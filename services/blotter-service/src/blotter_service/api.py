import re

import bottle

from blotter_service import live_valuations, repository, service
from desk_runtime.db import snapshot_session
from desk_runtime.http import json_error, json_response, normalized_uuid, query_text, query_upper
from desk_runtime.lifecycle import add_health_fields

app = bottle.Bottle()
MAX_TRADE_PAGE_SIZE = 500
add_health_fields(lambda: {"live_valuations": live_valuations.count()})


def _trade_query():
    try:
        limit = int(query_text("limit", 100))
        offset = int(query_text("offset", 0))
    except ValueError:
        bottle.abort(400, "limit and offset must be integers")
    if not 1 <= limit <= MAX_TRADE_PAGE_SIZE:
        bottle.abort(400, f"limit must be between 1 and {MAX_TRADE_PAGE_SIZE}")
    if offset < 0:
        bottle.abort(400, "offset must be zero or greater")
    book = query_text("book_id")
    book_id = normalized_uuid(book)
    if book and not book_id:
        bottle.abort(400, "book_id must be a UUID")
    keys = query_text("client_request_id")
    if keys is not None:
        keys = [key.strip() for key in keys.split(",") if key.strip()]
    if "client_request_id" in bottle.request.query and not keys:
        bottle.abort(400, "client_request_id must not be empty")
    if keys is not None and len(keys) > MAX_TRADE_PAGE_SIZE:
        bottle.abort(400, f"client_request_id takes at most {MAX_TRADE_PAGE_SIZE} ids")
    return {
        "book_id": book_id,
        "asset_class": query_text("asset_class"),
        "status": query_text("status"),
        "symbol": query_text("symbol"),
        "client_request_ids": keys,
        "limit": limit,
        "offset": offset,
    }


@app.route("/books/summary")
def books_summary():
    currency = query_upper("currency")
    if currency and not re.fullmatch(r"[A-Z]{3}", currency):
        return json_error("currency must be a 3-letter ISO currency code", 400)
    return json_response(service.books_summary(currency))


@app.route("/trades/overview")
def trades_overview():
    filters = _trade_query()
    with snapshot_session() as session:
        trades = service.list_trades(session, **filters)
        books = repository.book_counts(session)
    return json_response({"trades": trades, "books": books})


@app.route("/trades")
def list_trades():
    filters = _trade_query()
    with snapshot_session() as session:
        trades = service.list_trades(session, **filters)
    return json_response(trades)


def _trade_response(trade_id, read):
    normalized = normalized_uuid(trade_id)
    if normalized:
        with snapshot_session() as session:
            result = read(session, normalized)
        if result is not None:
            return json_response(result)
    return json_error("trade not found", 404, trade_id=trade_id)


@app.route("/trades/<trade_id>")
def trade_detail(trade_id):
    return _trade_response(trade_id, service.trade_detail)


@app.route("/trades/<trade_id>/valuations")
def trade_valuations(trade_id):
    return _trade_response(trade_id, repository.valuation_history)


@app.route("/trades/<trade_id>/audit-logs")
def trade_audit_logs(trade_id):
    return _trade_response(trade_id, repository.audit_logs)
