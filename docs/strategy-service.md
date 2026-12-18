# Strategy Service

Strategy Service turns market data into signals and optional simulated orders.
**One runner** updates all bar series and strategies. If a pause reaches its inbox
before a quote, the runner applies the pause first.

![Strategy Service inputs, runner, snapshot and workers](strategy-service.svg)

## Runner inbox

- **Stream client**
  - `Observed` — update the matching series with a quote or closed bar.
  - `Reconnected` — refresh market status and request missing history.
- **History loader**
  - `HistoryLoaded` — apply history, finish warm-up and process buffered quotes.
  - `HistoryFailed` — retry warm-up or a scheduled refresh. If missing bars cannot be
    recovered after reconnecting, warmed-up strategies can continue with a gap.
- **API**
  - `Create` — add a strategy or replace it after a parameter change.
  - `SetPaused` — pause signals and orders while indicators keep updating.
  - `Delete` — remove the strategy and drop the series when its last strategy leaves.
  - `ChartRequest` — build one strategy's bars and positions for the chart.

## What the runner keeps in memory

- `series[key]` — shared bars and strategy IDs for one provider, symbol and interval.
- `strategies[id]` — each strategy’s own indicators, state and chart.
- `snapshot[id]` — the strategy's current state, replaced after each quote. HTTP reads it
  without going through the queue.

## Starting a strategy

In **Strategies → New strategy**, choose a watched instrument, interval and strategy.
Select `PAPER` for signals only or `LIVE` with a book and quantity for simulated orders.

1. **Preview** runs a temporary model on historical data without registering it.
2. **Create** validates the settings and saves them in PostgreSQL before notifying the runner.
3. **Warm-up** uses existing bars or asks the history loader to fetch them from Market Data over HTTP.
4. **Trading** starts on new signals. A strategy that finishes warm-up in `LONG` waits for
   the next transition into `LONG` before opening a position.

## From a quote to a signal

1. Twelve Data supplies closed bars. For Finnhub, the first tick in a new interval closes
   the preceding bar. In tick mode, each tick is a bar.
2. The runner passes the close to every attached strategy. Each updates its indicators
   and checks its [entry and exit rules](#strategy-rules).
3. On a state change, the runner publishes the signal over SSE and queues any `LIVE` order.
4. It queues the signal and audit record for storage. Even without a signal, the runner
   queues the closed bar and refreshes the snapshot.

The writer flushes every 0.2 seconds or at 200 records. The runner never waits for a commit.

## Shared bars, independent indicators

- **Shared prices** — SMA and RSI on Finnhub NVDA can use the same one-minute bars.
  A five-minute strategy uses a separate series.
- **Incremental updates** — each model keeps its own calculations. A rolling SMA subtracts
  the oldest price from its sum and adds the newest.

## Strategy rules

| State | Meaning |
| --- | --- |
| `WAIT` | Indicators need more bars or market data is stale. |
| `FLAT` | Stay out of the market or close a long position. |
| `LONG` | Enter or hold a long position. |

| Strategy (defaults) | Enter LONG | Return to FLAT |
| --- | --- | --- |
| SMA (20/50) | Fast SMA > slow SMA | Fast SMA ≤ slow SMA |
| EMA (12/26) | Fast EMA > slow EMA | Fast EMA ≤ slow EMA |
| Donchian (20) | Close above previous high | Close below previous low |
| Bollinger (20, 2) | Close below lower band | Close above middle band |
| RSI (14) | RSI < 30 | RSI > 50 |

**RSI example.** The strategy starts `FLAT`. At 28 it enters `LONG`, at 35 it stays `LONG`,
and at 52 it returns to `FLAT`. Three readings produce two signals.

[Replay tests](../tests/strategy/test_strategies.py) compare all five strategies with a pandas
reference, bar by bar, on fixed and randomly generated prices.

## LIVE orders

- **Open** — on entry into `LONG`, the worker saves the opening order ID before sending the request.
- **Retry** — the strategy ID and bar time determine `signal_id`. Reusing it as
  `client_request_id` lets Trade Action recognize a repeated request.
- **Close** — on `LONG → FLAT`, the worker checks the opening order and closes its specific `trade_id`.
- **Price** — Trade Action uses the available quote, which can predate the bar close.

## History, gaps and restart

- **Retry** — the runner requests another attempt. The loader doubles the delay from 5 seconds up to 15 minutes.
- **Scheduling** — a min-heap sorts requests by deadline. While NVDA waits for a retry, AAPL can load immediately.
- **Stale data** — the displayed state becomes `WAIT` and orders stop until fresh data returns.
- **Restart** — each strategy replays saved bars from its first counted bar, the anchor.
  This rebuilds state without resending historical orders.

## UI updates

- **HTTP** — the list and state refresh every 2 seconds. Charts refresh every 5 seconds and on new bars.
- **SSE** — one stream feeds **Signals → Live Signals** and the **Signals** table on each strategy page.
  Both transitions in `FLAT → LONG → FLAT` can appear between two identical state reads.

## Possible extensions

- **Unrecoverable gaps** — suspend orders, reset indicators and warm up again from a new anchor.
- **Pending orders** — a transactional outbox could save each signal and its order together so queued work survives a crash.
