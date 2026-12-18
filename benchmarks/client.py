"""HTTP load and an independent signal subscriber, both in the simulator container."""

import asyncio
import json
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from time import monotonic_ns as clock

from market import DATA

TARGET = "strategy-service:8009"
EVENTS = Path("/tmp/events.jsonl")


def request(path, body=None, host=None):
    connection = HTTPConnection(host or TARGET, timeout=200)
    try:
        start = clock()
        connection.request("POST" if body else "GET", path, body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        raw = response.read()
        end = clock()
        if response.status >= 400:
            raise ConnectionError(f"{path} HTTP {response.status} {raw[:160]!r}")
        return start, end, json.loads(raw)
    finally:
        connection.close()


def get(path):
    return request(path)[2]


def ready(count):
    first = time.time()
    polls = 0
    while time.time() - first < 30:
        polls += 1
        try:
            if get("/health/ready")["status"] == "UP":
                views = get("/strategies")
                if len(views) == count and all(v["data_status"] == "LIVE" and v["warmup"]["ready"]
                                                for v in views):
                    return dict(polls=polls, first_poll=first, ready=time.time(), initial=views)
        except (OSError, HTTPException):
            pass
        time.sleep(0.01)
    raise TimeoutError("Service did not finish warm-up")


def drain():
    deadline = clock() + 90_000_000_000
    while clock() < deadline:
        health = get("/health")
        if not health["strategy_writer"]["depth"]:
            return health
        time.sleep(0.02)
    raise TimeoutError("Writer did not drain")


def config(symbol, name):
    return json.dumps(dict(type=name, symbol=symbol, market_data_provider="FINNHUB",
                           execution_mode="PAPER", bar_interval_seconds=0))


def setup(data):
    ready(0)
    for symbol, models in data["initial"].items():
        for name in models:
            request("/strategies", config(symbol, name))
    ready(20)
    drain()


def history(data):
    symbol = next(iter(data["prices"]))
    name = "bollinger_reversion"
    replay = json.dumps(dict(type=name, prices=data["prices"][symbol][:10_000]))
    result = {}
    for path, body in (("/replay", replay), ("/strategies/preview", config(symbol, name))):
        durations = []
        for i in range(21):
            start, end, reply = request(path, body)
            if path == "/replay":
                states = reply["states"]
                expected = data["replay"]
            else:
                states = [bar["state"] for bar in reply["bars"]]
                expected = data["replay"][:500]
            if states != expected:
                raise ValueError(f"{path} differs from pandas")
            if i:
                durations.append((end - start) / 1e6)
        result[path] = durations
    return result


def subscribe():
    from desk_runtime.streams import read_events

    with EVENTS.open("w") as out:
        first = True
        while True:
            connection = HTTPConnection(TARGET, timeout=180)
            connection.request("GET", "/signals/stream")
            response = connection.getresponse()
            if response.status != 200 or response.readline().strip() != b": connected":
                raise RuntimeError("Missing signal stream greeting")
            if first:
                print("ready", flush=True)
                first = False
            for name, event in read_events(response):
                received = time.time_ns(), clock()
                if name != "signal_update":
                    raise ValueError(name)
                print(json.dumps([*received, event]), file=out, flush=True)
            print("null", file=out, flush=True)
            connection.close()
            time.sleep(1)


async def read_at(address, path, due):
    # A slow response must not occupy the slot for the next arrival.
    while (delay := due - clock()) > 0:
        await asyncio.sleep(delay / 1e9)
    start = clock()
    reader, writer = await asyncio.open_connection(address, 8009)
    try:
        writer.write(f"GET {path} HTTP/1.0\r\nHost: {TARGET}\r\n\r\n".encode())
        head, body = (await reader.read()).split(b"\r\n\r\n", 1)
        end = clock()
        if head.split()[1] != b"200":
            raise ValueError(head)
        reply = json.loads(body)
        if path == "/metrics":
            return start, end, reply["signals"]
        if len({s["strategy_id"] for s in reply}) != len(reply) or len(reply) > 20:
            raise ValueError("Invalid latest signals")
        return start, end
    finally:
        writer.close()


async def http_load(start, duration):
    address = socket.gethostbyname("strategy-service")
    reads = [read_at(address, "/signals/latest", start + i * 10_000_000) for i in range(duration * 100)]
    probes = [read_at(address, "/metrics", start + i * 10**9) for i in range(1, duration + 1)]
    results = await asyncio.wait_for(asyncio.gather(*reads, *probes), timeout=240)
    return results[:-duration], results[-duration:]


def progress(start, duration, count):
    from market import wait_until

    wait_until(start + duration * 10**9)
    while clock() - start < (duration + 180) * 1e9:
        metrics = get("/metrics")["signals"]
        if metrics["bars_closed"] == count:
            views = get("/strategies")
            if all(v["warmup"]["bars_seen"] == 500 + count // 4 for v in views):
                break
        time.sleep(0.05)
    else:
        raise TimeoutError("Runner did not catch up")
    finished = clock()
    health = drain()
    return dict(finished=finished, health=health, drained=clock(), final=views,
                metrics=get("/metrics")["signals"])


def load(rate, data):
    duration = data["warm"] + data["seconds"]
    with subprocess.Popen([sys.executable, __file__, "listen"], stdout=subprocess.PIPE) as listener:
        try:
            if listener.stdout.readline() != b"ready\n":
                raise RuntimeError("Signal listener failed")
            with ThreadPoolExecutor(max_workers=2) as pool:
                start = clock() + 500_000_000
                epoch = datetime.now(UTC) + timedelta(seconds=0.5)
                play = pool.submit(request, f"/play/{rate}/{start}/{epoch.isoformat()}",
                                   None, "localhost:8001")
                status = pool.submit(progress, start, duration, rate * duration)
                http, samples = asyncio.run(http_load(start, duration))
                sent = play.result()[2]
                result = status.result()
            time.sleep(1)
            if listener.poll() is not None:
                raise RuntimeError("Subscriber disconnected")
        finally:
            listener.terminate()
    lines = EVENTS.read_text().splitlines()
    events = [json.loads(line) for line in lines if line != "null"]
    result.update(sent=sent, http=http, samples=samples, events=events, disconnects=lines.count("null"),
                  start=start, epoch=epoch.isoformat(),
                  rate=rate, clock_offset_ns=time.time_ns() - clock())
    return result


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "listen":
        subscribe()
    if mode == "setup":
        setup(json.loads(DATA.read_text()))
        sys.exit()
    if mode == "naive":
        TARGET = "naive:8009"
    run = ready(20)
    data = json.loads(DATA.read_text())
    drain()
    if mode.isdigit():
        run.update(load(int(mode), data))
    else:
        run.update(history(data))
    from verify import check

    check(run, data)
    print(json.dumps(run, allow_nan=False))
