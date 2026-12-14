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
| `/market-data` | GET `/providers`, `/symbols/search?q=…`, `/snapshot`, `/curves`, `/curves/<provider>`, `/curves/<provider>/<name>/<date>` |
| `/market-data` | GET or POST `/watchlist`, DELETE `/watchlist/<symbol>?provider=…`, POST `/refresh?symbol=EURUSD&provider=TWELVE_DATA`. Refresh requires a symbol. |
| `/pricing` | GET `/valuations` and `/valuations/<trade_id>` for current active valuations only. A retired ID returns 404. GET `/book-risk` and `/curves/<name>/at?maturity_years=5`. Curve previews use ticket limits (up to 50 years, optional `payments_per_year` from 1 to 12 or `index_tenor` of 3M or 6M). |
| `/books` | GET or POST `/books`, GET, PUT or DELETE `/books/<book_id>`. Supply `name` and `expected_asset_class` on creation. Deactivation requires an empty active book. |
| `/blotter` | GET `/books/summary?currency=PLN` for converted P&L, `/trades` for a page or `/trades/overview` for a page plus global book counts. |
| `/blotter` | GET `/trades/<trade_id>` with its latest valuation, `/trades/<trade_id>/valuations` and `/trades/<trade_id>/audit-logs` for up to 100 recent records each. |
| `/monitoring` | GET `/status`, `/audits?correlation_id=…`, `/logs?service=…` |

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
or `from` (an ISO timestamp within 5,000 minutes, URL-encode any plus sign). Range reads can
backfill earlier minute bars for a watched Twelve Data symbol and consume credits. Inspect
`backfill` and `truncated`. Rows are newest first. Missing minutes can reflect market closures.

## Server-sent events

| GET | Events | Reconnect |
|---|---|---|
| `/market-data/stream` | `market_tick`, `curve_tick`, `market_remove` | Subscribe first, buffer, then GET the snapshot. Keep later event IDs in the same `stream_id`. Reseed after a producer restart. |
| `/trade-action/trade-stream` | `trade_opened`, `trade_closed`, `trades_reassigned`, `trade_action_rejected`, `book_updated` | Supply `Last-Event-ID` or `?after=` for committed events after that ID, followed by live updates. Without an offset the stream is live only. |
| `/pricing/valuation-stream` | `valuation_update`, `book_risk_update` | Reload active valuations and risk. Merge by valuation time. A final wins over any live update. Retrieve missed finals from Blotter. |
| `/monitoring/logs/stream` | `run`, `log_line` | Reload recent logs. |

The browser refreshes trades on reconnect and checks pending orders by key. Only the trade
stream supports replay. Slow subscribers can be disconnected when their buffer fills.
