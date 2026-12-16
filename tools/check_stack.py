"""Read-only smoke check through the gateway. No provider keys or sample trades required."""

import argparse
import json
from urllib.request import Request, urlopen


def check(gateway):
    def get(path):
        with urlopen(f"{gateway}/api/{path}", timeout=10) as response:
            return json.load(response)

    def post(path, body):
        request = Request(f"{gateway}/api/{path}", data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=10) as response:
            return json.load(response)

    def require(condition, message):
        if not condition:
            raise RuntimeError(message)

    for service in ("market-data", "pricing", "trade-action", "books", "blotter", "monitoring", "strategy"):
        ready = get(f"{service}/health/ready")
        require(ready["status"] == "UP", f"{service} is not ready")
        require(isinstance(get(f"{service}/metrics"), dict), f"{service} metrics unavailable")
        print(f"PASS {service}")

    for path in ("market-data/stream", "pricing/valuation-stream", "trade-action/trade-stream",
                 "strategy/signals/stream"):
        with urlopen(f"{gateway}/api/{path}", timeout=10) as response:
            require(response.headers.get_content_type() == "text/event-stream", path)
            require(response.readline().startswith((b":", b"event:")), f"missing frame on {path}")
        print(f"PASS {path}")

    quotes = get("market-data/snapshot")
    live = get("pricing/valuations")
    page = get("blotter/trades/overview?status=ACTIVE&limit=250")
    require(all(t["status"] == "ACTIVE" for t in page["trades"]), "active filter ignored")
    require(all(not v["valuation_payload"].get("final") for v in live), "final in live snapshot")
    require(get("trade-action/queue/status")["worker"] == "running", "order worker unavailable")
    require(isinstance(get("strategy/catalog"), list), "strategy catalog unavailable")
    require(isinstance(get("strategy/strategies"), list), "strategy list unavailable")
    require(get("strategy/intervals").get("TWELVE_DATA"), "strategy bar intervals unavailable")
    require(isinstance(get("strategy/signals?limit=5"), list), "stored signals unavailable")
    require(isinstance(get("strategy/signals/latest"), list), "latest signals unavailable")
    signals = get("strategy/metrics").get("signals")
    require(isinstance(signals, dict) and isinstance(signals.get("latency_us"), dict)
            and isinstance(signals.get("stream"), dict), "strategy signal metrics unavailable")
    prices = [100.0 + i % 7 for i in range(60)]
    replayed = post("strategy/replay", {"type": "sma_crossover", "prices": prices})
    require(len(replayed["states"]) == len(prices), "strategy replay states do not match prices")
    print(f"PASS {len(quotes['spots'])} quotes, {len(live)} live valuations, {len(page['books'])} books")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", default="http://127.0.0.1:3000")
    check(parser.parse_args().gateway.rstrip("/"))
