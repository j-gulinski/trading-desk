import uuid

from sqlalchemy import func
from sqlalchemy.orm import contains_eager

from desk_domain.contract_data import trade_instrument, trade_terms
from desk_domain.fx import official_rates
from desk_domain.instruments import type_view
from desk_domain.models import (
    AuditLog,
    Book,
    Instrument,
    MarketDataSpotPrice,
    Trade,
    Valuation,
)
from desk_domain.providers import OFFICIAL_FIXING_PROVIDERS
from desk_domain.trade_records import active_trades, closed_totals, trade_fields
from desk_domain.valuation_records import valuation_fields
from desk_runtime.db import snapshot_session


def _trade_record(trade: Trade) -> dict:
    instrument = trade_instrument(trade)
    return {
        **trade_fields(trade, instrument),
        **type_view(instrument),
        "position_size": instrument.position_size(trade.quantity),
        "quoted_trade_price": instrument.quoted_price(trade.trade_price),
        "closed_at": trade.closed_at,
        "close_price": trade.close_price,
        "quoted_close_price": instrument.quoted_price(trade.close_price),
        "close_reason": trade.close_reason,
        "entry_price_timestamp": trade.entry_price_timestamp,
        "entry_snapshot_id": trade.entry_snapshot_id,
        "close_price_timestamp": trade.close_price_timestamp,
        "close_snapshot_id": trade.close_snapshot_id,
        "client_seen_price": trade.client_seen_price,
        "client_request_id": trade.client_request_id,
        "source": trade.source,
        "created_by_service": trade.created_by_service,
        "terms": trade_terms(trade, instrument),
        "model_priced": instrument.ticket_kind != "spot",
    }


def list_trades(session, *, book_id=None, asset_class=None, status=None, symbol=None,
                client_request_ids=None, limit=100, offset=0) -> list[dict]:
    query = session.query(Trade).join(Trade.instrument).options(contains_eager(Trade.instrument))
    if book_id is not None:
        query = query.filter(Trade.book_id == uuid.UUID(book_id))
    if asset_class is not None:
        query = query.filter(Instrument.asset_class == asset_class)
    if status is not None:
        query = query.filter(Trade.status == status)
    if symbol is not None:
        query = query.filter(Instrument.symbol == symbol)
    if client_request_ids is not None:
        query = query.filter(Trade.client_request_id.in_(client_request_ids))
    rows = query.order_by(Trade.opened_at.desc(), Trade.trade_id.desc()).limit(limit).offset(offset).all()
    return [_trade_record(row) for row in rows]


def get_trade(session, trade_id: str) -> dict | None:
    row = session.get(Trade, uuid.UUID(trade_id))
    return _trade_record(row) if row else None


def latest_valuations(session, trade_ids: list[str]) -> dict[str, dict]:
    if not trade_ids:
        return {}
    rows = (
        session.query(Valuation)
        .filter(Valuation.trade_id.in_([uuid.UUID(trade_id) for trade_id in trade_ids]))
        .order_by(Valuation.trade_id, Valuation.valuation_time.desc())
        .distinct(Valuation.trade_id)
        .all()
    )
    return {str(row.trade_id): valuation_fields(row) for row in rows}


def valuation_history(session, trade_id: str, limit: int = 100) -> list[dict]:
    rows = (
        session.query(Valuation)
        .filter(Valuation.trade_id == uuid.UUID(trade_id))
        .order_by(Valuation.valuation_time.desc())
        .limit(limit)
        .all()
    )
    return [valuation_fields(row) for row in rows]


def audit_logs(session, trade_id: str, limit: int = 100) -> list[dict]:
    rows = (
        session.query(AuditLog)
        .filter(AuditLog.entity_id == trade_id)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "created_at": a.created_at,
            "service_name": a.service_name,
            "event_type": a.event_type,
            "severity": a.severity,
            "message": a.message,
        }
        for a in rows
    ]


def book_counts(session):
    rows = (
        session.query(
            Book.book_id, Book.name,
            func.count(Trade.trade_id).filter(Trade.status == "ACTIVE"),
            func.count(Trade.trade_id).filter(Trade.status == "CLOSED"),
        )
        .outerjoin(Trade, Trade.book_id == Book.book_id)
        .group_by(Book.book_id)
        .order_by(Book.name)
    )
    return [
        {"book_id": str(book_id), "name": name, "active_trades": active, "closed_trades": closed}
        for book_id, name, active, closed in rows
    ]


def _rates(session):
    spot = MarketDataSpotPrice
    rows = session.query(spot.provider, spot.symbol, spot.mid, spot.provider_timestamp).filter(
        spot.provider.in_(OFFICIAL_FIXING_PROVIDERS), spot.asset_class == "FX",
    )
    return official_rates(rows)


def book_snapshot(*, include_rates):
    # Reading across two commits could count the same trade as both active and closed.
    with snapshot_session() as session:
        books = {
            str(book.book_id): {
                "book_id": str(book.book_id),
                "name": book.name,
                "expected_asset_class": book.expected_asset_class,
                "is_active": book.is_active,
                "active": [],
                "closed": [],
            }
            for book in session.query(Book).order_by(Book.created_at)
        }
        for trade in active_trades(session):
            books[trade.book_id]["active"].append(trade)
        for row in closed_totals(session):
            books[row["book_id"]]["closed"].append(row)
        rates = _rates(session) if include_rates else {}
    return list(books.values()), rates
