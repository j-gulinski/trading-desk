"""Local calculations, separate from HTTP, the runner and the database."""

import cProfile
import gc
import gzip
import tracemalloc
from array import array
from contextlib import nullcontext
from pathlib import Path
from time import perf_counter_ns as clock

import numpy as np
import pandas as pd

from strategy_service.engine.replay import replay
from strategy_service.indicators.ema import Ema
from strategy_service.indicators.rolling import RollingExtremes, RollingMean, RollingStd
from strategy_service.indicators.rsi import Rsi
from strategy_service.strategies import create_strategy

import naive
from verify import distribution
from workload import BOLLINGER, REPEATS, reference, save

INDICATORS = {
    "SMA": (RollingMean, naive.Mean, reference.sma, 20),
    "EMA": (Ema, naive.Ema, reference.ema, 12),
    "Std": (RollingStd, naive.Std, reference.rolling_std, 20),
    "Max/min": (RollingExtremes, naive.Channel, reference.donchian, 20),
    "RSI": (Rsi, naive.Rsi, reference.rsi, 14),
}
MODELS = list(reference.STRATEGIES)
WINDOWS = (20, 50, 200)


def validate(prices):
    series = pd.Series(prices[:200_000])
    for fast, slow, oracle, n in INDICATORS.values():
        expected = oracle(series, n)
        for cls in (fast, slow):
            model = cls(n)
            actual = [model.update(x) for x in prices[:200_000]]
            if isinstance(expected, tuple):
                actual = [v if v is not None else (None, None) for v in actual]
                actual = np.asarray(actual, dtype=float).T
            np.testing.assert_allclose(np.asarray(actual, dtype=float), np.asarray(expected),
                                       rtol=1e-9, atol=0, equal_nan=True)
    for name in MODELS:
        data = prices if name == BOLLINGER else prices[:200_000]
        expected = reference.STRATEGIES[name](pd.Series(data)).tolist()
        for variant in (nullcontext(), naive.installed()):
            with variant:
                if replay(name, data) != expected:
                    raise ValueError(f"{name} states differ from reference")


def time_calls(update, data, path, gc_on):
    gc.collect()
    before = sum(s["collections"] for s in gc.get_stats())
    if not gc_on:
        gc.disable()
    try:
        samples = []
        for x in data:
            start = clock()
            update(x)
            samples.append(clock() - start)
        collections = sum(s["collections"] for s in gc.get_stats())
    finally:
        gc.enable()
    with gzip.open(path, "wb", compresslevel=1) as out:
        out.write(array("Q", samples))
    return {k: v / 1000 for k, v in distribution(samples).items()} | {"collections": collections - before}


def calls(prices, slow, gc_on, directory):
    timings = {}
    for name in [*INDICATORS, *MODELS]:
        if name in INDICATORS:
            fast, rescan, _, arg = INDICATORS[name]
            factory = rescan if slow else fast
        else:
            factory, arg = create_strategy, name
        warm = factory(arg)
        for price in prices[:2000]:
            warm.update(price)
        path = directory / (name.replace("/", "-") + ".ns.gz")
        timings[name] = time_calls(factory(arg).update, prices, path, gc_on)
    return timings


def windows(prices, directory):
    """SMA per call as the window grows: a rescan sums every price in it, the incremental update
    does the same work at any length."""
    timings = {}
    for n in WINDOWS:
        for variant, factory in (("main", RollingMean), ("rescan", naive.Mean)):
            warm = factory(n)
            for price in prices[:2000]:
                warm.update(price)
            path = directory / f"sma-{n}-{variant}.ns.gz"
            timings[f"{variant}-{n}"] = time_calls(factory(n).update, prices, path, True)
    return timings


def memory(prices):
    gc.collect()
    tracemalloc.start()
    try:
        model = create_strategy(BOLLINGER)
        for i in range(1000):
            model.update(prices[i] * 1.0)  # Trace even the floats retained in the window.
        gc.collect()
        short = tracemalloc.get_traced_memory()[0]
        for i in range(1000, len(prices)):
            model.update(prices[i] * 1.0)
        gc.collect()
        long = tracemalloc.get_traced_memory()[0]
        return short, long
    finally:
        tracemalloc.stop()


def shared_rate(prices):
    models = [create_strategy(name) for name in MODELS]
    start = clock()
    for x in prices:
        for model in models:
            model.update(x)
    elapsed = clock() - start
    if not all(m.bars_seen == len(prices) for m in models):
        raise ValueError("Incomplete shared replay")
    return len(prices) * 1e9 / elapsed


def profile(prices, path):
    profiler = cProfile.Profile()
    profiler.runcall(replay, BOLLINGER, prices)
    profiler.dump_stats(str(path))
    times = {}
    for entry in profiler.getstats():
        code = entry.code
        name = code if isinstance(code, str) else (
            f"{Path(code.co_filename).name}:{code.co_firstlineno} {code.co_qualname}")
        times[name] = entry.inlinetime
    return times


def measure(directory):
    prices = reference.simulate_range(1_000_000, seed=17).tolist()
    short = prices[:200_000]
    print("Checking both variants against pandas", flush=True)
    validate(prices)
    rows = []
    for i in range(REPEATS):
        print(f"Local {i + 1}/{REPEATS}", flush=True)
        folder = directory / f"local-{i + 1}"
        folder.mkdir()
        row = {"empty": time_calls(lambda x: None, short, folder / "empty.ns.gz", True),
               "windows": windows(short, folder)}
        for slow in (False, True) if i % 2 == 0 else (True, False):
            variant = "rescan" if slow else "main"
            run = row[variant] = {}
            with naive.installed() if slow else nullcontext():
                for on in (True, False) if i % 2 == 0 else (False, True):
                    key = "gc" if on else "no_gc"
                    path = folder / f"{variant}-{key}"
                    path.mkdir()
                    run[key] = calls(short, slow, on, path)
                shared_rate(short[:2000])
                run["shared"] = shared_rate(short)
                replay(BOLLINGER, short[:2000])
                start = clock()
                states = replay(BOLLINGER, prices)
                run["seconds"] = (clock() - start) / 1e9
                if len(states) != len(prices):
                    raise ValueError("Incomplete million-bar replay")
                del states
                run["memory"] = memory(prices)
        row["profile"] = profile(prices, folder / "replay.prof")
        save(folder / "results.json", row)
        rows.append(row)
    return rows
