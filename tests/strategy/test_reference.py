"""The copied reference code reproduces the control numbers from appendix B."""

import pytest

import reference

# first and last three prices; SMA20, SMA50; EMA12, EMA20, EMA26; RSI14;
# Bollinger(20, 2) mid, upper, lower; Donchian(20) upper, lower — all at t = 755
INDICATORS = {
    "trend": {
        "first": [99.2325, 97.8894, 97.7498],
        "last": [126.3207, 127.2673, 127.6374],
        "sma": [123.8648, 118.3063],
        "ema": [124.9095, 123.6337, 122.7160],
        "rsi": 71.3974,
        "bollinger": [123.8648, 128.3080, 119.4216],
        "donchian": [127.2673, 118.7196],
    },
    "range": {
        "first": [100.0000, 101.3303, 101.6754],
        "last": [100.6055, 103.6999, 101.8667],
        "sma": [101.0341, 98.4903],
        "ema": [100.6619, 100.3353, 100.0989],
        "rsi": 56.1119,
        "bollinger": [101.0341, 104.7569, 97.3114],
        "donchian": [104.0893, 98.0577],
    },
}

# WAIT bars, state changes, first six change indices, last change, LONG bars, final state
STRATEGIES = {
    "trend": {
        "sma_crossover": (49, 14, [49, 71, 94, 125, 267, 272], 726, 406, "LONG"),
        "ema_crossover": (25, 18, [25, 62, 83, 119, 255, 259], 719, 407, "LONG"),
        "donchian_breakout": (20, 22, [20, 59, 81, 120, 167, 173], 722, 388, "LONG"),
        "bollinger_reversion": (19, 19, [19, 36, 58, 81, 105, 168], 702, 186, "FLAT"),
        "rsi_reversion": (14, 13, [14, 18, 58, 101, 106, 294], 534, 129, "FLAT"),
    },
    "range": {
        "sma_crossover": (49, 20, [49, 80, 131, 153, 177, 250], 737, 319, "LONG"),
        "ema_crossover": (25, 41, [25, 30, 74, 122, 144, 169], 733, 341, "LONG"),
        "donchian_breakout": (20, 34, [20, 74, 121, 142, 162, 185], 733, 363, "LONG"),
        "bollinger_reversion": (19, 25, [19, 121, 137, 162, 180, 226], 715, 122, "FLAT"),
        "rsi_reversion": (14, 7, [14, 221, 241, 327, 346, 422], 429, 46, "FLAT"),
    },
}

TOLERANCE = 5e-5  # the appendix rounds to four decimals


@pytest.fixture(params=["trend", "range"])
def series(request, trend_series, range_series):
    make = trend_series if request.param == "trend" else range_series
    return request.param, make()


def close(actual, expected):
    return all(abs(a - e) <= TOLERANCE for a, e in zip(actual, expected, strict=True))


def test_indicators_match_appendix(series):
    name, price = series
    expected = INDICATORS[name]
    upper, lower = reference.donchian(price, 20)
    assert len(price) == 756
    assert close(price.iloc[:3], expected["first"])
    assert close(price.iloc[-3:], expected["last"])
    assert close([reference.sma(price, n).iloc[-1] for n in (20, 50)], expected["sma"])
    assert close([reference.ema(price, s).iloc[-1] for s in (12, 20, 26)], expected["ema"])
    assert close([reference.rsi(price, 14).iloc[-1]], [expected["rsi"]])
    assert close([band.iloc[-1] for band in reference.bollinger(price, 20, 2.0)], expected["bollinger"])
    assert close([upper.iloc[-1], lower.iloc[-1]], expected["donchian"])


def test_strategies_match_appendix(series):
    name, price = series
    for strategy, expected in STRATEGIES[name].items():
        states = reference.STRATEGIES[strategy](price).tolist()
        changes = [t for t in range(1, len(states)) if states[t] != states[t - 1]]
        actual = (
            states.count(reference.WAIT), len(changes), changes[:6], changes[-1],
            states.count(reference.LONG), states[-1],
        )
        assert actual == expected, strategy
