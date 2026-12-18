"""Market Data for the user-wait run: quotes at a realistic pace, each published on the stream
and then written to the quote board that Trade Action prices orders from."""

import json
import math
import os
import random
import time
import uuid
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Empty, Queue

from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from desk_domain.instrument_store import ensure_instrument
from desk_domain.models import MarketDataSpotPrice, WatchlistItem
from desk_domain.providers import FINNHUB, quote_grade
from market import quote, wait_until

SYMBOLS = ("AAPL", "MSFT", "NVDA", "AMZN")
HISTORY = 500
RATE = 4

engine = create_engine(os.environ["DATABASE_URL"])
walk = random.Random(17)
prices = dict.fromkeys(SYMBOLS, 100.0)


def step(symbol):
    prices[symbol] = round(prices[symbol] * math.exp(walk.gauss(0, 0.002)), 4)
    return prices[symbol]


def watch():
    with Session(engine) as session, session.begin():
        for symbol in SYMBOLS:
            instrument = ensure_instrument(session, symbol, "EQUITY", "USD")
            session.merge(WatchlistItem(instrument_id=instrument.instrument_id,
                                        providers={FINNHUB: True}, created_at=datetime.now(UTC)))


def store(symbol, price, stamp):
    row = dict(asset_class="EQUITY", currency="USD", last=price, mid=price, price_basis="LAST",
               quote_grade=quote_grade(FINNHUB, "EQUITY").value, provider_timestamp=stamp,
               received_at=stamp, stale_after_seconds=3600, market_open=True)
    statement = insert(MarketDataSpotPrice).values(
        market_data_id=uuid.uuid4(), provider=FINNHUB, symbol=symbol, created_at=stamp, **row,
    ).on_conflict_do_update(constraint="uq_market_data_spot_prices_provider_symbol", set_=row)
    with engine.begin() as connection:
        connection.execute(statement)


def send(stream, seconds):
    """Publishes each quote, then stores it, as Market Data does; returns (symbol, time, sent)."""
    sent = []
    start = time.monotonic_ns() + 100_000_000
    for i in range(RATE * seconds):
        symbol = SYMBOLS[i % len(SYMBOLS)]
        price = step(symbol)
        wait_until(start + i * 1_000_000_000 // RATE)
        stamp = datetime.now(UTC)
        frame = f"event: market_tick\ndata: {json.dumps(quote(symbol, price, stamp))}\n\n".encode()
        before = time.monotonic_ns()
        stream.write(frame)
        sent.append((symbol, stamp.isoformat(), before))
        store(symbol, price, stamp)
    return sent


class Market(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/stream":
            self.stream()
            return
        if self.path.startswith("/play/"):
            result = Queue()
            seconds = int(self.path.split("/")[2])
            self.server.stream.put((seconds, result))
            body = result.get(timeout=seconds + 10)
        elif self.path == "/capabilities":
            body = {FINNHUB: {"ticks": True}}
        elif self.path == "/watchlist":
            body = [dict(symbol=s, providers={FINNHUB: True}, asset_class="EQUITY") for s in SYMBOLS]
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
                    seconds, result = commands.get(timeout=1)
                except Empty:
                    self.wfile.write(b": ping\n\n")
                    continue
                result.put(send(self.wfile, seconds))
        except (BrokenPipeError, ConnectionResetError):
            return


if __name__ == "__main__":
    watch()
    origin = datetime.now(UTC) - timedelta(seconds=5)
    history = {s: [quote(s, step(s), origin + timedelta(milliseconds=i)) for i in range(HISTORY)]
               for s in SYMBOLS}
    for symbol, rows in history.items():
        store(symbol, rows[-1]["last"], origin + timedelta(milliseconds=HISTORY))
    ThreadingHTTPServer(("", 8001), Market).serve_forever()
