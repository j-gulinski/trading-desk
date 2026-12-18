import queue
import uuid
from time import monotonic
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

import reference
from strategy_service.engine.messages import (
    ChartRequest, Create, Delete, HistoryFailed, HistoryLoaded, Observed, Reconnected, SetPaused,
)
from strategy_service.engine.metrics import Metrics
from strategy_service.engine.publisher import Publisher
from strategy_service.engine.runner import Runner
from strategy_service.engine.series import LOADING, STALE, SeriesKey, data_status
from strategy_service.market.bars import Freshness, MarketEvent, ProviderBar, Quote, Rejection
from strategy_service.strategies import create_strategy

T0 = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
KEY = SeriesKey("FINNHUB", "AAPL", 60)
WARMUP_BARS = 300


def minute_quotes(prices, start=0):
    return [
        Quote("FINNHUB", "AAPL", price, T0 + timedelta(minutes=start + i), T0 + timedelta(minutes=start + i))
        for i, price in enumerate(prices)
    ]


class Records:
    """Collects what the runner puts on the writer."""

    def __init__(self):
        self.bars, self.signals, self.ordered, self.anchors, self.audits = [], [], [], [], []
        self.audit_fields = []

    def bar(self, provider, symbol, interval_seconds, bar):
        self.bars.append(bar)

    def signal(self, event, ordered):
        self.signals.append(event)
        self.ordered.append(ordered)

    def anchor(self, strategy_id, anchor_bar_time):
        self.anchors.append((strategy_id, anchor_bar_time))

    def audit(self, event_type, message, **fields):
        self.audits.append(event_type)
        self.audit_fields.append((event_type, fields))

    def pending(self):
        return 0


class Orders:
    """Collects the orders the runner hands to the order worker."""

    def __init__(self):
        self.handed = []

    def open(self, **order):
        self.handed.append(("open", order))
        return True

    def close(self, **order):
        self.handed.append(("close", order))
        return True


class Hub:
    def __init__(self):
        self.events = []

    def publish(self, event_type, data):
        self.events.append(data)


def make_runner(now=None):
    """The runner's clock is `now[0]` when set, else the receipt time of the newest data it holds."""
    requests = []
    now = now or [None]
    runner = Runner(queue.Queue(), WARMUP_BARS, lambda *request, **_: requests.append(request),
                    Records(), Orders(), 100, Publisher(Hub()), Metrics(100),
                    clock=lambda: data_time(runner) if now[0] is None else now[0])
    return runner, requests


def data_time(runner):
    received = [f.received_at for f in runner.freshness.values() if f.received_at is not None]
    return max(received, default=T0)


def status(view):
    return data_status(view.loading, view.freshness, datetime.now(timezone.utc))[0]


def create(runner, strategy_type="sma_crossover", params=None, key=KEY, kind="QUOTES",
           created_at=None, strategy_id=None, anchor_bar_time=None, execution_mode="PAPER",
           book_id=None, quantity=None, paused=False):
    reply = Future()
    runner.process(Create(
        strategy_id or str(uuid.uuid4()), create_strategy(strategy_type, params), strategy_type,
        params or {}, key, kind, "EQUITY", created_at or datetime.now(timezone.utc),
        execution_mode, book_id, quantity, anchor_bar_time, paused, reply=reply,
    ))
    return reply.result(timeout=0)


def load(runner, requests, prices, key=KEY):
    request_key, series_id, kind, attempt = requests[-1]
    assert (request_key, kind) == (key, "QUOTES")
    runner.process(HistoryLoaded(key, series_id, minute_quotes(prices)))


def observed(observation, key=KEY):
    """A stream event as the stream client hands it over, received as it happened."""
    if isinstance(observation, ProviderBar):
        interval, time = key.interval_seconds, observation.end_time
    else:
        interval, time = None, observation.provider_timestamp
    freshness = Freshness(time, time, 60.0, True, None, None)
    return Observed(MarketEvent(key.provider, key.symbol, observation, interval, freshness), monotonic(), time)


def expected(strategy_type, closes, params=None):
    strategy = create_strategy(strategy_type, params)
    states = [strategy.update(close) for close in closes]
    return states, strategy


def test_warm_up_matches_replay_on_series_closes():
    prices = reference.simulate_trend(400, 5).tolist()
    runner, requests = make_runner()
    strategy_id = create(runner)
    assert status(runner.snapshot[strategy_id]) == LOADING
    load(runner, requests, prices)

    view, drawn = runner.snapshot[strategy_id], chart_of(runner, strategy_id)
    closes = prices[:-1][-WARMUP_BARS:]
    states, reference_strategy = expected("sma_crossover", closes)
    assert [bar["close"] for bar in drawn.bars] == closes
    assert [bar["state"] for bar in drawn.bars] == states
    # no stream event for the pair yet
    assert status(view) == STALE
    assert view.state["indicators"] == reference_strategy.indicators
    assert view.state["warmup"] == {"required_bars": 50, "bars_seen": 300, "ready": True, "source": "HISTORY"}
    assert drawn.open_bar["close"] == prices[-1] and drawn.open_bar["complete"] is False


def test_two_strategies_share_bars_and_keep_own_state():
    prices = reference.simulate_range(200, 17).tolist()
    runner, requests = make_runner()
    sma = create(runner)
    rsi = create(runner, "rsi_reversion")
    assert len(requests) == 1
    load(runner, requests, prices)

    assert len(runner.series) == 1
    sma_view, rsi_view = chart_of(runner, sma), chart_of(runner, rsi)
    closes = prices[:-1]
    assert [bar["close"] for bar in sma_view.bars] == [bar["close"] for bar in rsi_view.bars] == closes
    assert [bar["state"] for bar in sma_view.bars] == expected("sma_crossover", closes)[0]
    assert [bar["state"] for bar in rsi_view.bars] == expected("rsi_reversion", closes)[0]


def test_strategy_added_to_a_live_series_warms_up_on_its_bars():
    prices = reference.simulate_trend(400, 5).tolist()
    runner, requests = make_runner()
    first = create(runner)
    load(runner, requests, prices)
    later = create(runner, "ema_crossover", {"fast": 5, "slow": 10})
    assert len(requests) == 1

    held = prices[:-1][-WARMUP_BARS:]
    drawn = chart_of(runner, later)
    assert [bar["close"] for bar in drawn.bars] == held
    assert [bar["state"] for bar in drawn.bars] == expected("ema_crossover", held, {"fast": 5, "slow": 10})[0]
    assert [bar["close"] for bar in chart_of(runner, first).bars] == held


def test_strategy_created_while_catching_up_warms_up_after_history():
    prices = reference.simulate_trend(120, 5).tolist()
    runner, requests = make_runner()
    first = create(runner)
    second = create(runner, "donchian_breakout")
    assert runner.snapshot[second].state["warmup"]["bars_seen"] == 0
    load(runner, requests, prices)
    for strategy_id in (first, second):
        assert runner.snapshot[strategy_id].state["warmup"]["bars_seen"] == len(prices) - 1


def test_failed_history_keeps_loading_until_a_later_load():
    runner, requests = make_runner()
    strategy_id = create(runner)
    _, series_id, _, _ = requests[-1]
    runner.process(HistoryFailed(KEY, series_id, 0, "Market Data returned HTTP 503"))

    view = runner.snapshot[strategy_id]
    assert status(view) == LOADING
    assert view.state["last_error"] == "Market Data returned HTTP 503"
    assert requests[-1] == (KEY, series_id, "QUOTES", 1)

    load(runner, requests, reference.simulate_trend(60, 5).tolist())
    view = runner.snapshot[strategy_id]
    assert status(view) == STALE
    assert view.state["last_error"] is None


def test_deleting_the_last_strategy_drops_the_series_and_late_history():
    runner, requests = make_runner()
    strategy_id = create(runner)
    _, old_series_id, _, _ = requests[-1]
    reply = Future()
    runner.process(Delete(strategy_id, reply))
    assert reply.result(timeout=0) is True
    assert runner.series == {} and runner.snapshot == {}
    assert chart_of(runner, strategy_id) is False

    again = create(runner)
    runner.process(HistoryLoaded(KEY, old_series_id, minute_quotes([100.0, 101.0])))
    assert status(runner.snapshot[again]) == LOADING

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

    loader = HistoryLoader(fetch, lambda key: [], delivered.append, clock=lambda: now[0])
    loader.load(HistoryRequest(KEY, 7, "QUOTES", 0))
    now[0] = T0 + timedelta(minutes=30)
    loader.load(HistoryRequest(KEY, 7, "QUOTES", 1))

    assert calls == [T0 - timedelta(minutes=4990), T0 + timedelta(minutes=30 - 4990)]
    assert delivered == [HistoryFailed(KEY, 7, 0, "down"), HistoryFailed(KEY, 7, 1, "down")]
    assert [retry_delay(attempt) for attempt in (0, 1, 2, 5, 8, 9, 40)] == [0, 5, 10, 80, 640, 900, 900]

    read = []
    loader = HistoryLoader(fetch, read.append, delivered.append, clock=lambda: now[0])
    loader.load(HistoryRequest(KEY, 7, "QUOTES", 0, after=T0))
    loader.load(HistoryRequest(KEY, 7, "QUOTES", 0, stored_bars=True, after=T0))
    assert read == [KEY]


def stored_from(bars, anchor_bar_time):
    """What the database gives back for a series: its closed bars from the oldest anchor."""
    return [
        ProviderBar(bar.bar_time, bar.end_time, bar.open, bar.high, bar.low, bar.close, None, bar.quotes)
        for bar in bars if bar.bar_time >= anchor_bar_time
    ]


def chart_of(runner, strategy_id):
    """What GET /strategies/<id>/bars asks the runner for."""
    reply = Future()
    runner.process(ChartRequest(strategy_id, reply))
    return reply.result()


def comparable(runner, strategy_id):
    """Everything a reader sees but where the bars came from: after a restart, bars read back from
    the database count as history."""
    view, drawn = runner.snapshot[strategy_id], chart_of(runner, strategy_id)
    state = {name: value for name, value in view.state.items() if name != "warmup"}
    bars = [{name: value for name, value in bar.items() if name != "source"} for bar in drawn.bars]
    return state, bars, drawn.open_bar, drawn.simulation, drawn.since_start


@pytest.mark.parametrize("strategy_type", ["ema_crossover", "rsi_reversion", "bollinger_reversion"])
def test_restart_from_anchor_matches_running_without_a_break(strategy_type):
    """The service stops after quote 420 and is back before quote 430: the restarted runner
    replays its stored bars from the anchor and Market Data's newer quotes in silence, then
    takes the stream, and ends where a runner that never stopped ends."""
    quotes = minute_quotes(reference.simulate_range(500, 11).tolist())
    created_at = quotes[350].provider_timestamp

    steady, requests = make_runner()
    strategy_id = create(steady, strategy_type, created_at=created_at)
    steady.process(HistoryLoaded(KEY, requests[-1][1], quotes[:350]))
    for quote in quotes[350:420]:
        steady.process(observed(quote))
    stored_at_stop = list(steady.records.bars)
    for quote in quotes[420:]:
        steady.process(observed(quote))
    (_, anchor_bar_time), = steady.records.anchors

    restarted, requests = make_runner()
    create(restarted, strategy_type, created_at=created_at, strategy_id=strategy_id,
           anchor_bar_time=anchor_bar_time)
    stored = stored_from(stored_at_stop, anchor_bar_time)
    newer = [quote for quote in quotes[:430] if quote.provider_timestamp >= stored[-1].end_time]
    restarted.process(HistoryLoaded(KEY, requests[-1][1], newer, stored=stored))
    assert restarted.publisher.hub.events == []
    assert restarted.records.anchors == []
    for quote in quotes[430:]:
        restarted.process(observed(quote))

    assert comparable(restarted, strategy_id) == comparable(steady, strategy_id)
    after_restart = [event for event in steady.publisher.hub.events if event["bar_time"] >= quotes[429].provider_timestamp]
    assert [event["signal_id"] for event in restarted.publisher.hub.events] == [event["signal_id"] for event in after_restart]


def test_repeated_observations_after_reconnect_change_nothing():
    quotes = minute_quotes(reference.simulate_range(400, 3).tolist())
    runner, requests = make_runner()
    strategy_id = create(runner, "rsi_reversion", created_at=quotes[0].provider_timestamp)
    runner.process(HistoryLoaded(KEY, requests[-1][1], quotes[:300]))
    for quote in quotes[300:]:
        runner.process(observed(quote))
    before = comparable(runner, strategy_id)
    bars, signals = len(runner.records.bars), len(runner.publisher.hub.events)

    runner.process(Reconnected({}))
    assert status(runner.snapshot[strategy_id]) == LOADING
    # Market Data sends its last state again on connect, and the top-up covers what we hold
    runner.process(observed(quotes[-1]))
    runner.process(HistoryLoaded(KEY, requests[-1][1], quotes))

    assert comparable(runner, strategy_id)[1:] == before[1:]
    assert (len(runner.records.bars), len(runner.publisher.hub.events)) == (bars, signals)
    assert runner.series[KEY].rejected[Rejection.DUPLICATE] == 1


def test_signals_follow_state_changes_once_warmed():
    quotes = minute_quotes(reference.simulate_range(400, 5).tolist())
    runner, requests = make_runner()
    strategy_id = create(runner, "rsi_reversion", created_at=quotes[0].provider_timestamp)
    runner.process(HistoryLoaded(KEY, requests[-1][1], quotes[:300]))
    assert runner.publisher.hub.events == []
    for quote in quotes[300:350]:
        runner.process(observed(quote))
    live_signals = len(runner.publisher.hub.events)
    assert len(runner.metrics.latency_us) == len(runner.metrics.strategy_update_us) == live_signals
    # observations that wait through a history load keep their latency_us out of the window
    runner.process(Reconnected({}))
    for quote in quotes[350:]:
        runner.process(observed(quote))
    runner.process(HistoryLoaded(KEY, requests[-1][1], quotes[:350]))
    assert len(runner.publisher.hub.events) > live_signals
    assert len(runner.metrics.latency_us) == len(runner.metrics.strategy_update_us) == live_signals
    assert runner.metrics.signals == len(runner.publisher.hub.events)

    chart = chart_of(runner, strategy_id).bars
    changes = [(now["bar_time"], before["state"], now["state"])
               for before, now in zip(chart, chart[1:]) if now["state"] != before["state"]
               and now["bar_time"] >= quotes[299].provider_timestamp]
    events = runner.publisher.hub.events
    assert [(event["bar_time"], event["previous_state"], event["state"]) for event in events] == changes
    assert len(changes) > 0 and runner.records.signals == events
    assert all(event["signal_id"] == str(uuid.uuid5(uuid.UUID(strategy_id), event["bar_time"].isoformat()))
               for event in events)
    assert runner.snapshot[strategy_id].last_signal == events[-1]


def test_strategy_created_before_any_bar_anchors_on_its_first_bar():
    quotes = minute_quotes(reference.simulate_range(5, 3).tolist())
    runner, requests = make_runner()
    strategy_id = create(runner)
    runner.process(HistoryLoaded(KEY, requests[-1][1], []))
    assert runner.records.anchors == []
    for quote in quotes:
        runner.process(observed(quote))
    assert runner.records.anchors == [(strategy_id, quotes[0].provider_timestamp)]


def test_failed_top_up_lets_the_stream_go_on():
    quotes = minute_quotes(reference.simulate_range(320, 3).tolist())
    runner, requests = make_runner()
    strategy_id = create(runner, created_at=quotes[0].provider_timestamp)
    runner.process(HistoryLoaded(KEY, requests[-1][1], quotes[:300]))
    runner.process(Reconnected({}))
    runner.process(observed(quotes[300]))
    runner.process(HistoryFailed(KEY, requests[-1][1], 0, "Market Data returned HTTP 503"))
    for quote in quotes[301:]:
        runner.process(observed(quote))

    view = runner.snapshot[strategy_id]
    assert status(view) != LOADING and len(requests) == 2
    assert chart_of(runner, strategy_id).bars[-1]["bar_time"] == quotes[-2].provider_timestamp


def test_a_new_series_takes_its_pairs_freshness_at_once():
    now = datetime.now(timezone.utc)
    runner, requests = make_runner()
    snapshot = Freshness(now - timedelta(seconds=30), now - timedelta(seconds=20), 720.0, True, 720.0, None)
    runner.process(Reconnected({(KEY.provider, KEY.symbol): snapshot}))
    later = Quote(KEY.provider, KEY.symbol, 101.0, now - timedelta(seconds=5), now - timedelta(seconds=4))
    runner.process(observed(later))
    runner.process(Reconnected({(KEY.provider, KEY.symbol): snapshot}))

    strategy_id = create(runner)
    runner.process(HistoryLoaded(KEY, requests[-1][1], minute_quotes([100.0, 100.5])))
    assert status(runner.snapshot[strategy_id]) == "LIVE"
    assert runner.freshness[(KEY.provider, KEY.symbol)].received_at == later.provider_timestamp


BOOK_ID = str(uuid.uuid4())


def live_orders(quotes, warm=300, strategy_type="rsi_reversion", now=None):
    runner, requests = make_runner(now)
    strategy_id = create(runner, strategy_type, created_at=quotes[0].provider_timestamp,
                         execution_mode="LIVE", book_id=BOOK_ID, quantity=Decimal("10"))
    runner.process(HistoryLoaded(KEY, requests[-1][1], quotes[:warm]))
    assert runner.orders.handed == []
    for quote in quotes[warm:]:
        runner.process(observed(quote))
    return runner, strategy_id


def test_live_strategy_hands_an_order_on_each_open_and_close():
    quotes = minute_quotes(reference.simulate_range(400, 5).tolist())
    runner, strategy_id = live_orders(quotes)

    events = runner.publisher.hub.events
    expected_orders = []
    for event in events:
        common = {"strategy_id": strategy_id, "signal_id": event["signal_id"],
                  "client_seen_price": event["price"]}
        if event["state"] == "LONG":
            expected_orders.append(("open", {**common, "book_id": BOOK_ID, "asset_class": "EQUITY",
                                             "symbol": "AAPL", "provider": "FINNHUB",
                                             "quantity": Decimal("10")}))
        elif event["previous_state"] == "LONG" and event["state"] == "FLAT":
            expected_orders.append(("close", common))
    kinds = [kind for kind, _ in expected_orders]
    assert "open" in kinds and "close" in kinds
    assert runner.orders.handed == expected_orders
    chart = chart_of(runner, strategy_id).bars
    turns = [now["bar_time"] for before, now in zip(chart, chart[1:])
             if (before["state"] == "LONG") != (now["state"] == "LONG")]
    assert runner.snapshot[strategy_id].state["position_since"] == turns[-1]
    closes = {bar["bar_time"]: bar["close"] for bar in chart_of(runner, strategy_id).bars}
    assert all(event["price"] == closes[event["bar_time"]] for event in events)
    assert runner.records.ordered == [event["state"] == "LONG" or event["previous_state"] == "LONG"
                                      for event in events]


def test_paper_strategy_hands_no_orders():
    quotes = minute_quotes(reference.simulate_range(400, 5).tolist())
    runner, requests = make_runner()
    create(runner, "rsi_reversion", created_at=quotes[0].provider_timestamp)
    runner.process(HistoryLoaded(KEY, requests[-1][1], quotes[:300]))
    for quote in quotes[300:]:
        runner.process(observed(quote))
    assert runner.publisher.hub.events and runner.orders.handed == []
    assert not any(runner.records.ordered)


def test_restart_of_a_live_strategy_replays_without_orders():
    quotes = minute_quotes(reference.simulate_range(500, 11).tolist())
    created_at = quotes[350].provider_timestamp
    steady, requests = make_runner()
    strategy_id = create(steady, "rsi_reversion", created_at=created_at, execution_mode="LIVE",
                         book_id=BOOK_ID, quantity=Decimal("10"))
    steady.process(HistoryLoaded(KEY, requests[-1][1], quotes[:350]))
    for quote in quotes[350:]:
        steady.process(observed(quote))
    assert steady.orders.handed
    (_, anchor_bar_time), = steady.records.anchors

    restarted, requests = make_runner()
    create(restarted, "rsi_reversion", created_at=created_at, strategy_id=strategy_id,
           anchor_bar_time=anchor_bar_time, execution_mode="LIVE", book_id=BOOK_ID,
           quantity=Decimal("10"))
    restarted.process(HistoryLoaded(KEY, requests[-1][1], quotes,
                                    stored=stored_from(steady.records.bars, anchor_bar_time)))
    assert restarted.orders.handed == [] and restarted.publisher.hub.events == []


def signals_of(events):
    """A signal without the times and latency of its publication."""
    return [(event["signal_id"], event["previous_state"], event["state"], event["price"])
            for event in events]


def set_paused(runner, strategy_id, paused):
    reply = Future()
    runner.process(SetPaused(strategy_id, paused, reply))
    return reply.result(timeout=0)


def test_paused_strategy_takes_bars_but_publishes_and_orders_nothing():
    quotes = minute_quotes(reference.simulate_range(500, 3).tolist())
    steady, strategy_id = live_orders(quotes[:300])
    paused, requests = make_runner()
    create(paused, "rsi_reversion", created_at=quotes[0].provider_timestamp, strategy_id=strategy_id,
           execution_mode="LIVE", book_id=BOOK_ID, quantity=Decimal("10"))
    paused.process(HistoryLoaded(KEY, requests[-1][1], quotes[:300]))

    assert set_paused(paused, strategy_id, True) is True
    assert paused.snapshot[strategy_id].paused is True
    for quote in quotes[300:400]:
        steady.process(observed(quote))
        paused.process(observed(quote))
    during_pause = list(steady.publisher.hub.events)
    assert during_pause and paused.publisher.hub.events == []
    assert paused.records.signals == [] and paused.orders.handed == []
    assert "SIGNAL_STATE_CHANGED" not in paused.records.audits
    assert comparable(paused, strategy_id)[1:] == comparable(steady, strategy_id)[1:]

    assert set_paused(paused, strategy_id, False) is True
    assert paused.snapshot[strategy_id].paused is False
    assert paused.publisher.hub.events == []
    for quote in quotes[400:]:
        steady.process(observed(quote))
        paused.process(observed(quote))
    after_resume = steady.publisher.hub.events[len(during_pause):]
    assert after_resume and signals_of(paused.publisher.hub.events) == signals_of(after_resume)
    assert paused.records.signals == paused.publisher.hub.events
    chart = {bar["bar_time"]: bar for bar in chart_of(paused, strategy_id).bars}
    first = paused.publisher.hub.events[0]
    previous_bar = first["bar_time"] - timedelta(minutes=1)
    assert first["previous_state"] == chart[previous_bar]["state"] != first["state"]
    resumed_ids = {event["signal_id"] for event in after_resume}
    assert paused.orders.handed == [order for order in steady.orders.handed
                                    if order[1]["signal_id"] in resumed_ids]
    assert set_paused(paused, "not-a-strategy", True) is False


def test_strategy_restored_paused_stays_paused():
    quotes = minute_quotes(reference.simulate_range(400, 5).tolist())
    steady, strategy_id = live_orders(quotes[:350])
    (_, anchor_bar_time), = steady.records.anchors

    restarted, requests = make_runner()
    create(restarted, "rsi_reversion", created_at=quotes[0].provider_timestamp, strategy_id=strategy_id,
           anchor_bar_time=anchor_bar_time, execution_mode="LIVE", book_id=BOOK_ID,
           quantity=Decimal("10"), paused=True)
    restarted.process(HistoryLoaded(KEY, requests[-1][1], quotes[349:350],
                                    stored=stored_from(steady.records.bars, anchor_bar_time)))
    for quote in quotes[350:]:
        steady.process(observed(quote))
        restarted.process(observed(quote))

    view = restarted.snapshot[strategy_id]
    assert view.paused is True
    assert comparable(restarted, strategy_id)[1:] == comparable(steady, strategy_id)[1:]
    assert steady.publisher.hub.events[-1]["bar_time"] > quotes[349].provider_timestamp
    assert restarted.publisher.hub.events == [] and restarted.orders.handed == []


BARS_KEY = SeriesKey("TWELVE_DATA", "EURUSD", 300)


def five_minute_bars(prices):
    return [ProviderBar(T0 + timedelta(minutes=5 * i), T0 + timedelta(minutes=5 * i + 5),
                        price, price, price, price, None) for i, price in enumerate(prices)]


def starts(observation):
    return observation.start_time if isinstance(observation, ProviderBar) else observation.provider_timestamp


def connected(runner, key):
    """Market Data's state of the pair at connection, fresh at the runner's clock."""
    runner.process(Reconnected({(key.provider, key.symbol): Freshness(T0, T0, 60.0, True, None, None)}))


@pytest.mark.parametrize("kind", ["QUOTES", "BARS"])
def test_parameter_change_replays_from_the_anchor_like_a_restart(kind):
    """The anchor is older than the bars the live series keeps, the newest bars have not been
    flushed yet, and a result asked for before the change lands first (a top-up after a
    reconnect, or a scheduled refresh of 300 s provider bars): the replaced strategy ignores
    it, replays the stored bars quietly, then the series' newer bars, and ends where a restart
    with the new params ends."""
    prices = reference.simulate_range(700, 11).tolist()
    if kind == "QUOTES":
        key, observations = KEY, minute_quotes(prices)
    else:
        key, observations = BARS_KEY, five_minute_bars(prices)
    created_at = starts(observations[350])
    new_params = {"fast": 5, "slow": 10}

    def feed(runner, observation):
        if kind == "QUOTES":
            runner.process(observed(observation))
        else:
            runner.process(HistoryLoaded(key, runner.series[key].series_id, [observation], refresh=True))

    live, requests = make_runner()
    connected(live, key)
    strategy_id = create(live, "ema_crossover", key=key, kind=kind, created_at=created_at,
                         execution_mode="LIVE", book_id=BOOK_ID, quantity=Decimal("10"))
    neighbour = create(live, "rsi_reversion", key=key, kind=kind, created_at=created_at)
    live.process(HistoryLoaded(key, requests[-1][1], observations[:350]))
    for observation in observations[350:650]:
        feed(live, observation)
    anchors = dict(live.records.anchors)
    anchor_bar_time = anchors[strategy_id]
    series = live.series[key]
    assert anchor_bar_time < series.bars[0].bar_time
    neighbour_before = live.snapshot[neighbour]
    neighbour_bars = chart_of(live, neighbour).bars
    signals, orders = len(live.publisher.hub.events), len(live.orders.handed)
    stored_bars = len(live.records.bars)

    asked = []
    live.request_history = lambda *request, **options: asked.append((request, options))
    if kind == "QUOTES":
        live.process(Reconnected({}))
    else:
        assert series.refresh_due
    earlier_series_id = series.series_id
    reply = Future()
    live.process(Create(
        strategy_id, create_strategy("ema_crossover", new_params), "ema_crossover", new_params, key,
        kind, "EQUITY", created_at, "LIVE", BOOK_ID, Decimal("10"), anchor_bar_time, reply=reply,
    ))
    assert reply.result(timeout=0) == strategy_id
    assert series.strategy_ids.count(strategy_id) == 1 and len(series.strategy_ids) == 2
    request, options = asked[-1]
    assert request[1] == series.series_id != earlier_series_id and options["stored_bars"] is True

    last_bar = series.bars[-1]
    live.process(HistoryLoaded(key, earlier_series_id, observations[650:652], refresh=kind == "BARS"))
    assert not live.strategies[strategy_id].warmed and series.loading
    assert series.bars[-1] is last_bar

    flushed = stored_from(live.records.bars[:-2], anchor_bar_time)
    newer = [o for o in observations[:652] if starts(o) >= flushed[-1].end_time]
    live.process(HistoryLoaded(key, series.series_id, newer, stored=flushed))
    assert not series.loading
    if kind == "BARS":
        request, options = asked[-1]
        assert request[1] == series.series_id and options["refresh"] is True

    assert all(event["strategy_id"] != strategy_id for event in live.publisher.hub.events[signals:])
    assert len(live.orders.handed) == orders
    entered = len(live.records.bars) - stored_bars
    assert entered > 0
    neighbour_after = live.snapshot[neighbour]
    assert chart_of(live, neighbour).bars[:-entered] == neighbour_bars[entered:]
    assert (neighbour_after.state["warmup"]["bars_seen"]
            == neighbour_before.state["warmup"]["bars_seen"] + entered)

    restarted, requests = make_runner()
    connected(restarted, key)
    create(restarted, "ema_crossover", new_params, key=key, kind=kind, created_at=created_at,
           strategy_id=strategy_id, anchor_bar_time=anchor_bar_time, execution_mode="LIVE",
           book_id=BOOK_ID, quantity=Decimal("10"))
    stored = stored_from(live.records.bars, anchor_bar_time)
    restarted.process(HistoryLoaded(
        key, requests[-1][1], [o for o in observations[:652] if starts(o) >= stored[-1].end_time],
        stored=stored,
    ))
    replaced, again = live.snapshot[strategy_id], restarted.snapshot[strategy_id]
    bars, _, simulation, since_start = comparable(live, strategy_id)[1:]
    again_bars, _, *again_rest = comparable(restarted, strategy_id)[1:]
    assert (bars, simulation, since_start) == (again_bars, *again_rest)
    assert replaced.state["indicators"] == again.state["indicators"]
    assert replaced.state["state"] == again.state["state"]
    assert replaced.state["params"] == new_params

    for observation in observations[652:]:
        feed(live, observation)
        feed(restarted, observation)
    assert comparable(live, strategy_id) == comparable(restarted, strategy_id)
    published = [event for event in live.publisher.hub.events[signals:]
                 if event["strategy_id"] == strategy_id]
    assert published and signals_of(published) == signals_of(restarted.publisher.hub.events)
    assert live.orders.handed[orders:] == restarted.orders.handed


STALE_AFTER = timedelta(seconds=61)


def stale_events(runner):
    return [event for event in runner.publisher.hub.events if event["reason"] == "STALE_DATA"]


def suppressed(runner):
    return [fields for event_type, fields in runner.records.audit_fields if event_type == "SIGNAL_SUPPRESSED"]


def test_stale_series_holds_its_strategy_at_wait_until_data_returns():
    quotes = minute_quotes(reference.simulate_range(600, 5).tolist())
    now = [None]
    runner, strategy_id = live_orders(quotes[:350], now=now)
    runner.check()
    assert stale_events(runner) == [] and suppressed(runner) == []
    view = runner.snapshot[strategy_id]
    state, signals, orders = view.state["state"], len(runner.records.signals), len(runner.orders.handed)
    last_bar = chart_of(runner, strategy_id).bars[-1]

    now[0] = quotes[349].received_at + STALE_AFTER
    runner.check()
    runner.check()
    event = runner.publisher.hub.events[-1]
    assert stale_events(runner) == [event]
    assert (event["previous_state"], event["state"], event["reason"]) == (state, "WAIT", "STALE_DATA")
    assert (event["bar_time"], event["price"], event["indicators"]) == (
        last_bar["bar_time"], last_bar["close"], last_bar["indicators"])
    assert event["signal_id"] == str(uuid.uuid5(uuid.UUID(strategy_id), f"{last_bar['bar_time'].isoformat()} STALE_DATA"))
    assert event["signal_id"] != str(uuid.uuid5(uuid.UUID(strategy_id), last_bar["bar_time"].isoformat()))
    assert event["quote_received_at"] == quotes[349].received_at
    (audit,) = suppressed(runner)
    assert audit["severity"] == "WARNING" and audit["entity_id"] == strategy_id
    assert ({name: audit["payload"][name] for name in ("previous_state", "state", "reason")}
            == {"previous_state": state, "state": "WAIT", "reason": "STALE_DATA"})
    assert len(runner.records.signals) == signals and len(runner.orders.handed) == orders
    view = runner.snapshot[strategy_id]
    assert view.last_signal == event and view.state["state"] == state
    assert runner.metrics.signals == signals

    runner.process(Reconnected({}))
    runner.check()
    runner.process(HistoryLoaded(KEY, runner.series[KEY].series_id, []))
    runner.check()
    assert stale_events(runner) == [event] and len(suppressed(runner)) == 1

    published = len(runner.publisher.hub.events)
    now[0] = quotes[449].received_at + STALE_AFTER
    for quote in quotes[350:450]:
        runner.process(observed(quote))
    chart = chart_of(runner, strategy_id).bars
    held = [(before["state"], after["state"], after["reason"]) for before, after in zip(chart, chart[1:])
            if after["state"] != before["state"] and after["bar_time"] >= quotes[349].provider_timestamp]
    assert held and len(runner.publisher.hub.events) == published
    assert len(runner.records.signals) == signals and len(runner.orders.handed) == orders
    assert [(a["payload"]["previous_state"], a["payload"]["state"], a["payload"]["reason"])
            for a in suppressed(runner)[1:]] == held
    assert all(a["severity"] == "WARNING" for a in suppressed(runner))

    now[0] = None
    runner.check()
    assert len(runner.publisher.hub.events) == published
    for quote in quotes[450:]:
        runner.process(observed(quote))
    resumed = runner.publisher.hub.events[published:]
    assert resumed and stale_events(runner) == [event]
    chart = {bar["bar_time"]: bar for bar in chart_of(runner, strategy_id).bars}
    first = resumed[0]
    assert first["previous_state"] == chart[first["bar_time"] - timedelta(minutes=1)]["state"]
    assert runner.records.signals[signals:] == resumed

    (_, anchor_bar_time), = runner.records.anchors
    last = quotes[-1].provider_timestamp
    restarted, requests = make_runner([last + STALE_AFTER])
    create(restarted, "rsi_reversion", created_at=quotes[0].provider_timestamp, strategy_id=strategy_id,
           anchor_bar_time=anchor_bar_time, execution_mode="LIVE", book_id=BOOK_ID,
           quantity=Decimal("10"))
    restarted.process(HistoryLoaded(KEY, requests[-1][1], quotes,
                                    stored=stored_from(runner.records.bars, anchor_bar_time)))
    restarted.check()
    assert restarted.publisher.hub.events == [] and suppressed(restarted) == []
    restarted.process(Reconnected({(KEY.provider, KEY.symbol): Freshness(last, last, 60.0, True, None, None)}))
    restarted.check()
    restarted.process(HistoryLoaded(KEY, restarted.series[KEY].series_id, []))
    restarted.check()
    restarted.check()
    assert len(stale_events(restarted)) == len(restarted.publisher.hub.events) == 1
    assert len(suppressed(restarted)) == 1


def test_closed_market_loading_and_paused_strategies_publish_no_stale_data():
    quotes = minute_quotes(reference.simulate_range(320, 5).tolist())
    now = [None]
    closed, _ = live_orders(quotes[:300], now=now)
    for quote in quotes[300:]:
        time = quote.provider_timestamp
        freshness = Freshness(time, time, 60.0, False, 3600.0, None)
        closed.process(Observed(MarketEvent(KEY.provider, KEY.symbol, quote, None, freshness), monotonic(), time))
    now[0] = quotes[-1].received_at + timedelta(minutes=30)
    closed.check()
    assert stale_events(closed) == [] and suppressed(closed) == []

    now = [None]
    loading, _ = live_orders(quotes, now=now)
    loading.process(Reconnected({}))
    now[0] = quotes[-1].received_at + STALE_AFTER
    loading.check()
    assert stale_events(loading) == [] and suppressed(loading) == []

    now = [None]
    paused, strategy_id = live_orders(quotes, now=now)
    set_paused(paused, strategy_id, True)
    now[0] = quotes[-1].received_at + STALE_AFTER
    paused.check()
    assert stale_events(paused) == [] and suppressed(paused) == []


@pytest.mark.parametrize("market_open", [True, False])
def test_repeated_quotes_are_audited_only_while_the_market_is_open(market_open):
    quotes = minute_quotes(reference.simulate_range(310, 5).tolist())
    runner, _ = live_orders(quotes[:300])
    for quote in [quotes[300], quotes[300]]:
        time = quote.provider_timestamp
        freshness = Freshness(time, time, 60.0, market_open, 3600.0, None)
        runner.process(Observed(MarketEvent(KEY.provider, KEY.symbol, quote, None, freshness), monotonic(), time))
    runner.check()
    assert runner.series[KEY].rejected[Rejection.DUPLICATE] == 1
    assert ("QUOTE_REJECTED" in runner.records.audits) is market_open
