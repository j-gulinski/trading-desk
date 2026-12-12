"""The valuation record that pricing publishes and the blotter caches."""

import datetime
from dataclasses import dataclass, fields
from decimal import Decimal

from desk_pricing.valuation import record_totals, signed_quantity

from desk_domain.instruments import type_view_for
from desk_domain.quotes import as_decimal

AMOUNT_FIELDS = (
    "quoted_price", "fair_value", "market_value", "unrealized_pnl", "realized_pnl", "total_pnl",
)


@dataclass(frozen=True)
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
    valuation_time: str
    valuation_payload: dict

    @classmethod
    def create(cls, *, trade_id, book_id, book_name, asset_class, symbol, currency, side,
               quantity, trade_price, quoted_price, multiplier, fair_value, unrealized_pnl,
               realized_pnl, total_pnl, market_data_provider, market_data_timestamp, valuation_time,
               valuation_payload):
        """A record for a position of quantity units on the given side."""
        type_view = type_view_for(asset_class)
        totals = record_totals(trade_price, quantity, multiplier, total_pnl)
        return cls(
            trade_id=trade_id,
            book_id=book_id,
            book_name=book_name,
            asset_class=asset_class,
            label=type_view["label"],
            ticket_kind=type_view["ticket_kind"],
            symbol=symbol,
            currency=currency,
            quantity=signed_quantity(side, quantity),
            trade_price=trade_price,
            quoted_price=quoted_price,
            fair_value=fair_value,
            market_value=fair_value,
            unrealized_pnl=unrealized_pnl,
            realized_pnl=realized_pnl,
            total_pnl=total_pnl,
            notional=totals["notional"],
            return_percent=totals["return_percent"],
            market_data_provider=market_data_provider,
            market_data_timestamp=market_data_timestamp,
            valuation_time=valuation_time,
            valuation_payload=valuation_payload,
        )

    @classmethod
    def from_json(cls, data):
        """Parse a published record. Only the amounts become Decimals; every other value keeps
        its JSON form, so timestamps stay the strings pricing sent."""
        values = {field.name: data.get(field.name) for field in fields(cls)}
        for name in AMOUNT_FIELDS:
            values[name] = as_decimal(values[name])
        return cls(**values)

    @property
    def is_final(self):
        return bool((self.valuation_payload or {}).get("final"))

    def valued_at(self):
        try:
            return datetime.datetime.fromisoformat(str(self.valuation_time))
        except (TypeError, ValueError):
            return None
