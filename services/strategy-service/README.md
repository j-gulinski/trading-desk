# Strategy Service

Runs rule-based strategies on live quotes from the Market Data Service and publishes their
state (WAIT, FLAT, LONG) as signals. Port 8009.

## Architecture and data flow



## Strategies, parameters, state machine and `shift(1)`

## Bar builder, tick mode, stale and invalid data

## Warm-up from history and its equivalence with the stream

## Incremental indicators and drift control

`strategy_service.indicators` holds the indicators from the assignment's table, one class
each, in plain Python. Each takes its parameters in the constructor and has `update(price)`,
which does constant work per bar and returns the value, or `None` until the warm-up ends,
plus a `ready` property. Memory is bounded by the window: nothing grows with history.

| Class | Parameters | Returns | First value (bar from 0) | State | Cost per bar | Memory | Used by |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `RollingMean(n)` | n: window | SMA | n − 1 | window and its running sum | O(1); O(n) once per 1,000 bars | O(n) | `sma_crossover`, Bollinger middle band |
| `RollingStd(n)` | n: window, at least 2 | sample std (ddof 1) | n − 1 | a `RollingMean` and m2 | O(1); O(n) once per 1,000 bars | O(n) | `Bollinger` |
| `Bollinger(n, k)` | n: window, k: band width in std | (mid, upper, lower) | n − 1 | one `RollingStd` | as `RollingStd` | O(n) | `bollinger_reversion` |
| `RollingExtremes(n)` | n: window | Donchian (upper, lower) of the previous n bars | n | two monotonic queues of (bar, price) | amortized O(1), one bar at worst O(n) | O(n) | `donchian_breakout` |
| `Ema(span)` | span: alpha = 2 / (span + 1) | EMA | span − 1 | one value and a bar count | O(1) | O(1) | `ema_crossover` |
| `Rsi(n)` | n: alpha = 1 / n | RSI | n | previous price, two averages, a bar count | O(1) | O(1) | `rsi_reversion` |




## Database schema and migrations

## Endpoints and the `signal_update` event

## PAPER and LIVE modes, idempotency, position reconciliation limits

## Running tests and benchmarks

Test dependencies are local only and never enter a service image:

```sh
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q                  # everything except integration tests
.venv/bin/python -m pytest -q -m "not slow and not integration"  # quick loop while working
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/trading_desk \
  .venv/bin/python -m pytest -q -m integration   # the development database of the running stack
```

## Benchmark and latency results

## Known limitations

- The last bar of a session is the last minute of trading, not the closing-auction price.
  On 7 December 2026 the 20:59–21:00 UTC AAPL bar closed at 349.41, while Finnhub reported
  the official close 349.46 at 21:00:00 and Twelve Data `/quote` showed it from about 21:48.
  The quote board shows the official close; strategies stay on bars so that warm-up and the
  stream agree.
- One live bar per minute costs one Twelve Data credit, about 390 per US session per symbol,
  so the daily budget allows about one strategy symbol on Twelve Data.

## Tests and experiments

| Test or experiment | What it checks | Result |
| --- | --- | --- |
| `tests/market_data/test_twelve_data.py` | A `time_series` answer becomes quotes only for finished minutes, stamped with the end of the minute, oldest first; a poll publishes every minute after the last stored one in order and asks for just enough bars; with no new minute it repeats the newest. Marker `integration`: history keeps one snapshot per minute when a backfill and the live path meet. | 3 passed, integration 1 passed; without the duplicate check in `store_quote` the integration test fails |
| Twelve Data connector on the running stack, 8 December 2026 | After the switch, a restart catches up the day and the stream carries each new minute once. | The first poll read 1,283 bars for AAPL and MSFT (2 credits) and stored 231 minutes each, 14:31–18:21 UTC without a gap; previous close 349.41 = last minute of 7 December; `market_state` gave NASDAQ open. A refresh at 18:24:25 published 18:23 and 18:24 in order; refreshes inside a minute repeated it with the same provider time. |
| `tests/strategy/test_reference.py` | The copied reference code reproduces the appendix control numbers for the trend (seed 5) and range (seed 17) series: prices, every indicator at the last bar, and per strategy the WAIT bars, state changes, first six change indices, last change, LONG bars and final state. | 4 passed |
| `tests/strategy/test_indicators.py` | Every indicator against the appendix A reference on the trend and range series (756 bars), several windows each: `None` exactly where the reference is NaN, otherwise a relative error of at most 1e-9 on every bar. | 34 passed; each of four deliberate bugs (channel including the current price, EMA and RSI masks one bar short, std divided by n) fails 6–10 of them |
| `tests/strategy/test_indicators.py`, marker `slow` | The same check on `simulate_trend` and `simulate_range` with 300,000 bars: SMA, EMA, RSI and Donchian against the reference, std and Bollinger against an exact window. | 4 passed in 8 s; without the recompute every 1,000 bars 2 fail, with a sum of squared prices instead of Welford 1 fails (the trend series), while the 756-bar tests still pass |
| Drift on 300,000 bars, 7 December 2026 | Running sums, Welford alone and Welford with a recompute every 1,000 bars against pandas and against an exact window, on five series. | See "Incremental indicators and drift control"; pandas std disagrees with the exact window by 2.4e-6 to 2e45 on every series except `simulate_range` |
| Twelve Data history and live bars, 7 December 2026 | Whether `time_series` gives complete one-minute history and final bars, compared with `/quote`. | History of 3 × 5,000 bars had no missing minute in full sessions. Live bars from `time_series` were final at the first read (25 of 25) and appeared 20–30 s after the minute ended. `/quote` read 10 s after a full minute gave the new time with the old price in 15 of 15 reads. |
| Twelve Data bar times, 7 December 2026 history | Whether `time_series` labels a bar with the start or the end of its minute. | Requested in UTC, every full session runs 14:30–20:59, so the label is the start; a bar is stored with its end (label + 60 s). |
| `POST /quotes/TWELVE_DATA/MSFT/bars/ensure?count=300`, called twice after the 7 December close | Backfill adds only missing minutes and leaves the quote board alone. | 300 added (16:01–21:00), then 0 added; the board row kept its price, time and snapshot id. Errors: Finnhub 409, a symbol not on the provider's watchlist 404, a count outside 1–5,000 400. |
