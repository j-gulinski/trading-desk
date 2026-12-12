"""Active trade records and realized totals shared by the read models."""

from decimal import Decimal

from sqlalchemy import and_, func

from desk_domain.models import Trade, Valuation

from desk_domain.contract_data import trade_instrument, trade_terms

# Instrument terms and trade metadata are read from JSONB, so a JSON round trip changes
# only the Decimal columns.
_MONEY_FIELDS = ("quantity", "trade_price")
# trade_opened adds these next to the record.
_EVENT_FIELDS = ("status", "opened_at")


def active_trade_record(trade, book_name) -> dict:
    return {
        "trade_id": str(trade.trade_id),
        "book_id": str(trade.book_id),
        "book_name": book_name,
        "asset_class": trade.instrument.asset_class,
        "symbol": trade.instrument.symbol,
        "side": trade.side,
        "quantity": trade.quantity,
        "trade_price": trade.trade_price,
        "currency": trade.trade_currency,
        "market_data_provider": trade.market_data_provider,
        "metadata": trade_terms(trade, trade_instrument(trade)),
    }


def active_trade_from_json(data) -> dict:
    """The active_trade_record behind a trade_opened event's "trade" object."""
    return {
        key: Decimal(value) if key in _MONEY_FIELDS else value
        for key, value in data.items() if key not in _EVENT_FIELDS
    }


def closed_totals(session) -> list[dict]:
    """Closed trade count and final realized P&L per book and currency."""
    final = and_(
        Valuation.trade_id == Trade.trade_id,
        Valuation.valuation_payload["final"].as_boolean().is_(True),
    )
    rows = (
        session.query(
            Trade.book_id,
            Trade.trade_currency,
            func.count(Trade.trade_id),
            func.coalesce(func.sum(Valuation.realized_pnl), 0),
        )
        .outerjoin(Valuation, final)
        .filter(Trade.status == "CLOSED")
        .group_by(Trade.book_id, Trade.trade_currency)
        .all()
    )
    return [
        {
            "book_id": str(book_id),
            "currency": currency,
            "trades": trades,
            "realized_pnl": realized_pnl,
        }
        for book_id, currency, trades, realized_pnl in rows
    ]
