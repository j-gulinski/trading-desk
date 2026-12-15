from concurrent.futures import Future, TimeoutError as FutureTimeout
from datetime import timedelta

import bottle
from bottle import request

from desk_domain.providers import QUOTE_PROVIDERS
from desk_runtime.functions import utcnow
from desk_runtime.http import json_error, json_response, normalized_uuid, query_text
from desk_runtime.logging_config import get_logger

from strategy_service.config import MAX_BAR_INTERVAL_SECONDS, settings
from strategy_service.engine.chart import replay_history, simulate
from strategy_service.engine.history_loader import HISTORY_WINDOW_MINUTES
from strategy_service.engine.messages import Create, Delete
from strategy_service.engine.series import SeriesKey
from strategy_service.market.bars import BARS
from strategy_service.market.history import (
    MarketDataUnavailable, data_kind, fetch_bars, fetch_quotes, intervals, provider_capabilities,
    watched_asset_class,
)
from strategy_service.state import runner
from strategy_service.strategies import SignalState, catalog, create_strategy

log = get_logger(settings.runtime.service_name)
app = bottle.Bottle()

COMMAND_TIMEOUT_SECONDS = 5
# A preview accepts provider bars one bar behind, so editing parameters reuses the stored bars.
PREVIEW_MAX_MISSING_BARS = 1
CONFIG_FIELDS = (
    "strategy_id", "type", "params", "symbol", "market_data_provider", "asset_class",
    "bar_interval_seconds", "status", "created_at",
)


@app.route("/catalog")
def get_catalog():
    return json_response(catalog())


@app.route("/intervals")
def get_intervals():
    try:
        return json_response(intervals(provider_capabilities(settings.market_data_url)))
    except MarketDataUnavailable as error:
        log.warning("capabilities_unavailable", error=str(error))
        return json_error("Market Data is unavailable; try again", 503)


@app.route("/strategies")
def list_strategies():
    views = sorted(runner.snapshot.values(), key=lambda view: view.state["created_at"])
    return json_response([_state(view) for view in views])


@app.route("/strategies", method="POST")
def post_strategy():
    body = request.json
    if not isinstance(body, dict):
        return json_error("request body must be an object", 400)
    try:
        strategy_type, params, strategy, key = _new_strategy(body)
    except ValueError as error:
        return json_error(str(error), 400)

    asset_class, kind, refusal = _source(body, key)
    if refusal is not None:
        return refusal

    reply = _send(lambda future: Create(strategy, strategy_type, params, key, kind, asset_class, future))
    if reply is None:
        return json_error("strategy runner is busy; try again", 503)
    view = runner.snapshot[reply]
    log.info("strategy_created", strategy_id=reply, type=strategy_type, provider=key.provider,
             symbol=key.symbol, interval_seconds=key.interval_seconds, params=params)
    return json_response(_state(view), 201)


@app.route("/strategies/preview", method="POST")
def preview_strategy():
    body = request.json
    if not isinstance(body, dict):
        return json_error("request body must be an object", 400)
    try:
        _, _, strategy, key = _new_strategy(body)
    except ValueError as error:
        return json_error(str(error), 400)
    asset_class, kind, refusal = _source(body, key)
    if refusal is not None:
        return refusal

    freshness = None
    try:
        if kind == BARS:
            observations, freshness = fetch_bars(
                settings.market_data_url, key.provider, key.symbol, key.interval_seconds,
                settings.warmup_bars, PREVIEW_MAX_MISSING_BARS,
            )
        else:
            since = utcnow() - timedelta(minutes=HISTORY_WINDOW_MINUTES)
            observations = fetch_quotes(settings.market_data_url, key.provider, key.symbol, since)
    except MarketDataUnavailable as error:
        log.warning("preview_history_unavailable", error=str(error))
        return json_error("Market Data history is unavailable; try again", 503)
    entries = replay_history(strategy, key, observations, settings.warmup_bars)
    return json_response({
        "asset_class": asset_class,
        "data_kind": kind,
        "data_freshness": freshness,
        "state": strategy.state,
        "reason": strategy.reason,
        "warmup": {
            "required_bars": strategy.required_bars,
            "bars_seen": strategy.bars_seen,
            "ready": strategy.state != SignalState.WAIT,
        },
        "bars": entries,
        "historical_simulation": simulate(entries),
    })


@app.route("/strategies/<strategy_id>")
def get_strategy(strategy_id):
    view = _view(strategy_id)
    if view is None:
        return _not_found(strategy_id)
    return json_response({name: view.state[name] for name in CONFIG_FIELDS})


@app.route("/strategies/<strategy_id>", method="DELETE")
def delete_strategy(strategy_id):
    view = _view(strategy_id)
    if view is None:
        return _not_found(strategy_id)
    deleted = _send(lambda future: Delete(view.state["strategy_id"], future))
    if deleted is None:
        return json_error("strategy runner is busy; try again", 503)
    if not deleted:
        return _not_found(strategy_id)
    log.info("strategy_deleted", strategy_id=view.state["strategy_id"])
    return json_response({name: view.state[name] for name in CONFIG_FIELDS})


@app.route("/strategies/<strategy_id>/state")
def get_strategy_state(strategy_id):
    view = _view(strategy_id)
    if view is None:
        return _not_found(strategy_id)
    return json_response(_state(view))


@app.route("/strategies/<strategy_id>/bars")
def get_strategy_bars(strategy_id):
    view = _view(strategy_id)
    if view is None:
        return _not_found(strategy_id)
    limit_text = query_text("limit")
    limit = settings.warmup_bars
    if limit_text is not None:
        try:
            limit = int(limit_text)
        except ValueError:
            limit = 0
        if not 1 <= limit <= settings.warmup_bars:
            return json_error(f"limit must be an integer between 1 and {settings.warmup_bars}", 400)
    return json_response({
        "strategy_id": view.state["strategy_id"],
        "bars": view.bars[-limit:],
        "open_bar": view.open_bar,
        "historical_simulation": view.simulation,
        "since_start": view.since_start,
    })


def _new_strategy(body):
    """Validates a request before Market Data is asked about the pair; raises ValueError."""
    strategy_type = body.get("type")
    entry = next((item for item in catalog() if item["type"] == strategy_type), None)
    if entry is None:
        raise ValueError(f"unknown strategy type: {strategy_type}")
    given = body.get("params")
    strategy = create_strategy(strategy_type, given)
    params = {name: spec["default"] for name, spec in entry["params"].items()} | (given or {})

    provider = body.get("market_data_provider")
    if provider not in QUOTE_PROVIDERS:
        raise ValueError("market_data_provider must be one of " + ", ".join(QUOTE_PROVIDERS))
    symbol = body.get("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol is required")
    interval = body.get("bar_interval_seconds", settings.default_bar_interval_seconds)
    if type(interval) is not int or not 0 <= interval <= MAX_BAR_INTERVAL_SECONDS:
        raise ValueError(f"bar_interval_seconds must be an integer between 0 and {MAX_BAR_INTERVAL_SECONDS}")
    return strategy_type, params, strategy, SeriesKey(provider, symbol.strip().upper(), interval)


def _source(body, key):
    """The pair's asset class from the watchlist and how its bars arrive, or (None, None, the
    error response)."""
    try:
        capabilities = provider_capabilities(settings.market_data_url)
        asset_class = watched_asset_class(settings.market_data_url, key.provider, key.symbol)
    except MarketDataUnavailable as error:
        log.warning("watchlist_unavailable", error=str(error))
        return None, None, json_error("Market Data is unavailable; try again", 503)
    kind = data_kind(capabilities, key.provider, key.interval_seconds)
    if kind is None:
        served = intervals(capabilities).get(key.provider, [])
        return None, None, json_error(
            f"{key.provider} serves bar_interval_seconds {', '.join(map(str, served)) or 'none'}", 400,
        )
    if asset_class is None:
        return None, None, json_error(f"{key.symbol} is not on the {key.provider} watchlist", 409)
    requested_class = body.get("asset_class")
    if requested_class is not None and requested_class != asset_class:
        return None, None, json_error(f"{key.symbol} is {asset_class} on the watchlist", 400)
    return asset_class, kind, None


def _send(message_for):
    """The runner's reply, or None when it does not answer in time."""
    future = Future()
    runner.send(message_for(future))
    try:
        return future.result(timeout=COMMAND_TIMEOUT_SECONDS)
    except FutureTimeout:
        log.warning("runner_timeout")
        return None


def _view(strategy_id):
    normalized = normalized_uuid(strategy_id)
    return None if normalized is None else runner.snapshot.get(normalized)


def _state(view):
    age = None
    if view.last_received_at is not None:
        age = round((utcnow() - view.last_received_at).total_seconds(), 1)
    return {**view.state, "last_data_age_seconds": age}


def _not_found(strategy_id):
    return json_error("strategy not found", 404, strategy_id=strategy_id)
