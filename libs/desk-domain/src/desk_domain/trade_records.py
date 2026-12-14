from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import and_, func

from desk_domain.contract_data import trade_instrument, trade_terms
from desk_domain.instruments import FinancialInstrument, instrument_for
from desk_domain.models import Book, Trade, Valuation


@dataclass(frozen=True, slots=True, kw_only=True)
class TradeRecord:
    """Detached contract and execution terms shared by Pricing and Blotter."""

    trade_id: str
    book_id: str
    book_name: str
    side: str
    quantity: Decimal
    trade_price: Decimal
    market_data_provider: str | None
    instrument: FinancialInstrument
    terms: dict

    @classmethod
    def from_trade(cls, trade, book_name):
        instrument = trade_instrument(trade)
        return cls(
            trade_id=str(trade.trade_id), book_id=str(trade.book_id), book_name=book_name,
            side=trade.side, quantity=trade.quantity, trade_price=trade.trade_price,
            market_data_provider=trade.market_data_provider, instrument=instrument,
            terms=trade_terms(trade, instrument),
        )

    @classmethod
    def from_event(cls, data):
        terms = data["metadata"]
        return cls(
            trade_id=data["trade_id"], book_id=data["book_id"], book_name=data["book_name"],
            side=data["side"], quantity=Decimal(data["quantity"]), trade_price=Decimal(data["trade_price"]),
            market_data_provider=data["market_data_provider"],
            instrument=instrument_for(data["asset_class"], data["symbol"], terms), terms=terms,
        )


def trade_fields(trade: Trade, instrument: FinancialInstrument) -> dict:
    """Execution fields shared by the opening event and the trade list."""
    return {
        "trade_id": str(trade.trade_id),
        "book_id": str(trade.book_id),
        "asset_class": instrument.asset_class,
        "symbol": instrument.symbol,
        "currency": trade.trade_currency,
        "side": trade.side,
        "quantity": trade.quantity,
        "trade_price": trade.trade_price,
        "market_data_provider": trade.market_data_provider,
        "status": trade.status,
        "opened_at": trade.opened_at,
    }


def active_trades(session):
    rows = (session.query(Trade, Book.name).join(Book, Book.book_id == Trade.book_id)
            .filter(Trade.status == "ACTIVE").order_by(Trade.opened_at.desc()))
    return [TradeRecord.from_trade(trade, name) for trade, name in rows]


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
