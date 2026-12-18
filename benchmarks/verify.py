"""Compare the subscriber and committed rows with the offline reference."""

from datetime import datetime, timedelta
from math import ceil
from uuid import UUID, uuid5


class TimingSlip(ValueError):
    """The Docker VM paused the feed or stepped its clock: the trial is repeated, not trusted."""


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def on_time(condition, reason):
    if not condition:
        raise TimingSlip(reason)


def distribution(values):
    ordered = sorted(values)
    return {f"p{p}": ordered[ceil(len(ordered) * p / 100) - 1] for p in (50, 95, 99)} | {
        "max": ordered[-1]}


def check(run, data):
    import psycopg

    initial = run["initial"]
    states = {(s, name): state for s, models in data["initial"].items() for name, state in models.items()}
    ids = {(v["symbol"], v["type"]): v["strategy_id"] for v in initial}
    require(len(initial) == len(ids) == 20 and ids.keys() == states.keys(), "Wrong lineup")
    for v in initial:
        require(v["execution_mode"] == "PAPER" and v["status"] == "ACTIVE"
                and v["bar_interval_seconds"] == 0 and v["warmup"]["bars_seen"] == 500
                and v["state"] == states[v["symbol"], v["type"]], "Wrong initial state")

    with psycopg.connect("postgresql://postgres:bench@postgres/bench") as db:
        warm = db.execute("""
            SELECT entity_id FROM audit_logs WHERE event_type = 'WARMUP_COMPLETED'
              AND payload->>'source' = 'STORED_BARS_FROM_ANCHOR' AND payload->>'bars' = '500'
        """).fetchall()
        require(sorted(x for x, in warm) == sorted(ids.values()), "Missing restart audits")
        if "rate" in run:
            check_stream(db, run, data, ids, states)


def check_stream(db, run, data, ids, states):
    rate = run["rate"]
    count = rate * (data["seconds"] + data["warm"])
    symbols = list(data["prices"])
    epoch = datetime.fromisoformat(run["epoch"])
    step = 1_000_000 // rate
    metrics = run["metrics"]
    writer = run["health"]["strategy_writer"]
    require(len(run["sent"]) == metrics["observations_received"] == metrics["bars_closed"] == count,
            "Incomplete quote stream")
    require(not metrics["observations_rejected"] and not metrics["stream"]["reconnects"]
            and metrics["strategies_active"] == 20, "Rejected ticks, reconnect or inactive strategy")
    require(not writer["depth"] and not writer["failed_items"] and not writer["replaced"],
            "Writer failure or backlog")
    require(not any(run["health"]["strategy_orders"].values()), "Unexpected order")

    events = {}
    expected = {}
    for i, name, previous, state in data["changes"]:
        if i >= count:
            break
        symbol = symbols[i % 4]
        key = ids[symbol, name]
        stamp = (epoch + timedelta(microseconds=i * step)).isoformat()
        signal = str(uuid5(UUID(key), stamp))
        expected[signal] = (i, key, symbol, name, stamp, previous, state)
        states[symbol, name] = state
    require(len(run["final"]) == 20 and all(
        v["state"] == states[v["symbol"], v["type"]] and v["data_status"] == "LIVE"
        for v in run["final"]), "Final states differ from reference")
    previous_index = -1
    for _, _, event in run["events"]:
        signal = event["signal_id"]
        require(signal not in events and signal in expected, f"Duplicate or unexpected signal {signal}")
        i, key, symbol, name, stamp, previous, state = expected[signal]
        require(i >= previous_index and event["strategy_id"] == key and event["symbol"] == symbol
                and event["type"] == name and event["bar_time"] == stamp
                and event["previous_state"] == previous and event["state"] == state
                and event["price"] == data["prices"][symbol][500 + i // 4]
                and event["market_data_provider"] == "FINNHUB" and event["bar_interval_seconds"] == 0,
                f"Incorrect transition at quote {i}")
        previous_index = i
        event["index"] = i
        events[signal] = event
    require(len(expected) == metrics["signals_emitted"], "Wrong emitted count")
    require(len(events) == len(expected) or run["disconnects"], "Unexplained loss at subscriber")
    measured = [e for e in events.values() if e["index"] >= data["warm"] * rate]
    require(metrics["samples"] == metrics["window"] == sum(
        x[0] >= data["warm"] * rate for x in expected.values()), "Incorrect metrics window")
    if len(measured) == metrics["samples"]:
        require(distribution([e["latency_us"] for e in measured]) == metrics["latency_us"],
                "Signal timing differs from /metrics")

    published = {e["index"]: e["emitted_at"] for e in events.values()}
    stored = {}
    for signal, key, symbol, stamp, price, before, state, reason, indicators, latency, t0, t2 in db.execute("""
        SELECT signal_id::text, strategy_id::text, symbol, bar_time, price::float8,
               previous_state, state, reason, indicators, latency_us, quote_received_at, emitted_at
        FROM strategy_signals
    """):
        i, identity, ticker, _, time, old, new = expected[signal]
        require(signal not in stored and (key, symbol, stamp.isoformat(), before, state, price) == (
            identity, ticker, time, old, new, data["prices"][ticker][500 + i // 4]), f"Bad row {signal}")
        if signal in events:
            e = events[signal]
            require((reason, indicators, latency, t0.isoformat(), t2.isoformat()) == tuple(
                e[k] for k in ("reason", "indicators", "latency_us", "quote_received_at", "emitted_at")),
                f"Stored payload differs from SSE {signal}")
        published[i] = t2.isoformat()
        stored[signal] = reason
    audits = set()
    for key, payload in db.execute("""
        SELECT entity_id, payload FROM audit_logs WHERE event_type = 'SIGNAL_STATE_CHANGED'
    """):
        signal = payload["signal_id"]
        _, identity, _, _, time, old, new = expected[signal]
        reason = stored.get(signal, events.get(signal, {}).get("reason"))
        require(signal not in audits and key == identity and payload["bar_time"] == time
                and payload["previous_state"] == old and payload["state"] == new
                and (reason is None or reason == payload["reason"]), f"Bad audit {signal}")
        audits.add(signal)
    bars = set()
    for symbol, stamp, price, valid in db.execute("""
        SELECT symbol, bar_time, close::float8,
               open=close AND high=close AND low=close AND quotes_count=1 AND end_time=bar_time
               AND interval_seconds=0 AND market_data_provider='FINNHUB'
        FROM strategy_bars WHERE bar_time > (SELECT max(created_at) FROM strategies)
    """):
        delta = stamp - epoch
        i, remainder = divmod(delta // timedelta(microseconds=1), step)
        require(valid and not remainder and 0 <= i < count and i not in bars and symbols[i % 4] == symbol
                and data["prices"][symbol][500 + i // 4] == price, f"Bad stored bar {i}")
        bars.add(i)
    run["published"] = sorted(published.items())
    run["counts"] = dict(expected=len(expected), delivered=len(events), missing_sse=len(expected) - len(events),
                         disconnects=run["disconnects"], stored=len(stored),
                         audits=len(audits), bars=len(bars), missing_bars=count - len(bars),
                         missing_signals=len(expected) - len(stored), missing_audits=len(expected) - len(audits),
                         unobserved=len(expected.keys() - stored.keys() - events.keys() - audits))
    missing = count - len(bars) + 2 * len(expected) - len(stored) - len(audits)
    require(missing <= writer["dropped"], "Unexplained persistence loss")
