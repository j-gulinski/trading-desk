from functools import partial

from bottle import response
from sqlalchemy.exc import SQLAlchemyError

from desk_runtime.http import json_error, json_response, normalized_uuid, query_text
from desk_runtime.streams import EventHub

from strategy_service.api.strategies import database_error
from strategy_service.engine.runner import Runner
from strategy_service.persistence.signals import recent_signals

SIGNALS_LIMIT = 100
SIGNALS_MAX_LIMIT = 1000


def install(app, runner: Runner, hub: EventHub):
    app.route("/signals", callback=list_signals)
    app.route("/signals/latest", callback=partial(latest_signals, runner))
    app.route("/signals/stream", callback=partial(signal_stream, hub))


def list_signals():
    strategy_text = query_text("strategy_id")
    strategy_id = None if strategy_text is None else normalized_uuid(strategy_text)
    if strategy_text is not None and strategy_id is None:
        return json_error("strategy_id must be a UUID", 400)
    limit_text = query_text("limit")
    try:
        limit = SIGNALS_LIMIT if limit_text is None else int(limit_text)
    except ValueError:
        limit = 0
    if not 1 <= limit <= SIGNALS_MAX_LIMIT:
        return json_error(f"limit must be an integer between 1 and {SIGNALS_MAX_LIMIT}", 400)
    try:
        return json_response(recent_signals(strategy_id, query_text("symbol"), limit))
    except SQLAlchemyError as error:
        return database_error(error)


def latest_signals(runner):
    """The last signal of each running strategy, from memory."""
    views = runner.snapshot.values()
    return json_response([view.last_signal for view in views if view.last_signal is not None])


def signal_stream(hub):
    response.content_type = "text/event-stream"
    response.set_header("Cache-Control", "no-cache")
    return hub.subscribe()
