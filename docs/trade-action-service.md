# Trade Action Service

Trade Action decides which orders change the ledger. A manual ticket and a `LIVE`
strategy use the same queue, validation rules and transaction.

![Request key, order queue, worker and committed outcomes](trade-action-service.svg)

## From request to trade

1. **API** — check the request shape and reserve its `client_request_id`.
2. **Queue** — return `202 RECEIVED` once the order is pending in memory.
   The caller can follow the trade stream or check status by request ID.
3. **Worker** — process one order at a time in arrival order. Check for an existing result
   before executing it.
4. **Validation** — check order age, book, instrument and current stored inputs.
   A price move beyond the allowed tolerance can invalidate a ticket preview.
5. **Commit** — save the decision, any trade changes and the audit in one transaction.
6. **Relay** — publish the committed event over SSE. Pricing updates the affected trades.

## What changes in the ledger

| Action | Result |
| --- | --- |
| `OPEN_TRADE` | Create an active trade with the execution price and its market inputs. |
| `CLOSE_TRADE` | Record the exit price and mark the trade closed. Pricing calculates the final P&L. |
| `REASSIGN_TRADES` | Move active trades to a compatible book. |
| Business rejection | Record the reason and leave positions unchanged. |

For spot trades, a buy uses the ask and a sell uses the bid when available.
The fallback is the midpoint, or the last price on a last-only feed.

## Retrying an order

Suppose the connection drops after a buy. The browser has the request ID but no result.

- **Pending** — a retry with the same ID shares the outstanding order.
- **Committed** — the worker finds the recorded result and skips execution.
- **Unknown** — the process may have stopped before committing. For the same intent,
  reuse the original ID so a late result cannot cause a second purchase.

## Recovery

- **Orders** — a crash can lose queued requests. The client can reconcile them by ID.
- **Events** — the relay reads committed rows from `trade_events`. A subscriber can
  resume after its last event ID, including across a service restart.

[Order API](api.md#submit-and-reconcile-an-order) · [Pricing](pricing-service.md)
