# Architecture

The browser connects to one nginx gateway. PostgreSQL stores the trade ledger. Each service
runs one Gunicorn process with a threaded Bottle worker, so its queues, caches and stream
subscribers share one address space. The [server comparison](https://github.com/j-gulinski/trading-desk/blob/804ba0f770bbff60b66e18eb8d1e9fe3dc2f551e/docs/report.md)
records the earlier WSGI/ASGI decision. Its numbers describe that experiment.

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

## Limits

Local simulation has no authentication, durable intake queue, exchange matching or settlement.
A slow order can block the queue. Each open SSE connection occupies a thread and HTTP/1.1 browsers
limit concurrent connections per origin. Measure queue age, time to first valuation and reconnects
before changing the server model. More worker processes would split the live state.
