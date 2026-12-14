from collections import defaultdict, deque
from datetime import datetime
from decimal import Decimal

from desk_pricing.risk import alpha_beta
from desk_runtime.config import market_defaults
from desk_runtime.functions import get_iso_timestamp, utcnow

from pricing_service.config import settings
from pricing_service.state import state
from pricing_service.valuation_publisher import publish_book_risk

PORTFOLIO_ID = "PORTFOLIO"
PORTFOLIO_NAME = "All books"


class BookRiskEngine:
    """Store dollar P&L changes so the same window can be scaled by book or portfolio capital."""

    def __init__(
        self,
        window=settings.book_risk_window,
        minimum_observations=settings.book_risk_minimum_observations,
        capital_base=settings.book_capital_base,
        portfolio_capital_base=settings.portfolio_capital_base,
    ):
        self.window = window
        self.minimum_observations = minimum_observations
        self.capital_base = float(capital_base)
        self.portfolio_capital_base = (
            float(portfolio_capital_base) if portfolio_capital_base else None
        )
        self.last_observation = None
        self.previous_benchmark = None
        self.previous_pnl = {}
        self.samples = defaultdict(lambda: deque(maxlen=window))

    def update(self, benchmark_level, books):
        benchmark_level = float(benchmark_level)
        if benchmark_level <= 0:
            return []

        benchmark_return = None
        if self.previous_benchmark is not None and self.previous_benchmark > 0:
            benchmark_return = benchmark_level / self.previous_benchmark - 1.0
        self.previous_benchmark = benchmark_level

        books = dict(books)
        book_count = len(books)
        if books:
            amounts = [book["pnl"] for book in books.values()]
            books[PORTFOLIO_ID] = {
                "book_name": PORTFOLIO_NAME,
                "pnl": None if None in amounts else sum(amounts, Decimal(0)),
            }

        # A book can leave the sample after its last active trade moves elsewhere.
        for book_id in self.samples.keys() - books.keys():
            self.previous_pnl.pop(book_id, None)
            del self.samples[book_id]

        events = []
        for book_id, book in books.items():
            pnl = book["pnl"]
            if pnl is None:
                self.previous_pnl.pop(book_id, None)
                self.samples[book_id].clear()
                event = self._metric(book_id, book.get("book_name"), book_count)
                events.append({**event, "status": "MISSING_FX"})
                continue
            previous_pnl = self.previous_pnl.get(book_id)
            self.previous_pnl[book_id] = pnl
            if benchmark_return is not None and previous_pnl is not None:
                self.samples[book_id].append((float(pnl - previous_pnl), benchmark_return))
            events.append(self._metric(book_id, book.get("book_name"), book_count))
        return events

    def _capital_for(self, book_id, book_count):
        if book_id != PORTFOLIO_ID:
            return self.capital_base
        if self.portfolio_capital_base is not None:
            return self.portfolio_capital_base
        return self.capital_base * max(1, book_count)

    def _metric(self, book_id, book_name, book_count):
        pairs = self.samples[book_id]
        pnl_changes = [pair[0] for pair in pairs]
        benchmark_returns = [pair[1] for pair in pairs]
        result = alpha_beta(pnl_changes, benchmark_returns, self.minimum_observations)

        capital = self._capital_for(book_id, book_count)
        dollar_alpha = result["alpha"]
        dollar_beta = result["beta"]
        alpha = dollar_alpha / capital if dollar_alpha is not None else None
        observations = len(pairs)
        book_window_pnl = sum(pnl_changes) if pnl_changes else None
        # The regression uses arithmetic returns. Compounding would break the attribution.
        benchmark_move = sum(benchmark_returns) if benchmark_returns else None
        market_pnl = dollar_beta * benchmark_move if dollar_beta is not None else None
        return {
            "book_id": book_id,
            "book_name": book_name,
            "is_portfolio": book_id == PORTFOLIO_ID,
            "benchmark": market_defaults().benchmark_symbol,
            "benchmark_provider": market_defaults().benchmark_provider,
            "benchmark_level": self.previous_benchmark,
            "benchmark_window_return": benchmark_move,
            "market_window_pnl": market_pnl,
            "market_window_return": market_pnl / capital if market_pnl is not None else None,
            "pnl_per_percent": dollar_beta / 100 if dollar_beta is not None else None,
            "currency": "USD",
            "capital_base": capital,
            "observations": observations,
            "window": self.window,
            "minimum_observations": self.minimum_observations,
            "book_window_pnl": book_window_pnl,
            "book_window_return": (
                book_window_pnl / capital if book_window_pnl is not None else None
            ),
            "alpha": alpha,
            "alpha_window_return": alpha * observations if alpha is not None else None,
            "alpha_window_pnl": (
                dollar_alpha * observations if dollar_alpha is not None else None
            ),
            "beta": dollar_beta / capital if dollar_beta is not None else None,
            "dollar_beta": dollar_beta,
            "r_squared": result["r_squared"],
            "status": result["status"],
            "calculated_at": get_iso_timestamp(),
        }


engine = BookRiskEngine()


def sample_and_publish(tick):
    if tick.get("freshness") != "LIVE" or tick.get("mid") is None:
        return
    if not tick.get("provider_timestamp") or not tick.get("stale_at"):
        return
    # Polling the same trade again can change its receipt time without creating a return.
    observed = datetime.fromisoformat(tick["provider_timestamp"])
    if engine.last_observation is not None and observed <= engine.last_observation:
        return
    if datetime.fromisoformat(tick["stale_at"]) <= utcnow():
        return
    events = engine.update(tick["mid"], state.book_pnl_snapshot())
    engine.last_observation = observed
    state.replace_book_risk(events)
    for event in events:
        publish_book_risk(event)
