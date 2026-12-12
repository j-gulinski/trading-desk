import time
import uuid
import bottle
from bottle import request, response

from trade_action_service import order_queue
from trade_action_service.trade_handlers import ACTIONS, OUTCOME_ACTIONS, REJECTED_EVENT
from trade_action_service.trade_stream import hub
from desk_domain.active_set import load_active_set
from desk_domain.curve_registry import latest_curve_sets
from desk_runtime.db import session_scope
from desk_runtime.event_log import event_stream, first_outcome, relay_health, relay_started
from desk_runtime.functions import utcnow
from desk_domain.providers import QUOTE_PROVIDERS, supports_quotes
from desk_domain.symbols import watchlist_spot_catalog
from desk_domain.term_schemas import public_term_schemas
from desk_runtime.http import json_error, json_response
from desk_runtime.lifecycle import add_health_fields, add_readiness_check, on_stop

app = bottle.Bottle()
add_health_fields(relay_health)
add_health_fields(order_queue.health_fields)
add_readiness_check("event_relay", relay_started)
add_readiness_check("order_worker", order_queue.worker_alive)
on_stop(order_queue.stop_accepting)
MAX_EVENT_ID = 2 ** 63 - 1
MAX_REQUEST_ID_LENGTH = 128


def _normalize_text(intent, field, required=False):
    value = intent.get(field)
    if value is None:
        if required:
            raise ValueError(f"{field} must be a non-empty string")
        return
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    intent[field] = value.strip()


def _normalize_uuid(intent, field):
    try:
        intent[field] = str(uuid.UUID(str(intent.get(field))))
    except ValueError:
        raise ValueError(f"{field} must be a UUID") from None


def _normalize(body):
    """The request as an order intent; raises ValueError with the 400 message."""
    if not isinstance(body, dict):
        raise ValueError("request body must be an object")
    intent = dict(body)
    raw_action = intent.get("action_type", "OPEN_TRADE")
    if not isinstance(raw_action, str) or not raw_action.strip():
        raise ValueError("action_type must be a non-empty string")
    action = raw_action.strip().upper()
    intent["action_type"] = action
    if action not in ACTIONS:
        raise ValueError(f"unknown action type: {action}")
    _normalize_text(intent, "client_request_id", required=True)
    if len(intent["client_request_id"]) > MAX_REQUEST_ID_LENGTH:
        raise ValueError(f"client_request_id must be at most {MAX_REQUEST_ID_LENGTH} characters")

    if action == "OPEN_TRADE":
        intent.pop("trade_id", None)
        for field in ("asset_class", "side"):
            _normalize_text(intent, field, required=True)
        for field in ("symbol", "currency", "market_data_provider", "source"):
            if field in intent:
                _normalize_text(intent, field)
        _normalize_uuid(intent, "book_id")
        intent["trade_id"] = str(uuid.uuid4())
    elif action == "CLOSE_TRADE":
        _normalize_uuid(intent, "trade_id")
        if "close_reason" in intent:
            _normalize_text(intent, "close_reason")
    elif action == "REASSIGN_TRADES":
        for field in ("book_id", "target_book_id"):
            _normalize_uuid(intent, field)
    return intent


def _tradeable_instruments(session):
    return sorted(
        (
            {
                "symbol": entry.symbol,
                "asset_class": entry.asset_class,
                "currency": entry.currency,
                "providers": sorted(
                    provider for provider in QUOTE_PROVIDERS
                    if entry.serves_open(provider)
                ),
                "capabilities": {
                    provider: supports_quotes(provider, entry.asset_class)
                    for provider in QUOTE_PROVIDERS
                },
            }
            for entry in load_active_set(session).values() if entry.tradeable
        ),
        key=lambda item: item["symbol"],
    )


@app.route("/instruments/term-schemas")
def term_schemas():
    with session_scope() as session:
        spot_catalog = watchlist_spot_catalog(session)
        curves = latest_curve_sets(session)
        instruments = _tradeable_instruments(session)
    return json_response({
        "instruments": instruments,
        "schemas": public_term_schemas(spot_catalog, curves),
        "curves": curves,
    })


@app.route("/trade-actions", method="POST")
def trade_action():
    """Queues the action for the order worker; no database access on this path."""
    body = request.json
    try:
        intent = _normalize(body)
    except ValueError as error:
        return json_error(str(error), 400)
    order = order_queue.Order(
        client_request_id=intent["client_request_id"],
        action_type=intent["action_type"],
        payload=intent,
        received_at=utcnow(),
        received_monotonic=time.monotonic(),
    )
    submitted = order_queue.submit(order)
    if submitted in ("full", "stopping"):
        # Full and stopping mean the same to the sender: nothing was accepted; resend later.
        response.set_header("Retry-After", "1")
        return json_error("trade action queue is full; retry later", 503)
    body = {"status": "accepted", "client_request_id": order.client_request_id,
            "action_type": order.action_type, "order_status": "RECEIVED"}
    if submitted == "duplicate":
        body["idempotent_replay"] = True
    return json_response(body, 202)


def _outcome_body(client_request_id, record):
    payload = record.payload
    rejected = record.event_type == REJECTED_EVENT
    if rejected:
        action_type = payload.get("action_type")
        trade_id = payload.get("trade_id")
    else:
        action_type = OUTCOME_ACTIONS.get(record.event_type)
        trade_id = (payload.get("trade") or {}).get("trade_id") or payload.get("trade_id")
    return {
        "client_request_id": client_request_id,
        "action_type": action_type,
        "order_status": "REJECTED" if rejected else "EXECUTED",
        "trade_id": trade_id,
        "event_id": record.event_id,
        "processed_at": record.created_at,
        "result": payload.get("result"),
        "reject_reason": payload.get("reason") if rejected else None,
    }


@app.route("/trade-actions/<client_request_id:path>")
def trade_action_status(client_request_id):
    """RECEIVED while queued or executing, then the first outcome recorded for the key;
    404 when the key was never accepted, was lost with a restart or was released without an
    outcome after an internal error."""
    order = order_queue.pending(client_request_id)
    if order is not None:
        return json_response({
            "client_request_id": client_request_id, "action_type": order.action_type,
            "order_status": "RECEIVED", "received_at": order.received_at, "trade_id": None,
            "event_id": None, "processed_at": None, "result": None, "reject_reason": None,
        })
    with session_scope() as session:
        record = first_outcome(session, client_request_id)
    if record is None:
        return json_error("unknown client_request_id", 404)
    return json_response(_outcome_body(client_request_id, record))


@app.route("/queue/status")
def queue_status():
    return json_response(order_queue.status())


def _stream_offset():
    """The event_id to replay after: Last-Event-ID, else ?after=; None for live events only."""
    raw = (request.get_header("Last-Event-ID") or "").strip()
    source = "Last-Event-ID"
    if not raw:
        raw = (request.query.get("after") or "").strip()
        source = "after"
    if not raw:
        return None
    if not (raw.isascii() and raw.isdigit()) or int(raw) > MAX_EVENT_ID:
        raise ValueError(f"{source} must be a non-negative integer event id")
    return int(raw)


@app.route("/trade-stream")
def trade_stream():
    try:
        after_id = _stream_offset()
    except ValueError as error:
        return json_error(str(error), 400)
    if not relay_started():
        response.set_header("Retry-After", "1")
        return json_error("trade stream is starting; retry later", 503)
    response.content_type = "text/event-stream"
    response.set_header("Cache-Control", "no-cache")
    return event_stream(hub, after_id)
