# Architecture

The [system map](../README.md#read-the-system) shows how the services connect.
Three moments matter when following an order.

1. **Accepted** — Trade Action has a request in memory.
2. **Committed** — PostgreSQL holds the outcome. A successful order has changed the ledger.
3. **Valued** — Pricing has calculated the effect on the position.

## Why the displayed price can change

- **Preview** reads Pricing’s live cache. Market Data can publish a quote before its
  background writer saves it. A revision check helps the ticket catch up.
- **Execution** uses stored market inputs. Trade Action can check price, age and eligibility
  in its own transaction without waiting for a response from Pricing.
- **Valuation** uses the latest inputs for the booked position. It can already differ
  from the execution price when the first update reaches the screen.

## Commands and committed outcomes

```mermaid
sequenceDiagram
    participant C as Browser
    participant T as Trade Action
    participant D as PostgreSQL
    participant P as Pricing
    C->>T: Close trade with request ID
    T-->>C: 202 received
    T->>D: Commit close, audit and event
    T-->>P: trade_closed
    P->>D: Finalize valuation
    P-->>C: Final valuation over SSE
```

- **One request ID per intent.** A retry can recover a committed decision. A crash
  can lose pending orders. [Check status by key](api.md#submit-and-reconcile-an-order).
- **One event ID per committed fact.** Books and Trade Action share a transaction-level
  advisory lock when appending events. Otherwise event 42 could commit before 41 and a
  consumer resuming after 42 would skip 41.
- **Separate finalization.** A trade can be closed before its final P&L appears.
  If Pricing stops in between, it finds unfinished closes on restart.

## Why one database

Each service owns [specific writes](data-model.md#writers-and-readers). Shared tables
let Trade Action lock a book while validating an order and let Blotter read a portfolio
without calling every service. A schema change can affect several readers.

Pricing loads active trades and its event offset in one repeatable-read snapshot.
It can then apply later events without losing a trade committed during startup.

## Concurrency and scaling

Each service runs one threaded Gunicorn worker. Threads share the local caches,
queues and stream subscribers. Starting another process would give it a separate copy.

- **Serialize decisions.** One worker processes orders in queue order. The Strategy
  runner also has one owner for mutable state, with history, writes and orders off its loop.
- **Compute outside locks.** Pricing uses immutable trade records. If a trade moves
  during calculation, the old result cannot overwrite the new book’s valuation.
- **Isolate slow readers.** Each SSE subscriber has its own queue. A full buffer can
  disconnect that reader while the publisher continues serving others.
- **Limit repeated work.** Pricing indexes trades by input. Strategy shares bars across
  strategies. The [frontend](frontend.md) shares feeds and batches screen updates.

## Recovery by stream

Only trade events have durable replay. For other feeds the consumer needs a fresh
view of the data. See [stream contracts](api.md#server-sent-events) for the wire format.

| Stream | How readers recover |
| --- | --- |
| Market Data | Subscribe before fetching the snapshot. Merge newer events. Strategy also requests missing history when available. |
| Trade Action | Resume after the last committed event ID. Check pending orders separately by request ID. |
| Pricing | Reload active valuations and risk. Get closed results from Blotter. |
| Strategy | Reload stored signal changes. Temporary stale-data warnings are live only. |
| Monitoring | Reload the recent log buffer. Use stored audits for business history. |

## WSGI and ASGI

An open SSE connection occupies a Gunicorn thread. The [server experiment](../benchmark/README.md)
tested whether moving to asynchronous I/O justified the extra framework. Both servers
met the target loads. The measured CPU savings on quotes and streams were small in
absolute terms, and orders cost more CPU on FastAPI.

The desk uses Bottle with Gunicorn. To assess current capacity, measure queue age,
time to a committed decision and time to the first valuation separately.
