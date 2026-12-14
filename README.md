# Trading Desk

A local simulator for following a market quote from a trade ticket to a book’s profit and loss.
Trade equities, FX and commodities, or price fixed-coupon bonds, interest rate swaps and European
options. Each order stays in the local database once processed. There is no broker connection.

## Run locally

Install Docker with Compose. From a fresh checkout, copy the example and set
`POSTGRES_PASSWORD` in `.env` to a URL-safe value such as the output of `openssl rand -hex 24`.

```sh
cp .env.example .env
# Edit .env before starting
docker compose up -d --build --wait
python3 tools/check_stack.py
```

Open [Trading Desk](http://127.0.0.1:3000). The smoke check needs only Python’s standard library.
The stack runs without API keys. ECB and NBP supply reference FX, ECB and EIOPA supply curves.
Add `TWELVE_DATA_API_KEY` for FX, `FINNHUB_API_KEY` for equities or `FRED_API_KEY` for US rates.
Availability depends on the provider, subscription and market hours. Run Compose again after edits.

## Read the system

Six Bottle services share PostgreSQL. The arrows below follow information across the desk.
React uses a single nginx gateway for HTTP and event streams.

```mermaid
flowchart LR
    M[Market Data] -->|Quotes and curves| P[Pricing]
    T[Trade Action] -->|Committed events| P
    P -->|Valuations| B[Blotter]
    K[Books] -->|Book metadata| D[(PostgreSQL)]
    T -->|Trade ledger| D
    D -->|Positions and history| B
    D -.->|Audit| O[Monitoring]
```

Monitoring also probes service health. The [architecture guide](docs/architecture.md)
shows which paths run in memory, which wait for a commit and how each stream recovers.

[Market inputs](docs/architecture.md#1-market-inputs-and-valuation) · [Order decisions](docs/architecture.md#2-commands-and-committed-outcomes) · [Final values](docs/architecture.md#3-final-values-and-history) · [Recovery](docs/architecture.md#recovery-by-stream)

For a first run without keys, follow [one position through the desk](docs/development.md#first-run).
The walkthrough shows where to find the accepted command, its outcome and the final valuation.

`docker compose down` stops the stack and keeps the database. The unauthenticated gateway
binds to loopback. Use a separate Compose project and volume for experiments.

## Simulation rules

- A 202 accepts work into memory. A restart can lose pending orders. Check status and reuse the
  same `client_request_id` for retries. Each committed result is recoverable by key.
- Opening requires an eligible price. Missing, stale or end-of-day spot quotes block entry.
  A still-valid market-closed quote is allowed for simulation. A stale curve needs confirmation.
  A close can use an older price, never a missing one. Provider freshness cannot certify an open venue.
- P&L uses the price change times signed quantity and contract multiplier. Buys are positive,
  sells negative. A close uses the exit price and realizes the result.
- Risk compares changes in USD P&L with Finnhub SPY as a broad US equity proxy.
  It is an illustrative benchmark for a mixed portfolio. Other reporting currencies affect display.

## Explore the code

- [Pricing conventions](docs/architecture.md#pricing-conventions) · [Database diagram](docs/data-model.md)
- [Why we kept Gunicorn](docs/architecture.md#wsgi-and-asgi) · [WSGI and ASGI experiment](benchmark/README.md) · [Original report (PDF)](docs/report.pdf)
- [Provider inputs](docs/architecture.md#provider-inputs) · [HTTP and event contracts](docs/api.md)
- [Python design decisions](docs/architecture.md#design-decisions-in-python) · [Development, checks and troubleshooting](docs/development.md)

## Strategies

The [strategy package](services/strategy-service/src/strategy_service/strategies) imports
five classes that register by name with `@register`. The [registry](services/strategy-service/src/strategy_service/strategies/registry.py)
provides `catalog()` to list their parameters, types and defaults.
`create_strategy(type, params)` validates the parameters and creates a fresh instance.

| Type | Defaults | Enter LONG (reason) | Exit to FLAT (reason) | Initial WAIT bars |
| --- | --- | --- | --- | ---: |
| `sma_crossover` | fast 20, slow 50 | fast SMA > slow SMA (`SMA_FAST_ABOVE_SLOW`) | fast SMA ≤ slow SMA (`SMA_FAST_NOT_ABOVE_SLOW`) | 49 |
| `ema_crossover` | fast 12, slow 26 | fast EMA > slow EMA (`EMA_FAST_ABOVE_SLOW`) | fast EMA ≤ slow EMA (`EMA_FAST_NOT_ABOVE_SLOW`) | 25 |
| `donchian_breakout` | window 20 | close > previous high (`DONCHIAN_PRICE_ABOVE_UPPER`) | close < previous low (`DONCHIAN_PRICE_BELOW_LOWER`) | 20 |
| `bollinger_reversion` | window 20, k 2 | close < lower band (`BOLLINGER_PRICE_BELOW_LOWER`) | close > middle band (`BOLLINGER_PRICE_ABOVE_MID`) | 19 |
| `rsi_reversion` | window 14, oversold 30, exit_at 50 | RSI < oversold (`RSI_BELOW_OVERSOLD`) | RSI > exit_at (`RSI_ABOVE_EXIT`) | 14 |

K