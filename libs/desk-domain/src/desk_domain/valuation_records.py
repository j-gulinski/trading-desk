from dataclasses import dataclass, fields
from datetime import datetime
from decimal import Decimal

from desk_pricing.valuation import pnl, position_value, record_totals, signed_quantity

from desk_domain.quotes import as_decimal
from desk_domain.trade_records import TradeRecord

AMOUNT_FIELDS = (
    "quantity", "trade_price", "quoted_price", "fair_value", "market_value", "unrealized_pnl",
    "realized_pnl", "total_pnl", "notional", "return_percent",
)


@dataclass(frozen=True, slots=True)
class ValuationRecord:
    trade_id: str
    book_id: str
    book_name: str
    asset_class: str
    label: str
    ticket_kind: str
    symbol: str
    currency: str
    quantity: Decimal
    trade_price: Decimal
    # The current (or, once final, the close) price in the instrument's quote convention.
    quoted_price: Decimal | None
    fair_value: Decimal
    market_value: Decimal
    unrealized_pnl: Decimal
    realized_pnl: Decimal
    total_pnl: Decimal
    notional: Decimal
    return_percent: Decimal | None
    market_data_provider: str | None
    market_data_timestamp: str | None
    valuation_time: datetime
    valuation_payload: dict

    @classmethod
    def create(cls, trade: TradeRecord, price: Decimal, *, provider, market_time,
               valued_at: datetime, payload: dict):
        instrument = trade.instrument
        multiplier = instrument.multiplier
        value = position_value(price, trade.quantity, multiplier)
        result = pnl(trade.side, price, trade.trade_price, trade.quantity, multiplier)
        totals = record_totals(trade.trade_price, trade.quantity, multiplier, result)
        final = payload.get("final", False)
        return cls(
            trade_id=trade.trade_id,
            book_id=trade.book_id,
            book_name=trade.book_name,
            asset_class=instrument.asset_class,
            label=instrument.label,
            ticket_kind=instrument.ticket_kind,
            symbol=instrument.symbol,
            currency=instrument.currency,
            quantity=signed_quantity(trade.side, trade.quantity),
            trade_price=trade.trade_price,
            quoted_price=instrument.quoted_price(price),
            fair_value=value,
            market_value=value,
            unrealized_pnl=Decimal(0) if final else result,
            realized_pnl=result if final else Decimal(0),
            total_pnl=result,
            notional=totals["notional"],
            return_percent=totals["return_percent"],
            market_data_provider=provider,
            market_data_timestamp=market_time,
            valuation_time=valued_at,
            valuation_payload={
                "close_price" if final else "current_price": str(price),
                "multiplier": multiplier,
                "pricing": instrument.pricing(),
                **payload,
            },
        )

    @classmethod
    def from_json(cls, data):
        values = {field.name: data.get(field.name) for field in fields(cls)}
        for name in AMOUNT_FIELDS:
            values[name] = as_decimal(values[name])
        values["valuation_time"] = datetime.fromisoformat(data["valuation_time"])
        return cls(**values)

    @property
    def is_final(self):
        return bool(self.valuation_payload.get("final"))


def valuation_fields(valuation) -> dict:
    return {
        "valuation_time": valuation.valuation_time,
        "fair_value": valuation.fair_value,
        "unrealized_pnl": valuation.unrealized_pnl,
        "realized_pnl": valuation.realized_pnl,
        "total_pnl": valuation.total_pnl,
        "currency": valuation.currency,
        "market_data_provider": valuation.market_data_provider,
        "market_data_timestamp": valuation.market_data_timestamp,
        "valuation_payload": valuation.valuation_payload or {},
    }
