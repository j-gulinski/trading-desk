# Pricing Service

Pricing owns the current value of each open trade and the final P&L after a close.
It keeps active trades, market inputs and the latest valuations in memory.

![Market and trade events feed pricing, live valuations and final results](pricing-service.svg)

## Which positions need a new price?

The service indexes trade IDs by the inputs each trade uses. A quote is identified
by provider and symbol. A curve is identified by name.

| Position | Revalue when |
| --- | --- |
| Equity, FX or commodity | Its quote changes |
| Fixed-coupon bond or interest rate swap | Its discount curve changes |
| European option priced with Black–Scholes | Its underlying quote or curve changes |
| Option marked at intrinsic value | Its underlying quote changes |

**Example.** A new NVDA quote can move both a share position and an option on NVDA.
A new USD curve can move the option and a bond while leaving the shares unchanged.

## From a tick to live P&L

1. **Market Data** sends a quote or curve. Pricing updates its cache and looks up affected trades.
2. **Valuation engine** passes the trade terms and inputs to [desk-pricing](shared-libraries.md#desk-pricing).
3. **Pricing state** accepts the result only if the trade is still current.
4. **Publisher** sends `valuation_update` to Blotter and the browser.
   A background writer saves periodic samples for the history chart.

Ticket previews use the same pricing library. Trade Action checks the inputs again
when it executes the order.

## Closing a trade

- **Trade Action** commits the exit price and publishes `trade_closed`.
- **Pricing** saves the final valuation and completion flag together, removes the live
  position and publishes the result. Final values bypass the sampling queue.
- **Restart** — Pricing finishes incomplete closes and reloads active trades from a
  consistent database snapshot. It resumes the trade stream from that snapshot’s event ID.

## Book risk

- A fresh benchmark observation triggers a sample of each book’s USD P&L.
- Divide changes in USD P&L by configured capital to get book returns.
  Compare them with benchmark returns to estimate alpha, beta and R².
- Repeated benchmark timestamps add no sample. Missing FX resets affected windows. All windows refill after a restart.

[Pricing API](api.md#pricing) · [Valuation conventions](shared-libraries.md#desk-pricing)
