# Trading Desk

Follow a simulated trade from the first quote to a portfolio’s profit and loss (P&L).
Orders stay on your machine. The desk has no broker connection.

- **Trade** equities, FX and commodities, or price fixed-coupon bonds, interest rate swaps and European options.
- **Run strategies** on market data and follow their signals or simulated orders.
- **Track positions** from the opening price through live valuations to realized P&L.

## Run locally

You'll need Docker with Compose to run the desk and Python 3 to check the services.

1. From a fresh checkout, run `cp .env.example .env`.
2. Set `POSTGRES_PASSWORD` in `.env` to a URL-safe value. Generate one with `openssl rand -hex 24`.
3. Start the stack and check the services.

```sh
docker compose up -d --build --wait
python3 tools/check_stack.py
```

Open [Trading Desk](http://127.0.0.1:3000). The gateway binds to loopback and has no authentication.
Run `docker compose down` to stop the stack and keep the database.

- **Without API keys** — [open and close a bond position](docs/development.md#first-run)
  using a public discount curve. ECB and NBP also provide reference FX rates.
- **With API keys** — set `FINNHUB_API_KEY` for equities, `TWELVE_DATA_API_KEY` for FX
  or `FRED_API_KEY` for US rates in `.env`. Run Compose again after editing.

## Read the system

React connects to seven Python services through one nginx gateway. The services use
Bottle, share PostgreSQL and publish live updates over server-sent events (SSE).

```mermaid
flowchart TB
    M[Market Data] -->|Quotes and curves| P[Pricing]
    M -->|Quotes and bars| S[Strategy]
    S -->|Book check| K[Books]
    S -->|LIVE orders| T[Trade Action]
    T -->|Committed trades| P
    P -->|Valuations| B[Blotter]
    K -->|Book metadata| D[(PostgreSQL)]
    T -->|Trade ledger| D
    D -->|Positions and history| B
    D -.->|Audit events| O[Monitoring]
```

### From a quote to P&L

1. **Market Data** supplies the quotes and curves that **Pricing** uses for ticket previews.
2. **Trade Action** checks orders from the trade ticket or a `LIVE` strategy against stored
   market data and records the outcome.
3. **Pricing** follows the open trade and updates its value as market inputs change.
4. **Blotter** groups positions by book. After a close, it shows the realized result and trade history.

**Books** manages portfolios and their asset classes. **Monitoring** checks service health
and makes audit events searchable.

## Simulation rules

- **Order status** — HTTP `202` means queued. A restart can lose pending orders.
  [Check the result](docs/api.md#submit-and-reconcile-an-order) before retrying with the same `client_request_id`.
- **Opening** — missing, stale or end-of-day spot quotes block entry. A valid quote from
  a closed market is allowed. A stale discount curve requires confirmation.
- **Closing** — an older price can be used if it passes the price checks. A missing price blocks execution.
- **P&L** — price change × signed quantity × contract multiplier. Buys are positive, sells negative.
- **Risk** — the desk compares changes in USD P&L with SPY as a broad US equity proxy.
  Changing the display currency leaves that comparison unchanged.

## Inside the desk

| Guide | Follow one operation |
| --- | --- |
| [Market Data](docs/market-data-service.md) | From a provider poll to a streamed quote |
| [Strategy](docs/strategy-service.md) | From a closed bar to a signal or simulated order |
| [Trade Action](docs/trade-action-service.md) | From a queued request to a committed trade |
| [Pricing](docs/pricing-service.md) | From a price change to the affected positions |
| [Books](docs/books-service.md) | Create a book and see when it can be deactivated |
| [Blotter](docs/blotter-service.md) | Combine live and realized P&L across currencies |
| [Monitoring](docs/monitoring-service.md) | Trace slow signals, service health and audits |
| [React frontend](docs/frontend.md) | Follow a ticket and see how each screen refreshes |
| [Shared libraries](docs/shared-libraries.md) | Find the instrument rules, pricing models and runtime helpers |

## Developer reference

- [Architecture](docs/architecture.md) · [API and streams](docs/api.md) · [Data model](docs/data-model.md)
- [Development and checks](docs/development.md) · [Strategy benchmarks](docs/benchmarks.md)
- [Server benchmarks](benchmark/README.md) · [Original report (PDF)](docs/report.pdf)
