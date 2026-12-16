import os
from dataclasses import dataclass

from desk_runtime.config import EnvReader, RuntimeSettings, read_runtime_settings, service_url

POLL_INTERVAL_SECONDS = 5

LOG_SCAN_INTERVAL_SECONDS = 1.0
LOG_BUFFER_LINES = 10_000
LOG_MINUTE_BUCKETS = 15
LOG_WARM_START_TAIL_BYTES = 64_000

# Own health is reported from local state; polling itself over HTTP would spend one
# of this process's own handler threads on every cycle.
MONITORED_SERVICES = (
    ("market-data-service", 8001),
    ("pricing-service", 8002),
    ("books-service", 8004),
    ("blotter-service", 8006),
    ("trade-action-service", 8008),
    ("strategy-service", 8009),
)


@dataclass(frozen=True)
class Settings:
    runtime: RuntimeSettings
    targets: dict
    degraded_p95_ms: float
    degraded_signal_p95_ms: float


def load_settings(environ=os.environ):
    env = EnvReader(environ)
    loaded = Settings(
        runtime=read_runtime_settings(env, "monitoring-service", 8003),
        targets={name: service_url(env, name, port) for name, port in MONITORED_SERVICES},
        degraded_p95_ms=env.number("DEGRADED_P95_MS", 1000.0, minimum=0),
        degraded_signal_p95_ms=env.number("DEGRADED_SIGNAL_P95_MS", 10.0, minimum=0),
    )
    env.finish()
    return loaded


settings = load_settings()
