"""Generate prices and the expected states on the host. No pandas in the service image."""

import json
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/strategy"))
import reference  # noqa: E402

REPEATS = 5
BOLLINGER = "bollinger_reversion"
SYMBOLS = ("AAPL", "MSFT", "NVDA", "AMZN")
RATES = (500, 1000, 5000)
WARM = 5
SECONDS = 30


def output_dir():
    path = ROOT / "tmp/strategy-benchmarks" / datetime.now().strftime("%Y%m%d-%H%M%S")
    path.mkdir(parents=True)
    print(f"Raw results in {path}", flush=True)
    return path


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def scenario():
    length = 500 + max(RATES) * (WARM + SECONDS) // len(SYMBOLS)
    prices = {}
    changes = []
    initial = {}
    for offset, symbol in enumerate(SYMBOLS):
        p = pd.Series(reference.simulate_range(length, seed=17 + offset))
        prices[symbol] = p.tolist()
        initial[symbol] = {}
        for name, oracle in reference.STRATEGIES.items():
            states = oracle(p).tolist()
            initial[symbol][name] = states[499]
            for i in range(500, length):
                if states[i] != states[i - 1]:
                    index = (i - 500) * len(SYMBOLS) + offset
                    changes.append((index, name, states[i - 1], states[i]))
    changes.sort()
    replay = reference.bollinger_reversion(pd.Series(prices[SYMBOLS[0]][:10_000])).tolist()
    return dict(prices=prices, initial=initial, changes=changes, replay=replay,
                warm=WARM, seconds=SECONDS)
