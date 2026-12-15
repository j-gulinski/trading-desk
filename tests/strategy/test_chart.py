import queue
from concurrent.futures import Future
from datetime import timedelta

import pytest

import reference
from strategy_service.engine.chart import SinceStart, replay_history, simulate
from strategy_service.engine.messages import Create, HistoryLoaded
from strategy_service.engine.runner import Runner
from strategy_service.engine.series import SeriesKey
from strategy_service.market.bars import ProviderBar
from strategy_service.strategies import create_strategy
from test_runner import T0, WARMUP_BARS, minute_quotes


def entries(states_and_closes):
    return [
        {"bar_time": T0 + timedelta(minutes=i), "end_time": T0 + timedelta(minutes=i + 1),
         "close": close, "state": state, "reason": f"R{i}"}
        for i, (state, close) in enumerate(states_and_closes)
    ]


def minute_bars(prices):
    return [
        ProviderBar(T0 + timedelta(minutes=i), T0 + timedelta(minutes=i + 1), p, p * 1.001, p * 0.999, p, None)
        for i, p in enumerate(prices)
    ]


def test_simulation_buys_and_sells_at_the_closes_around_each_long_period():
    result = simulate(entries([
        ("WAIT", 90.0), ("FLAT", 95.0), ("LONG", 100.0), ("LONG", 102.0), ("FLAT", 101.0),
        ("LONG", 100.0), ("LONG", 99.0),
    ]))

    closed, still_open = result["signals"]
    assert closed["entry_time"] == T0 + timedelta(minutes=2)
    assert (closed["entry_price"], closed["exit_price"], closed["bars"]) == (100.0, 101.0, 2)
    assert closed["return"] == pytest.approx(0.01)
    assert (closed["entry_reason"], closed["exit_reason"], closed["status"]) == ("R2", "R4", "CLOSED")
    assert (still_open["exit_time"], still_open["bars"], still_open["status"]) == (None, 1, "UNFINISHED")
    assert still_open["return"] == pytest.approx(-0.01)

    summary = result["summary"]
    assert (summary["bars"], summary["signals"], summary["closed"], summary["wins"]) == (6, 2, 1, 1)
    assert summary["hit_rate"] == 1.0
    assert summary["strategy_return"] == pytest.approx(1.01 * 0.99 - 1)
    assert summary["buy_and_hold_return"] == pytest.approx(99 / 95 - 1)
    assert summary["long_bars"] == 4
    assert summary["from"] == T0 + timedelta(minutes=1)


def test_simulation_before_any_ready_bar():
    result = simulate(entries([("WAIT", 1.0), ("WAIT", 2.0)]))
    assert result["signals"] == []
    assert result["summary"]["hit_rate"] is None
    assert result["summary"]["buy_and_hold_return"] is None
    assert result["summary"]["strategy_return"] == 0


def test_long_carried_from_history_opens_no_position_until_the_next_change():
    since_start = SinceStart(started_at=T0 + timedelta(minutes=2), max_positions=10)
    rows = entries([
        ("FLAT", 99.0), ("LONG", 100.0),          # history: LONG before the start
        ("LONG", 101.0), ("FLAT", 102.0),          # carried LONG ends: no position
        ("LONG", 103.0), ("LONG", 104.0), ("FLAT", 102.0), ("LONG", 105.0),
    ])
    previous = "WAIT"
    positions = []
    for row in rows:
        since_start.add(previous, row)
        previous = row["state"]
        positions.append(since_start.position)

    assert positions == ["FLAT", "FLAT", "FLAT", "FLAT", "LONG", "LONG", "FLAT", "LONG"]
    closed, still_open = since_start.view()["positions"]
    assert (closed["entry_price"], closed["exit_price"], closed["status"]) == (103.0, 102.0, "CLOSED")
    assert (still_open["entry_price"], still_open["status"]) == (105.0, "OPEN")
    summary = since_start.view()["summary"]
    assert summary["bars"] == 6 and summary["buy_and_hold_return"] == pytest.approx(105 / 100 - 1)


@pytest.mark.parametrize("kind", ["QUOTES", "BARS"])
@pytest.mark.parametrize("split", [0, 120, 249])
def test_history_split_in_two_loads_matches_one_replay(kind, split):
    """Warming up on part of the history and taking the rest later gives the states of one
    replay; fewer bars than the series keeps, so both see the same bars."""
    prices = reference.simulate_trend(250, 7).tolist()
    observations = minute_quotes(prices) if kind == "QUOTES" else minute_bars(prices)
    key = SeriesKey("FINNHUB" if kind == "QUOTES" else "TWELVE_DATA", "AAPL", 60)
    requests = []
    runner = Runner(queue.Queue(), WARMUP_BARS, lambda *request, **_: requests.append(request))
    reply = Future()
    runner.process(Create(create_strategy("rsi_reversion", None), "rsi_reversion", {}, key, kind, "EQUITY", reply))
    strategy_id = reply.result(timeout=0)
    runner.process(HistoryLoaded(key, requests[-1][1], observations[:split], None))
    runner.process(HistoryLoaded(key, requests[-1][1], observations, None))

    replayed = replay_history(create_strategy("rsi_reversion", None), key, observations, WARMUP_BARS)
    held = runner.snapshot[strategy_id].bars
    assert [(bar["bar_time"], bar["state"]) for bar in held] == [(bar["bar_time"], bar["state"]) for bar in replayed]
    # a provider bar is closed on arrival, so the last minute is in the series
    assert held[-1]["close"] == (prices[-2] if kind == "QUOTES" else prices[-1])
