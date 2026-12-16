# Market Data Service

Market Data is the only service that calls external providers. It owns the watchlist,
the latest quotes, historical bars and discount curves.

![Provider polling, quote publication and storage](market-data-service.svg)

## What gets polled

- **Watched instruments** — selected in the UI for a specific provider.
- **Open positions** — keep their source active. The watchlist blocks removal while a trade depends on it.
- **Benchmark and fixings** — support portfolio risk and currency conversion.

Each enabled provider has one polling thread. A deadline queue runs the next due job.
Feeds from the same provider share its request budget and cooldown.

## From provider to price

1. **Schedule** a poll when the provider has capacity. Daily usage is restored from PostgreSQL at startup.
2. **Normalize** the response. Keep both the time the provider observed the price and the time the desk received it.
3. **Update the quote board** by provider and symbol. An older observation cannot replace a newer one.
4. **Publish** `market_tick` over SSE to Pricing, Strategy and the browser.
5. **Queue the write** to PostgreSQL. Readers of the live board may briefly see a newer price than Trade Action.

## Where the data comes from

| Provider | Input |
| --- | --- |
| Finnhub | Equity quotes and the SPY benchmark |
| Twelve Data | Spot quotes and closed bars |
| ECB | EUR exchange rates and yield curves |
| NBP | PLN exchange rates and gold |
| EIOPA | Risk-free discount curves |
| FRED | US Treasury yields |

## Bars and curves

- **Twelve Data** — one poll supplies both the latest price and closed one-minute bars.
  Longer intervals come from bar history over HTTP. Stored bars can satisfy a request without another provider call.
- **Finnhub** — Market Data stores quotes. [Strategy](strategy-service.md) groups them into bars.
- **Curves** — Market Data stores the curve and its points before publishing `curve_tick`.
  A valuation can then refer back to the exact curve it used.

## Why two timestamps matter

A provider may return Friday's last trade again on Monday. The receipt time changes,
but the price still belongs to Friday. The desk checks market status and age before
allowing a new trade.

[Market Data API](api.md#market-data) · [Stream recovery](architecture.md#recovery-by-stream)
