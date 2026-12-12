"""Thread-safe in-memory state for the pricing process."""

import threading
from datetime import datetime
from decimal import Decimal

from pricing_service.config import settings
from desk_runtime.config import market_defaults
from desk_runtime.logging_config import get_logger
from desk_domain.quotes import as_decimal
from desk_domain.fx import official_rates, resolve_rate
from desk_domain.instruments import FinancialInstrument, instrument_for

log = get_logger(settings.runtime.service_name)

SPOT_PRICE_FIELDS = ("bid", "ask", "last", "mid")


def _parsed_spot(tick):
    return {
        **tick,
        **{field: as_decimal(tick.get(field)) for field in SPOT_PRICE_FIELDS},
    }


def _revision(row, primary):
    return (str(row.get(primary) or ""), str(row.get("received_at") or ""))


def _routes(trade):
    """(quote key, curve name) whose updates revalue the trade; None for either when unused."""
    try:
        instrument = instrument_for(trade["asset_class"], trade["symbol"], trade["metadata"])
    except (TypeError, ValueError):
        log.warning("trade_not_indexed", trade_id=trade["trade_id"])
        return None, None
    quote = (trade["market_data_provider"], instrument.quote_symbol) if instrument.needs_quote else None
    curve = instrument.discount_curve if instrument.uses_curve() else None
    return quote, curve


class PricingState:
    """Live pricing state behind one lock; durable data access belongs in repository.py.

    Nothing under the lock logs or does I/O. Trade and valuation records are stored and
    returned as the same objects and never changed in place: pricing threads hold them
    outside the lock, and valuation currency is checked by identity.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._ticks_received = 0
        self._last_event_timestamp = None
        self._market_data_connection = "DISCONNECTED"
        self._trade_stream_connection = "DISCONNECTED"
        self._last_trade_event_id = None
        # Spot quotes are keyed by (provider, symbol), while curves use the stable curve name.
        self._spots = {}
        self._curves = {}
        self._active_trades = {}
        self._trades_by_quote = {}
        self._trades_by_curve = {}
        # trade_id -> (quote key, curve name) the trade is indexed under.
        self._trade_routes = {}
        self._last_written_at = {}
        self._latest_valuations = {}
        self._realized = {}
        self._book_names = {}
        self._book_risk_metrics = {}

    # Market data state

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

    # Active trade state and market-data routing

    def _route(self, trade_id, routes):
        quote, curve = routes
        self._trade_routes[trade_id] = routes
        if quote is not None:
            self._trades_by_quote.setdefault(quote, set()).add(trade_id)
        if curve is not None:
            self._trades_by_curve.setdefault(curve, set()).add(trade_id)

    def _unroute(self, trade_id):
        quote, curve = self._trade_routes.pop(trade_id, (None, None))
        for index, key in ((self._trades_by_quote, quote), (self._trades_by_curve, curve)):
            if key is None:
                continue
            ids = index.get(key)
            if ids is not None:
                ids.discard(trade_id)
                if not ids:
                    del index[key]

    def trades_for_quote(self, provider, symbol):
        with self._lock:
            return [
                self._active_trades[trade_id]
                for trade_id in self._trades_by_quote.get((provider, symbol), ())
            ]

    def trades_for_curve(self, curve_name):
        with self._lock:
            return [
                self._active_trades[trade_id]
                for trade_id in self._trades_by_curve.get(curve_name, ())
            ]

    def replace_trades(self, trades, realized, names):
        """Replace the whole active set, as loaded from the database."""
        routes = {trade_id: _routes(trade) for trade_id, trade in trades.items()}
        with self._lock:
            self._active_trades = dict(trades)
            self._realized = realized
            self._book_names = names
            self._latest_valuations.clear()
            self._trades_by_quote, self._trades_by_curve, self._trade_routes = {}, {}, {}
            for trade_id, trade_routes in routes.items():
                self._route(trade_id, trade_routes)
            # Write times of trades still active are kept, so a reload does not shorten the interval.
            self._last_written_at = {
                trade_id: at for trade_id, at in self._last_written_at.items() if trade_id in trades
            }

    def add_active_trade(self, trade):
        routes = _routes(trade)
        trade_id = trade["trade_id"]
        with self._lock:
            self._unroute(trade_id)
            self._active_trades[trade_id] = trade
            self._book_names[trade["book_id"]] = trade["book_name"]
            self._route(trade_id, routes)

    def retire_trade(self, trade_id, finals):
        with self._lock:
            self._last_written_at.pop(trade_id, None)
            self._latest_valuations.pop(trade_id, None)
            self._active_trades.pop(trade_id, None)
            self._unroute(trade_id)
            for valuation in finals:
                key = valuation.book_id, valuation.currency
                self._realized[key] = self._realized.get(key, Decimal(0)) + valuation.realized_pnl
                self._book_names[valuation.book_id] = valuation.book_name

    def move_trades(self, trade_ids, book_id, book_name):
        """Assign active trades to another book; returns the moved records."""
        moved = []
        with self._lock:
            self._book_names[book_id] = book_name
            for trade_id in trade_ids:
                trade = self._active_trades.get(trade_id)
                if trade is None:
                    continue
                self._active_trades[trade_id] = {**trade, "book_id": book_id, "book_name": book_name}
                moved.append(self._active_trades[trade_id])
        return moved

    def rename_book(self, book_id, name):
        """Set the book name on its active trades; returns the records that changed."""
        renamed = []
        with self._lock:
            self._book_names[book_id] = name
            for trade_id, trade in self._active_trades.items():
                if trade["book_id"] == book_id and trade["book_name"] != name:
                    self._active_trades[trade_id] = {**trade, "book_name": name}
                    renamed.append(self._active_trades[trade_id])
        return renamed

    def active_trades_snapshot(self):
        with self._lock:
            return list(self._active_trades.values())

    def claim_valuation_write(self, trade_id, now, interval_seconds):
        with self._lock:
            # A trade retired since its valuation was recorded gets no row and no entry.
            if trade_id not in self._active_trades:
                return False
            last = self._last_written_at.get(trade_id)
            if last is not None and (now - last).total_seconds() < interval_seconds:
                return False
            self._last_written_at[trade_id] = now
            return True

    # Latest valuation and book-risk state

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

    def set_book_risk(self, metrics):
        with self._lock:
            self._book_risk_metrics[metrics["book_id"]] = metrics

    def all_book_risk(self):
        with self._lock:
            return list(self._book_risk_metrics.values())

    def record_live_valuation(self, valuation):
        """Records a live valuation only while its trade is active in the valuation's book.

        The check and the record share one lock hold, so a trade retired after its close
        cannot get a live valuation recorded (and queued for writing) afterwards.
        """
        with self._lock:
            trade = self._active_trades.get(valuation.trade_id)
            if trade is None or trade["book_id"] != valuation.book_id:
                return False
            existing = self._latest_valuations.get(valuation.trade_id)
            if existing and existing.valued_at() > valuation.valued_at():
                return False
            self._latest_valuations[valuation.trade_id] = valuation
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
