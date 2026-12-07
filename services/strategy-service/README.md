# Strategy Service

Runs rule-based strategies on live quotes from the Market Data Service and publishes their
state (WAIT, FLAT, LONG) as signals. Port 8009.

## Architecture and data flow

The service is not running yet. Two additions to the Market Data Service prepare its data
and go beyond the assignment's rule of leaving existing services unchanged:

- Quote history stores a snapshot for every new provider timestamp, not only for a price
  change, so a symbol has one observation per minute to build bars from.
- `POST /quotes/<provider>/<symbol>/bars/ensure?count=N` backfills the last N closed
  one-minute Twelve Data bars into quote history without touching the quote board.

### Quotes and bars

Market Data Service stores two kinds of observation in `market_data_snapshots`:

| | Quote | Minute bar |
| --- | --- | --- |
| Source | provider quote endpoint, polled on the provider's cadence | Twelve Data `time_series`, one-minute interval |
| Providers | all quote providers | Twelve Data only (`minute_bars` in `PROVIDERS`) |
| `provider_timestamp` | the provider's quote time; Twelve Data rounds it to the minute | end of the minute (the provider labels its start) |
| Price | latest price, which on Twelve Data can lag one minute | close of the minute, final from the first read |
| Available | when polled | 20–30 s after the minute ends |
| Marker | none | `raw_payload.kind = "minute_bar"` |
| Used by | quote board, ticket, valuations, market open/closed state | strategies on Twelve Data pairs |

A quote and a bar of the same pair can share a `provider_timestamp` with different prices.
Readers therefore always choose one kind: quote history takes `kind=quotes|bars`, and the
quote panel switches between them.

A strategy uses exactly one kind, fixed by its provider, for both warm-up and live updates:

| Pair | Warm-up reads | Live updates from the stream | Quotes are used for |
| --- | --- | --- | --- |
| Twelve Data | minute-bar snapshots | bar events | data state only (open, closed, stale) |
| Finnhub | quote snapshots, built into bars by the bar builder | quote events, built into bars by the same bar builder | bars and data state |

History is read only when a strategy has no continuous state: when it is created, when the
service starts, and after the stream reconnects. For a Twelve Data pair the service first
calls `bars/ensure` so the missing minutes are in history, then reads them. Every later bar
arrives through the stream; history is not read per bar.

Missing data follows the assignment's rules:

- No quote or bar for longer than the stale threshold: the strategy publishes WAIT with
  reason `STALE_DATA` (or `MARKET_CLOSED` when the market is closed), keeps its model state
  and position, and sends no orders.
- A gap of several minutes creates no empty bars. The next bar follows the last one and the
  gap is logged. Across the night the next session's first bar follows the previous
  session's last bar without resetting indicators.
- For a strategy symbol on Twelve Data, Market Data Service reads the last few bars each
  minute (one credit for the request) and stores and publishes only the new ones, so a minute
  missed by one read arrives with the next. This repair goes beyond the assignment, which only
  requires a gap to be logged.
- On a Finnhub pair a minute without any quote has no bar. On a Twelve Data pair quotes do not
  feed indicators, so a missing quote changes only the data state.

Implemented now: quote history with every new provider timestamp, the minute-bar backfill
endpoint and the quote/bar switch in the quote panel. The live bar per minute for a strategy
symbol, the warm-up and the stream client are not implemented yet.

## Strategies, parameters, state machine and `shift(1)`

## Bar builder, tick mode, stale and invalid data

## Warm-up from history and its equivalence with the stream

## Incremental indicators and drift control

## Database schema and migrations

## Endpoints and the `signal_update` event

## PAPER and LIVE modes, idempotency, position reconciliation limits

## Running tests and benchmarks

Test dependencies are local only and never enter a service image:

```sh
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q                  # everything except integration tests
.venv/bin/python -m pytest -q -m "not slow and not integration"  # quick loop while working
.venv/bin/python -m pytest -q -m integration   # needs the running stack or a database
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
| `tests/strategy/test_reference.py` | The copied reference code reproduces the appendix control numbers for the trend (seed 5) and range (seed 17) series: prices, every indicator at the last bar, and per strategy the WAIT bars, state changes, first six change indices, last change, LONG bars and final state. | 4 passed |
| Twelve Data history and live bars, 7 December 2026 | Whether `time_series` gives complete one-minute history and final bars, compared with `/quote`. | History of 3 × 5,000 bars had no missing minute in full sessions. Live bars from `time_series` were final at the first read (25 of 25) and appeared 20–30 s after the minute ended. `/quote` read 10 s after a full minute gave the new time with the old price in 15 of 15 reads. |
| Twelve Data bar times, 7 December 2026 history | Whether `time_series` labels a bar with the start or the end of its minute. | Requested in UTC, every full session runs 14:30–20:59, so the label is the start; a bar is stored with its end (label + 60 s). |
| `POST /quotes/TWELVE_DATA/MSFT/bars/ensure?count=300`, called twice after the 7 December close | Backfill adds only missing minutes and leaves the quote board alone. | 300 added (16:01–21:00), then 0 added; the board row kept its price, time and snapshot id. Errors: Finnhub 409, a symbol not on the provider's watchlist 404, a count outside 1–5,000 400. |
