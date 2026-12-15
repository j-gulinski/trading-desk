import queue
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone

import reference
from strategy_service.engine.messages import Create, Delete, HistoryFailed, HistoryLoaded
from strategy_service.engine.runner import Runner
from strategy_service.engine.series import CATCHING_UP, HISTORY_LOADED, SeriesKey
from strategy_service.market.bars import Quote
from strategy_service.strategies import create_strategy

T0 = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
KEY = SeriesKey("FINNHUB", "AAPL", 60)
WARMUP_BARS = 300


def minute_quotes(prices, start=0):
    return [
        Quote("FINNHUB", "AAPL", price, T0 + timedelta(minutes=start + i), T0 + timedelta(minutes=start + i))
        for i, price in enumerate(prices)
    ]


def make_runner():
    requests = []
    runner = Runner(queue.Queue(), WARMUP_BARS, lambda *request, **_: requests.append(request))
    return runner, requests


def create(runner, strategy_type="sma_crossover", params=None, key=KEY):
    reply = Future()
    runner.process(Create(create_strategy(strategy_type, params), strategy_type, params or {}, key, "QUOTES", "EQUITY", reply))
    return reply.result(timeout=0)


def load(runner, requests, prices, key=KEY):
    request_key, series_id, kind, attempt = requests[-1]
    assert (request_key, kind) == (key, "QUOTES")
    runner.process(HistoryLoaded(key, series_id, minute_quotes(prices), None))


def expected(strategy_type, closes, params=None):
    strategy = create_strategy(strategy_type, params)
    states = [strategy.update(close) for close in closes]
    return states, strategy


def test_warm_up_matches_replay_on_series_closes():
    prices = reference.simulate_trend(400, 5).tolist()
    runner, requests = make_runner()
    strategy_id = create(runner)
    assert runner.snapshot[strategy_id].state["data_status"] == CATCHING_UP
    load(runner, requests, prices)

    view = runner.snapshot[strategy_id]
    closes = prices[:-1][-WARMUP_BARS:]
    states, reference_strategy = expected("sma_crossover", closes)
    assert [bar["close"] for bar in view.bars] == closes
    assert [bar["state"] for bar in view.bars] == states
    assert view.state["data_status"] == HISTORY_LOADED
    assert view.state["indicators"] == reference_strategy.indicators
    assert view.state["warmup"] == {"required_bars": 50, "bars_seen": 300, "ready": True, "source": "HISTORY"}
    assert view.open_bar["close"] == prices[-1] and view.open_bar["complete"] is False


def test_two_strategies_share_bars_and_keep_own_state():
    prices = reference.simulate_range(200, 17).tolist()
    runner, requests = make_runner()
    sma = create(runner)
    rsi = create(runner, "rsi_reversion")
    assert len(requests) == 1
    load(runner, requests, prices)

    assert len(runner.series) == 1
    sma_view, rsi_view = runner.snapshot[sma], runner.snapshot[rsi]
    closes = prices[:-1]
    assert [bar["close"] for bar in sma_view.bars] == [bar["close"] for bar in rsi_view.bars] == closes
    assert [bar["state"] for bar in sma_view.bars] == expected("sma_crossover", closes)[0]
    assert [bar["state"] for bar in rsi_view.bars] == expected("rsi_reversion", closes)[0]


def test_later_strategy_gets_the_bars_closed_since_the_first_load():
    prices = reference.simulate_trend(500, 5).tolist()
    runner, requests = make_runner()
    first = create(runner)
    load(runner, requests, prices[:400])
    later = create(runner, "ema_crossover", {"fast": 5, "slow": 10})
    assert len(requests) == 2 and runner.snapshot[later].state["data_status"] == CATCHING_UP
    # the top-up returns the whole window again; only the newer quotes are added
    load(runner, requests, prices)

    held = prices[:-1][-WARMUP_BARS:]
    view = runner.snapshot[later]
    assert [bar["close"] for bar in view.bars] == held
    assert [bar["state"] for bar in view.bars] == expected("ema_crossover", held, {"fast": 5, "slow": 10})[0]
    assert [bar["close"] for bar in runner.snapshot[first].bars] == held
    assert sum(runner.series[KEY].rejected.values()) == 0


def test_strategy_created_while_catching_up_warms_up_after_history():
    prices = reference.simulate_trend(120, 5).tolist()
    runner, requests = make_runner()
    first = create(runner)
    second = create(runner, "donchian_breakout")
    assert runner.snapshot[second].state["warmup"]["bars_seen"] == 0
    load(runner, requests, prices)
    for strategy_id in (first, second):
        assert runner.snapshot[strategy_id].state["warmup"]["bars_seen"] == len(prices) - 1


def test_failed_history_keeps_catching_up_until_a_later_load():
    runner, requests = make_runner()
    strategy_id = create(runner)
    _, series_id, _, _ = requests[-1]
    runner.process(HistoryFailed(KEY, series_id, 0, "Market Data returned HTTP 503"))

    view = runner.snapshot[strategy_id]
    assert view.state["data_status"] == CATCHING_UP
    assert view.state["last_error"] == "Market Data returned HTTP 503"
    assert requests[-1] == (KEY, series_id, "QUOTES", 1)

    load(runner, requests, reference.simulate_trend(60, 5).tolist())
    view = runner.snapshot[strategy_id]
    assert view.state["data_status"] == HISTORY_LOADED
    assert view.state["last_error"] is None


def test_deleting_the_last_strategy_drops_the_series_and_late_history():
    runner, requests = make_runner()
    strategy_id = create(runner)
    _, old_series_id, _, _ = requests[-1]
    reply = Future()
    runner.process(Delete(strategy_id, reply))
    assert reply.result(timeout=0) is True
    assert runner.series == {} and runner.snapshot == {}

    again = create(runner)
    runner.process(HistoryLoaded(KEY, old_series_id, minute_quotes([100.0, 101.0]), None))
    assert runner.snapshot[again].state["data_status"] == CATCHING_UP

    missing = Future()
    runner.process(Delete("not-a-strategy", missing))
    assert missing.result(timeout=0) is False


def test_history_loader_measures_the_window_at_each_attempt():
    from strategy_service.engine.history_loader import HistoryLoader, HistoryRequest, retry_delay
    from strategy_service.market.history import MarketDataUnavailable

    calls, delivered = [], []
    now = [T0]

    def fetch(key, kind, since):
        calls.append(since)
        raise MarketDataUnavailable("down")

    loader = HistoryLoader(fetch, delivered.append, clock=lambda: now[0])
    loader.load(HistoryRequest(KEY, 7, "QUOTES", 0))
    now[0] = T0 + timedelta(minutes=30)
    loader.load(HistoryRequest(KEY, 7, "QUOTES", 1))

    assert calls == [T0 - timedelta(minutes=4990), T0 + timedelta(minutes=30 - 4990)]
    assert delivered == [HistoryFailed(KEY, 7, 0, "down"), HistoryFailed(KEY, 7, 1, "down")]
    assert [retry_delay(attempt) for attempt in (0, 1, 2, 5, 8, 9, 40)] == [0, 5, 10, 80, 640, 900, 900]
