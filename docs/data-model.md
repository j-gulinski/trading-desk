# Data model

PostgreSQL holds sixteen tables, defined in [`models.py`](../libs/desk-domain/src/desk_domain/models.py)
and created by [migrations](#migrations). The diagram shows keys. See [other columns](#other-columns) for the remaining fields.

```mermaid
erDiagram
    books ||--o{ trades : "book_id"
    instruments ||--o{ trades : "instrument_id"
    instruments |o--o{ instruments : "underlying_instrument_id"
    instruments ||--o| watchlist_items : "instrument_id"
    trades ||--o{ valuations : "trade_id"
    market_data_snapshots |o--o{ trades : "entry_snapshot_id, close_snapshot_id"
    market_data_snapshots |o--o{ market_data_spot_prices : "latest_snapshot_id"
    market_data_curves ||--o{ market_data_curve_points : "curve_id"
    books |o--o{ strategies : "book_id"
    strategies ||--o{ strategy_signals : "strategy_id"
    books {
        uuid book_id PK
        text name UK
    }
    instruments {
        uuid instrument_id PK
        text symbol UK
        uuid underlying_instrument_id FK
    }
    trades {
        uuid trade_id PK
        uuid book_id FK
        uuid instrument_id FK
        uuid entry_snapshot_id FK
        uuid close_snapshot_id FK
        text client_request_id UK
    }
    valuations {
        uuid valuation_id PK
        uuid trade_id FK
    }
    watchlist_items {
        uuid instrument_id PK, FK
    }
    market_data_spot_prices {
        uuid market_data_id PK
        text provider UK
        text symbol UK
        uuid latest_snapshot_id FK
    }
    market_data_snapshots {
        uuid snapshot_id PK
    }
    market_data_bars {
        text provider PK
        text symbol PK
        int interval_seconds PK
        timestamptz start_time PK
    }
    market_data_curves {
        uuid curve_id PK
        text provider UK
        text curve_name UK
        date as_of_date UK
    }
    market_data_curve_points {
        uuid curve_point_id PK
        uuid curve_id FK, UK
        text tenor_label UK
    }
    provider_request_ledgers {
        text provider PK
        date usage_date PK
    }
    audit_logs {
        uuid audit_id PK
    }
    trade_events {
        bigint event_id PK
    }
    strategies {
        uuid strategy_id PK
        uuid book_id FK
        text open_order_id
    }
    strategy_signals {
        uuid signal_id PK
        uuid strategy_id FK
    }
    strategy_bars {
        uuid bar_id PK
        text market_data_provider UK
        text symbol UK
        int interval_seconds UK
        timestamptz bar_time UK
    }
```

Unique keys over several columns: `(provider, symbol)` on the quote board,
`(provider, curve_name, as_of_date)` on curves, `(curve_id, tenor_label)` on curve points and
`(market_data_provider, symbol, interval_seconds, bar_time)` on strategy bars.
A foreign key without an `ondelete` rule has PostgreSQL's default, `NO ACTION`.

## Writers and readers

A request writes synchronously. Trade Action's order worker runs after intake. Background writers may lag publication.

| Table | Written by | Write path | Read by |
|---|---|---|---|
| `books` | Books | request | Books, Blotter, Trade Action, Pricing |
| `instruments` | Market Data (watchlist), Trade Action (model contracts) | request; order worker | Market Data, Trade Action, Pricing, Blotter |
| `trades` | Trade Action; Pricing sets `valuation_finalized` | order worker; Pricing's trade-stream thread | Blotter, Pricing, Books, Market Data, Trade Action |
| `valuations` | Pricing | background (live rows); trade-stream thread (terminal row) | Blotter, Pricing (realized totals) |
| `watchlist_items` | Market Data | request | Market Data, Trade Action, Pricing |
| `market_data_spot_prices` | Market Data | background (`quote-writer`) | Market Data, Trade Action, Blotter (foreign exchange rates) |
| `market_data_snapshots` | Market Data | background (`quote-writer`) | Market Data, Trade Action |
| `market_data_bars` | Market Data | request (bar history) | Market Data |
| `market_data_curves`, `market_data_curve_points` | Market Data | provider poll thread, before publication | Market Data, Trade Action, Pricing (`POST /price`) |
| `provider_request_ledgers` | Market Data | background (`ledger-writer`) | Market Data at startup |
| `audit_logs` | all seven services | request or order worker; background audit writers (Strategy: `strategy-writer`); provider poll thread (`CURVE_SET_WRITTEN`, in the curve transaction) | Monitoring, Blotter |
| `trade_events` | Trade Action, Books | order worker; request (book rename) | Trade Action, Pricing |
| `strategies` | Strategy; the writer sets `anchor_bar_time`; Strategy's order worker sets `open_order_id` | request; background (`strategy-writer`); Strategy's `order-worker` thread | Strategy at startup; Strategy's order worker |
| `strategy_signals`, `strategy_bars` | Strategy | background (`strategy-writer`); request deletes a series' bars | Strategy |

## Tables

- `books`: Trading books with a unique `name`. `DELETE /books/<book_id>` sets `is_active` to
  false and is refused while the book has active trades. A rename appends `book_updated` to
  `trade_events` in the same transaction.
- `instruments`: A tradeable symbol (unique) with contract `terms`; an option points at its underlying
  (`ON DELETE RESTRICT`). Trade Action inserts model contracts (bonds, swaps, options) in the order
  transaction. No code sets `retired_at`; checks refuse a retired row. Indexed on `asset_class`, `underlying_instrument_id`.
- `trades`: Inserted by the order worker with its audit entry and outcome event. The unique
  `client_request_id` (`uq_trades_client_request_id`) opens at most one trade per key; `instrument_id`
  is `ON DELETE RESTRICT`. A close updates the row. Indexed on `status`, `book_id`, `instrument_id`.
- `valuations`: Value and profit and loss (P&L) at `valuation_time`. The `valuation-writer` stores at most one live row
  per trade per `VALUATION_WRITE_INTERVAL_SECONDS` (default 60), only while the trade is active in the
  book it was valued in; the terminal row follows `trade_closed`. Indexed on `(trade_id, valuation_time)`.
- `watchlist_items`: Which quote providers serve an instrument (`ON DELETE RESTRICT`). Removal deletes
  this row only and is refused while an active trade depends on that source.
- `market_data_spot_prices`: The quote board: the last accepted quote per provider and symbol. The
  `quote-writer` writes it in batches targeting a 250 ms interval and deletes rows of pairs no longer served.
- `market_data_snapshots`: Observations per pair, inserted before the board row points at it.
  The `quote-writer` keeps one pending write per pair, so an observation replaced before a flush
  gets no snapshot row. A daily sweep deletes snapshots older than `SNAPSHOT_RETENTION_DAYS` (default 90)
  that no trade or board row references. Indexed on `(provider, symbol, received_at)`.
- `market_data_bars`: Closed provider bars, one row per provider, symbol, interval and bar start
  on the provider's grid. A bar history request stores what it fetches; a bar fetched again
  overwrites the stored values. Nothing deletes old bars.
- `market_data_curves`, `market_data_curve_points`: One curve set per provider, curve and
  `as_of_date`; points go with their set (`ON DELETE CASCADE`). The ECB, FRED and EIOPA poll
  threads store a set before publishing it. Startup deletes sets whose curve left the catalogue.
- `provider_request_ledgers`: Requests and credits per provider and UTC day. Market Data counts
  in memory, seeds the counts from here at startup and periodically writes absolute totals.
- `audit_logs`: Trade Action, Books, the Market Data watchlist and curve writes and Strategy's
  create and delete add entries in their own transaction; provider status, Pricing, Blotter,
  Monitoring and the rest of Strategy's entries go through audit writers. Indexed on `entity_id`, and on `created_at` for `WARNING`, `ERROR` and `CRITICAL`.
- `trade_events`: Committed trade facts. `event_id` is `GENERATED ALWAYS AS IDENTITY`; writers hold an
  advisory lock from insert to commit, so ids become visible in commit order ([ordering](architecture.md#2-commands-and-committed-outcomes)).
  A partial index on `client_request_id` serves the order status read.
- `strategies`: One row per strategy, inserted with its `STRATEGY_CREATED` audit before the
  strategy runs. `data_kind` is `BARS` or `QUOTES`. `execution_mode` is `PAPER` or `LIVE`; a
  `LIVE` strategy has the `book_id` and `quantity` it trades, a `PAPER` one has neither. These
  three never change. `open_order_id` is the `client_request_id` of the order that opened the
  strategy's trade. Strategy's order worker sets it before it sends the open. It clears it when
  Trade Action refuses the open (400), when Trade Action accepts a close, and when a close finds
  the open order `REJECTED` or unknown to Trade Action. `status` is `ACTIVE`, `PAUSED` or `DELETED`; a delete keeps the row. `params` change with
  a `STRATEGY_UPDATED` audit in the same transaction; pause and resume write `STRATEGY_PAUSED`
  and `STRATEGY_RESUMED`.
  `anchor_bar_time` is the anchor, the first bar the strategy counted from. A restart replays the
  series' stored bars from there. The writer sets it once, only while it is empty. A partial
  index on provider, symbol and interval covers rows that are not deleted.
- `strategy_signals`: Each published `signal_update`. `signal_id` is a UUIDv5 of the strategy and
  the bar start, so writing a signal again changes nothing. `trade_client_request_id` is the
  `signal_id` when the signal handed an order to Strategy's order worker, else empty. Indexed on
  `(strategy_id, bar_time)` and `(symbol, bar_time)`.
- `strategy_bars`: Every closed bar that entered a strategy series, from history or the stream.
  A bar already stored is left as it is. Deleting the last strategy of a series deletes the
  series' bars in the same transaction.

## Other columns

| Table | Columns not shown in the diagram |
|---|---|
| `books` | `description`, `expected_asset_class`, `is_active`, `created_at`, `updated_at` |
| `instruments` | `name`, `asset_class`, `currency`, `market`, `terms`, `retired_at`, `created_at` |
| `trades` | `side`, `quantity`, `trade_price`, `trade_currency`, `status`, `opened_at`, `closed_at`, `close_price`, `close_price_timestamp`, `close_reason`, `source`, `valuation_finalized`, `market_data_provider`, `entry_price_timestamp`, `client_seen_price`, `created_by_service`, `metadata`, `created_at`, `updated_at` |
| `valuations` | `valuation_time`, `fair_value`, `unrealized_pnl`, `realized_pnl`, `total_pnl`, `currency`, `market_data_provider`, `market_data_timestamp`, `valuation_payload`, `created_at` |
| `watchlist_items` | `providers`, `created_at` |
| `market_data_spot_prices` | `asset_class`, `currency`, `bid`, `ask`, `last`, `mid`, `price_basis`, `quote_grade`, `previous_close`, `provider_timestamp`, `received_at`, `stale_after_seconds`, `closed_stale_after_seconds`, `market_open`, `created_at` |
| `market_data_snapshots` | `provider`, `symbol`, `asset_class`, `currency`, `bid`, `ask`, `last`, `mid`, `price_basis`, `quote_grade`, `provider_timestamp`, `received_at`, `created_at`, `raw_payload` |
| `market_data_bars` | `end_time`, `open`, `high`, `low`, `close`, `received_at` |
| `market_data_curves` | `curve_basis`, `currency`, `index_tenor`, `received_at`, `created_at`, `raw_payload` |
| `market_data_curve_points` | `tenor_years`, `rate`, `source_series`, `source_as_of`, `created_at` |
| `provider_request_ledgers` | `requests`, `credits`, `updated_at` |
| `audit_logs` | `service_name`, `event_type`, `entity_type`, `entity_id`, `correlation_id`, `severity`, `message`, `payload`, `created_at` |
| `trade_events` | `event_type`, `client_request_id`, `payload`, `created_at` |
| `strategies` | `type`, `symbol`, `asset_class`, `market_data_provider`, `params`, `bar_interval_seconds`, `data_kind`, `quantity`, `execution_mode`, `status`, `anchor_bar_time`, `created_at`, `updated_at` |
| `strategy_signals` | `symbol`, `market_data_provider`, `bar_time`, `price`, `previous_state`, `state`, `reason`, `indicators`, `latency_us`, `quote_received_at`, `emitted_at`, `trade_client_request_id`, `created_at` |
| `strategy_bars` | `end_time`, `open`, `high`, `low`, `close`, `quotes_count`, `created_at` |

## Migrations

`db/versions/0001_baseline.py` creates the schema; `db/versions/0002_trade_events.py` adds `trade_events`
and names the unique constraint on `trades.client_request_id`; `db/versions/0003_market_data_bars.py`
adds `market_data_bars`; `db/versions/0004_strategies.py` adds `strategies`, `strategy_signals`
and `strategy_bars`; `db/versions/0005_strategy_open_order.py` adds `strategies.open_order_id`.
The `db-migrations` Compose service runs `alembic upgrade head` before the services start; in
an empty database this creates the schema.
Revision 0002 does not backfill events for older trades. Use a fresh database for a reproducible demo.
