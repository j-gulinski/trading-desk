import logging
import math
import os
from dataclasses import dataclass, field
from functools import cache
from urllib.parse import urlsplit

LOG_LEVELS = tuple(logging.getLevelNamesMapping())


class SettingsError(RuntimeError):
    def __init__(self, problems):
        self.problems = tuple(problems)
        super().__init__(
            "invalid configuration: " + "; ".join(f"{name} {rule}" for name, rule in self.problems)
        )


class EnvReader:
    """Reads typed values and collects every problem; messages never include values."""

    def __init__(self, environ=os.environ):
        self._environ = environ
        self._problems = []

    def _raw(self, name):
        # An empty string means "not set": .env lists provider keys with empty values.
        value = self._environ.get(name)
        return None if value in (None, "") else value

    def _problem(self, name, rule, fallback):
        self._problems.append((name, rule))
        return fallback

    def _check_range(self, name, value, default, minimum, maximum):
        if minimum is not None and maximum is not None and not minimum <= value <= maximum:
            return self._problem(name, f"must be between {minimum} and {maximum}", default)
        if minimum is not None and value < minimum:
            return self._problem(name, f"must be at least {minimum}", default)
        if maximum is not None and value > maximum:
            return self._problem(name, f"must be at most {maximum}", default)
        return value

    def text(self, name, default=None):
        raw = self._raw(name)
        return default if raw is None else raw

    def required(self, name):
        raw = self._raw(name)
        return self._problem(name, "is required", "") if raw is None else raw

    def integer(self, name, default, minimum=None, maximum=None):
        raw = self._raw(name)
        if raw is None:
            return default
        try:
            value = int(raw)
        except ValueError:
            return self._problem(name, "must be an integer", default)
        return self._check_range(name, value, default, minimum, maximum)

    def number(self, name, default, minimum=None, maximum=None):
        raw = self._raw(name)
        if raw is None:
            return default
        try:
            value = float(raw)
        except ValueError:
            return self._problem(name, "must be a number", default)
        if not math.isfinite(value):
            return self._problem(name, "must be a finite number", default)
        return self._check_range(name, value, default, minimum, maximum)

    def choice(self, name, default, choices, ignore_case=False):
        raw = self._raw(name)
        if raw is None:
            return default
        value = raw.upper() if ignore_case else raw
        if value not in choices:
            return self._problem(name, "must be one of " + ", ".join(choices), default)
        return value

    def url(self, name, default):
        raw = self._raw(name)
        if raw is None:
            return default.rstrip("/")
        parts = urlsplit(raw)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return self._problem(name, "must be an http(s) URL", default.rstrip("/"))
        return raw.rstrip("/")

    def check(self, name, condition, rule):
        """Records a rule that involves more than one setting; rule says what name must meet."""
        if not condition:
            self._problems.append((name, rule))

    def finish(self):
        if self._problems:
            raise SettingsError(self._problems)


@dataclass(frozen=True)
class RuntimeSettings:
    service_name: str
    port: int
    database_url: str = field(repr=False)
    database_pool_size: int
    database_max_overflow: int
    database_pool_timeout: float
    server_threads: int
    server_graceful_timeout: int
    log_level: str
    log_dir: str | None
    log_file_max_bytes: int
    log_file_backup_count: int


def read_runtime_settings(env, service_name, default_port, default_graceful_timeout=5):
    return RuntimeSettings(
        service_name=env.text("SERVICE_NAME", service_name),
        port=env.integer("SERVICE_PORT", default_port, minimum=1, maximum=65535),
        database_url=env.required("DATABASE_URL"),
        database_pool_size=env.integer("DATABASE_POOL_SIZE", 5, minimum=1),
        database_max_overflow=env.integer("DATABASE_MAX_OVERFLOW", 10, minimum=0),
        database_pool_timeout=env.number("DATABASE_POOL_TIMEOUT", 5.0, minimum=0.1),
        server_threads=env.integer("SERVER_THREADS", 40, minimum=1),
        # Seconds from SIGTERM until the server kills the worker; keep it below the
        # container stop grace period.
        server_graceful_timeout=env.integer("SERVER_GRACEFUL_TIMEOUT", default_graceful_timeout, minimum=2),
        log_level=env.choice("LOG_LEVEL", "INFO", LOG_LEVELS, ignore_case=True),
        log_dir=env.text("LOG_DIR"),
        log_file_max_bytes=env.integer("LOG_FILE_MAX_BYTES", 5_000_000),
        log_file_backup_count=env.integer("LOG_FILE_BACKUP_COUNT", 3),
    )


def service_url(env, service_name, default_port):
    return env.url(
        service_name.upper().replace("-", "_") + "_URL", f"http://{service_name}:{default_port}"
    )


@dataclass(frozen=True)
class MarketDefaults:
    benchmark_symbol: str
    benchmark_provider: str
    default_quote_provider: str


@cache
def market_defaults():
    env = EnvReader()
    defaults = MarketDefaults(
        benchmark_symbol=env.text("BENCHMARK_SYMBOL", "SPY"),
        benchmark_provider=env.text("BENCHMARK_PROVIDER", "FINNHUB"),
        default_quote_provider=env.text("DEFAULT_QUOTE_PROVIDER", "FINNHUB"),
    )
    env.finish()
    return defaults
