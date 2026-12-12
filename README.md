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

## Follow one trade

1. With Twelve Data enabled, add EURUSD in **Market Data** and wait for a live quote.
2. Create an FX book in **Books**. In **New trade**, check the provider, units and price.
3. Submit the simulated trade. A queued order can still be rejected. Check **Trade Actions**.
4. In **Trades & PnL**, select **Open**, inspect the valuation and close the trade.
   Look under **Closed** for the realized result, valuation history and audit trail.

`docker compose down` stops the stack and keeps the database. The unauthenticated gateway
binds to loopback. Use a separate Compose project and volume for experiments.

## Explore the code

- [Architecture and recovery](docs/architecture.md) · [Database diagram](docs/data-model.md)
- [HTTP and event contracts](docs/api.md) · [Development and troubleshooting](docs/development.md)

Six Bottle services share PostgreSQL. React receives updates over server-sent events.
The [indicator package](services/strategy-service/src/strategy_service/indicators) has tests
and no running service. There is no automated execution.
