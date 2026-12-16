# React frontend

The browser owns forms, filters and display state. Services supply prices, trade
decisions and portfolio totals through one nginx gateway.

![HTTP reads and shared event streams reach React views through the gateway](frontend.svg)

## From a ticket to a trade

1. **Preview** — editing contract terms triggers a debounced Pricing request.
   If Pricing has a different market revision, the ticket refreshes the preview.
2. **Submit** — the ticket keeps the original order and request ID until the outcome is known.
3. **Confirm** — after acceptance, the trade stream can provide the outcome immediately.
   A status lookup covers a delayed or missed event.
4. **Display** — the trade list shows the booked position. Valuations arrive separately.
   A final result takes priority over an older live update.

## How screens stay current

| Data | Initial read | Updates |
| --- | --- | --- |
| Quotes and curves | Market Data snapshot | Market SSE |
| Valuations and risk | Active marks and book risk | Pricing SSE |
| Orders | Request ID and status | Trade events and status checks |
| Strategies | List, state and closed bars | HTTP polling |
| Signals | Stored changes | Shared Strategy SSE |
| Logs | Recent lines | Monitoring SSE |

## Sharing work across screens

- **FeedProvider** shares market, valuation and signal feeds across the application.
- **AppShell** connects the trade feed for the trades view or an open panel.
- **Buffered updates** collect market and valuation changes on a shared 500 ms clock.
  Multiple ticks for the same key can become a single screen update.
- **Signal history** merges stored and streamed rows by signal ID. Two different state
  changes remain separate even if they arrive within the same refresh interval.

## Charts

The strategy chart draws prices and indicators from closed bars in SVG. RSI has its
own 0–100 scale. Hovering over a bar links the chart to the corresponding position.
The backend supplies the position periods, returns and indicator values.

[Strategy UI](strategy-service.md#ui-updates) · [Gateway and streams](api.md)
