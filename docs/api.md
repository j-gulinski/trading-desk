# Gateway contracts

Paths below start at `http://127.0.0.1:3000/api`. Use JSON bodies, UUIDs for entity IDs,
timestamps with a UTC offset and decimal strings for prices and amounts. Errors carry `error`.
Every service has `/health/live`, `/health/ready` (also `/health`) and `/metrics`.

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
| `/strategy` | GET `/catalog`, `/intervals`, GET or POST `/strategies`, POST `/strategies/preview`, GET or DELETE `/strategies/<id>`, GET `/strategies/<id>/state` and `/strategies/<id>/bars?limit=…` (1–300, default 300). |

On a trade valuation, `fair_value` is the full position value and `quoted_price` follows
the instrument's display convention. Pricing also publishes the full amount as `market_value`.
Blotter exposes `latest_valuation.fair_value`. After a close, wait for `valuation_payload.final`
and read `realized_pnl` for the gain or loss. The price used to calculate P&L is in
`valuation_payload.current_price` or `valuation_payload.close_price`.

The gateway returns the original quote or valuation status and its `stale_at` deadline.
Check both before displaying a live price. A quiet stream can pass the deadline without
another event. A position with missing marks remains `PENDING` and reports `unvalued`.

Both trade lists take `status=ACTIVE` or `CLOSED`, `book_id`, `asset_class`, `symbol`,
`limit` (1–500, default 100), `offset` and exact `client_request_id`. This last key identifies
the **opening** order. Use order status for closes, moves and rejections. The UI requests
250 rows at a time by lifecycle. Its book, asset and text filters work on loaded rows.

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

### Strategies

`GET /strategy/intervals` lists the bar intervals a strategy can use with each provider: the
provider's own bars and, when it sends ticks, tick, 60, 300 and 900 seconds built from quotes.
A quote falls in the bar `floor(provider_timestamp / interval)`, and the first quote of a later
interval closes that bar. The price is `last`, or the bid–ask midpoint when `last` is missing.
Interval 0 makes every quote a bar. Gaps create no empty bars. An observation without a usable
price, or whose time repeats or goes back, is rejected; the log counts rejections by reason.

`POST /strategy/strategies` takes `type`, `market_data_provider` (`FINNHUB` or `TWELVE_DATA`),
`symbol`, optional `params` and optional `bar_interval_seconds` (default 60, one of that
provider's intervals). Missing parameters take the catalog defaults. The asset class comes from
the watchlist; a supplied `asset_class` must match it. Creation returns 201 with the strategy
state, even while the bars are still loading. An invalid type, parameter or interval returns 400,
a pair not on that provider's watchlist 409, and 503 when Market Data does not answer or the
runner is busy.

GET and DELETE `/strategy/strategies/<id>` return the configuration: `strategy_id`, `type`,
`params`, `symbol`, `market_data_provider`, `asset_class`, `bar_interval_seconds`, `status` and
`created_at`. The state (from `/state`, the list and creation) adds `state` (the signal: `WAIT`,
`FLAT` or `LONG`), `position` (`FLAT` or `LONG`), `reason`, `indicators`, `warmup`
(`required_bars`, `bars_seen`, `ready`, `source`), `last_bar_time`, `last_price`, `data_kind`
(`BARS` from the provider or `QUOTES` built into bars), `data_status` (`CATCHING_UP` or
`HISTORY`), `data_freshness` (the `freshness` of the last bar history, null for quotes),
`last_data_time` (provider time of the newest quote or bar end), `last_data_received_at`,
`last_data_age_seconds` and `last_error`. The signal continues from the warm-up history; the
position opens only on a change to `LONG` on a bar closed after `created_at`.

`/strategy/strategies/<id>/bars` returns closed bars, each with `bar_time`, `end_time`, `open`,
`high`, `low`, `close`, `quotes`, `source`, `complete: true` and the `indicators`, `state` and
`reason` after that bar. `open_bar` is the bar still being built, with `complete: false`, or null
when none is (always for provider bars). The response also has:

- `historical_simulation`: `signals` and `summary` on the bars closed before `created_at`, fixed
  at warm-up (null until then). A signal has `entry_time`, `entry_price`, `entry_reason`,
  `exit_time`, `exit_price`, `exit_reason`, `bars`, `return` as a fraction and `status`: `CLOSED`,
  or `UNFINISHED` when still `LONG` at the last bar, marked at its close and left out of `closed`,
  `wins` and `hit_rate`. The summary also has `signals`, `strategy_return`,
  `buy_and_hold_return`, `long_bars`, `bars`, `from` and `to`, counted from the first ready bar.
- `since_start`: `started_at`, `positions` (the same fields, `status` `OPEN` or `CLOSED`) and a
  summary with `bars` closed since start, `signals`, `closed`, `wins`, `hit_rate`,
  `strategy_return` and `buy_and_hold_return` from the last close before start.

`POST /strategy/strategies/preview` takes the creation body and creates nothing. It returns 200
with `asset_class`, `state`, `reason`, `warmup` (without `source`), `data_kind`,
`data_freshness`, `bars` and `historical_simulation` on all of them, or the same 400, 409 and 503
as creation. A preview accepts provider bars one bar behind, so changing parameters reads the
stored bars.

## Server-sent events

| GET | Events | Reconnect |
|---|---|---|
| `/market-data/stream` | `market_tick`, `curve_tick`, `market_remove` | Subscribe first, buffer, then GET the snapshot. Keep later event IDs in the same `stream_id`. Reseed after a producer restart. |
| `/trade-action/trade-stream` | `trade_opened`, `trade_closed`, `trades_reassigned`, `trade_action_rejected`, `book_updated` | Supply `Last-Event-ID` or `?after=` for committed events after that ID, followed by live updates. Without an offset the stream is live only. |
| `/pricing/valuation-stream` | `valuation_update`, `book_risk_update` | Reload active valuations and risk. Merge by valuation time. A final wins over any live update. Retrieve missed finals from Blotter. |
| `/monitoring/logs/stream` | `run`, `log_line` | Reload recent logs. |

The browser refreshes trades on reconnect and checks pending orders by key. Only the trade
stream supports replay. Slow subscribers can be disconnected when their buffer fills.
