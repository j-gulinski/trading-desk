"""One bar rule for history and stream: a quote is added to its interval, a provider bar is a
closed bar already. Stream events are parsed here once, into the same observations."""

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum

HISTORY = "HISTORY"
STREAM = "STREAM"
# how a series' bars arrive: closed provider bars, or quotes built into bars here
BARS = "BARS"
QUOTES = "QUOTES"


class Rejection(StrEnum):
    INVALID_PRICE = "INVALID_PRICE"
    LATE = "LATE"
    DUPLICATE = "DUPLICATE"


@dataclass(frozen=True, slots=True)
class Quote:
    """A price observed at provider_timestamp."""

    provider: str
    symbol: str
    price: float | None
    provider_timestamp: datetime
    received_at: datetime | None


@dataclass(frozen=True, slots=True)
class ProviderBar:
    """A closed bar covering [start_time, end_time): a provider's, or one this service built
    from `quotes` quotes and stored."""

    start_time: datetime
    end_time: datetime
    open: float
    high: float
    low: float
    close: float
    received_at: datetime | None
    quotes: int = 1


@dataclass(slots=True)
class Bar:
    bar_time: datetime
    end_time: datetime
    open: float
    high: float
    low: float
    close: float
    quotes: int
    source: str


def closed_bar(bar: ProviderBar, source: str) -> Bar:
    return Bar(bar.start_time, bar.end_time, bar.open, bar.high, bar.low, bar.close, bar.quotes, source)


@dataclass(frozen=True, slots=True)
class Freshness:
    """What Market Data published with a pair's latest event, as desk_domain.freshness.classify
    takes it."""

    provider_timestamp: datetime | None
    received_at: datetime | None
    stale_after_seconds: float | None
    market_open: bool | None
    closed_stale_after_seconds: float | None
    grade: str | None


@dataclass(frozen=True, slots=True)
class MarketEvent:
    """One stream event for a pair: a quote, or a provider bar of `interval_seconds`."""

    provider: str
    symbol: str
    observation: Quote | ProviderBar
    interval_seconds: int | None
    freshness: Freshness


def parse_event(event_type: str, data: dict) -> MarketEvent | None:
    """A market_tick or market_bar event; None for other events and for one without a pair or
    a provider time."""
    provider, symbol = data.get("provider"), data.get("symbol")
    if not isinstance(provider, str) or not isinstance(symbol, str):
        return None
    if event_type == "market_tick":
        observation, interval = parse_quote(provider, symbol, data), None
    elif event_type == "market_bar":
        observation, interval = parse_bar(data), data.get("interval_seconds")
    else:
        return None
    if observation is None:
        return None
    data_time = observation.provider_timestamp if isinstance(observation, Quote) else observation.end_time
    market_open = data.get("market_open")
    freshness = Freshness(
        data_time, _instant(data.get("received_at")), _seconds(data.get("stale_after_seconds")),
        market_open if isinstance(market_open, bool) else None,
        _seconds(data.get("closed_stale_after_seconds")), data.get("quote_grade"),
    )
    return MarketEvent(provider, symbol, observation, interval, freshness)


def parse_quote(provider: str, symbol: str, fields: dict) -> Quote | None:
    """A quote from a history row or a stream event; None without a usable provider time.

    The price is last, or the bid/ask midpoint without last. An unusable price stays in the
    quote, so the bar builder rejects it with a reason.
    """
    timestamp = _instant(fields.get("provider_timestamp"))
    if timestamp is None:
        return None
    last = _number(fields.get("last"))
    if last is not None:
        price = last
    else:
        bid, ask = _number(fields.get("bid")), _number(fields.get("ask"))
        price = None if bid is None or ask is None else (bid + ask) / 2
    return Quote(provider, symbol, price, timestamp, _instant(fields.get("received_at")))


def parse_bar(fields: dict) -> ProviderBar | None:
    """A provider bar from a bar history row or a stream event; None without its start and end."""
    start, end = _instant(fields.get("start_time")), _instant(fields.get("end_time"))
    if start is None or end is None:
        return None
    prices = [_number(fields.get(name)) for name in ("open", "high", "low", "close")]
    return ProviderBar(start, end, *(math.nan if p is None else p for p in prices),
                       _instant(fields.get("received_at")))


def _number(value) -> float | None:
    """None for a missing value; NaN for one that is present but not a number."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def _seconds(value) -> float | None:
    number = _number(value)
    return number if number is not None and math.isfinite(number) and number > 0 else None


def _instant(value) -> datetime | None:
    if isinstance(value, datetime):
        instant = value
    else:
        try:
            instant = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            return None
    return None if instant.tzinfo is None else instant.astimezone(timezone.utc)


def _valid(price) -> bool:
    return price is not None and math.isfinite(price) and price > 0


class BarBuilder:
    """Bars of `interval_seconds` by provider time.

    A quote opens or extends the bar of its interval, and the bar closes when the first quote of
    a later interval arrives; interval 0 makes every quote a bar. A provider bar is closed when it
    arrives and passes through as it is. A gap creates no empty bars.
    """

    def __init__(self, interval_seconds: int):
        self.interval_seconds = interval_seconds
        self.open_bar: Bar | None = None
        self.last_timestamp: datetime | None = None

    def add(self, observation: Quote | ProviderBar, source: str) -> Bar | Rejection | None:
        """The bar this observation closed, None when it only extended the open bar, or a rejection."""
        if isinstance(observation, ProviderBar):
            return self._add_bar(observation, source)
        price = observation.price
        if not _valid(price):
            return Rejection.INVALID_PRICE
        timestamp = observation.provider_timestamp
        rejection = self._order(timestamp)
        if rejection is not None:
            return rejection

        if self.interval_seconds == 0:
            return Bar(timestamp, timestamp, price, price, price, price, 1, source)

        start = self._bar_start(timestamp)
        closed = None
        if self.open_bar is not None and self.open_bar.bar_time != start:
            closed, self.open_bar = self.open_bar, None
        if self.open_bar is None:
            end = start + timedelta(seconds=self.interval_seconds)
            self.open_bar = Bar(start, end, price, price, price, price, 0, source)
        bar = self.open_bar
        bar.high = max(bar.high, price)
        bar.low = min(bar.low, price)
        bar.close = price
        bar.quotes += 1
        return closed

    def _add_bar(self, bar: ProviderBar, source: str) -> Bar | Rejection:
        if not all(_valid(price) for price in (bar.open, bar.high, bar.low, bar.close)):
            return Rejection.INVALID_PRICE
        rejection = self._order(bar.start_time)
        if rejection is not None:
            return rejection
        return closed_bar(bar, source)

    def _order(self, timestamp: datetime) -> Rejection | None:
        """Rejects an observation that is not newer than the last accepted one."""
        if self.last_timestamp is not None:
            if timestamp == self.last_timestamp:
                return Rejection.DUPLICATE
            if timestamp < self.last_timestamp:
                return Rejection.LATE
        self.last_timestamp = timestamp
        return None

    def _bar_start(self, timestamp: datetime) -> datetime:
        seconds = math.floor(timestamp.timestamp() / self.interval_seconds) * self.interval_seconds
        return datetime.fromtimestamp(seconds, timezone.utc)
