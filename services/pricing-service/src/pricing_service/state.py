import threading
from dataclasses import replace
from datetime import datetime
from decimal import Decimal

from desk_domain.fx import official_rates, resolve_rate
from desk_domain.instruments import FinancialInstrument
from desk_domain.quotes import as_decimal
from desk_domain.trade_records import TradeRecord
from desk_runtime.config import market_defaults

SPOT_PRICE_FIELDS = ("bid", "ask", "last", "mid")


def _parsed_spot(tick):
    return {
        **tick,
        **{field: as_decimal(tick.get(field)) for field in SPOT_PRICE_FIELDS},
    }


def _revision(row, primary):
    return (str(row.get(primary) or ""), str(row.get("received_at") or ""))


def _routes(trade: TradeRecord):
    instrument = trade.instrument
    if instrument.needs_quote:
        yield trade.market_data_provider, instrument.quote_symbol
    if instrument.uses_curve():
        yield instrument.discount_curve


class PricingState:
    """Readers keep records after releasing the lock. Replace records instead of mutating them."""

    def __init__(self):
        self._lock = threading.Lock()
        self._ticks_received = 0
        self._last_event_timestamp = None
        self._market_data_connection = "DISCONNECTED"
        self._trade_stream_connection = "DISCONNECTED"
        self._last_trade_event_id = None
        self._spots = {}
        self._curves = {}
        self._active_trades: dict[str, TradeRecord] = {}
        self._trade_ids: dict[tuple[str, str] | str, set[str]] = {}
        self._blocked = set()
        self._last_written_at = {}
        self._latest_valuations = {}
        self._realized = {}
        self._book_names = {}
        self._book_risk_metrics = []

    def update_spot(self, tick):
        parsed = _parsed_spot(tick)
        with self._lock:
            key = (tick["provider"], tick["symbol"])
            current = self._spots.get(key)
            if current is not None and _revision(parsed, "provider_timestamp") \
                    <= _revision(current, "provider_timestamp"):
                return False
            self._spots[key] = parsed
            return True

    def update_curve(self, tick):
        with self._lock:
            key = tick["curve_name"]
            current = self._curves.get(key)
            if current is not None and _revision(tick, "as_of_date") \
                    <= _revision(current, "as_of_date"):
                return False
            self._curves[key] = tick
            return True

    def replace_market_state(self, snapshot_spots, snapshot_curves):
        replacement_spots = {
            (row["provider"], row["symbol"]): _parsed_spot(row) for row in snapshot_spots.values()
        }
        replacement_curves = {row["curve_name"]: row for row in snapshot_curves.values()}
        with self._lock:
            self._spots = replacement_spots
            self._curves = replacement_curves

    def drop_spots(self, rows):
        with self._lock:
            for row in rows:
                self._spots.pop((row.get("provider"), row.get("symbol")), None)

    def curve(self, curve_name):
        with self._lock:
            return self._curves.get(curve_name)

    def market_inputs(self, instrument: FinancialInstrument, provider=None):
        """Spot and curve for one instrument, read together under the lock."""
        if instrument.needs_quote:
            provider = provider or market_defaults().default_quote_provider
        with self._lock:
            inputs = {}
            if instrument.needs_quote:
                inputs["spot"] = self._spots.get((provider, instrument.quote_symbol))
            if instrument.uses_curve():
                inputs["curve"] = self._curves.get(instrument.discount_curve)
            return inputs

    def record_market_event(self, event_time):
        with self._lock:
            self._ticks_received += 1
            self._last_event_timestamp = event_time

    def set_market_data_connection(self, connection):
        with self._lock:
            self._market_data_connection = connection

    def set_trade_stream_connection(self, connection):
        with self._lock:
            self._trade_stream_connection = connection

    def record_trade_event_id(self, event_id):
        with self._lock:
            self._last_trade_event_id = event_id

    def health_snapshot(self):
        with self._lock:
            return {
                "market_data_connection": self._market_data_connection,
                "received_events": self._ticks_received,
                "active_trades": len(self._active_trades),
                "last_market_event_time": self._last_event_timestamp,
                "trade_stream_connection": self._trade_stream_connection,
                "last_trade_event_id": self._last_trade_event_id,
            }

    def _index(self, trade):
        self._active_trades[trade.trade_id] = trade
        for key in _routes(trade):
            self._trade_ids.setdefault(key, set()).add(trade.trade_id)

    def _remove(self, trade_id):
        self._blocked.discard(trade_id)
        self._latest_valuations.pop(trade_id, None)
        trade = self._active_trades.pop(trade_id, None)
        if trade:
            for key in _routes(trade):
                ids = self._trade_ids[key]
                ids.remove(trade_id)
                if not ids:
                    del self._trade_ids[key]

    def trades_for(self, key: tuple[str, str] | str):
        """A quote routes by (provider, symbol), a curve by name."""
        with self._lock:
            return [self._active_trades[trade_id] for trade_id in self._trade_ids.get(key, ())]

    def replace_trades(self, trades, realized, names):
        with self._lock:
            self._realized = realized
            self._book_names = names
            self._latest_valuations.clear()
            self._active_trades.clear()
            self._trade_ids.clear()
            for trade in trades:
                self._index(trade)
            self._blocked.intersection_update(self._active_trades)
            # Reconnecting must not shorten the write interval.
            self._last_written_at = {
                trade_id: at for trade_id, at in self._last_written_at.items() if trade_id in self._active_trades
            }

    def add_active_trade(self, trade):
        with self._lock:
            self._remove(trade.trade_id)
            self._book_names[trade.book_id] = trade.book_name
            self._index(trade)

    def retire_trade(self, trade_id, finals):
        with self._lock:
            self._last_written_at.pop(trade_id, None)
            self._remove(trade_id)
            for valuation in finals:
                key = valuation.book_id, valuation.currency
                self._realized[key] = self._realized.get(key, Decimal(0)) + valuation.realized_pnl
                self._book_names[valuation.book_id] = valuation.book_name

    def _update_book(self, trade_ids, book_id, book_name):
        self._book_names[book_id] = book_name
        changed = []
        for trade_id in trade_ids:
            trade = self._active_trades.get(trade_id)
            if trade is None or (trade.book_id, trade.book_name) == (book_id, book_name):
                continue
            updated = replace(trade, book_id=book_id, book_name=book_name)
            self._active_trades[trade_id] = updated
            self._latest_valuations.pop(trade_id, None)
            changed.append(updated)
        return changed

    def move_trades(self, trade_ids, book_id, book_name):
        with self._lock:
            return self._update_book(trade_ids, book_id, book_name)

    def rename_book(self, book_id, name):
        with self._lock:
            ids = (t.trade_id for t in self._active_trades.values() if t.book_id == book_id)
            return self._update_book(ids, book_id, name)

    def active_trades_snapshot(self):
        with self._lock:
            return list(self._active_trades.values())

    def claim_valuation_write(self, valuation, interval_seconds):
        trade_id = valuation.trade_id
        now = valuation.valuation_time
        with self._lock:
            if self._latest_valuations.get(trade_id) is not valuation:
                return False
            last = self._last_written_at.get(trade_id)
            if last is not None and (now - last).total_seconds() < interval_seconds:
                return False
            self._last_written_at[trade_id] = now
            return True

    def book_pnl_snapshot(self):
        """Mark cumulative P&L in USD using the latest official fixings in the feed."""
        with self._lock:
            amounts = self._realized.copy()
            names = self._book_names.copy()
            live = list(self._latest_valuations.values())
            spots = list(self._spots.values())
        for valuation in live:
            key = valuation.book_id, valuation.currency
            amounts[key] = amounts.get(key, Decimal(0)) + valuation.total_pnl

        rates = official_rates(
            (row["provider"], row["symbol"], row["mid"],
             datetime.fromisoformat(row["provider_timestamp"]))
            for row in spots if row.get("reference") and row.get("asset_class") == "FX"
            and row.get("provider_timestamp")
        )
        totals = {}
        for (book_id, currency), amount in amounts.items():
            entry = totals.setdefault(book_id, {
                "book_name": names.get(book_id), "pnl": Decimal(0),
            })
            rate = resolve_rate(currency, "USD", rates)["rate"]
            if rate is None:
                entry["pnl"] = None
            elif entry["pnl"] is not None:
                entry["pnl"] += amount * rate
        return totals

    def replace_book_risk(self, metrics):
        with self._lock:
            self._book_risk_metrics = metrics

    def all_book_risk(self):
        with self._lock:
            return self._book_risk_metrics.copy()

    def mark_blocked(self, trade):
        """Audit a missing input once until the trade can be valued again."""
        with self._lock:
            if self._active_trades.get(trade.trade_id) is not trade or trade.trade_id in self._blocked:
                return False
            self._blocked.add(trade.trade_id)
            return True

    def record_live_valuation(self, trade, valuation):
        with self._lock:
            # A move, rename or reload can supersede the trade while pricing runs outside the lock.
            if self._active_trades.get(trade.trade_id) is not trade:
                return False
            existing = self._latest_valuations.get(trade.trade_id)
            if existing and existing.valuation_time > valuation.valuation_time:
                return False
            self._blocked.discard(trade.trade_id)
            self._latest_valuations[trade.trade_id] = valuation
            return True

    def is_current_valuation(self, valuation):
        with self._lock:
            return self._latest_valuations.get(valuation.trade_id) is valuation

    def all_valuations(self):
        with self._lock:
            return list(self._latest_valuations.values())

    def get_valuation(self, trade_id):
        with self._lock:
            return self._latest_valuations.get(trade_id)


state = PricingState()
