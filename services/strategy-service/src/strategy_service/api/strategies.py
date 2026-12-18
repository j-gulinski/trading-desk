import json
import threading
import uuid
from concurrent.futures import Future, TimeoutError as FutureTimeout
from functools import partial

from bottle import request
from sqlalchemy.exc import SQLAlchemyError

from desk_domain.instruments import instrument_for
from desk_domain.providers import QUOTE_PROVIDERS
from desk_domain.trade_rules import validate_quantity
from desk_runtime.db import is_database_unavailable
from desk_runtime.functions import utcnow
from desk_runtime.http import json_error, json_response, normalized_uuid, query_text
from desk_runtime.logging_config import get_logger

from strategy_service.config import MAX_BAR_INTERVAL_SECONDS, settings
from strategy_service.engine.messages import ChartRequest, Create, Delete, SetPaused
from strategy_service.engine.preview import preview
from strategy_service.engine.replay import replay_summary
from strategy_service.engine.runner import Runner
from strategy_service.engine.running import EXECUTION_MODES, LIVE, PAPER
from strategy_service.engine.series import STALE, STALE_DATA, SeriesKey, data_status
from strategy_service.market.history import (
    MarketDataUnavailable, data_kind, intervals, provider_capabilities, watched_asset_class,
)
from strategy_service.persistence import strategies as stored_strategies
from strategy_service.persistence.strategies import ACTIVE, PAUSED
from strategy_service.strategies import SignalState, catalog, create_strategy
from strategy_service.trading.books import BooksUnavailable, fetch_book

log = get_logger(settings.runtime.service_name)

COMMAND_TIMEOUT_SECONDS = 5
MAX_REPLAY_BODY_BYTES = 32 * 1024 * 1024
CONFIG_FIELDS = (
    "strategy_id", "type", "params", "symbol", "market_data_provider", "asset_class",
    "bar_interval_seconds", "execution_mode", "book_id", "quantity", "status", "created_at",
)


def install(app, runner: Runner):
    commands = threading.Lock()
    app.route("/catalog", callback=get_catalog)
    app.route("/intervals", callback=get_intervals)
    app.route("/strategies", callback=partial(list_strategies, runner))
    app.route("/strategies", method="POST", callback=partial(post_strategy, runner))
    app.route("/strategies/preview", method="POST", callback=preview_strategy)
    app.route("/replay", method="POST", callback=post_replay)
    app.route("/strategies/<strategy_id>", callback=partial(get_strategy, runner))
    app.route("/strategies/<strategy_id>", method="PUT",
              callback=partial(put_strategy, runner, commands))
    app.route("/strategies/<strategy_id>", method="DELETE",
              callback=partial(delete_strategy, runner, commands))
    app.route("/strategies/<strategy_id>/state", callback=partial(get_strategy_state, runner))
    app.route("/strategies/<strategy_id>/bars", callback=partial(get_strategy_bars, runner))
    app.route("/strategies/<strategy_id>/replay", method="POST",
              callback=partial(post_strategy_replay, runner))


def get_catalog():
    return json_response(catalog())


def get_intervals():
    try:
        return json_response(intervals(provider_capabilities(settings.market_data_url)))
    except MarketDataUnavailable as error:
        log.warning("capabilities_unavailable", error=str(error))
        return json_error("Market Data is unavailable; try again", 503)


def list_strategies(runner):
    views = sorted(runner.snapshot.values(), key=lambda view: view.state["created_at"])
    return json_response([_state(view) for view in views])


def post_strategy(runner):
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
    try:
        execution_mode, book_id, quantity = _execution(body, key, asset_class)
    except ValueError as error:
        return json_error(str(error), 400)
    except BooksUnavailable as error:
        log.warning("books_unavailable", error=str(error))
        return json_error("Books is unavailable; try again", 503)

    stored = stored_strategies.StoredStrategy(
        str(uuid.uuid4()), strategy_type, params, key.provider, key.symbol, key.interval_seconds,
        asset_class, kind, execution_mode, book_id, quantity, utcnow(),
    )
    try:
        stored_strategies.insert_strategy(stored)
    except SQLAlchemyError as error:
        return database_error(error)
    reply = _send(runner, lambda future: Create(
        stored.strategy_id, strategy, strategy_type, params, key, kind, asset_class,
        stored.created_at, execution_mode, book_id, quantity, reply=future,
    ))
    if reply is None:
        return json_error("strategy runner is busy; try again", 503)
    view = runner.snapshot[reply]
    log.info("strategy_created", strategy_id=reply, type=strategy_type, provider=key.provider,
             symbol=key.symbol, interval_seconds=key.interval_seconds, params=params,
             execution_mode=execution_mode)
    return json_response(_state(view), 201)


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
    try:
        result = preview(strategy, key, kind, settings.market_data_url, settings.warmup_bars, utcnow())
    except MarketDataUnavailable as error:
        log.warning("preview_history_unavailable", error=str(error))
        return json_error("Market Data history is unavailable; try again", 503)
    return json_response({"asset_class": asset_class, **result})


def post_replay():
    body, refusal = _replay_body()
    if refusal is not None:
        return refusal
    try:
        strategy, _ = _strategy_params(body.get("type"), body.get("params"))
        return json_response(replay_summary(strategy, body.get("prices")))
    except ValueError as error:
        return json_error(str(error), 400)


def post_strategy_replay(runner, strategy_id):
    """A new instance with the running strategy's type and params; the running one is untouched."""
    view = _view(runner, strategy_id)
    if view is None:
        return _not_found(strategy_id)
    body, refusal = _replay_body()
    if refusal is not None:
        return refusal
    try:
        strategy, _ = _strategy_params(view.state["type"], view.state["params"])
        return json_response(replay_summary(strategy, body.get("prices")))
    except ValueError as error:
        return json_error(str(error), 400)


def _replay_body():
    """(the JSON object, None) or (None, the error response)."""
    if request.content_length > MAX_REPLAY_BODY_BYTES:
        return None, json_error(f"request body must be at most {MAX_REPLAY_BODY_BYTES:,} bytes", 413)
    try:
        body = json.loads(request.body.read())
    except (ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        return None, json_error("request body must be an object", 400)
    return body, None


def get_strategy(runner, strategy_id):
    view = _view(runner, strategy_id)
    if view is None:
        return _not_found(strategy_id)
    return json_response(_config(view))


def put_strategy(runner, commands, strategy_id):
    view = _view(runner, strategy_id)
    if view is None:
        return _not_found(strategy_id)
    body = request.json
    if not isinstance(body, dict) or len(body) != 1 or not body.keys() & {"status", "params"}:
        return json_error("request body must be an object with exactly one of status or params", 400)
    if "status" in body and body["status"] not in (ACTIVE, PAUSED):
        return json_error(f"status must be one of {ACTIVE}, {PAUSED}", 400)
    if "params" in body and not isinstance(body["params"], dict):
        return json_error("params must be an object", 400)
    strategy_id = view.state["strategy_id"]
    with commands:
        if "status" in body:
            response = _set_status(runner, strategy_id, body["status"] == PAUSED)
        else:
            response = _set_params(runner, view, body["params"])
        if response is not None:
            return response
        view = runner.snapshot.get(strategy_id)
    if view is None:
        return _not_found(strategy_id)
    return json_response(_state(view))


def _set_status(runner, strategy_id, paused):
    """None when the strategy is paused or resumed, else the error response."""
    try:
        if not stored_strategies.set_paused(strategy_id, paused, utcnow()):
            return _not_found(strategy_id)
    except SQLAlchemyError as error:
        return database_error(error)
    reply = _send(runner, lambda future: SetPaused(strategy_id, paused, future))
    if reply is None:
        return json_error("strategy runner is busy; try again", 503)
    if not reply:
        return _not_found(strategy_id)
    log.info("strategy_paused" if paused else "strategy_resumed", strategy_id=strategy_id)
    return None


def _set_params(runner, view, given):
    """None when the strategy runs with the new params, else the error response."""
    strategy_id = view.state["strategy_id"]
    try:
        strategy, params = _strategy_params(view.state["type"], given)
    except ValueError as error:
        return json_error(str(error), 400)
    try:
        stored = stored_strategies.update_params(strategy_id, params, utcnow())
    except SQLAlchemyError as error:
        return database_error(error)
    if stored is None:
        return _not_found(strategy_id)
    reply = _send(runner, lambda future: Create(
        strategy_id, strategy, stored.strategy_type, params,
        SeriesKey(stored.provider, stored.symbol, stored.interval_seconds), stored.data_kind,
        stored.asset_class, stored.created_at, stored.execution_mode, stored.book_id,
        stored.quantity, stored.anchor_bar_time, stored.paused, reply=future,
    ))
    if reply is None:
        return json_error("strategy runner is busy; try again", 503)
    log.info("strategy_updated", strategy_id=strategy_id, params=params)
    return None


def delete_strategy(runner, commands, strategy_id):
    with commands:
        view = _view(runner, strategy_id)
        if view is None:
            return _not_found(strategy_id)
        try:
            if not stored_strategies.delete_strategy(view.state["strategy_id"], utcnow()):
                return _not_found(strategy_id)
        except SQLAlchemyError as error:
            return database_error(error)
        deleted = _send(runner, lambda future: Delete(view.state["strategy_id"], future))
    if deleted is None:
        return json_error("strategy runner is busy; try again", 503)
    if not deleted:
        return _not_found(strategy_id)
    log.info("strategy_deleted", strategy_id=view.state["strategy_id"])
    return json_response(_config(view))


def get_strategy_state(runner, strategy_id):
    view = _view(runner, strategy_id)
    if view is None:
        return _not_found(strategy_id)
    return json_response(_state(view))


def get_strategy_bars(runner, strategy_id):
    view = _view(runner, strategy_id)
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
    strategy_id = view.state["strategy_id"]
    reply = _send(runner, lambda future: ChartRequest(strategy_id, future))
    if reply is None:
        return json_error("strategy runner is busy; try again", 503)
    if not reply:
        return _not_found(strategy_id)
    return json_response({
        "strategy_id": strategy_id,
        "bars": reply.bars[-limit:],
        "open_bar": reply.open_bar,
        "historical_simulation": reply.simulation,
        "since_start": reply.since_start,
    })


def _new_strategy(body):
    """Validates a request before Market Data is asked about the pair; raises ValueError."""
    strategy_type = body.get("type")
    strategy, params = _strategy_params(strategy_type, body.get("params"))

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


def _strategy_params(strategy_type, given):
    """The strategy and its params with the defaults filled in; raises ValueError."""
    entry = next((item for item in catalog() if item["type"] == strategy_type), None)
    if entry is None:
        raise ValueError(f"unknown strategy type: {strategy_type}")
    strategy = create_strategy(strategy_type, given)
    params = {name: spec["default"] for name, spec in entry["params"].items()} | (given or {})
    return strategy, params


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


def _execution(body, key, asset_class):
    """(execution_mode, book_id, quantity) for a strategy on a pair of `asset_class`; raises
    ValueError for a refused request and BooksUnavailable when Books does not answer."""
    execution_mode = body.get("execution_mode", PAPER)
    if execution_mode not in EXECUTION_MODES:
        raise ValueError("execution_mode must be one of " + ", ".join(EXECUTION_MODES))
    if execution_mode != LIVE:
        return execution_mode, None, None
    book_id = normalized_uuid(body.get("book_id"))
    if book_id is None:
        raise ValueError("book_id must be a UUID for a LIVE strategy")
    if body.get("quantity") is None:
        raise ValueError("quantity is required for a LIVE strategy")
    quantity = validate_quantity(instrument_for(asset_class, key.symbol), body["quantity"])
    book = fetch_book(settings.books_url, book_id)
    if book is None:
        raise ValueError(f"book {book_id} does not exist")
    if not book["is_active"]:
        raise ValueError(f"book {book['name']} is inactive")
    if book["expected_asset_class"] != asset_class:
        raise ValueError(
            f"book {book['name']} takes {book['expected_asset_class']}, not {asset_class}",
        )
    return execution_mode, book_id, quantity


def _send(runner, message_for):
    """The runner's reply, or None when it does not answer in time."""
    future = Future()
    runner.send(message_for(future))
    try:
        return future.result(timeout=COMMAND_TIMEOUT_SECONDS)
    except FutureTimeout:
        log.warning("runner_timeout")
        return None


def _view(runner, strategy_id):
    normalized = normalized_uuid(strategy_id)
    return None if normalized is None else runner.snapshot.get(normalized)


def _config(view):
    state = {**view.state, "status": _status(view)}
    return {name: state[name] for name in CONFIG_FIELDS}


def _state(view):
    now = utcnow()
    status, market_closed = data_status(view.loading, view.freshness, now)
    age = None
    if view.last_received_at is not None:
        age = round((now - view.last_received_at).total_seconds(), 1)
    state = view.state
    if status == STALE:
        state = {**state, "state": SignalState.WAIT, "reason": STALE_DATA}
    return {**state, "status": _status(view), "data_status": status,
            "market_closed": market_closed, "last_data_age_seconds": age}


def _status(view):
    return PAUSED if view.paused else ACTIVE


def database_error(error):
    if not is_database_unavailable(error):
        raise error
    log.warning("strategy_database_unavailable", error=type(error).__name__)
    return json_error("database is unavailable; try again", 503)


def _not_found(strategy_id):
    return json_error("strategy not found", 404, strategy_id=strategy_id)
