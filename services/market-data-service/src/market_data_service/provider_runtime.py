import math
import threading
import time
from collections import deque

from desk_domain.audit import AuditEvent, write_audits
from desk_runtime.background_writer import BackgroundWriter
from desk_runtime.functions import get_iso_timestamp, utcnow
from desk_runtime.logging_config import get_logger
from market_data_service import provider_ledger
from market_data_service.providers.base import (
    ProviderAuthError,
    ProviderDataError,
    ProviderError,
    ProviderRateLimited,
)
from market_data_service.config import (
    AUTH_FAILURE_COOLDOWN_SECONDS,
    PROVIDER_WRITER_FLUSH_SECONDS,
    RATE_LIMIT_DEFAULT_COOLDOWN_SECONDS,
    TRANSIENT_ERROR_BACKOFF_SECONDS,
    settings,
)

log = get_logger(settings.runtime.service_name)

DEGRADED_STATUSES = ("RATE_LIMITED", "AUTH_FAILED", "ERROR")
DISABLED_REASON = "API key is not set"
BUDGET_WINDOW_SECONDS = 60

# The day's totals of a provider replace the ones still waiting; each write stores absolute counts.
ledger_writer = BackgroundWriter(
    "ledger-writer",
    provider_ledger.write_usage,
    key=lambda usage: (usage.provider, usage.usage_date),
    flush_interval=PROVIDER_WRITER_FLUSH_SECONDS,
)
audit_writer = BackgroundWriter(
    "provider-audit-writer",
    write_audits,
    flush_interval=PROVIDER_WRITER_FLUSH_SECONDS,
)


class ProviderRuntime:
    """Health of one provider: status, cooldown after failures and its request budget
    (per-minute and per-day limits, with calls counted per UTC day in memory and written to
    the daily ledger in the background)."""

    def __init__(self, provider, enabled=True, keyless=False, per_minute=None, per_day=None,
                 provider_minute_limit=None, provider_daily_limit=None):
        self.provider = provider
        self.enabled = enabled
        self.keyless = keyless
        self._per_minute = per_minute
        self._per_day = per_day
        self._provider_minute_limit = provider_minute_limit
        self._provider_daily_limit = provider_daily_limit
        self._recent = deque()
        self._usage = None
        # The budget lock guards the minute window and the day's counts, and orders the ledger
        # puts; status reads take only the status lock, and neither lock is taken while the
        # other is held.
        self._budget_lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._status = "STARTING" if enabled else "DISABLED"
        self._last_error = None if enabled else DISABLED_REASON
        self._last_success_at = None
        self._last_polled_at = None
        self._error_count = 0
        self._cooldown_until = 0.0
        self._market_open = None
        self._market_session = None

    def acquire(self, cost=1, calls=1):
        """Takes cost from every limit and counts the calls; returns the refusal reason or None."""
        refusal = self._take_budget(cost, calls)
        if refusal is None:
            with self._status_lock:
                self._last_polled_at = get_iso_timestamp()
        return refusal

    def call(self, work, event, cost=1, calls=1, log_level="info", **context):
        """One budgeted provider call of `work`, its errors mapped by guarded();
        returns (result, error, http_status)."""
        return self.budgeted_call(
            lambda: self.guarded(work, event, log_level, **context), cost, calls,
        )

    def budgeted_call(self, attempt, cost=1, calls=1):
        """Runs `attempt`, which returns (result, error), when the provider is enabled, out of
        cooldown and within budget; returns (result, error, http_status)."""
        refused = self.disabled() or self.unavailable()
        if refused is not None:
            return None, refused, 503
        refusal = self.acquire(cost, calls)
        if refusal is not None:
            return None, refusal, 429
        result, error = attempt()
        if result is None:
            return None, error, 429 if self.status() == "RATE_LIMITED" else 502
        return result, None, 200

    def budget_wait_seconds(self, cost=1):
        """Seconds until the per-minute limit allows a call of this cost."""
        with self._budget_lock:
            return self._minute_wait(time.monotonic(), cost)

    def seed_usage(self, usage):
        """Starts counting from a DailyUsage read from the ledger; runs before the poll threads."""
        with self._budget_lock:
            self._usage = usage

    def credits_left_today(self):
        with self._budget_lock:
            return self._per_day - self._today(utcnow()).credits

    def cooldown_seconds_left(self):
        with self._status_lock:
            return self._cooldown_until - time.monotonic()

    def status(self):
        with self._status_lock:
            return self._status

    def disabled(self):
        """Why this provider serves no request at all, or None."""
        return None if self.enabled else f"{self.provider} is disabled: no API key configured"

    def unavailable(self):
        """The reason this provider cannot be polled right now, or None."""
        cooldown_left = self.cooldown_seconds_left()
        if cooldown_left > 0:
            return f"{self.provider} is {self.status()}: retry in {round(cooldown_left)}s"
        return None

    def guarded(self, work, unavailable_event, log_level="info", **context):
        """Runs one provider call, mapping its errors onto this runtime; returns (result, error)."""
        try:
            return work(), None
        except ProviderRateLimited as error:
            self.enter_cooldown(
                "RATE_LIMITED", "rate limited", error.detail,
                error.retry_after_seconds or RATE_LIMIT_DEFAULT_COOLDOWN_SECONDS,
                "PROVIDER_RATE_LIMITED", "WARNING",
            )
            return None, f"{self.provider} is rate limited"
        except ProviderAuthError as error:
            self.enter_cooldown(
                "AUTH_FAILED", "authentication failed", error.detail,
                AUTH_FAILURE_COOLDOWN_SECONDS, "PROVIDER_AUTH_FAILED", "ERROR",
            )
            return None, f"{self.provider} rejected the API key"
        except ProviderDataError as error:
            getattr(log, log_level)(unavailable_event, provider=self.provider,
                                    detail=error.detail, **context)
            return None, error.detail
        except ProviderError as error:
            self.transient_error(error.detail, TRANSIENT_ERROR_BACKOFF_SECONDS)
            return None, error.detail
        except Exception as error:
            detail = f"unexpected {type(error).__name__} while processing provider data"
            log.exception("provider_processing_failed", provider=self.provider, **context)
            self.transient_error(detail, TRANSIENT_ERROR_BACKOFF_SECONDS)
            return None, detail

    def set_market_status(self, is_open, session_name):
        with self._status_lock:
            self._market_open = is_open
            self._market_session = session_name

    def market_open(self):
        with self._status_lock:
            return self._market_open

    def record_success(self):
        with self._status_lock:
            previous = self._status
            self._status = "OK"
            self._last_error = None
            self._last_success_at = get_iso_timestamp()
        if previous in DEGRADED_STATUSES:
            self._audit("PROVIDER_RECOVERED",
                        f"{self.provider} serving quotes again after {previous}")

    def enter_cooldown(self, status, label, detail, cooldown_seconds, event_type, severity):
        with self._status_lock:
            previous = self._status
            self._status = status
            self._last_error = detail
            self._error_count += 1
            self._cooldown_until = time.monotonic() + cooldown_seconds
        log.warning(
            "provider_cooldown",
            provider=self.provider,
            status=status,
            cooldown_seconds=cooldown_seconds,
            detail=detail,
        )
        if previous != status:
            self._audit(
                event_type,
                f"{self.provider} {label} — polling paused for {cooldown_seconds}s",
                severity=severity,
                payload={"cooldown_seconds": cooldown_seconds},
            )

    def transient_error(self, detail, backoff_seconds):
        with self._status_lock:
            previous = self._status
            self._status = "ERROR"
            self._last_error = detail
            self._error_count += 1
            self._cooldown_until = time.monotonic() + backoff_seconds
        log.warning("provider_request_failed", provider=self.provider, detail=detail)
        if previous != "ERROR":
            self._audit(
                "PROVIDER_UNAVAILABLE",
                f"{self.provider} request failed — retrying in {backoff_seconds}s",
                severity="WARNING",
                payload={"backoff_seconds": backoff_seconds},
            )

    def _audit(self, event_type, message, severity="INFO", payload=None):
        audit_writer.put(AuditEvent(
            settings.runtime.service_name, event_type, message, utcnow(),
            entity_type="PROVIDER", entity_id=self.provider, severity=severity, payload=payload,
        ))

    def snapshot(self, active_symbols):
        with self._status_lock:
            state = {
                "status": self._status,
                "last_error": self._last_error,
                "last_success_at": self._last_success_at,
                "last_polled_at": self._last_polled_at,
                "error_count": self._error_count,
                "cooldown_seconds_left": max(
                    0, round(self._cooldown_until - time.monotonic())
                ),
                "market_open": self._market_open,
                "market_session": self._market_session,
            }
        return {
            **state,
            "keyless": self.keyless,
            "budget": self._budget_state(),
            "active_symbols": active_symbols,
        }

    def _take_budget(self, cost, calls):
        with self._budget_lock:
            now = time.monotonic()
            if self._minute_wait(now, cost) > 0:
                return f"{self.provider} request budget is exhausted: retry shortly"
            if not self._count_today(cost, calls):
                return f"{self.provider} daily budget is spent for now: retry later"
            self._recent.append((now, cost))
            return None

    def _budget_state(self):
        with self._budget_lock:
            today = self._today(utcnow())
            used = self._minute_used(time.monotonic())
        state = {}
        if self._per_minute is not None:
            state.update(
                tokens_available=self._per_minute - used,
                capacity=self._per_minute,
                window_seconds=BUDGET_WINDOW_SECONDS,
                budget_per_minute=self._per_minute,
            )
        state["requests_today"] = today.requests
        if self._per_day is not None:
            state.update(
                persisted=True,
                credits_today=today.credits,
                daily_budget=self._per_day,
                provider_daily_limit=self._provider_daily_limit,
            )
        if self._provider_minute_limit is not None:
            state.update(
                provider_minute_limit=self._provider_minute_limit,
                usage_percent=settings.provider_budget_usage_percent,
            )
        if self._per_minute is not None and self._per_day is not None:
            state["active_window_hours"] = settings.provider_active_window_hours
        return state

    def _minute_used(self, now):
        while self._recent and self._recent[0][0] <= now - BUDGET_WINDOW_SECONDS:
            self._recent.popleft()
        return sum(cost for _, cost in self._recent)

    def _minute_wait(self, now, cost):
        if self._per_minute is None:
            return 0
        excess = self._minute_used(now) + cost - self._per_minute
        if excess <= 0:
            return 0
        for taken_at, taken in self._recent:
            excess -= taken
            if excess <= 0:
                return math.ceil(taken_at + BUDGET_WINDOW_SECONDS - now)
        return BUDGET_WINDOW_SECONDS

    def _count_today(self, cost, calls):
        """Counts the calls when the day's credits allow them and queues the new totals for the
        ledger; False when they would pass per_day. The caller holds the budget lock."""
        now = utcnow()
        today = self._today(now)
        if self._per_day is not None and today.credits + cost > self._per_day:
            return False
        self._usage = provider_ledger.DailyUsage(
            self.provider, today.usage_date, today.requests + calls, today.credits + cost, now,
        )
        ledger_writer.put(self._usage)
        return True

    def _today(self, now):
        """The counts of now's UTC day: nothing counted yet when the day has changed. The caller
        holds the budget lock."""
        if self._usage is None or self._usage.usage_date != now.date():
            return provider_ledger.DailyUsage(self.provider, now.date(), 0, 0, now)
        return self._usage
