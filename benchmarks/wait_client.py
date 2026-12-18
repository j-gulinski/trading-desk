"""What a browser does, through the gateway: create LIVE strategies, then listen to the signal and
trade streams while the quotes play. Runs in the Market Data container, so every time below is
on the same monotonic clock as the quotes it is compared with."""

import json
import sys
import threading
import time
from http.client import HTTPConnection, HTTPException

from live_market import SYMBOLS

GATEWAY = "gateway:8080"
STREAMS = ("/api/strategy/signals/stream", "/api/trade-action/trade-stream")


def request(path, body=None, host=GATEWAY, timeout=30):
    connection = HTTPConnection(host, timeout=timeout)
    try:
        connection.request("POST" if body else "GET", path, json.dumps(body) if body else None,
                           {"Content-Type": "application/json"})
        response = connection.getresponse()
        raw = response.read()
        if response.status >= 400:
            raise ConnectionError(f"{path} HTTP {response.status} {raw[:200]!r}")
        return json.loads(raw)
    finally:
        connection.close()


def setup(fast, slow):
    deadline = time.time() + 60
    while True:
        try:
            book = request("/api/books/books", {"name": "User wait", "expected_asset_class": "EQUITY"})
            break
        except (OSError, HTTPException, ConnectionError):
            if time.time() > deadline:
                raise
            time.sleep(0.5)
    for symbol in SYMBOLS:
        request("/api/strategy/strategies", {
            "type": "sma_crossover", "params": {"fast": fast, "slow": slow},
            "market_data_provider": "FINNHUB", "symbol": symbol, "bar_interval_seconds": 0,
            "execution_mode": "LIVE", "book_id": book["book_id"], "quantity": "10",
        })
    while time.time() < deadline:
        views = request("/api/strategy/strategies")
        if all(v["data_status"] == "LIVE" and v["warmup"]["ready"] for v in views):
            return
        time.sleep(0.2)
    raise TimeoutError("strategies did not warm up")


def listen(path, events, connected):
    connection = HTTPConnection(GATEWAY, timeout=None)
    connection.request("GET", path, headers={"Accept": "text/event-stream"})
    response = connection.getresponse()
    connected.release()
    kind, data = None, []
    while line := response.fp.readline():
        line = line.decode().rstrip("\n")
        if line.startswith("event:"):
            kind = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())
        elif not line and data:
            events.append((time.monotonic_ns(), kind, json.loads("\n".join(data))))
            kind, data = None, []


def play(seconds):
    events = []
    connected = threading.Semaphore(0)
    for path in STREAMS:
        threading.Thread(target=listen, args=(path, events, connected), daemon=True).start()
    for _ in STREAMS:
        if not connected.acquire(timeout=30):
            raise TimeoutError("a stream did not connect")
    sent = request(f"/play/{seconds}", host="localhost:8001", timeout=seconds + 30)
    time.sleep(5)
    return dict(sent=sent, events=list(events))


if __name__ == "__main__":
    if sys.argv[1] == "setup":
        setup(int(sys.argv[2]), int(sys.argv[3]))
    else:
        print(json.dumps(play(int(sys.argv[2]))))
