import math
from datetime import datetime, timedelta, timezone

from hypothesis import given, strategies as st

from strategy_service.market.bars import HISTORY, BarBuilder, ProviderBar, Quote, Rejection, parse_quote

T0 = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)


def quote(price, seconds, provider="FINNHUB"):
    return Quote(provider, "AAPL", price, T0 + timedelta(seconds=seconds), None)


def test_next_interval_closes_the_bar():
    builder = BarBuilder(60)
    assert builder.add(quote(100.0, 0), HISTORY) is None
    assert builder.add(quote(101.0, 30), HISTORY) is None
    closed = builder.add(quote(98.0, 60), HISTORY)
    assert (closed.bar_time, closed.open, closed.high, closed.low, closed.close, closed.quotes) == (
        T0, 100.0, 101.0, 100.0, 101.0, 2,
    )
    opened = builder.open_bar
    assert (opened.bar_time, opened.open, opened.close, opened.quotes) == (
        T0 + timedelta(minutes=1), 98.0, 98.0, 1,
    )


def test_price_is_last_then_mid():
    row = {"provider_timestamp": "2026-12-14T10:00:00+00:00", "bid": "99", "ask": "101"}
    assert parse_quote("FINNHUB", "AAPL", row).price == 100.0
    assert parse_quote("FINNHUB", "AAPL", {**row, "last": "100.5"}).price == 100.5
    assert parse_quote("FINNHUB", "AAPL", {**row, "ask": None}).price is None


def test_quote_without_provider_time_is_skipped():
    assert parse_quote("FINNHUB", "AAPL", {"last": 1.0}) is None
    assert parse_quote("FINNHUB", "AAPL", {"last": 1.0, "provider_timestamp": "2026-12-14T10:00:00"}) is None


def test_provider_bar_is_closed_when_it_arrives():
    builder = BarBuilder(3600)
    # an AAPL hour starts at :30 in the provider's grid and its last session hour is 30 minutes
    start = T0 + timedelta(minutes=30)
    bar = builder.add(ProviderBar(start, start + timedelta(minutes=30), 1.0, 2.0, 0.5, 1.5, None), HISTORY)
    assert (bar.bar_time, bar.end_time, bar.open, bar.high, bar.low, bar.close) == (
        start, start + timedelta(minutes=30), 1.0, 2.0, 0.5, 1.5,
    )
    assert builder.open_bar is None


def test_tick_mode_makes_every_quote_a_bar():
    builder = BarBuilder(0)
    bars = [builder.add(quote(price, i), HISTORY) for i, price in enumerate([10.0, 11.0, 9.0])]
    assert [(bar.bar_time, bar.close, bar.quotes) for bar in bars] == [
        (T0, 10.0, 1), (T0 + timedelta(seconds=1), 11.0, 1), (T0 + timedelta(seconds=2), 9.0, 1),
    ]
    assert builder.open_bar is None


def test_gap_creates_no_empty_bars():
    builder = BarBuilder(60)
    builder.add(quote(100.0, 0), HISTORY)
    closed = builder.add(quote(105.0, 600), HISTORY)
    assert closed.bar_time == T0
    assert builder.open_bar.bar_time == T0 + timedelta(minutes=10)


def test_rejections_have_reasons():
    builder = BarBuilder(60)
    builder.add(quote(100.0, 30), HISTORY)
    assert builder.add(quote(101.0, 30), HISTORY) == Rejection.DUPLICATE
    assert builder.add(quote(101.0, 10), HISTORY) == Rejection.LATE
    for price in (None, math.nan, 0.0, -1.0):
        assert builder.add(quote(price, 40), HISTORY) == Rejection.INVALID_PRICE
    text = parse_quote("FINNHUB", "AAPL", {"provider_timestamp": "2026-12-14T10:00:50Z", "last": "x"})
    assert builder.add(text, HISTORY) == Rejection.INVALID_PRICE
    assert (builder.open_bar.close, builder.open_bar.quotes) == (100.0, 1)


bad_prices = st.one_of(st.none(), st.just(math.nan), st.floats(max_value=0), st.just(math.inf))


@given(
    good=st.lists(st.floats(1, 1000), min_size=1, max_size=20),
    bad=bad_prices,
    offset=st.integers(-120, 120),
)
def test_bad_quote_never_raises_or_changes_the_bar(good, bad, offset):
    builder = BarBuilder(60)
    for i, price in enumerate(good):
        builder.add(quote(price, i * 7), HISTORY)
    before = (builder.open_bar.bar_time, builder.open_bar.close, builder.open_bar.quotes)
    last = (len(good) - 1) * 7
    assert builder.add(quote(bad, last + 1 + abs(offset)), HISTORY) == Rejection.INVALID_PRICE
    assert builder.add(quote(1.0, last + min(offset, 0)), HISTORY) in (Rejection.LATE, Rejection.DUPLICATE)
    assert (builder.open_bar.bar_time, builder.open_bar.close, builder.open_bar.quotes) == before
