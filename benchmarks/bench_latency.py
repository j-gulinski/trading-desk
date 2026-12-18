"""Start the stock service in an isolated Compose project and verify each trial."""

import gzip
import json
import subprocess
import uuid
from bisect import bisect_left, bisect_right
from datetime import datetime

from verify import TimingSlip, distribution, on_time, require
from workload import RATES, REPEATS, ROOT, SECONDS, WARM, output_dir, save, scenario

TIMING_ATTEMPTS = 3

# Separate observer process. Linux v2 counters cover the whole service container.
USAGE = """
import time
from pathlib import Path

for _ in range(39):
    cpu = int(open('/sys/fs/cgroup/cpu.stat').readline().split()[1])
    memory = int(open('/sys/fs/cgroup/memory.current').read())
    costs = {}
    for task in Path("/proc").glob("[0-9]*/task/*"):
        try:
            name = (task / "comm").read_text().strip()
            if name in ("strategy-runner", "strategy-writer"):
                costs[name] = int((task / "schedstat").read_text().split()[0])
        except FileNotFoundError:
            pass
    print(time.monotonic_ns(), cpu, memory, costs.get("strategy-runner", 0),
          costs.get("strategy-writer", 0), flush=True)
    time.sleep(1)
"""


def command(*args, stdin=None, timeout=300):
    return subprocess.run(args, input=stdin, check=True, stdout=subprocess.PIPE,
                          text=True, timeout=timeout).stdout.strip()


def summarize(run):
    if "rate" not in run:
        started = datetime.fromisoformat(run["started"]).timestamp()
        require(started <= run["first_poll"] < run["ready"] and run["polls"] > 1, "Late startup poll")
        require(len(run["/replay"]) == len(run["/strategies/preview"]) == 20, "Incomplete HTTP trial")
        return dict(start=run["ready"] - started, replay=distribution(run["/replay"]),
                    preview=distribution(run["/strategies/preview"]))

    rate = run["rate"]
    start = run["start"] + WARM * 10**9
    stop = start + SECONDS * 10**9
    sent = run["sent"]
    sends = [end for _, end in sent]
    http = run["http"]
    require(len(http) == (SECONDS + WARM) * 100, "Missing latest requests")
    # gather() preserves deadline order even if two client tasks start out of order.
    actual = [t for t, _ in http]
    stats = {}
    for key, times, hz in (("send", sends, rate), ("http", actual, 100)):
        delays = [(t - run["start"] - i * (10**9 // hz)) / 1e6 for i, t in enumerate(times)]
        on_time(min(delays) >= 0 and max(delays) < 100, f"{key} schedule slip {min(delays)}..{max(delays)} ms")
        stats[key + "_delay"] = distribution(delays[WARM * hz:])
        measured = times[WARM * hz:]
        stats[key + "_rate"] = (len(measured) - 1) * 1e9 / (max(measured) - min(measured))

    events = [(wall, end, e) for wall, end, e in run["events"] if e["index"] >= WARM * rate]
    delivery, overall, planned, pipeline = [], [], [], []
    for wall, end, event in events:
        emitted = datetime.fromisoformat(event["emitted_at"])
        i = event["index"]
        delivery.append((wall - round(emitted.timestamp() * 1e9)) / 1e6)
        # The synthetic feed stamps its quotes with their scheduled UTC time.
        pipeline.append((emitted - datetime.fromisoformat(event["bar_time"])).total_seconds() * 1000)
        overall.append((end - sent[i][0]) / 1e6)
        planned.append((end - run["start"] - i * (10**9 // rate)) / 1e6)
    require(run["overflow"] == run["disconnects"], "Unexplained SSE disconnect")
    offset = round(datetime.fromisoformat(run["epoch"]).timestamp() * 1e9) - run["start"]
    on_time(abs(run["clock_offset_ns"] - offset) < 5_000_000, "Clock drift exceeds 5 ms")
    require(not delivery or min(delivery) >= 0 and min(overall) >= 0, "Inconsistent clocks")
    metrics = run["metrics"]
    samples = run["samples"][WARM - 1:]
    # Under overload an HTTP probe may arrive seconds late. A single runner must
    # finish one bar before the next, so bracket its progress by publication times.
    indices = [i for i, _ in run["published"]]
    stamps = [round(datetime.fromisoformat(t).timestamp() * 1e9) - offset for _, t in run["published"]]
    require(stamps == sorted(stamps), "Emission clock moved backwards")
    pending = []
    for second in range(SECONDS + 1):
        instant = start + second * 10**9
        offered = bisect_right(sends, instant)
        lo = bisect_left(stamps, instant - 5_000_000)
        hi = bisect_right(stamps, instant + 5_000_000)
        before = indices[lo - 1] + 1 if lo else 0
        after = indices[hi] + 1 if hi < len(indices) else len(sent)
        pending.append([max(0, offered - after), max(0, offered - before)])
    usage = [row for row in run["usage"] if start <= row[0] < stop]
    require(len(usage) >= SECONDS - 2, "Incomplete cgroup sampling")
    require(all(usage[-1][i] > usage[0][i] for i in (1, 3, 4)), "Missing CPU counters")
    elapsed = usage[-1][0] - usage[0][0]
    return dict(
        **stats, update=metrics["strategy_update_us"], signal=metrics["latency_us"],
        sse=distribution(delivery) if delivery else None,
        pipeline=distribution(pipeline) if pipeline else None,
        overall=distribution(overall) if overall else None,
        planned=distribution(planned) if planned else None,
        latest=distribution([(end - t) / 1e6 for t, end in http[WARM * 100:]]),
        scheduled_http=distribution([(end - start - i * 10_000_000) / 1e6
                                     for i, (_, end) in enumerate(http[WARM * 100:])]),
        observed=metrics["observations_received"], signals=metrics["samples"], delivered=len(events),
        counts=run["counts"], probe_max=max((end - before) / 1e6 for before, end, _ in samples),
        processed=len(sent) * 1e9 / (run["finished"] - run["start"]),
        backlog=pending, writer=[m["persistence_queue_depth"] for _, _, m in samples],
        catchup=(run["finished"] - stop) / 1e6, drain=(run["drained"] - run["finished"]) / 1e6,
        dropped=run["health"]["strategy_writer"]["dropped"],
        cpu=100 * (usage[-1][1] - usage[0][1]) * 1000 / elapsed,
        runner=100 * (usage[-1][3] - usage[0][3]) / elapsed,
        writer_cpu=100 * (usage[-1][4] - usage[0][4]) / elapsed,
        memory=max(row[2] for row in usage) / 2**20,
    )


def measure(folder, *, streaming_only=False):
    data = scenario()
    project = "strategy-bench-" + uuid.uuid4().hex[:10]
    env = folder / "window.env"
    env.write_text("")
    groups = {str(rate): [] for rate in RATES}
    groups["busy"] = []
    if not streaming_only:
        groups.update(main=[], naive=[])

    def compose(*args):
        return command("docker", "compose", "-p", project, "--env-file", env,
                       "-f", ROOT / "benchmarks/compose.yml", *args)

    def client(mode):
        return command("docker", "exec", market, "python", "/bench/client.py", mode)

    def trial(mode, index):
        for attempt in range(1, TIMING_ATTEMPTS + 1):
            try:
                return attempt_trial(mode, index)
            except TimingSlip as slip:
                print(f"Repeating {mode} {index + 1}/{REPEATS} after attempt {attempt}: {slip}", flush=True)
                if attempt == TIMING_ATTEMPTS:
                    raise

    def attempt_trial(mode, index):
        print(f"Service {mode} {index + 1}/{REPEATS}", flush=True)
        name = "naive" if mode == "naive" else "strategy-service"
        rate = 500 if mode == "busy" else int(mode) if mode.isdigit() else 0
        # The last N signals cover exactly the measured part, excluding the warm-up.
        n = sum(WARM * rate <= i < (WARM + SECONDS) * rate for i, *_ in data["changes"])
        env.write_text(f"SIGNALS={n or 10000}\n")
        compose("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "bench",
                "-v", "ON_ERROR_STOP=1", "-c", """
            TRUNCATE audit_logs, strategy_signals;
            DELETE FROM strategy_bars WHERE bar_time > (SELECT max(created_at) FROM strategies);
        """)
        if mode == "busy":
            compose("up", "-d", "--no-build", "busy")
        compose("create", "--no-build", "--force-recreate", name)
        container = compose("ps", "-aq", name)
        command("docker", "start", container)
        observer = None
        try:
            if rate:
                observer = subprocess.Popen(["docker", "exec", container, "python", "-S", "-c", USAGE],
                                            stdout=subprocess.PIPE, text=True)
            run = json.loads(client(str(rate) if rate else mode))
            run["started"] = command("docker", "inspect", "-f", "{{.State.StartedAt}}", container)
            if observer:
                output, _ = observer.communicate(timeout=10)
                run["usage"] = [list(map(int, row.split())) for row in output.splitlines()]
            if rate:
                run["overflow"] = compose("logs", name).count("stream_client_overflow_reconnect_required")
            if mode == "busy":
                cpu = compose("exec", "-T", "busy", "cat", "/sys/fs/cgroup/cpu.stat")
                run["busy_cpu_seconds"] = int(cpu.split()[1]) / 1e6
                require(run["busy_cpu_seconds"] >= SECONDS, "Insufficient CPU load")
            path = folder / f"{mode}-{index + 1}"
            with gzip.open(str(path) + ".json.gz", "wt", compresslevel=1) as out:
                json.dump(run, out)
            row = summarize(run)
            save(path.with_suffix(".json"), row)
            print({k: row[k] for k in ("start", "update", "signals", "catchup", "dropped")
                   if k in row}, flush=True)
            groups[mode].append(row)
        except Exception:
            print(compose("logs", "--tail", "12", name, "market-data-service"))
            raise
        finally:
            if observer and observer.poll() is None:
                observer.terminate()
                observer.wait()
            compose("stop", name, "busy")

    try:
        compose("build", "strategy-service", "migrations")
        compose("up", "-d", "--no-build", "--wait", "postgres", "market-data-service")
        market = compose("ps", "-q", "market-data-service")
        command("docker", "exec", "-i", market, "sh", "-c", "cat >/tmp/data && mv /tmp/data /tmp/input.json",
                stdin=json.dumps(data))
        compose("run", "--rm", "migrations")
        compose("up", "-d", "--no-build", "strategy-service")
        client("setup")
        info = command("docker", "exec", market, "python", "-c",
                       "import platform,gunicorn; print(platform.python_version(),gunicorn.__version__)")
        (folder / "runtime.txt").write_text(info + "\n")
        compose("stop", "strategy-service")
        for i in range(REPEATS):
            if not streaming_only:
                for mode in ("main", "naive") if i % 2 == 0 else ("naive", "main"):
                    trial(mode, i)
            for mode in ("500", "busy") if i % 2 == 0 else ("busy", "500"):
                trial(mode, i)
            for rate in RATES[1:]:
                trial(str(rate), i)
        return groups
    finally:
        compose("down", "--volumes", "--rmi", "local")


if __name__ == "__main__":
    output = output_dir()
    results = measure(output, streaming_only=True)
    save(output / "latency.json", results)
