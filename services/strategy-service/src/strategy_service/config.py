import os
from dataclasses import dataclass

from desk_runtime.config import EnvReader, RuntimeSettings, read_runtime_settings, service_url

MAX_BAR_INTERVAL_SECONDS = 86_400


@dataclass(frozen=True)
class Settings:
    runtime: RuntimeSettings
    market_data_url: str
    default_bar_interval_seconds: int
    warmup_bars: int


def load_settings(environ=os.environ):
    env = EnvReader(environ)
    loaded = Settings(
        runtime=read_runtime_settings(env, "strategy-service", 8009),
        market_data_url=service_url(env, "market-data-service", 8001),
        default_bar_interval_seconds=env.integer(
            "STRATEGY_DEFAULT_BAR_INTERVAL_SECONDS", 60, minimum=0, maximum=MAX_BAR_INTERVAL_SECONDS,
        ),
        warmup_bars=env.integer("STRATEGY_WARMUP_BARS", 300, minimum=1),
    )
    env.finish()
    return loaded


settings = load_settings()
