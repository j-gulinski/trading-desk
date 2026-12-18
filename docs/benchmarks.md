# Strategy Service benchmarks

<!-- machine -->
2026-12-18 · `b8e73a2` · Apple M3, 16 GiB · macOS 27.0.1 · Docker 29.4.3, 8 vCPU · service Python 3.14.7
<!-- /machine -->

> **11 of 12 targets met.** Missed: Quote → strategies updated (`strategy_update_us`), 85 µs at
> p50 and 5.3 ms at p99 against 20 µs and 200 µs. The five strategies take about 3 µs of it; the
> rest is passing the quote between threads.
>
> - At p95 a signal is ready 0.62 ms after its quote and reaches a subscriber 1.3 ms later, far
>   below a Finnhub response (186 ms median) or a one-minute bar.
> - Through the gateway a signal reaches the browser 2.3 ms and the strategy's trade 21–23 ms
>   after the quote (p50).

## How it was measured

- **Calculations:** 200,000 calls per indicator and strategy on a synthetic price series, with
  GC on and off. The incremental version updates its state from the new price only; the naive
  version rescans the whole window on every call.
- **Service:** Strategy Service runs in Docker Compose with PostgreSQL and a fake Market Data
  feed: 20 strategies (5 types × 4 symbols) in tick mode, so every quote is a bar. Each run has
  5 s of warm-up and 30 s of measurement, with database writes on, 100 `GET /signals/latest` per
  second and one SSE (server-sent events) subscriber in a separate process.
- **Medians:** of 5 runs for every measure except [What the user waits for](#what-the-user-waits-for),
  which is one 10-minute run.
- **p50, p95, p99:** the time that 50, 95 and 99 % of samples stay within.

## Results

<!-- results -->
| Measure | Target | Result | Naive |  |
| --- | ---: | ---: | ---: | :---: |
| Indicator update, slowest p50 (µs) | ≤ 2 | 0.54 | 1.54 | ✓ |
| Strategy update, slowest p50 (µs) | ≤ 5 | 0.88 | 1.83 | ✓ |
| Strategy update, slowest p99 with GC (µs) | ≤ 50 | 1.04 | 2.12 | ✓ |
| Replay of 1,000,000 bars (s) | ≤ 10 | 0.84 | 1.83 | ✓ |
| Five strategies on one stream (bars/s) | ≥ 50,000 | 305,727 | 170,281 | ✓ |
| One strategy's state after 1,000,000 bars (KB) | ≤ 32 | 2.6 | 2.3 | ✓ |
| Warm-up of 20 strategies at start (s) | ≤ 2 | 0.40 | 0.44 | ✓ |
| POST /replay with 10,000 prices, p95 (ms) | ≤ 50 | 12.2 | 22.7 | ✓ |
| Quote to signal, p50 / p95 / p99 (ms) | 2 / 10 / 25 | 0.12 / 0.62 / 5.30 | — | ✓ |
| Quote → strategies updated (`strategy_update_us`), p50 / p99 (µs) | 20 / 200 | 85 / 5,252 | — | ✗ |
| GET /signals/latest at 100 requests/s, p95 (ms) | ≤ 20 | 16.9 | — | ✓ |
| SSE delivery to a subscriber, p95 (ms) | ≤ 50 | 1.3 | — | ✓ |
<!-- /results -->

## What missed

**Quote → strategies updated (`strategy_update_us`): p50 85 µs, p99 5.3 ms (targets 20 µs and 200 µs)**

- **What it is:** the time from Strategy Service receiving a quote until every strategy on that
  symbol has updated. The strategies take about 3 µs of it; the rest is passing the quote
  between threads.
- **Why it misses:** the database writer has its own thread but shares a process with the
  runner. **One process has one GIL, so its threads run one at a time** (GIL: Python's global
  interpreter lock). A quote waits while the writer or an HTTP request holds the lock, up to
  Python's 5 ms switch interval, which sets the p99.
- **Fix if it mattered:** move the database writer to its own process.

## Load

<!-- load -->
| Quotes/s | Strategies updated p50 | Strategies updated p99 | Signal p95 | Runner CPU | Writer CPU | Complete runs: stream / database | Records not stored |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| 500 | 85 µs | 5,252 µs | 625 µs | 6 % | 14 % | 5 / 5 of 5 | 0 |
| 500, one core kept busy | 48 µs | 1,853 µs | 162 µs | 3 % | 7 % | 5 / 5 of 5 | 0 |
| 1,000 | 96 µs | 6,012 µs | 706 µs | 7 % | 20 % | 5 / 5 of 5 | 0 |
| 5,000 | 715 µs | 8,766 µs | 5,474 µs | 20 % | 69 % | 5 / 1 of 5 | 7,367 |
<!-- /load -->

- **1,000 quotes/s is enough:** every signal and bar is stored, at about 1,000 times what the
  providers deliver (about 1 quote/s).
- **5,000 quotes/s misses:** the database writer shares the GIL with the runner, falls behind and
  loses up to 16,186 records per run (median 7,367). Signals still reach subscribers (p95 5.5 ms).

## What it means for the desk

- **Signal latency:** a signal is ready 0.12 ms after its quote at p50 and 5.3 ms at p99. A
  Finnhub quote takes 186 ms to arrive (median) and strategies use one-minute bars by default,
  so even the p99 changes no signal and no order.
- **Scaling further:** split symbols across processes and give the database writer its own
  process. Strategies are not the limit: five of them process 305,700 bars/s on one core.

## What the user waits for

<!-- wait -->
2026-12-18 · 2,400 quotes in one 10-minute run · 4 LIVE SMA(3/8) strategies · 0 orders rejected

| Step | Samples | p50 (ms) | p95 (ms) | Max (ms) |
| --- | ---: | ---: | ---: | ---: |
| Quote → signal in the browser | 353 | 2.3 | 3.2 | 12.4 |
| Quote → trade opened in the browser | 176 | 23.4 | 27.3 | 40.4 |
| Quote → trade closed in the browser | 174 | 20.7 | 24.4 | 27.1 |
<!-- /wait -->

- **How it runs:** a fake Market Data publishes one quote per symbol per second and writes each
  to the quote board Trade Action prices orders from. Strategy, Trade Action, Books and the
  gateway are the real services. A client reads the signal and trade streams through the
  gateway, as the browser does. Each wait starts when the quote is published.
- **Signal:** reaches the browser 2.3 ms after its quote (p50).
- **Trade:** reaches the browser 21–23 ms after its quote (p50). Most of it is the order: sent to Trade
  Action, executed on its worker and published on the trade stream.
- **What the screen adds:** the trade list reloads at most every 2 s after a trade event, and
  the strategy list polls every 2 s. These intervals and the 186 ms Finnhub response are far
  longer than anything measured here.

## Calculating per call

<!-- calls -->
| µs per call | p50 | p99 GC on | p99 GC off | Naive p50 | Not slower than naive |
| --- | ---: | ---: | ---: | ---: | :---: |
| SMA | 0.25 | 0.29 | 0.29 | 0.21 | ✗ |
| EMA | 0.12 | 0.17 | 0.17 | 0.42 | ✓ |
| Std | 0.54 | 0.62 | 0.67 | 1.54 | ✓ |
| Max/min | 0.46 | 0.67 | 0.67 | 0.46 | ✓ |
| RSI | 0.29 | 0.33 | 0.33 | 0.83 | ✓ |
| SMA strategy | 0.62 | 0.71 | 0.71 | 0.67 | ✓ |
| EMA strategy | 0.42 | 0.50 | 0.50 | 1.21 | ✓ |
| Donchian strategy | 0.62 | 0.88 | 0.88 | 0.67 | ✓ |
| Bollinger strategy | 0.88 | 1.04 | 1.04 | 1.83 | ✓ |
| RSI strategy | 0.50 | 0.58 | 0.58 | 1.04 | ✓ |
<!-- /calls -->

- **Naive is faster for SMA:** with a window of 20 prices, summing 20 numbers costs no more than
  updating a running total (naive SMA is one clock tick faster; Max/min ties). Every other
  indicator and strategy is faster incrementally.
- **With a longer window the incremental version wins:** its cost stays the same, while naive
  grows with the window and is 3 times slower at 200 prices.

<!-- windows -->
| SMA window | p50 (µs) | Naive p50 (µs) | Not slower than naive |
| --- | ---: | ---: | :---: |
| 20 | 0.25 | 0.21 | ✗ |
| 50 | 0.25 | 0.29 | ✓ |
| 200 | 0.25 | 0.75 | ✓ |
<!-- /windows -->

- **GC (Python's garbage collector):** p99 is the same with GC on and off because no collection
  runs during the measured calls.
- **cProfile, 1,000,000-bar Bollinger replay:** the three functions with the most time spent in
  their own code are below. Each bar needs a mean and a standard deviation, so time goes to these
  small Python calls, not to the arithmetic.

<!-- profile -->
1. `rolling.py:58 RollingStd.update`: 0.74 s, 20% of the replay
2. `rolling.py:29 RollingMean.update`: 0.45 s, 12% of the replay
3. `rolling.py:24 RollingMean.mean`: 0.43 s, 11% of the replay
<!-- /profile -->

## Reproduction

```sh
.venv/bin/python benchmarks/report.py         # everything, refreshes the tables above
.venv/bin/python benchmarks/bench_latency.py  # live service only
.venv/bin/python benchmarks/user_wait.py      # what the user waits for
```

- **Requirements:** Docker running, an otherwise idle machine and the dev environment from
  [Development](development.md#local-development).
- **What it does:** starts its own Compose project (PostgreSQL, a fake Market Data, Strategy
  Service), removes it afterwards and writes raw results to `tmp/strategy-benchmarks/<time>/`.
  `user_wait.py` adds Trade Action, Books and the gateway to the project.
- **Timing slips:** a trial that fails only a timing check (the Docker VM adjusting its clock or
  pausing the feed) is repeated, up to 3 attempts.
- **When it stops:** if any signal differs from the pandas reference, or if a signal, bar or
  audit record goes missing without being counted as dropped.
