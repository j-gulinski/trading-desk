import json
from collections import defaultdict
from decimal import Decimal

from desk_domain import fx
from desk_domain.instruments import instrument_for, type_view, type_view_for
from desk_domain.quotes import as_decimal
from desk_domain.valuation_records import valuation_fields
from desk_pricing.valuation import notional, signed_quantity

from blotter_service import live_valuations, repository

ZERO = Decimal(0)
METRICS = ("gross_entry", "unrealized", "realized", "total")


def _stored_view(trade: dict, row: dict) -> dict:
    payload = row["valuation_payload"]
    price = as_decimal(payload.get("current_price", payload.get("close_price")))
    instrument = instrument_for(trade["asset_class"], trade["symbol"], trade["terms"])
    return {**row, "quoted_price": instrument.quoted_price(price), "source": "valuations-db"}


def _live_valuation(trade: dict) -> dict | None:
    if trade["status"] != "ACTIVE":
        return None
    valuation = live_valuations.get(trade["trade_id"], trade["book_id"])
    if valuation is None:
        return None
    return {**valuation_fields(valuation), "quoted_price": valuation.quoted_price, "source": "valuation-stream"}


def list_trades(session, **filters) -> list[dict]:
    trades = repository.list_trades(session, **filters)
    for trade in trades:
        trade["latest_valuation"] = _live_valuation(trade)
    stored = repository.latest_valuations(
        session, [trade["trade_id"] for trade in trades if trade["latest_valuation"] is None]
    )
    for trade in trades:
        if trade["latest_valuation"] is None and trade["trade_id"] in stored:
            trade["latest_valuation"] = _stored_view(trade, stored[trade["trade_id"]])
    return trades


def trade_detail(session, trade_id: str) -> dict | None:
    trade = repository.get_trade(session, trade_id)
    if trade is None:
        return None
    history = repository.valuation_history(session, trade_id)
    latest = _live_valuation(trade)
    if latest is None and history:
        latest = _stored_view(trade, history[0])
    return {
        "trade": trade,
        "latest_valuation": latest,
        "valuation_history": history,
        "audit_logs": repository.audit_logs(session, trade_id),
    }


STATUS_RANK = {"LIVE": 0, "MARKET_CLOSED": 1, "STALE": 2}


def _position(instrument, provider, rows):
    trades = [trade for trade, _ in rows]
    marks = [mark for _, mark in rows if mark is not None]
    current = max(marks, key=lambda mark: mark.valuation_time, default=None)
    payload = current.valuation_payload if current else {}
    gross = sum(trade.quantity for trade in trades)
    net = sum(signed_quantity(trade.side, trade.quantity) for trade in trades)
    average = sum(trade.quantity * trade.trade_price for trade in trades) / gross
    status = "PENDING"
    if len(marks) == len(trades):
        states = (mark.valuation_payload.get("status") or "STALE" for mark in marks)
        status = max(states, key=lambda value: STATUS_RANK.get(value, 2))
    return {
        "contract_key": json.dumps(instrument.as_terms(), sort_keys=True),
        "symbol": instrument.symbol,
        "currency": instrument.currency,
        "asset_class": instrument.asset_class,
        **type_view(instrument),
        "market_data_provider": provider,
        "terms": trades[0].terms,
        "trades": len(trades),
        "net_quantity": net,
        "net_size": instrument.position_size(net),
        "average_entry": average,
        "quoted_average_entry": instrument.quoted_price(average),
        "unrealized_pnl": sum((mark.unrealized_pnl for mark in marks), ZERO),
        "current_price": payload.get("current_price"),
        "quoted_current_price": current.quoted_price if current else None,
        "valuation_time": current.valuation_time if current else None,
        "oldest_valuation_time": min((mark.valuation_time for mark in marks), default=None),
        "market_data_timestamp": current.market_data_timestamp if current else None,
        "oldest_market_data_timestamp": min(
            (mark.market_data_timestamp for mark in marks if mark.market_data_timestamp), default=None,
        ),
        "valuation_payload": payload,
        "status": status,
        "stale_at": min((mark.valuation_payload["stale_at"] for mark in marks
                         if mark.valuation_payload.get("stale_at")), default=None),
        "unvalued": len(trades) - len(marks),
    }


def _book_summary(book: dict) -> dict:
    active, closed = book["active"], book["closed"]
    totals = defaultdict(lambda: dict.fromkeys(METRICS, ZERO))
    grouped = defaultdict(list)
    for trade in active:
        mark = live_valuations.get(trade.trade_id, trade.book_id)
        provider = trade.market_data_provider or (mark.market_data_provider if mark else None)
        instrument = trade.instrument
        grouped[instrument, provider].append((trade, mark))
        amounts = totals[instrument.currency]
        amounts["gross_entry"] += notional(trade.trade_price, trade.quantity, instrument.multiplier)
        if mark:
            amounts["unrealized"] += mark.unrealized_pnl
    for row in closed:
        totals[row["currency"]]["realized"] = row["realized_pnl"]
    for amounts in totals.values():
        amounts["total"] = amounts["unrealized"] + amounts["realized"]
    positions = [_position(instrument, provider, rows) for (instrument, provider), rows in grouped.items()]
    positions.sort(key=lambda row: (row["symbol"], row["market_data_provider"] or "", row["currency"]))
    subtotals = [{"currency": code, "values": totals[code]} for code in sorted(totals)]
    single = _reported(subtotals, None, {})
    return {
        "book_id": book["book_id"],
        "name": book["name"],
        "expected_asset_class": book["expected_asset_class"],
        **type_view_for(book["expected_asset_class"]),
        "is_active": book["is_active"],
        "active_trades": len(active),
        "closed_trades": sum(row["trades"] for row in closed),
        "gross_entry_value": single["gross_entry"],
        "realized_pnl": single["realized"],
        "unrealized_pnl": single["unrealized"],
        "total_pnl": single["total"],
        "currency": single["currency"],
        "subtotals": subtotals,
        "positions": positions,
    }


def _portfolio_subtotals(books: list[dict]) -> list[dict]:
    totals: dict[str, dict] = {}
    for book in books:
        for row in book["subtotals"]:
            values = totals.setdefault(row["currency"], dict.fromkeys(METRICS, ZERO))
            for metric in METRICS:
                values[metric] += row["values"][metric]
    return [{"currency": currency, "values": totals[currency]} for currency in sorted(totals)]


def _fx_view(conversion: dict | None) -> dict | None:
    if conversion is None:
        return None
    if conversion["rate"] is None:
        return {"reason": conversion["reason"]}
    return {key: conversion[key] for key in ("rate", "path", "provider", "as_of")}


def _reported(subtotals: list[dict], currency: str | None, conversions: dict) -> dict:
    """Amounts in the reporting currency; all null when any currency cannot be converted."""
    if currency is None:
        if len(subtotals) != 1:
            return {"currency": None, **dict.fromkeys(METRICS), "excluded": []}
        return {"currency": subtotals[0]["currency"], **subtotals[0]["values"], "excluded": []}
    amounts = dict.fromkeys(METRICS, ZERO)
    excluded = []
    for row in subtotals:
        conversion = conversions[row["currency"]]
        if conversion["rate"] is None:
            excluded.append({"currency": row["currency"], "reason": conversion["reason"]})
            continue
        for metric in METRICS:
            amounts[metric] += row["values"][metric] * conversion["rate"]
    if excluded:
        amounts = dict.fromkeys(METRICS)
    return {"currency": currency, **amounts, "excluded": excluded}


def books_summary(currency: str | None = None) -> dict:
    snapshot, rates = repository.book_snapshot(include_rates=currency is not None)
    books = [_book_summary(book) for book in snapshot]
    subtotals = _portfolio_subtotals(books)
    conversions = {
        row["currency"]: fx.resolve_rate(row["currency"], currency, rates)
        for row in subtotals
    } if currency else {}
    for book in books:
        book["reported"] = _reported(book["subtotals"], currency, conversions)
    return {
        "currency": currency,
        "books": books,
        "portfolio": {
            "book_count": len(books),
            "active_trades": sum(book["active_trades"] for book in books),
            "closed_trades": sum(book["closed_trades"] for book in books),
            "subtotals": [
                {**row, "fx": _fx_view(conversions.get(row["currency"]))} for row in subtotals
            ],
            "reported": _reported(subtotals, currency, conversions),
        },
    }
