import os
from dataclasses import dataclass

from desk_pricing.risk import MINIMUM_OBSERVATIONS
from desk_runtime.config import EnvReader, RuntimeSettings, read_runtime_settings, service_url

VALUATION_STREAM_QUEUE_SIZE = 5000


@dataclass(frozen=True)
class Settings:
    runtime: RuntimeSettings
    valuation_write_interval_seconds: int
    valuation_writer_max_items: int
    market_data_stream_url: str
    market_data_snapshot_url: str
    trade_stream_url: str
    book_risk_window: int
    book_risk_minimum_observations: int
    book_capital_base: float
    portfolio_capital_base: float | None


def load_settings(environ=os.environ):
    env = EnvReader(environ)
    market_data_url = service_url(env, "market-data-service", 8001)
    loaded = Settings(
        runtime=read_runtime_settings(env, "pricing-service", 8002),
        valuation_write_interval_seconds=env.integer(
            "VALUATION_WRITE_INTERVAL_SECONDS", 60, minimum=0
        ),
        valuation_writer_max_items=env.integer("VALUATION_WRITER_MAX_ITEMS", 10_000, minimum=1),
        market_data_stream_url=market_data_url + "/stream",
        market_data_snapshot_url=market_data_url + "/snapshot",
        trade_stream_url=service_url(env, "trade-action-service", 8008) + "/trade-stream",
        book_risk_window=env.integer("BOOK_RISK_WINDOW", 100, minimum=2),
        book_risk_minimum_observations=env.integer("BOOK_RISK_MINIMUM_OBSERVATIONS", MINIMUM_OBSERVATIONS, minimum=2),
        book_capital_base=env.number("BOOK_CAPITAL_BASE", 1_000_000.0, minimum=0.01),
        portfolio_capital_base=env.number("PORTFOLIO_CAPITAL_BASE", None, minimum=0.01),
    )
    env.check("BOOK_RISK_WINDOW", loaded.book_risk_window >= loaded.book_risk_minimum_observations,
              "must cover BOOK_RISK_MINIMUM_OBSERVATIONS")
    env.finish()
    return loaded


settings = load_settings()
