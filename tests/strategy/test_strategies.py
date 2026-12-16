import itertools

import pandas as pd
import pytest
from hypothesis import given, strategies as st

import reference
from strategy_service.engine.replay import replay, replay_summary
from strategy_service.strategies import catalog, create_strategy
from strategy_service.strategies.base import WARMUP_COMPLETE


@pytest.mark.parametrize("name", reference.STRATEGIES)
def test_independent_strategies_match_appendix(name, trend_series, range_series):
    trend, sideways = trend_series(), range_series()
    first, second = create_strategy(name), create_strategy(name)
    expected = reference.STRATEGIES[name]
    trend_states = expected(trend).tolist()
    range_states = expected(sideways).tolist()
    for i, (a, b) in enumerate(zip(trend, sideways, strict=True)):
        first.update(a)
        second.update(b)
        assert first.state == trend_states[i]
        assert second.state == range_states[i]


@pytest.mark.parametrize("seed", range(30))
def test_replay_matches_reference(seed):
    length = 60 + seed * (5000 - 60) // 29
    if seed % 2:
        prices = reference.simulate_trend(length, seed, vol=0.08 + seed * 0.01)
    else:
        prices = reference.simulate_range(length, seed, vol=0.005 + seed * 0.0005)
    series = pd.Series(prices)
    closes = series.tolist()
    for name, expected in reference.STRATEGIES.items():
        assert replay(name, closes) == expected(series).tolist(), name


@given(
    prices=st.lists(st.floats(1, 1000), min_size=60, max_size=100),
    split=st.integers(0, 60),
)
def test_prefix_warmup_and_determinism(prices, split):
    for entry in catalog():
        name = entry["type"]
        strategy = create_strategy(name)
        states = replay(name, prices)
        assert replay(name, prices[:split]) == states[:split]
        steps = [(strategy.update(p), strategy.reason) for p in prices]
        assert [state for state, _ in steps] == states
        for before, after in zip([("WAIT", None)] + steps, steps):
            assert (before[1] == after[1]) == (before[0] == after[0])
        assert strategy.bars_seen == len(prices)
        ready_from = strategy.required_bars - 1
        assert states[:ready_from] == ["WAIT"] * ready_from
        assert set(states[ready_from:]) <= {"FLAT", "LONG"}


def test_replay_summary_fields_and_refused_prices(trend_series):
    prices = trend_series().tolist()
    summary = replay_summary(create_strategy("ema_crossover"), prices)
    states = replay("ema_crossover", prices)
    assert summary["states"] == states
    assert summary["changes"] == len(list(itertools.groupby(["WAIT", *states]))) - 1 > 0
    assert summary["ready_from"] == create_strategy("ema_crossover").required_bars - 1
    assert type(summary["elapsed_us"]) is int and summary["elapsed_us"] >= 0
    assert replay_summary(create_strategy("ema_crossover"), prices[:10])["ready_from"] is None
    for refused in ([], "1", [1.0, float("nan")], [1.0, 0], [1.0, -2.5], [True], ["1"], [10**400]):
        with pytest.raises(ValueError):
            replay_summary(create_strategy("ema_crossover"), refused)


def reference_conditions(name, price):
    """(enter, exit) per bar from the appendix A indicators with default parameters."""
    if name == "sma_crossover":
        fast, slow = reference.sma(price, 20), reference.sma(price, 50)
        return fast > slow, fast <= slow
    if name == "ema_crossover":
        fast, slow = reference.ema(price, 12), reference.ema(price, 26)
        return fast > slow, fast <= slow
    if name == "donchian_breakout":
        upper, lower = reference.donchian(price, 20)
        return price > upper, price < lower
    if name == "bollinger_reversion":
        mid, _, lower = reference.bollinger(price, 20, 2.0)
        return price < lower, price > mid
    value = reference.rsi(price, 14)
    return value < 30, value > 50


@pytest.mark.parametrize("name", reference.STRATEGIES)
def test_reason_names_the_condition_behind_each_change(name, trend_series, range_series):
    for price in (trend_series(), range_series()):
        enter, exit_ = (series.tolist() for series in reference_conditions(name, price))
        strategy = create_strategy(name)
        for t, close in enumerate(price):
            before = strategy.state
            strategy.update(close)
            if strategy.state == before:
                continue
            if enter[t]:
                expected = strategy.enter_reason
            elif exit_[t]:
                expected = strategy.exit_reason
            else:
                expected = WARMUP_COMPLETE
            assert strategy.reason == expected, (name, t)
