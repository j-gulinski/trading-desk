from dataclasses import dataclass

from desk_runtime.config import market_defaults
from desk_runtime.db import session_scope
from desk_domain.instruments import instrument_type_for
from desk_domain.models import Instrument, Trade
from sqlalchemy.orm import aliased
from desk_domain.providers import supports_quotes
from desk_domain.symbols import watched_providers, watchlist_items

EMPTY = frozenset()


@dataclass(frozen=True)
class ActiveSymbol:
    symbol: str
    asset_class: str
    currency: str
    tier: int
    watched_by: frozenset = EMPTY
    held_by: frozenset = EMPTY
    benchmark_by: frozenset = EMPTY

    @property
    def providers(self):
        return self.watched_by | self.held_by | self.benchmark_by

    def serves(self, provider):
        return provider in self.providers and supports_quotes(provider, self.asset_class)

    def origin(self, provider):
        return {
            "watched": provider in self.watched_by,
            "held": provider in self.held_by,
            "benchmark": provider in self.benchmark_by,
        }


def _read(session, symbol):
    watched = [
        (item.symbol, item.asset_class, item.currency,
         watched_providers(item.asset_class, item.providers))
        for item in watchlist_items(session, symbol)
    ]
    underlying = aliased(Instrument)
    open_rows = (
        session.query(Instrument.symbol, Instrument.asset_class, Instrument.currency,
                      Trade.market_data_provider, underlying.symbol,
                      underlying.asset_class, underlying.currency)
        .join(Instrument, Trade.instrument_id == Instrument.instrument_id)
        .outerjoin(underlying, Instrument.underlying_instrument_id == underlying.instrument_id)
        .filter(Trade.status == "ACTIVE")
    )
    if symbol is not None:
        open_rows = open_rows.filter((Instrument.symbol == symbol) | (underlying.symbol == symbol))
    return watched, open_rows.distinct().all()


def load_active_set(requested=None):
    """Build the polling universe, or restrict it to a single preview symbol."""
    with session_scope() as session:
        watched, open_rows = _read(session, requested)

    held = {}
    holders = {}
    for symbol, asset_class, currency, provider, underlying, underlying_class, underlying_currency in open_rows:
        instrument_type = instrument_type_for(asset_class)
        if not instrument_type.needs_quote:
            continue
        if instrument_type.underlying_field:
            symbol, asset_class, currency = underlying, underlying_class, underlying_currency
        held[symbol] = (asset_class, currency)
        holders.setdefault(symbol, set()).add(provider)

    defaults = market_defaults()
    benchmark_symbol = defaults.benchmark_symbol
    entries = {}
    for symbol, (asset_class, currency) in held.items():
        entries[symbol] = ActiveSymbol(
            symbol, asset_class, currency, 1,
            held_by=frozenset(holders[symbol]),
        )
    for symbol, asset_class, currency, chosen in watched:
        current = entries.get(symbol)
        entries[symbol] = ActiveSymbol(
            symbol, asset_class, currency,
            1 if current is not None or symbol == benchmark_symbol else 2,
            watched_by=chosen,
            held_by=current.held_by if current else EMPTY,
        )

    if requested is not None and requested != benchmark_symbol:
        return entries
    benchmark = entries.get(benchmark_symbol)
    entries[benchmark_symbol] = ActiveSymbol(
        benchmark_symbol,
        benchmark.asset_class if benchmark else "EQUITY",
        benchmark.currency if benchmark else "USD",
        1,
        watched_by=benchmark.watched_by if benchmark else EMPTY,
        held_by=benchmark.held_by if benchmark else EMPTY,
        benchmark_by=frozenset({defaults.benchmark_provider}),
    )
    return entries
