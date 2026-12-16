# Shared libraries

The services decide **when** to act. Three packages share the rules, calculations
and infrastructure used to carry out that work.

## desk-domain

- **Instruments** — each `FinancialInstrument` defines how to price its terms and express the quote.
- **Trading rules** — check quantity, price, market freshness and eligibility.
- **Records** — convert database rows to immutable `TradeRecord` values. `ValuationRecord` applies side, quantity and multiplier.
- **FX** — resolve official exchange rates and retain the conversion path and fixing date.

## desk-pricing

Numerical functions take explicit inputs. They can run in a unit test without a
database, HTTP service or system clock.

| Model | Calculation |
| --- | --- |
| Discount curve | Interpolate zero rates linearly, hold the endpoints flat and use annual compounding. |
| Fixed-coupon bond | Discount coupon payments and principal. Quote per 100 of face value. |
| Interest rate swap | Compare the fixed and floating legs using the same curve for projection and discounting. |
| European option | Black–Scholes uses spot, strike, maturity, volatility and discounting. Intrinsic value uses spot and strike. |
| P&L | Multiply the price change by signed quantity and contract multiplier. |
| Risk | Estimate alpha, beta and R² from paired book and benchmark observations. |

**Example.** An option premium rises from 2 to 2.50 per share. For three long contracts
with a multiplier of 100, the position gains `(2.50 − 2) × 3 × 100 = 150`.

**Why bonds and swaps share a schedule.** Both need the discounted coupon weights
(the annuity) and the final discount factor `DF`. The bond returns principal at maturity.
The swap’s floating leg is worth `notional × (1 − DF)`. At a fixed rate of
`(1 − DF) / annuity` both legs have the same value.

## desk-runtime

- **Configuration** — read and validate environment settings before starting the service.
- **Transactions** — scope database sessions and provide consistent snapshots for multi-query reads.
- **Streams** — encode one SSE frame per event, distribute it to subscribers and reconnect consumers.
- **Background writes** — batch records that can wait, such as live valuation samples.
- **Lifecycle** — coordinate threads, readiness checks, metrics, logging and shutdown.

## Where a change belongs

A new instrument needs contract rules in `desk-domain` and its numerical model in
`desk-pricing`. The service supplies market data, calls the model and owns the transaction.

[Service boundaries](architecture.md) · [Local checks](development.md#local-development)
