# Gateway contracts

[Trade Action](#submit-and-reconcile-an-order) · [Market Data](#market-data) · [Pricing](#pricing) · [Books](#books) · [Blotter](#blotter) · [Monitoring](#monitoring) · [Strategy](#strategies) · [SSE](#server-sent-events)

- **Base URL** — `http://127.0.0.1:3000/api`. Add the service prefix to common health and metrics paths.
- **Format** — JSON, UUIDs for entity IDs, timestamps with a UTC offset and decimal strings for prices and amounts. Errors carry `error`.
- **Health** — each service exposes `/health/live`, `/health/ready` and `/health` (readiness).
- **Metrics** — `/metrics` includes `service`, `uptime_seconds`, `requests` and `latency_ms` for the last five minutes.

## Submit and reconcile an order

Use `GET /trade-action/instruments/term-schemas` to build a ticket. It lists available instruments,
contract fields and curves. Preview with `POST /pricing/price` using a symbol or model terms,
provider, side and quantity. Pass `expected_market_revisions` to check the inputs.
A mismatch returns 409. Refresh the preview before submitting.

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

## Market Data

- **Discover** — `GET /market-data/providers` and `GET /market-data/symbols/search?q=…`.
- **Watch** — GET or POST `/market-data/watchlist`. Remove a source with `DELETE /market-data/watchlist/<symbol>?provider=…`.
- **Read** — `GET /market-data/snapshot`. Request a refresh with `POST /market-data/refresh?symbol=EURUSD&provider=TWELVE_DATA`. The symbol is required.
- **Curves** — GET `/market-data/curves`, `/market-data/curves/<provider>` or `/market-data/curves/<provider>/<name>/<date>`.

### Quote and bar history

`GET /market-data/quotes/<provider>/<symbol>/history` accepts either `limit` (1–200, default 60)
or `from` (an ISO timestamp within 5,000 minutes, URL-encode any plus sign). It returns stored
quotes, newest first, with `truncated` when the range holds more than 5,000 rows. Missing minutes
can reflect market closures.

`GET /market-data/capabilities` gives `ticks` and `bar_intervals` in seconds by provider.
Finnhub supplies ticks. Twelve Data serves 60, 300, 900, 3,600 and 86,400 second bars.

`GET /market-data/bars/<provider>/<symbol>/history?interval_seconds=…&limit=…&max_missing=…`

- **Bars** — oldest first, `limit` 1–5,000 (default 300). Each has `start_time`, `end_time`,
  `open`, `high`, `low`, `close` and `received_at`.
- **Timing** — `last_close` is the latest stored end. `expected_close` follows the provider’s
  grid. An AAPL hour starts at half past the hour. Equity days end at exchange midnight.
  FX and commodity days start at 07:00 Sydney time.
- **Status** — `market_open` can be null. Check `error` and `freshness` together.

| Freshness | Meaning |
| --- | --- |
| `FRESH` | Stored bars are within `max_missing` of the expected close (default 0). |
| `STALE` | More bars are missing and the provider request failed or was refused. |
| `MARKET_CLOSED` | More bars are missing and the provider reports a closed market. |
| `UNCONFIRMED` | More bars are missing and the provider supplied no newer bar. |

Market Data can request bars for one credit if the stored history is short, the gap
exceeds `max_missing` or the market is closed. While open, missing bars allow another
request after 30 seconds. While closed, requests stop once a fetch adds no newer bar.
Normal Twelve Data polls also store one-minute bars.

Expect 400 for invalid numbers or limits, 404 for an unknown provider, 409 for an
unsupported interval or unwatched pair, and 503 for provider failure without stored bars.

## Pricing

- **Preview** — `POST /pricing/price` with [ticket inputs](#submit-and-reconcile-an-order).
- **Active positions** — `GET /pricing/valuations` or `GET /pricing/valuations/<trade_id>`. A retired ID returns 404.
- **Risk** — `GET /pricing/book-risk`.
- **Curve** — `GET /pricing/curves/<name>/at?maturity_years=5`. Up to 50 years, with optional `payments_per_year` (1–12) or `index_tenor` (`3M` or `6M`).

On a trade valuation, `fair_value` is the full position value and `quoted_price` follows
the instrument's display convention. Pricing also publishes the full amount as `market_value`.
Blotter exposes `latest_valuation.fair_value`. After a close, wait for `valuation_payload.final`
and read `realized_pnl` for the gain or loss. The price used to calculate P&L is in
`valuation_payload.current_price` or `valuation_payload.close_price`.

The gateway returns the original quote or valuation status and its `stale_at` deadline.
Check both before displaying a live price. A quiet stream can pass the deadline without
another event. A position with missing marks remains `PENDING` and reports `unvalued`.

## Books

- GET `/books/books` or `/books/books/<book_id>`.
- POST `/books/books` with `name` (up to 60 characters), `expected_asset_class` and optional `description` (up to 200). Success returns 201.
- PUT `/books/books/<book_id>` to edit fields. DELETE at the same path deactivates the book.
- Invalid input returns 400. A missing book returns 404. A duplicate name returns 409.
  Active trades also cause 409 on deactivation or asset class change.

## Blotter

- **Totals** — `GET /blotter/books/summary?currency=PLN` requests converted P&L.
- **Lists** — `GET /blotter/trades` returns a page. `GET /blotter/trades/overview` adds global book counts.
- **Detail** — `GET /blotter/trades/<trade_id>` includes the latest valuation. Append `/valuations` or `/audit-logs` for up to 100 recent records each.

Both lists accept `status` (`ACTIVE` or `CLOSED`), `book_id`, `asset_class`, `symbol`,
`limit` (1–500, default 100) and `offset`.

`client_request_id` matches the **opening** order exactly. For a strategy this is the
opening signal ID. Use order status for closes, moves and rejections.

- Supply one key or up to 500 comma-separated keys. An empty value or too many keys returns 400.
- URL length limits a request to roughly 100 UUID-sized keys. A comma inside a key prevents matching.
- The UI loads 250 rows per lifecycle page and filters loaded rows by book, asset and text.

## Monitoring

- `GET /monitoring/status` lists each service and `postgres` with `status`, `p95_ms`,
  `last_checked` and, when available, `response_time_ms`, `error`, `reason` and `metrics_error`.
- `GET /monitoring/audits` filters by `correlation_id`, `entity_id`, `since`, `severity`,
  `service`, `event_type` and `limit`.
- `GET /monitoring/logs` accepts `service`, `level`, `q` and `limit`.

An `UP` service becomes `DEGRADED` above `DEGRADED_P95_MS` (HTTP, default 1,000 ms)
or `DEGRADED_SIGNAL_P95_MS` (signals, default 10 ms). The `reason` identifies exceeded
thresholds. A `signals` metrics section also supplies `stream` and `signal_p95_ms`
(converted from microseconds, null without samples).

## Strategies

[Configure](#configure-a-strategy) · [State](#strategy-state) · [Bars](#bars-and-preview) · [Replay](#replay) · [Signals](#signal-history) · [Metrics](#strategy-health-and-metrics)

### Configure a strategy

`GET /strategy/catalog` lists supported types and parameters.

`GET /strategy/intervals` lists each provider’s bars and supported quote intervals.

- **Tick mode** — interval 0 makes each quote a bar.
- **Timed quotes** — 60, 300 or 900 seconds. Group by `floor(provider_timestamp / interval)`.
  The first quote of a later interval closes the bar. Gaps produce no empty bars.
- **Price** — use `last` or the bid–ask midpoint. Ignore unusable prices and repeated or older timestamps.

`POST /strategy/strategies` persists the configuration and returns 201 with the current
state. Loading history can continue after the response.

| Field | Values |
|---|---|
| `type`, `params` | Catalog type and optional parameters. Missing parameters use catalog defaults. |
| `market_data_provider`, `symbol` | A watched pair on `FINNHUB` or `TWELVE_DATA`. Optional `asset_class` must match the watchlist. |
| `bar_interval_seconds` | A supported interval. Defaults to 60. |
| `execution_mode` | `PAPER` (default) produces signals. `LIVE` also buys on entry to `LONG` and closes on `LONG` to `FLAT`. |
| `book_id` | Active, compatible book for `LIVE`. Ignored and stored empty for `PAPER`. |
| `quantity` | 1–1,000,000 units for `LIVE`, whole for `EQUITY`. Ignored and stored empty for `PAPER`. |

- **400** — invalid type, parameters, interval or execution mode. `LIVE` requires a valid quantity and the UUID of an active, compatible book.
- **409** — the pair is missing from this provider’s watchlist.
- **503** — a dependency is unavailable or the runner is busy.

`LIVE` uses `POST /trade-action/trade-actions`. Opens set `source` to `STRATEGY_SERVICE`.
The signal ID becomes `client_request_id` and the bar close becomes `client_seen_price`.
Check execution via order status or trade events. Strategy records `TRADE_ACTION_SENT`,
`TRADE_ACTION_FAILED` and `POSITION_MISMATCH` audits.

### Update or delete

`PUT /strategy/strategies/<id>` takes exactly one field and returns 200 with the state.

| Body | Effect |
|---|---|
| `{"status": "PAUSED"}` | Keep processing bars. Skip signal publication, signal storage and orders. Audit `STRATEGY_PAUSED`. |
| `{"status": "ACTIVE"}` | Resume on the next state change. Skip missed transitions. Audit `STRATEGY_RESUMED`. |
| `{"params": {...}}` | Replaces the parameters, validated and defaulted as on creation. The strategy replays quietly from its anchor with the new parameters, without signals or orders. Audit `STRATEGY_UPDATED` with `old_params` and `new_params`. |

- Pausing a paused strategy or resuming an active one changes nothing, writes no audit and
  returns 200.
- A paused strategy stays paused after a restart.
- Invalid requests return 400, an unknown strategy 404 and database or runner unavailability 503.

`DELETE /strategy/strategies/<id>` marks the strategy `DELETED`. Removing the last
strategy on a series deletes its stored bars. Open trades stay open. Pause, parameter
replay and stale periods can suppress a transition. A later close without a matching
open trade produces a `POSITION_MISMATCH` audit.

### Strategy state

GET `/strategy/strategies/<id>` returns the configuration. DELETE returns the last
configuration before removal.

- **Identity** — `strategy_id`, `type`, `params`, `created_at` and `status` (`ACTIVE` or `PAUSED`).
- **Series** — `symbol`, `market_data_provider`, `asset_class` and `bar_interval_seconds`.
- **Orders** — `execution_mode`, `book_id` and `quantity` (decimal string when present).

`GET /strategy/strategies` and `GET /strategy/strategies/<id>/state` include the fields
below, as do creation and update responses.

- **Signal** — `state` (`WAIT`, `FLAT` or `LONG`), `reason` and `indicators`.
- **Position** — `position` (`FLAT` or `LONG`) and `position_since`, the starting bar time.
  Before the first position this is the oldest held bar, or null without bars.
- **Progress** — `warmup` (`required_bars`, `bars_seen`, `ready`, `source`), `last_bar_time` and `last_price`.
- **Data** — `data_kind` (provider `BARS` or aggregated `QUOTES`), `data_status`, `market_closed`,
  `last_data_time` (provider time or bar end), `last_data_received_at`, `last_data_age_seconds` and `last_error`.

The signal continues from the warm-up history. The position opens only on a change to `LONG` on
a bar closed after `created_at`.

| `data_status` | Visible behavior |
| --- | --- |
| `LOADING` | History is loading. Stream observations wait. |
| `LIVE` | The latest snapshot or stream observation passes freshness checks. A closed market can still be live with `market_closed: true`. |
| `STALE` | Missing or expired data. Responses show `WAIT` and `STALE_DATA`. Indicators and simulated positions keep updating. Orders stop and open trades remain open. |

### Bars and preview

`GET /strategy/strategies/<id>/bars?limit=…` returns closed bars (1–300, default 300).
Each has `bar_time`, `end_time`, `open`, `high`, `low`, `close`, `quotes`, `source`,
`complete: true` and the resulting `indicators`, `state` and `reason`. The separate
`open_bar` has `complete: false` or is null, including for provider bars. The runner builds
the response on request: an invalid limit returns 400, an unknown strategy 404 and a runner that
does not answer within 5 seconds 503.

- `historical_simulation` — `signals` and `summary` on the bars that ended by `created_at` (null
  until the warm-up ends). A signal has `entry_time`, `entry_price`, `entry_reason`, `exit_time`,
  `exit_price`, `exit_reason`, `bars`, `return` as a fraction and `status`. The `status` is
  `CLOSED`, or `UNFINISHED` when the signal is still `LONG` at the last bar. An `UNFINISHED`
  signal is marked at that bar's close and left out of `closed`, `wins` and `hit_rate`. The
  summary also has `signals`, `strategy_return`, `buy_and_hold_return`, `long_bars`, `bars`,
  `from` and `to`, counted from the first ready bar.
- `since_start` — `started_at`, `positions` (the same fields as a signal, with `status` `OPEN` or
  `CLOSED`) and a summary. The summary has `bars` closed since start, `signals`, `closed`, `wins`,
  `hit_rate`, `strategy_return`, and `buy_and_hold_return` from the last close before start.

`POST /strategy/strategies/preview` takes the creation body and creates nothing. It returns 200
with `asset_class`, `state`, `reason`, `warmup` (without `source`), `data_kind`, `bars` and
`historical_simulation` over all those bars. Its errors are the
same 400, 409 and 503 as creation. A preview accepts provider bars that are one bar behind, so
changing parameters reads the stored bars.

### Replay

- `POST /strategy/replay` takes `type`, optional `params` and consecutive closes in `prices`.
- `POST /strategy/strategies/<id>/replay` takes `{"prices": [...]}` and uses the saved type and parameters.

Both run a fresh instance outside the runner, without storing data or publishing signals.
A successful response returns 200.

| Field | Value |
|---|---|
| `states` | The state after each price, as many as `prices`. |
| `changes` | How often the state changed, counted from `WAIT` before the first price, so the end of the warm-up counts. |
| `ready_from` | The index of the first state that is not `WAIT`, or null when the prices never complete the warm-up. |
| `elapsed_us` | The time of the loop over the prices, in microseconds. |

- **400** — invalid JSON object, type, parameters or prices. Send 1–1,000,000 finite positive numbers. Strings and booleans are invalid.
- **404** — unknown strategy.
- **413** — service limit of 32 MiB. The gateway limits bodies to 1 MB.

### Signal history

- `GET /strategy/signals` returns stored changes newest bar first. Filter by `strategy_id`,
  `symbol` and `limit` (1–1,000, default 100). Invalid ID or limit returns 400. Database failure returns 503.
- `GET /strategy/signals/latest` returns the last signal in memory per running strategy.
  Restart clears this view until the next event.
- Stored records omit `type` and `bar_interval_seconds` from [signal events](#signal-events).
  They add `trade_client_request_id`, equal to `signal_id` if handed to the order worker, otherwise null.

### Strategy health and metrics

`GET /strategy/health` reports the market connection and two queues.

- `strategy_writer` — `depth`, `written`, `batches`, `replaced`, `dropped` and `failed_items` for background persistence.
- `strategy_orders` — `depth` waiting, `sent` accepted by Trade Action, `failed` unaccepted and `dropped` due to a full queue.

`GET /strategy/metrics` adds `signals`. Timing starts at stream receipt (`t0`),
passes through strategy updates (`t1`) and ends just before signal publication (`t2`).
Both timing metrics report `p50`, `p95`, `p99` and `max` in microseconds over the
latest eligible stream signals. Values are null without samples.

| Field | Value |
|---|---|
| `observations_received` | Market Data stream events read as quotes or bars since start. |
| `observations_rejected` | Rejected observations per series. One observation can count twice. |
| `bars_closed` | Bars that closed on a series from the stream or Market Data's history, not stored bars replayed. |
| `signals_emitted` | Published state changes excluding `STALE_DATA` warnings. |
| `strategies_active` | Running strategies that are not paused. |
| `latency_us` | Stream receipt to signal (`t0` to `t2`). Excludes observations held during a history load. |
| `strategy_update_us` | Stream receipt to completion of all strategy updates for the bar (`t0` to `t1`). |
| `window` | Sample limit from `STRATEGY_METRICS_WINDOW` (default 10,000). |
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

Only the trade stream supports replay. Slow subscribers can be disconnected when
their buffer fills. The browser refreshes trades and checks pending orders on reconnect.

### Market events

Every event carries `stream_id` and `event_id`. `market_bar` reports one closed
Twelve Data minute with `provider`, `symbol`, `interval_seconds` (60), `start_time`,
`end_time`, `open`, `high`, `low`, `close`, `received_at`, `event_time`,
`stale_after_seconds`, `closed_stale_after_seconds` and `market_open`.
The close also supplies the pair’s `market_tick`.

### Signal events

`signal_update` reports a state change on a closed bar after warm-up. Pauses,
historical replay and stale data suppress normal transitions.

| Fields | Meaning |
| --- | --- |
| `signal_id`, `strategy_id`, `type` | UUIDv5 of strategy and bar time, owning strategy and model |
| `symbol`, `market_data_provider`, `bar_interval_seconds` | Series |
| `bar_time`, `price`, `indicators` | Bar start, close and indicator values |
| `previous_state`, `state`, `reason` | Transition and trigger |
| `quote_received_at`, `emitted_at`, `latency_us` | Receipt of the event or history response, emission time and elapsed microseconds on the monotonic clock |

**Stale warning.** A warmed, active strategy with a bar emits one `WAIT` with
`STALE_DATA` when freshness information confirms a new stale period. Adding, resuming
or warming a strategy during that period does not repeat the warning.

- `previous_state` retains the internal signal. Bar fields use the last closed bar.
- The UUIDv5 input adds `STALE_DATA` to the bar time. `quote_received_at` uses Market Data’s
  last receipt time. Latency starts at the once-per-second freshness check.
- The warning appears in `/strategy/signals/latest` until replaced. It creates no stored
  signal or order. Recovery alone emits no event.
