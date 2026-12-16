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

Seven Bottle services share PostgreSQL. The arrows below follow information across the desk.
React uses a single nginx gateway for HTTP and event streams.

```mermaid
flowchart LR
    M[Market Data] -->|Quotes and curves| P[Pricing]
    M -->|Stream, quote and bar history| S[Strategy]
    S -->|LIVE orders| T
    S -->|LIVE book check| K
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

### Strategy service

Strategy runs on port 8009 behind `/api/strategy/`. It stores strategies, their bars and
signals, so a restart brings each strategy back in the same state. A strategy needs a
provider–symbol pair on the Market Data watchlist. Strategies with the same provider, symbol and
interval share one bar series. [Strategy Service](docs/strategy-service.md) describes the
service's threads, warm-up, restart and failure modes.

```sh
curl -X POST http://127.0.0.1:3000/api/strategy/strategies -H 'Content-Type: application/json' \
  -d '{"type":"sma_crossover","market_data_provider":"TWELVE_DATA","symbol":"EURUSD","bar_interval_seconds":60}'
curl http://127.0.0.1:3000/api/strategy/strategies
```

What the provider serves (`GET /api/market-data/capabilities`) decides how bars arrive:

- **Provider bars.** Twelve Data serves closed 1 min, 5 min, 15 min, 1 h and 1 day bars. Market
  Data stores them in `market_data_bars` and passes each one to the strategy unchanged, on the
  provider's own grid. One-minute bars arrive on the Market Data stream after each poll.
- **Bars built from quotes.** Finnhub sends quotes, and Strategy builds tick, 1, 5 and 15 minute
  bars from them ([rules](docs/api.md#strategies)).

A strategy shows `LOADING` until its history arrives: up to 300 provider bars, or up to 4,990
minutes of stored quotes. After that the stream keeps it current. Its data is `LIVE`, or
`STALE` when the pair's latest event is older than the provider's threshold or no event has
come yet. A closed market stays `LIVE` and is marked closed. A series of provider bars of 5
minutes or longer requests each next bar after that bar should have closed. A series keeps its
last 300 closed bars.

Every change of a strategy's signal after its warm-up is published as `signal_update` on
`GET /api/strategy/signals/stream` and stored. `GET /api/strategy/signals` reads the stored
signals back.

The signal (`state`) continues from the history. The position starts `FLAT`. It opens when the
signal changes to `LONG` on a bar closed after the strategy started, and closes when the signal
leaves `LONG`. A `LONG` carried over from history opens nothing.

Two views show strategies:

- **Strategies** lists strategies with their mode (`PAPER` or `LIVE`), status, signal, position
  and data state. **New strategy** opens a prefilled form; its bar choices depend on the
  provider, and a `LIVE` strategy takes an active book of the pair's asset class and a quantity.
  The form's preview replays current history and creates nothing. A watched pair in Market Data
  links to the same form.
- **Signals**, under System, shows signal latency and strategy update time (p50 to max), the
  service's counters and queue depths, its Market Data stream and every strategy's signals as
  they arrive.

Each strategy's page can pause, resume or edit the parameters of the strategy, and shows:

- the close with its indicators and a start line;
- its signals, newest first, kept current by the signal stream;
- for `LIVE`, the orders it sent and the trades they opened;
- the positions since start;
- the historical simulation on the bars before start, with its hit rate and its return against
  buy and hold.

Hovering over a bar shows its prices, its indicators and the signal or position it belongs to.

A signal or position buys at the close of its first `LONG` bar and sells at the close of the
first bar that is no longer `LONG`. An open position is marked at the last close. A simulated
signal still `LONG` at start is `UNFINISHED`. It is marked at the last close before start and
left out of the hit rate. Results ignore costs and slippage.

Known limitations:

- Warm-up uses at most the last 300 bars, so EMA and RSI match a replay of those 300 closes, not
  of a longer history.
- Market Data returns at most 5,000 stored quotes per history request. For a pair quoted every
  15 seconds that is about 21 hours, fewer than 300 five-minute bars.
- A closed market sends no quotes, so it adds no quote-built bars.
- Each Twelve Data bar request costs one credit from the budget quote polling also uses.
