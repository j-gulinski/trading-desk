import os
from dataclasses import dataclass

from desk_runtime.config import EnvReader, RuntimeSettings, read_runtime_settings, service_url

MAX_BAR_INTERVAL_SECONDS = 86_400


@dataclass(frozen=True)
class Settings:
    runtime: RuntimeSettings
    market_data_url: str
    market_data_stream_url: str
    trade_action_url: str
    books_url: str
    default_bar_interval_seconds: int
    warmup_bars: int
    persistence_backlog_threshold: int
    metrics_window: int


def load_settings(environ=os.environ):
    env = EnvReader(environ)
    market_data_url = service_url(env, "market-data-service", 8001)
    loaded = Settings(
        runtime=read_runtime_settings(env, "strategy-service", 8009),
        market_data_url=market_data_url,
        market_data_stream_url=env.url("MARKET_DATA_STREAM_URL", market_data_url + "/stream"),
        trade_action_url=service_url(env, "trade-action-service", 8008),
        books_url=service_url(env, "books-service", 8004),
        default_bar_interval_seconds=env.integer(
            "STRATEGY_DEFAULT_BAR_INTERVAL_SECONDS", 60, minimum=0, maximum=MAX_BAR_INTERVAL_SECONDS,
        ),
        warmup_bars=env.integer("STRATEGY_WARMUP_BARS", 300, minimum=1),
        persistence_backlog_threshold=env.integer(
            "STRATEGY_PERSISTENCE_BACKLOG_THRESHOLD", 5000, minimum=1,
        ),
        metrics_window=env.integer("STRATEGY_METRICS_WINDOW", 10_000, minimum=1),
    )
    env.finish()
    return loaded


settings = load_settings()
