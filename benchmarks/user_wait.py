"""How long a user waits: quotes at a realistic pace through Strategy, Trade Action, Books and the
gateway, with signals and trades read from the gateway streams as the browser reads them."""

import json
import uuid
from datetime import datetime

from bench_latency import command
from report import fill, table
from verify import distribution, require
from workload import ROOT, output_dir, save

SECONDS = 600
FAST, SLOW = 3, 8
SERVICES = ("market-data-service", "strategy-service", "trade-action-service", "books-service", "gateway")


def play(folder):
    project = "user-wait-" + uuid.uuid4().hex[:10]

    def compose(*args, timeout=300):
        return command("docker", "compose", "-p", project, "-f", ROOT / "benchmarks/user-wait.yml",
                       *args, timeout=timeout)

    try:
        compose("build", timeout=1200)
        compose("up", "-d", "--wait", "postgres")
        compose("run", "--rm", "migrations")
        compose("up", "-d", "--no-build", *SERVICES)
        market = compose("ps", "-q", "market-data-service")
        client = ("docker", "exec", market, "python", "/bench/wait_client.py")
        command(*client, "setup", str(FAST), str(SLOW))
        raw = json.loads(command(*client, "play", str(SECONDS), timeout=SECONDS + 120))
        raw["started"] = datetime.now().astimezone().isoformat(timespec="seconds")
        save(folder / "user-wait.json", raw)
        return raw
    finally:
        compose("down", "--volumes", "--rmi", "local")


def summarize(raw):
    """Each wait starts when Market Data publishes the quote that closed the bar."""
    quoted = {(symbol, datetime.fromisoformat(at)): sent for symbol, at, sent in raw["sent"]}
    signals, holding = {}, set()
    waits = {"signal": [], "opened": [], "closed": []}
    expected = {"opened": 0, "closed": 0}
    rejected = []
    for received, kind, event in raw["events"]:
        if kind != "signal_update":
            continue
        sent = quoted[event["symbol"], datetime.fromisoformat(event["bar_time"])]
        signals[event["signal_id"]] = sent
        waits["signal"].append(received - sent)
        strategy = event["strategy_id"]
        if event["state"] == "LONG":
            expected["opened"] += 1
            holding.add(strategy)
        elif strategy in holding:
            expected["closed"] += 1
            holding.remove(strategy)
    for received, kind, event in raw["events"]:
        if kind in ("trade_opened", "trade_closed"):
            waits[kind[6:]].append(received - signals[event["client_request_id"]])
        elif kind == "trade_action_rejected":
            rejected.append(event["reason"])
    missing = sum(expected.values()) - len(waits["opened"]) - len(waits["closed"]) - len(rejected)
    require(missing == 0, f"{missing} orders never reached the trade stream")
    return dict(quotes=len(raw["sent"]), started=raw["started"], rejected=rejected,
                waits={k: dict(n=len(v), **distribution([t / 1e6 for t in v])) for k, v in waits.items()})


def wait_table(summary):
    labels = {"signal": "Quote → signal in the browser", "opened": "Quote → trade opened in the browser",
              "closed": "Quote → trade closed in the browser"}
    rows = [[labels[k], str(w["n"]), f"{w['p50']:.1f}", f"{w['p95']:.1f}", f"{w['max']:.1f}"]
            for k, w in summary["waits"].items()]
    note = (f"{summary['started']:.10} · {summary['quotes']:,} quotes in one {SECONDS // 60}-minute run · "
            f"4 LIVE SMA({FAST}/{SLOW}) strategies · {len(summary['rejected'])} orders rejected")
    headers = ["Step", "Samples", "p50 (ms)", "p95 (ms)", "Max (ms)"]
    return note + "\n\n" + table(headers, rows).replace("| :---: |", "| ---: |")


if __name__ == "__main__":
    folder = output_dir()
    summary = summarize(play(folder))
    save(folder / "user-wait-summary.json", summary)
    fill({"wait": wait_table(summary)})
    print(json.dumps(summary["waits"], indent=2))
