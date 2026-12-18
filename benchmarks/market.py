"""One history and one paced SSE feed on the isolated Compose network."""

import json
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Queue

DATA = Path("/tmp/input.json")


def wait_until(target):
    delay = target - time.monotonic_ns()
    if delay > 0:
        time.sleep(delay / 1e9)


def quote(symbol, price, stamp):
    return dict(provider="FINNHUB", symbol=symbol, last=price, market_open=True,
                stale_after_seconds=3600, provider_timestamp=stamp.isoformat(),
                received_at=stamp.isoformat())


def send(stream, rate, start, epoch):
    sent = []
    step = 1_000_000_000 // rate
    symbols = list(prices)
    for i in range(rate * duration):
        symbol = symbols[i % 4]
        stamp = epoch + timedelta(microseconds=i * step // 1000)
        tick = quote(symbol, prices[symbol][500 + i // 4], stamp)
        frame = f"event: market_tick\ndata: {json.dumps(tick)}\n\n".encode()
        wait_until(start + i * step)
        before = time.monotonic_ns()
        stream.write(frame)
        sent.append((before, time.monotonic_ns()))
    return sent


class Market(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/stream":
            self.stream()
            return
        if self.path.startswith("/play/"):
            _, _, rate, start, epoch = self.path.split("/")
            result = Queue()
            self.server.stream.put((int(rate), int(start), datetime.fromisoformat(epoch), result))
            body = result.get(timeout=duration + 10)
        elif self.path == "/capabilities":
            body = {"FINNHUB": {"ticks": True}}
        elif self.path == "/watchlist":
            body = [dict(symbol=s, providers={"FINNHUB": True}, asset_class="EQUITY") for s in prices]
        elif self.path == "/snapshot":
            body = {"spots": {s: rows[-1] for s, rows in history.items()}}
        elif self.path.startswith("/quotes/"):
            body = {"rows": history[self.path.split("/")[3]][::-1]}
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def stream(self):
        commands = Queue()
        self.server.stream = commands
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            while self.server.stream is commands:
                try:
                    rate, start, epoch, result = commands.get(timeout=1)
                except Empty:
                    self.wfile.write(b": ping\n\n")
                    continue
                result.put(send(self.wfile, rate, start, epoch))
        except (BrokenPipeError, ConnectionResetError):
            return


if __name__ == "__main__":
    while not DATA.exists():
        time.sleep(0.05)
    data = json.loads(DATA.read_text())
    prices = data["prices"]
    duration = data["warm"] + data["seconds"]
    origin = datetime.now(UTC) - timedelta(seconds=5)
    history = {s: [quote(s, x, origin + timedelta(milliseconds=i)) for i, x in enumerate(xs[:500])]
               for s, xs in prices.items()}
    ThreadingHTTPServer(("", 8001), Market).serve_forever()
