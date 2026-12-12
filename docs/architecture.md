# Architecture

The browser connects to one nginx gateway. PostgreSQL stores the trade ledger. Each service
runs one Gunicorn process with a threaded Bottle worker, so its queues, caches and stream
subscribers share one address space. The [server comparison](https://github.com/j-gulinski/trading-desk/blob/804ba0f770bbff60b66e18eb8d1e9fe3dc2f551e/docs/report.md)
at `804ba0f` compared WSGI and ASGI under HTTP and long-lived stream workloads. It explains
the threaded worker choice. Those timings belong to the old test apps. Repeat that comparison
if the server, concurrency model or stream fan-out changes. For order latency, measure POST
to 202 and POST to the first valuation for the same trade separately.

```mermaid
flowchart LR
    UI[React] <-->|HTTP and SSE| G[nginx]
    G <--> M[Market Data]
    G <--> T[Trade Action]
    G <--> P[Pricing]
    G <--> B[Blotter]
    G <--> K[Books]
    G <--> O[Monitoring]
    M -->|quotes and curves| P
    T -->|committed events| P
    P -->|valuations| B
    M --> D[(PostgreSQL)]
    K --> D
    T --> D
    P --> D
    D --> B
    O -->|probes| D
```

Arrows show the main data paths. See [table ownership](data-model.md#writers-and-readers) for
all reads and writes. Books owns book metadata. Blotter joins trades to current and stored values.
Monitoring probes each service and reads shared logs.

## From intent to a valued position

```mermaid
sequenceDiagram
    participant UI as Ticket
    participant T as Trade Action
    participant DB as PostgreSQL
    participant P as Pricing
    UI->>P: Preview price and units
    UI->>T: POST action with key and observed price
    T-->>UI: 202 received in memory
    T->>DB: Check prior outcome, book, terms and current inputs
    alt Checks pass
        T->>DB: Commit trade, audit and event together
        T-->>UI: Executed
        T-->>P: trade_opened via SSE
        P-->>UI: valuation_update
        P->>DB: Sample live history in background
    else Invalid or expired
        T->>DB: Commit rejection and audit
        T-->>UI: Rejected with reason
    end
```

1. [Intake and worker](../services/trade-action-service/src/trade_action_service/worker.py)
   use a bounded FIFO and one consumer. A request waits behind earlier work, including database
   waits. Each order has its own transaction. A savepoint rolls back tentative changes if an
   open or close expires during validation or a write. The age check ends after the write,
   before the outcome is committed. A blocked commit can still finish later.
2. A crash before commit can lose a received order. Query its status and retry the **same**
   intent with the **same** key. The worker checks the first committed outcome on every attempt.
   This assumes one consumer. An indexed event key alone cannot serialize multiple replicas.
3. [The event log](../libs/desk-runtime/src/desk_runtime/event_log.py) serializes appends with a
   transaction advisory lock so a later ID cannot commit ahead of an earlier one. Gaps are safe.
   Books uses this path for renames. The relay publishes committed rows in ID order.
4. [Pricing](../services/pricing-service/src/pricing_service/repository.py) takes the offset,
   active positions, book names and realized totals in one repeatable-read transaction. It also
   finishes outstanding closes. Then it consumes subsequent events. A disconnect replays events after the
   last applied offset. A handler failure triggers a fresh snapshot before reconnecting.

## Prices, history and risk

- Market Data polls one schedule per enabled provider. Quotes reach subscribers before the
  background writer flushes the latest pending observation per pair. A burst can coalesce and a
  crash can lose unwritten ticks. Trade Action rechecks persisted inputs, so its execution price
  can differ from a preview. Curves are persisted before publication.
- Preview and execution build model contracts with the [same field and curve rules](../libs/desk-domain/src/desk_domain/term_schemas.py).
  At open, Trade Action locks the listed symbol or the option’s underlying. It records the
  contract on the instrument and stores model inputs and execution evidence on the trade.
  Closing reads that contract and uses the opposite side for a quoted position.
- Pricing routes each quote or curve to affected trades. [Numerical models](../libs/desk-pricing/src/desk_pricing)
  have no database, clock or HTTP dependency. The backend computes quantities, model quote units
  and P&L. For a long spot position, P&L equals quantity × (current price − entry price).
- The live writer samples history, skipping locked, moved or closed positions. A **final**
  valuation waits for the trade lock. Pricing writes it and marks the trade finalized in the same
  transaction. Closed history stays in Blotter. Pricing retains realized totals per book and currency.
- On live benchmark ticks, [book risk](../services/pricing-service/src/pricing_service/book_risk.py)
  compares changes in USD P&L, scaled by configured capital, with benchmark returns. Both realized
  and open amounts use the latest official conversion rates. A missing conversion resets the
  affected book and portfolio windows. A restart also requires fresh observations.

## Provider inputs

Only [Market Data](../services/market-data-service/src/market_data_service/providers) calls providers.
Get keys from the corresponding developer accounts and put them in the local `.env`.
The adapters retain provider and observation time separately from the time of receipt.
A provider error or exhausted budget can delay an update. A position keeps its original source.

| Adapter | Inputs used |
|---|---|
| Finnhub | JSON `/quote` for last price and previous close, `/search` and `/stock/market-status` for US listings |
| Twelve Data | JSON `/time_series` for completed one-minute bars stamped at minute end, `/market_state`, `/symbol_search` |
| NBP | JSON `/exchangerates/tables/a` for PLN per currency and `/cenyzlota` for gold |
| ECB | CSV `/data/EXR/D.<currencies>.EUR.SP00.A` for EUR fixings, `/data/YC/B.U2.EUR.4F.<dataset>.SV_C_YM.<tenors>` for EUR curves |
| FRED | JSON `/series/observations` for [DGS1MO through DGS30](../services/market-data-service/src/market_data_service/providers/fred/curves.py) mapped to Treasury tenors |
| EIOPA | Published risk-free term structure files for discount curves |

Curve points store percentages. Models interpolate decimal zero rates with flat ends. This is a
simplified curve model. A bond discounts coupons and principal, with the displayed quote per 100
of face. A swap discounts fixed and projected floating legs and takes their directional difference.
European options support Black–Scholes and intrinsic value. Position value scales the
unit mark by quantity and multiplier. P&L scales the change from entry by signed quantity and
multiplier. Closing substitutes the execution price for the live mark and realizes the result.

## Browser state

Market Data and pricing hooks buffer SSE updates during snapshot loads. React context shares
the current board and positions across views. Trade events refresh the blotter and settle
pending tickets, with a status read as fallback. Books and portfolio totals use HTTP snapshots.
Table preferences and reporting currency persist in browser local storage. System Overview,
Trade Actions and Logs expose service health, order audit and operational messages.

## Limits

Local simulation has no authentication, durable intake queue, exchange matching or settlement.
A slow order can block the queue. Each open SSE connection occupies a thread and HTTP/1.1 browsers
limit concurrent connections per origin. Measure queue age, time to first valuation and reconnects
before changing the server model. More worker processes would split the live state.
