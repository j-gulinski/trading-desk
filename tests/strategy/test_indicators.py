"""Incremental indicators agree with the appendix A reference on every bar.

Where the reference has NaN (warm-up), the indicator must return None; everywhere else
the values agree within a relative tolerance of 1e-9.
"""

import math

import pandas as pd
import pytest

import reference
from strategy_service.indicators.ema import Ema
from strategy_service.indicators.rolling import Bollinger, RollingExtremes, RollingMean, RollingStd
from strategy_service.indicators.rsi import Rsi

REL = 1e-9


@pytest.fixture(params=["trend", "range"])
def price(request, trend_series, range_series):
    return (trend_series if request.param == "trend" else range_series)()


def assert_matches(actual, expected):
    """Checks the warm-up mask and the value on every bar, naming the first bar that differs."""
    expected = expected.tolist()
    assert len(actual) == len(expected)
    for t, (a, e) in enumerate(zip(actual, expected)):
        if math.isnan(e):
            assert a is None, f"bar {t}: expected warm-up None, got {a}"
        else:
            assert a is not None, f"bar {t}: expected {e}, got None"
            assert abs(a - e) <= REL * abs(e), f"bar {t}: {a} != {e}"


def run(indicator, price):
    return [indicator.update(p) for p in price.tolist()]


@pytest.mark.parametrize("n", [5, 20, 50])
def test_rolling_mean_matches_sma(price, n):
    assert_matches(run(RollingMean(n), price), reference.sma(price, n))


@pytest.mark.parametrize("span", [12, 20, 26])
def test_ema_matches_reference(price, span):
    assert_matches(run(Ema(span), price), reference.ema(price, span))


@pytest.mark.parametrize("n", [5, 20, 50])
def test_rolling_std_matches_reference(price, n):
    assert_matches(run(RollingStd(n), price), reference.rolling_std(price, n))


@pytest.mark.parametrize(("n", "k"), [(20, 2.0), (50, 1.5)])
def test_bollinger_matches_reference(price, n, k):
    bands = run(Bollinger(n, k), price)
    for i, expected in enumerate(reference.bollinger(price, n, k)):
        assert_matches([b[i] if b else None for b in bands], expected)


@pytest.mark.parametrize("n", [5, 20, 55])
def test_rolling_extremes_match_donchian(price, n):
    channel = run(RollingExtremes(n), price)
    upper, lower = reference.donchian(price, n)
    assert_matches([c[0] if c else None for c in channel], upper)
    assert_matches([c[1] if c else None for c in channel], lower)


@pytest.mark.parametrize("n", [5, 14, 30])
def test_rsi_matches_reference(price, n):
    assert_matches(run(Rsi(n), price), reference.rsi(price, n))

LONG = 300_000


@pytest.fixture(scope="module", params=["trend", "range"])
def long_price(request):
    generate = reference.simulate_trend if request.param == "trend" else reference.simulate_range
    return pd.Series(generate(LONG))


def exact_window(price, n):
    """Mean and sample std of every full window computed from scratch: fsum and two passes."""
    prices = price.tolist()
    means, stds = [math.nan] * (n - 1), [math.nan] * (n - 1)
    for t in range(n - 1, len(prices)):
        window = prices[t - n + 1:t + 1]
        mean = math.fsum(window) / n
        means.append(mean)
        stds.append(math.sqrt(math.fsum((p - mean) ** 2 for p in window) / (n - 1)))
    return pd.Series(means), pd.Series(stds)


@pytest.mark.slow
def test_long_series_matches_reference(long_price):
    for n in (20, 50):
        assert_matches(run(RollingMean(n), long_price), reference.sma(long_price, n))
        channel = run(RollingExtremes(n), long_price)
        upper, lower = reference.donchian(long_price, n)
        assert_matches([c[0] if c else None for c in channel], upper)
        assert_matches([c[1] if c else None for c in channel], lower)
    for span in (12, 26):
        assert_matches(run(Ema(span), long_price), reference.ema(long_price, span))
    assert_matches(run(Rsi(14), long_price), reference.rsi(long_price, 14))


@pytest.mark.slow
def test_long_series_std_matches_exact_window(long_price):
    for n, k in ((20, 2.0), (50, 2.0)):
        mean, std = exact_window(long_price, n)
        assert_matches(run(RollingStd(n), long_price), std)
        bands = run(Bollinger(n, k), long_price)
        for i, expected in enumerate((mean, mean + k * std, mean - k * std)):
            assert_matches([b[i] if b else None for b in bands], expected)
