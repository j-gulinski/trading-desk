# Data model

PostgreSQL holds 16 tables. The [ORM](../libs/desk-domain/src/desk_domain/models.py)
defines the columns. [Migrations](#migrations) create the schema.

## Writers and readers

| Owner | Writes | Who needs the result |
| --- | --- | --- |
| Books | Book metadata and rename events | Trade Action checks eligibility. Pricing updates names. |
| Market Data | Watchlist instruments, quotes, bars, curves and provider usage | Trade Action checks prices. Pricing reads curves. Blotter converts currencies. Strategy requests history over HTTP. |
| Trade Action | Model instruments, trades and order outcomes | Pricing follows trade events. Blotter reads the ledger. Books and Market Data check for active trades. |
| Pricing | Valuations and the trade’s finalization flag | Blotter reads history and realized P&L. Pricing reloads realized totals. |
| Strategy | Configuration, bars, signals and opening request IDs | Strategy rebuilds state and its order worker checks positions. |
| All services | Business audits | Monitoring and Blotter show the audit trail. |

## Keys and relationships

[Ledger](#trade-ledger) · [Market history](#market-history) · [Curves](#curves-and-usage) · [Strategy](#strategy-state) · [Other columns](#other-columns)

Repeated `UK` labels on a table form one composite key. For example, a quote is
unique by provider **and** symbol. Independent tables such as `strategy_bars` use
business keys without a foreign key to each consumer.

### Trade ledger

```mermaid
erDiagram
    books ||--o{ trades : "book_id"
    instruments ||--o{ trades : "instrument_id"
    instruments |o--o{ instruments : "underlying_instrument_id"
    trades ||--o{ valuations : "trade_id"
    market_data_snapshots |o--o{ trades : "entry_snapshot_id, close_snapshot_id"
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
    trade_events {
        bigint event_id PK
    }
    audit_logs {
        uuid audit_id PK
    }
```

- **`books`** — deactivation preserves history. A rename and its `book_updated` event commit together.
- **`instruments`** — a unique symbol identifies a contract. An option references its underlying.
- **`trades`** — a unique `client_request_id` allows at most one opening per key. A close updates the same row.
- **`trade_events`** — an identity column orders [committed outcomes](architecture.md#commands-and-committed-outcomes).
  An index on non-null request IDs supports order status, including rejections.
- **`valuations`** — store at most one live sample per trade per `VALUATION_WRITE_INTERVAL_SECONDS`
  (default 60) while it remains active in the same book. The final row and `valuation_finalized` commit together.
- **`audit_logs`** — search by entity or correlation ID. Order decisions include an audit in the same transaction.
  Background audits can lag the event they describe.

### Market history

```mermaid
erDiagram
    instruments ||--o| watchlist_items : "instrument_id"
    market_data_snapshots |o--o{ market_data_spot_prices : "latest_snapshot_id"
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
```

- **`watchlist_items`** — each instrument lists its providers. An active trade protects its source from removal.
- **`market_data_spot_prices`** — one latest quote per pair. The writer targets 250 ms batches.
- **`market_data_snapshots`** — a pending quote can be replaced before flush. The daily sweep
  removes unreferenced snapshots older than `SNAPSHOT_RETENTION_DAYS` (default 90).
- **`market_data_bars`** — Twelve Data polls and history requests store closed provider bars.
  Fetching the same bar again can update its values.

### Curves and usage

```mermaid
erDiagram
    market_data_curves ||--o{ market_data_curve_points : "curve_id"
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
```

- **`market_data_curves`** and **`market_data_curve_points`** — store the dated curve and
  its points before publication. Deleting a curve cascades to its points.
- **`provider_request_ledgers`** — periodically save requests and credits per provider and UTC day.

### Strategy state

```mermaid
erDiagram
    books |o--o{ strategies : "book_id"
    strategies ||--o{ strategy_signals : "strategy_id"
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

- **`strategies`** — save configuration and audit before starting the runner. Pause keeps
  the row. Delete marks it `DELETED`. The writer sets `anchor_bar_time` once to mark where replay begins.
- **`strategy_bars`** — strategies on the same provider, symbol and interval share closed bars.
  A duplicate leaves the stored bar intact. Removing the last strategy deletes the series’ bars.
- **`strategy_signals`** — a UUIDv5 from strategy ID and bar start deduplicates state changes.
  The request ID links a signal to an order handed to the worker. Stale warnings are live only.

The order worker stores `strategies.open_order_id` **before** sending an open request.
It identifies the intent. Check Trade Action for execution. The worker clears the key
on an accepted close, a refused open or a close lookup that finds a rejected or missing open.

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

Compose runs `alembic upgrade head` through `db-migrations` before services start.

| Revision | Schema change |
| --- | --- |
| [0001](../db/versions/0001_baseline.py) | Base ledger, market data, valuations and audits |
| [0002](../db/versions/0002_trade_events.py) | Trade events and a named unique constraint on opening request IDs. Existing trades receive no historical events. |
| [0003](../db/versions/0003_market_data_bars.py) | Provider bars |
| [0004](../db/versions/0004_strategies.py) | Strategies, signals and shared bars |
| [0005](../db/versions/0005_strategy_open_order.py) | Opening order reference on strategies |
