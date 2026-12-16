# Gateway contracts

Paths below start at `http://127.0.0.1:3000/api`. Use JSON bodies, UUIDs for entity IDs,
timestamps with a UTC offset and decimal strings for prices and amounts. Errors carry `error`.
Every service has `/health/live`, `/health/ready` (also `/health`) and `/metrics`. Every
`/metrics` body has `service`, `uptime_seconds`, `requests` and `latency_ms` (HTTP latency over
the last five minutes); a service can add sections of its own, as Strategy adds `signals`.

## Submit and reconcile an order

Use `GET /trade-action/instruments/term-schemas` to build a ticket. It lists available instruments,
contract fields and curves. Preview with `POST /pricing/price` using a symbol or model terms,
provider, side and quantity. A revision mismatch returns 409. Refresh the preview before submitting.

Use `price` for `client_seen_price`. Display `quoted_price` for the instrument convention
(e.g. per 100 face for a bond) and `position_value` for the whole amount. For equity
options, `price` is the premium per share, `quantity` counts contracts and `terms.multiplier`
is shares per contract. The terminal order response includes `result.executed_price` on open.

`POST /trade-action/trade-actions` takes a new `client_request_id` (1–128 characters) per intent.
Replace the placeholders with a matching book, a unique key and a price from a fresh preview.

```json
{
  "action_type": "OPEN_TRADE",
  "client_request_id": "<unique-key>",
  "book_id": "<fx-book-uuid>",
  "asset_class": "FX",
  "symbol": "EURUSD",
  "market_data_provider": "TWELVE_DATA",
  "side": "BUY",
  "quantity": "2000",
  "client_seen_price": "<observed-price>"
}
```

| Action | Required inputs beyond the key |
|---|---|
| `OPEN_TRADE` (default) | Book, asset class, side, quantity, observed price, and a symbol or contract `terms`. Send the quote provider explicitly for a quoted instrument. |
| `CLOSE_TRADE` | `trade_id` and `client_seen_price`. Optional `close_reason`. |
| `REASSIGN_TRADES` | `book_id` and `target_book_id`. Moves the active trades of a book. |

New positions need a watched source for any required spot quote. A missing, stale or end-of-day
quote blocks entry. A recent observation from a closed market is allowed in this simulation.
Opening on a stale discount curve requires `stale_curve_acknowledged: true`. Closing can use a
stale price. The price tolerance still applies and missing inputs block execution.

- **400** rejects malformed input at intake. **503** indicates unavailable capacity.
- **202 RECEIVED** means the order is in memory. An outstanding duplicate gets
  `idempotent_replay: true`. Even a previously completed key can get another 202.
- Read `GET /trade-action/trade-actions/<key>` for `RECEIVED`, `EXECUTED` or `REJECTED`.
  Use `trade_id`, `event_id` and `reject_reason` to explain the result. Missing prices, stale
  quotes, excessive deviations and expired orders can fail in the worker after acceptance.
- A 404 after a restart means no pending or committed outcome was found. For an uncertain
  result, reconcile first and only retry the same intent with its original key while still valid.
  Changing the payload under an existing key cannot replace a committed outcome.
- `GET /trade-action/queue/status` reports depth, capacity, in-flight work, age and counters.

## Read and manage the desk

| Prefix | Operations |
|---|---|
| `/market-data` | GET `/providers`, `/capabilities`, `/symbols/search?q=…`, `/snapshot`, `/curves`, `/curves/<provider>`, `/curves/<provider>/<name>/<date>` |
| `/market-data` | GET or POST `/watchlist`, DELETE `/watchlist/<symbol>?provider=…`, POST `/refresh?symbol=EURUSD&provider=TWELVE_DATA`. Refresh requires a symbol. |
| `/pricing` | GET `/valuations` and `/valuations/<trade_id>` for current active valuations only. A retired ID returns 404. GET `/book-risk` and `/curves/<name>/at?maturity_years=5`. Curve previews use ticket limits (up to 50 years, optional `payments_per_year` from 1 to 12 or `index_tenor` of 3M or 6M). |
| `/books` | GET or POST `/books`, GET, PUT or DELETE `/books/<book_id>`. Supply `name` and `expected_asset_class` on creation. Deactivation requires an empty active book. |
| `/blotter` | GET `/books/summary?currency=PLN` for converted P&L, `/trades` for a page or `/trades/overview` for a page plus global book counts. |
| `/blotter` | GET `/trades/<trade_id>` with its latest valuation, `/trades/<trade_id>/valuations` and `/trades/<trade_id>/audit-logs` for up to 100 recent records each. |
| `/monitoring` | GET `/status`, `/audits?correlation_id=…`, `/logs?service=…` |
| `/strategy` | GET `/catalog`, `/intervals`, GET or POST `/strategies`, POST `/strategies/preview`, GET, PUT or DELETE `/strategies/<id>`, GET `/strategies/<id>/state` and `/strategies/<id>/bars?limit=…` (1–300, default 300), GET `/signals?strategy_id=…&symbol=…&limit=…` (1–1000, default 100) and `/signals/latest`, POST `/replay` and `/strategies/<id>/replay`. |

`GET /monitoring/status` has one entry per service and for `postgres`: `status` (`UP`,
`DEGRADED`, `DOWN` or the service's own health status), `p95_ms` (the service's HTTP p95),
`last_checked`, `response_time_ms` when the probe answered, and `error`, `reason` or
`metrics_error` when they apply. An
`UP` service is `DEGRADED` when its HTTP p95 is above `DEGRADED_P95_MS` (default 1,000 ms) or its
signal p95 is above `DEGRADED_SIGNAL_P95_MS` (default 10 ms); `reason` names each one above. The
entry of a service whose `/metrics` has a `signals` section also has `signal_p95_ms`
(`signals.latency_us.p95` in milliseconds, null without samples) and `stream` (that section's
`stream` object).

On a trade valuation, `fair_value` is the full position value and `quoted_price` follows
the instrument's display convention. Pricing also publishes the full amount as `market_value`.
Blotter exposes `latest_valuation.fair_value`. After a close, wait for `valuation_payload.final`
and read `realized_pnl` for the gain or loss. The price used to calculate P&L is in
`valuation_payload.current_price` or `valuation_payload.close_price`.

The gateway returns the original quote or valuation status and its `stale_at` deadline.
Check both before displaying a live price. A quiet stream can pass the deadline without
another event. A position with missing marks remains `PENDING` and reports `unvalued`.

Both trade lists take `status=ACTIVE` or `CLOSED`, `book_id`, `asset_class`, `symbol`,
`limit` (1–500, default 100), `offset` and `client_request_id`: one key or a comma-separated
list of up to 500, matched exactly; an empty value or more keys return 400. The list travels in
the URL, so in practice about 100 UUID-sized keys fit in one request, and a key that itself
contains a comma cannot be matched through this filter. Each trade row, in
the lists and in `GET /blotter/trades/<trade_id>`, carries `client_request_id`, the key of the
**opening** order; a strategy's open order uses its signal ID. Use order status for closes,
moves and rejections. The UI requests 250 rows at a time by lifecycle. Its book, asset and text
filters work on loaded rows.

`GET /market-data/quotes/<provider>/<symbol>/history` accepts either `limit` (1–200, default 60)
or `from` (an ISO timestamp within 5,000 minutes, URL-encode any plus sign). It returns stored
quotes, newest first, with `truncated` when the range holds more than 5,000 rows. Missing minutes
can reflect market closures.

`GET /market-data/capabilities` lists, per provider, `ticks` (its quotes can be built into bars)
and `bar_intervals` (the closed provider bars it serves, in seconds). Twelve Data serves 60, 300,
900, 3,600 and 86,400; Finnhub serves ticks only.

`GET /market-data/bars/<provider>/<symbol>/history?interval_seconds=…&limit=…&max_missing=…`
returns up to `limit` (1–5,000, default 300) closed provider bars, oldest first, each with
`start_time`, `end_time`, `open`, `high`, `low`, `close` and `received_at`. Bars follow the
provider's grid: an AAPL hour starts at :30, an equity day ends at midnight in the exchange's time
zone, and an FX or commodity day starts at 07:00 in Sydney (20:00 or 21:00 UTC). The response also has `last_close` (the newest
bar's end), `expected_close` (the newest bar end that should have passed on that grid),
`market_open` (null when unknown), `error` and `freshness`:

- `FRESH`: bars are stored and at most `max_missing` (default 0) are missing before
  `expected_close`;
- `STALE`: more are missing and the provider request failed or was refused;
- `MARKET_CLOSED`: more are missing and the provider reports the market closed;
- `UNCONFIRMED`: more are missing and the provider had no newer bar.

Market Data asks the provider, at one credit a request, when fewer than `limit` bars are stored,
more than `max_missing` are missing or the market is closed, and stores what it gets. While the
market is open it asks again every 30 seconds as long as bars are missing; while it is closed, it
asks until a request brings no newer bar. Non-integer parameters or a `limit` out of range return 400, an unknown provider 404,
an interval the provider does not serve or a pair not on its watchlist 409, and a provider
failure with no bar stored 503.

Every Twelve Data poll also stores the closed one-minute bars it reads, so one-minute bar history
grows without extra credits.

### Strategies

`GET /strategy/intervals` lists the bar intervals a strategy can use with each provider: the
provider's own bars and, for a provider that sends ticks, tick, 60, 300 and 900 second bars
built from quotes. A quote falls in the bar `floor(provider_timestamp / interval)`. The first
quote of a later interval closes that bar. The price is `last`, or the bid–ask midpoint when
`last` is missing. Interval 0 makes every quote a bar. Gaps create no empty bars. An observation
is rejected if it has no usable price or if its time repeats or goes back. The log counts
rejections by reason.

`POST /strategy/strategies` takes `type`, `market_data_provider` (`FINNHUB` or `TWELVE_DATA`),
`symbol`, optional `params` and optional `bar_interval_seconds` (default 60, one of that
provider's intervals). Missing parameters take the catalog defaults. The asset class comes from
the watchlist; a supplied `asset_class` must match it. Creation returns 201 with the strategy
state, even while the bars are still loading. The strategy is stored first, so it survives a
restart.

| Field | Values |
|---|---|
| `execution_mode` | `PAPER` (default): signals only. `LIVE`: a change to `LONG` opens a BUY trade, `LONG` to `FLAT` closes it. |
| `book_id` | `LIVE` only: an active book whose `expected_asset_class` is the pair's asset class. Ignored and stored empty for `PAPER`. |
| `quantity` | `LIVE` only: units per trade, 1 to 1,000,000, whole for `EQUITY`. Ignored and stored empty for `PAPER`. |

Errors:

- 400 for an invalid type, parameter or interval, an `execution_mode` other than `PAPER` or
  `LIVE`, or a `LIVE` strategy without a UUID `book_id` or a valid `quantity`, with an unknown or
  inactive book, or with a book of another asset class;
- 409 for a pair not on that provider's watchlist;
- 503 when Market Data, Books (for `LIVE`) or the database does not answer, or the runner is busy.

A `LIVE` order:

- goes to `POST /trade-action/trade-actions` with `source` `STRATEGY_SERVICE`;
- has `client_request_id` = the signal's `signal_id` and `client_seen_price` = the signal bar's
  close; Trade Action sets the trade price;
- shows its outcome in the Trade Action status, the trade stream and the `TRADE_ACTION_SENT`,
  `TRADE_ACTION_FAILED` and `POSITION_MISMATCH` audits.

`PUT /strategy/strategies/<id>` takes exactly one field and returns 200 with the strategy state:

| Body | Effect |
|---|---|
| `{"status": "PAUSED"}` | The strategy keeps taking bars; it publishes no `signal_update`, stores no signal and sends no order. Audit `STRATEGY_PAUSED`. |
| `{"status": "ACTIVE"}` | Resumes. Nothing is caught up: the next state change is published. Audit `STRATEGY_RESUMED`. |
| `{"params": {...}}` | Replaces the parameters, validated and defaulted as on creation. The strategy replays quietly from its anchor with the new parameters, without signals or orders. Audit `STRATEGY_UPDATED` with `old_params` and `new_params`. |

- Pausing a paused strategy or resuming an active one changes nothing, writes no audit and
  returns 200.
- A paused strategy stays paused after a restart.
- Errors: 400 for any other body, status or invalid params; 404 for an unknown strategy; 503
  when the database does not answer or the runner is busy.

DELETE marks the strategy `DELETED`. Deleting the last strategy of a series also deletes the
series' stored bars. Deleting a `LIVE` strategy does not close its open trade. Pausing a `LIVE`
strategy, or changing its parameters, while it holds an open trade sends no order. If its state
is `FLAT` when it resumes, or after the replay, the trade stays open, and the next close attempt
without an open trade is audited as `POSITION_MISMATCH`. A change held back while the series is
`STALE` works the same way: a held-back close leaves the trade open, and after a held-back open
the next close without an open trade is audited as `POSITION_MISMATCH`.

GET and DELETE `/strategy/strategies/<id>` return the configuration: `strategy_id`, `type`,
`params`, `symbol`, `market_data_provider`, `asset_class`, `bar_interval_seconds`,
`execution_mode`, `book_id`, `quantity` (a decimal string), `status` (`ACTIVE` or `PAUSED`)
and `created_at`. The
state, returned by `/state`, the list and creation, adds:

- `state` (the signal: `WAIT`, `FLAT` or `LONG`), `position` (`FLAT` or `LONG`),
  `position_since` (the `bar_time` of the bar the current position began on; for a strategy that
  has held no position since it started, the oldest bar the strategy holds; null before the
  first bar),
  `reason`, `indicators`;
- `warmup` (`required_bars`, `bars_seen`, `ready`, `source`), `last_bar_time`, `last_price`;
- `data_kind` (`BARS` from the provider or `QUOTES` built into bars), `data_status`,
  `market_closed`, `last_data_time` (provider time of the newest quote or bar end),
  `last_data_received_at`, `last_data_age_seconds` and `last_error`.

The signal continues from the warm-up history. The position opens only on a change to `LONG` on
a bar closed after `created_at`.

`data_status` is `LOADING` while the series loads history and holds the stream back. After that
it follows the ticket's freshness rule on the pair's latest state: the newer of the last
stream event and the snapshot Market Data served when the stream connected. It is `STALE` when
that state is stale or Market Data has none. Otherwise it is `LIVE`. A closed market stays `LIVE` with `market_closed: true`.

While `data_status` is `STALE`, `GET` responses and the POST and PUT responses show `state`
`WAIT` and `reason` `STALE_DATA`; the other fields keep their real values. The strategy's own
state, chart, since-start results and `position` go on following the bars, but a change of state
sends no order, so an open trade stays open. Once the status is `LIVE` again, the strategy's own
state shows.

`/strategy/strategies/<id>/bars` returns closed bars. Each has `bar_time`, `end_time`, `open`,
`high`, `low`, `close`, `quotes`, `source`, `complete: true`, and the `indicators`, `state` and
`reason` after that bar. `open_bar` is the bar still being built, with `complete: false`. It is
null when no bar is being built, which is always the case for provider bars. The response also
has:

- `historical_simulation`: `signals` and `summary` on the bars that ended by `created_at` (null
  until the warm-up ends). A signal has `entry_time`, `entry_price`, `entry_reason`, `exit_time`,
  `exit_price`, `exit_reason`, `bars`, `return` as a fraction and `status`. The `status` is
  `CLOSED`, or `UNFINISHED` when the signal is still `LONG` at the last bar. An `UNFINISHED`
  signal is marked at that bar's close and left out of `closed`, `wins` and `hit_rate`. The
  summary also has `signals`, `strategy_return`, `buy_and_hold_return`, `long_bars`, `bars`,
  `from` and `to`, counted from the first ready bar.
- `since_start`: `started_at`, `positions` (the same fields as a signal, with `status` `OPEN` or
  `CLOSED`) and a summary. The summary has `bars` closed since start, `signals`, `closed`, `wins`,
  `hit_rate`, `strategy_return`, and `buy_and_hold_return` from the last close before start.

`POST /strategy/strategies/preview` takes the creation body and creates nothing. It returns 200
with `asset_class`, `state`, `reason`, `warmup` (without `source`), `data_kind`, `bars` and
`historical_simulation` over all those bars. Its errors are the
same 400, 409 and 503 as creation. A preview accepts provider bars that are one bar behind, so
changing parameters reads the stored bars.

`POST /strategy/replay` takes `type`, optional `params` and `prices`, consecutive bar closes. It
runs a new instance of the strategy over them and creates nothing: no strategy, no stored row, no
`signal_update`, and the runner is not involved. `POST /strategy/strategies/<id>/replay` takes
`{"prices": [...]}` and does the same with a new instance of that strategy's type and params; the
running strategy is not touched. Both return 200 with:

| Field | Value |
|---|---|
| `states` | The state after each price, as many as `prices`. |
| `changes` | How often the state changed, counted from `WAIT` before the first price, so the end of the warm-up counts. |
| `ready_from` | The index of the first state that is not `WAIT`, or null when the prices never complete the warm-up. |
| `elapsed_us` | The time of the loop over the prices, in microseconds. |

Errors: 400 for a body that is not a JSON object, an unknown type, invalid params, or `prices`
that is not a list of 1 to 1,000,000 finite positive numbers (booleans and strings are refused);
404 for an unknown strategy; 413 for a body over 32 MiB. The gateway accepts bodies up to 1 MB.

`GET /strategy/signals` reads stored signals, newest bar first, optionally for one strategy or
symbol. An invalid `strategy_id` or `limit` returns 400; an unavailable database returns 503.
`/signals/latest` returns the last signal of each running strategy from memory, so it is empty
after a restart until the next change. Items have the `signal_update` fields below. Stored
signals leave out `type` and `bar_interval_seconds` and add `trade_client_request_id`: the
`signal_id` when the signal handed an order to Strategy's order worker, else null.

Strategy's `/health` adds `strategy_writer` and `strategy_orders`:

- `depth`: orders waiting;
- `sent`: orders accepted by Trade Action;
- `failed`: orders not accepted;
- `dropped`: orders dropped because the order queue was full.

Strategy's `/metrics` adds `signals`:

| Field | Value |
|---|---|
| `observations_received` | Market Data stream events read as quotes or bars since start. |
| `observations_rejected` | Stream observations a series' bar builder rejected; an observation that feeds two series can count twice. |
| `bars_closed` | Bars that closed on a series from the stream or Market Data's history, not stored bars replayed. |
| `signals_emitted` | Published state changes; `WAIT` with `STALE_DATA` is not counted. |
| `strategies_active` | Running strategies that are not paused. |
| `latency_us` | `p50`, `p95`, `p99` and `max` of `latency_us` (`t0` to `t2`) over the last `window` signals from the stream; null without samples. A signal from an observation that waited through a history load is left out: its time includes the load. |
| `strategy_update_us` | The same for `t0` to `t1`, until every strategy on the series took the bar. |
| `window` | How many signals the percentiles cover at most: `STRATEGY_METRICS_WINDOW` (default 10,000). |
| `samples` | How many signals the window holds now. |
| `persistence_queue_depth` | Records waiting for the writer. |
| `order_queue_depth` | Orders waiting for the order worker. |
| `stream` | `connected`, `reconnects` and `last_event_at` of the Market Data stream, as in `/health`. |

## Server-sent events

| GET | Events | Reconnect |
|---|---|---|
| `/market-data/stream` | `market_tick`, `market_bar`, `curve_tick`, `market_remove` | Subscribe first, buffer, then GET the snapshot. Keep later event IDs in the same `stream_id`. Reseed after a producer restart. |
| `/trade-action/trade-stream` | `trade_opened`, `trade_closed`, `trades_reassigned`, `trade_action_rejected`, `book_updated` | Supply `Last-Event-ID` or `?after=` for committed events after that ID, followed by live updates. Without an offset the stream is live only. |
| `/pricing/valuation-stream` | `valuation_update`, `book_risk_update` | Reload active valuations and risk. Merge by valuation time. A final wins over any live update. Retrieve missed finals from Blotter. |
| `/monitoring/logs/stream` | `run`, `log_line` | Reload recent logs. |
| `/strategy/signals/stream` | `signal_update` | Live only. Read missed signals from `GET /strategy/signals`. |

Every Market Data event carries `stream_id` and `event_id`; a consumer ignores event types it does not use.
`market_bar` is a closed one-minute Twelve Data bar, published once after the poll that brought
it: `provider`, `symbol`, `interval_seconds` (60), `start_time`, `end_time`, `open`, `high`,
`low`, `close`, `received_at`, `event_time` and the pair's freshness inputs `stale_after_seconds`,
`closed_stale_after_seconds` and `market_open`. Its close is also published as the pair's
`market_tick`.

`signal_update` is published once for each change of a strategy's signal on a closed bar after
its warm-up, while the series is not `STALE`. It is never published during a warm-up or a
restart. Its fields are `signal_id` (a UUIDv5 of the strategy and `bar_time`), `strategy_id`,
`type`, `symbol`, `market_data_provider`,
`bar_interval_seconds`, `bar_time`, `price` (the bar's close), `previous_state`, `state`,
`reason`, `indicators`, `quote_received_at` (when Strategy received the event or the history
response that closed the bar), `emitted_at` and `latency_us`. `latency_us` is the time from
`quote_received_at` to `emitted_at`, measured on Strategy's monotonic clock.

When a series whose pair has freshness facts from Market Data turns `STALE`, each warmed, active
strategy on it with at least one bar publishes one `signal_update` with `state` `WAIT` and
`reason` `STALE_DATA`. It is published once per stale period; a history load in between does not
repeat it. A strategy resumed, warmed up or added while the series is already `STALE` gets none; its
state reads `WAIT` and `STALE_DATA` all the same. While the pair has no freshness facts yet, for
example after a restart before Market Data's first snapshot, nothing is published; the event
comes once the facts show the series is `STALE`.

- `previous_state` is the strategy's state, which it keeps;
- `bar_time`, `price` and `indicators` are those of its last bar;
- `signal_id` is a UUIDv5 of the strategy and `<bar_time> STALE_DATA`, so it differs from a state
  change on the same bar;
- `quote_received_at` is Market Data's receipt time of the pair's last data, the same value as the
  state's `last_data_received_at`;
- `latency_us` counts from the once-a-second check that found the series `STALE`.

This event is not stored, so `GET /strategy/signals` does not return it, and it sends no order.
`/signals/latest` shows it until the next signal. Nothing is published when data returns.

The browser refreshes trades on reconnect and checks pending orders by key. Only the trade
stream supports replay. Slow subscribers can be disconnected when their buffer fills.
