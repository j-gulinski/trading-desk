# Blotter Service

Blotter builds the trade list, trade details and portfolio totals. It combines the
committed ledger with an in-memory copy of Pricing’s latest valuations.

![Stored trades and streamed valuations meet in Blotter](blotter-service.svg)

## Opening a trade detail

1. Read the trade, sampled valuation history and audit records from PostgreSQL.
2. For an active trade, look for a live valuation with the same trade ID **and book ID**.
3. If no live value matches, use the latest stored valuation when available.
4. After a close, read the stored result. The final valuation can arrive just after the trade closes.

The book check matters during a move. A late value for the old book cannot supply
the new book’s live mark.

## Book and portfolio totals

- **One database snapshot** — read books, active trades, closed totals and any required FX fixings together.
- **Open positions** — group by instrument and provider. Sum signed quantities and unrealized P&L from available marks.
- **Missing marks** — flag the position as `PENDING` and count unvalued trades. The summary uses live marks only.
- **Closed positions** — add realized P&L by currency.
- **Reporting currency** — convert subtotals with official rates. Keep the currency breakdown
  and withhold the converted total if any rate is missing.

**Example.** A USD gain of 100 and a PLN loss of 50 give a reported gain of 350 PLN
at 4 PLN per USD. Without a conversion rate the two subtotals remain visible.

## Keeping the cache current

- `valuation_update` replaces an older mark. A final valuation removes it from the live cache.
- On reconnect, Blotter opens the stream and reloads active valuations from Pricing.
- A trade list can show a stored sample while live marks are still arriving.

[Blotter API](api.md#blotter) · [Pricing](pricing-service.md)
