"""Run every measurement, then refresh only the generated blocks of docs/benchmarks.md."""

import json
import os
import platform
import time
from datetime import datetime
from statistics import median

import bench_latency
import calculations
from bench_latency import command
from calculations import INDICATORS, MODELS, WINDOWS
from workload import REPEATS, ROOT, output_dir, save

REPORT = ROOT / "docs/benchmarks.md"
LOADS = ("500", "1000", "5000", "busy")


def machine():
    if platform.system() == "Darwin":
        chip = command("sysctl", "-n", "machdep.cpu.brand_string")
        ram = int(command("sysctl", "-n", "hw.memsize"))
        system = "macOS " + platform.mac_ver()[0]
    else:
        chip = platform.processor() or platform.machine()
        ram = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        system = platform.platform()
    vm = json.loads(command("docker", "info", "--format", "{{json .}}"))
    return dict(date=datetime.now().astimezone().isoformat(timespec="seconds"),
                revision=command("git", "rev-parse", "--short", "HEAD"), cpu=chip,
                cores=os.cpu_count(), ram=ram / 2**30, os=system, python=platform.python_version(),
                clock=time.get_clock_info("perf_counter").resolution * 1e9,
                docker=command("docker", "version", "-f", "{{.Server.Platform.Name}}"),
                engine=vm["ServerVersion"], compose=command("docker", "compose", "version", "--short"),
                arch=vm["Architecture"], vcpu=vm["NCPU"], vm_ram=vm["MemTotal"] / 2**30)


def table(headers, rows):
    def line(cells):
        return "| " + " | ".join(cells) + " |"

    return "\n".join([line(headers), line(["---"] + ["---:"] * (len(headers) - 2) + [":---:"]),
                      *(line(row) for row in rows)])


def mid(runs, value):
    return median(value(r) for r in runs)


def call(local, variant, key, stat, gc="gc"):
    return median(r[variant][gc][key][stat] for r in local)


def service(runs, key, stat):
    return median(r[key][stat] for r in runs)


def number(value, digits=1):
    return f"{value:,.{digits}f}"


def mark(ok):
    return "✓" if ok else "✗"


def results(local, groups):
    """One row per target: the median of the runs, the naive variant beside it."""
    def slowest(variant, keys, stat):
        return max(call(local, variant, key, stat) for key in keys)

    def both(value):
        return value(local, "main"), value(local, "rescan")

    def started(variant, key, stat=None):
        return mid(groups[variant], lambda r: r[key] if stat is None else r[key][stat])

    rows = []
    for label, target, (value, naive), ok, digits in (
        ("Indicator update, slowest p50 (µs)", "≤ 2",
         (slowest("main", INDICATORS, "p50"), slowest("rescan", INDICATORS, "p50")), lambda v: v <= 2, 2),
        ("Strategy update, slowest p50 (µs)", "≤ 5",
         (slowest("main", MODELS, "p50"), slowest("rescan", MODELS, "p50")), lambda v: v <= 5, 2),
        ("Strategy update, slowest p99 with GC (µs)", "≤ 50",
         (slowest("main", MODELS, "p99"), slowest("rescan", MODELS, "p99")), lambda v: v <= 50, 2),
        ("Replay of 1,000,000 bars (s)", "≤ 10",
         both(lambda runs, v: mid(runs, lambda r: r[v]["seconds"])), lambda v: v <= 10, 2),
        ("Five strategies on one stream (bars/s)", "≥ 50,000",
         both(lambda runs, v: mid(runs, lambda r: r[v]["shared"])), lambda v: v >= 50_000, 0),
        ("One strategy's state after 1,000,000 bars (KB)", "≤ 32",
         both(lambda runs, v: mid(runs, lambda r: r[v]["memory"][1]) / 1000), lambda v: v <= 32, 1),
        ("Warm-up of 20 strategies at start (s)", "≤ 2",
         (started("main", "start"), started("naive", "start")), lambda v: v <= 2, 2),
        ("POST /replay with 10,000 prices, p95 (ms)", "≤ 50",
         (started("main", "replay", "p95"), started("naive", "replay", "p95")), lambda v: v <= 50, 1),
    ):
        rows.append([label, target, number(value, digits), number(naive, digits), mark(ok(value))])

    live = groups["500"]
    signal = [service(live, "signal", s) / 1000 for s in ("p50", "p95", "p99")]
    update = [service(live, "update", s) for s in ("p50", "p99")]
    rows += [
        ["Quote to signal, p50 / p95 / p99 (ms)", "2 / 10 / 25", " / ".join(number(v, 2) for v in signal),
         "—", mark(all(v <= t for v, t in zip(signal, (2, 10, 25), strict=True)))],
        ["Quote → strategies updated (`strategy_update_us`), p50 / p99 (µs)", "20 / 200", " / ".join(number(v, 0) for v in update),
         "—", mark(update[0] <= 20 and update[1] <= 200)],
    ]
    for label, key, target in (("GET /signals/latest at 100 requests/s, p95 (ms)", "latest", 20),
                               ("SSE delivery to a subscriber, p95 (ms)", "sse", 50)):
        value = service(live, key, "p95")
        rows.append([label, f"≤ {target}", number(value, 1), "—", mark(value <= target)])
    return table(["Measure", "Target", "Result", "Naive", ""], rows)


def duration(us):
    """Microseconds below 10 ms, milliseconds below 10 s, else seconds."""
    if us < 10_000:
        return f"{us:,.0f} µs"
    return f"{us / 1000:,.0f} ms" if us < 10_000_000 else f"{us / 1e6:,.0f} s"


def load(groups):
    rows = []
    for mode, label in (("500", "500"), ("busy", "500, one core kept busy"), ("1000", "1,000"),
                        ("5000", "5,000")):
        runs = groups[mode]
        delivered = sum(not r["counts"]["missing_sse"] for r in runs)
        stored = sum(not r["counts"]["missing_signals"] for r in runs)
        rows.append([label, duration(service(runs, "update", "p50")), duration(service(runs, "update", "p99")),
                     duration(service(runs, "signal", "p95")),
                     f"{mid(runs, lambda r: r['runner']):.0f} %",
                     f"{mid(runs, lambda r: r['writer_cpu']):.0f} %",
                     f"{delivered} / {stored} of {len(runs)}",
                     f"{mid(runs, lambda r: r['dropped']):,.0f}"])
    return table(["Quotes/s", "Strategies updated p50", "Strategies updated p99", "Signal p95",
                  "Runner CPU", "Writer CPU", "Complete runs: stream / database", "Records not stored"],
                 rows)


def calls(local):
    rows = []
    for key in (*INDICATORS, *MODELS):
        name = key.split("_")[0]
        if key in MODELS:
            name = (name.upper() if name in ("sma", "ema", "rsi") else name.title()) + " strategy"
        p50, naive = call(local, "main", key, "p50"), call(local, "rescan", key, "p50")
        rows.append([name, number(p50, 2), number(call(local, "main", key, "p99"), 2),
                     number(call(local, "main", key, "p99", "no_gc"), 2), number(naive, 2),
                     mark(p50 <= naive)])
    return table(["µs per call", "p50", "p99 GC on", "p99 GC off", "Naive p50", "Not slower than naive"], rows)


def windows(local):
    rows = []
    for n in WINDOWS:
        fast, slow = (median(r["windows"][f"{v}-{n}"]["p50"] for r in local) for v in ("main", "rescan"))
        rows.append([str(n), number(fast, 2), number(slow, 2), mark(fast <= slow)])
    return table(["SMA window", "p50 (µs)", "Naive p50 (µs)", "Not slower than naive"], rows)


def profile(local):
    times = {name: median(r["profile"].get(name, 0) for r in local) for name in local[0]["profile"]}
    total = sum(times.values())
    top = sorted(times.items(), key=lambda item: -item[1])[:3]
    return "\n".join(f"{i}. `{name}`: {seconds:.2f} s, {seconds / total:.0%} of the replay"
                      for i, (name, seconds) in enumerate(top, start=1))


def refresh(local, groups, env):
    if len(local) != REPEATS or any(len(groups[k]) != REPEATS for k in (*LOADS, "main", "naive")):
        raise ValueError("Incomplete run")
    setup = ("{date:.10} · `{revision}` · {cpu}, {ram:.0f} GiB · {os} · Docker {engine}, "
             "{vcpu} vCPU · service Python {service}").format(**env)
    fill({"machine": setup, "results": results(local, groups), "load": load(groups),
          "calls": calls(local), "windows": windows(local), "profile": profile(local)})


def fill(blocks):
    """Replaces the generated blocks of the report, leaving the written text as it is."""
    text = REPORT.read_text()
    for key, body in blocks.items():
        start, end = f"<!-- {key} -->", f"<!-- /{key} -->"
        before, tail = text.split(start)
        _, after = tail.split(end)
        text = f"{before}{start}\n{body}\n{end}{after}"
    draft = REPORT.with_suffix(".md.tmp")
    draft.write_text(text)
    draft.replace(REPORT)


if __name__ == "__main__":
    folder = output_dir()
    env = machine()
    local = calculations.measure(folder)
    groups = bench_latency.measure(folder)
    env["service"], env["gunicorn"] = (folder / "runtime.txt").read_text().split()
    save(folder / "results.json", dict(local=local, groups=groups, env=env))
    refresh(local, groups, env)
    print("Report tables updated. Check the conclusions against them.")
