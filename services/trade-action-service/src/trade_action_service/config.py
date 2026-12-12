import os
from dataclasses import dataclass

from desk_runtime.config import EnvReader, RuntimeSettings, read_runtime_settings

# Leave time after the drain for the current order, shutdown logging and worker exit.
DRAIN_MARGIN_SECONDS = 5


@dataclass(frozen=True)
class Settings:
    runtime: RuntimeSettings
    trade_price_tolerance_pct: float
    order_queue_size: int
    order_max_attempts: int
    order_db_retry_seconds: float
    order_drain_seconds: float
    order_max_age_seconds: float


def load_settings(environ=os.environ):
    env = EnvReader(environ)
    runtime = read_runtime_settings(env, "trade-action-service", 8008, default_graceful_timeout=15)
    loaded = Settings(
        runtime=runtime,
        trade_price_tolerance_pct=env.number("TRADE_PRICE_TOLERANCE_PCT", 1.0),
        order_queue_size=env.integer("ORDER_QUEUE_SIZE", 1000, minimum=1),
        order_max_attempts=env.integer("ORDER_MAX_ATTEMPTS", 3, minimum=1),
        order_db_retry_seconds=env.number("ORDER_DB_RETRY_SECONDS", 1.0, minimum=0.1),
        order_drain_seconds=env.number("ORDER_DRAIN_SECONDS", 10.0, minimum=0),
        order_max_age_seconds=env.number("ORDER_MAX_AGE_SECONDS", 30.0, minimum=1),
    )
    env.check(
        "ORDER_DRAIN_SECONDS",
        loaded.order_drain_seconds + DRAIN_MARGIN_SECONDS <= runtime.server_graceful_timeout,
        f"must be at most SERVER_GRACEFUL_TIMEOUT - {DRAIN_MARGIN_SECONDS}",
    )
    env.finish()
    return loaded


settings = load_settings()
