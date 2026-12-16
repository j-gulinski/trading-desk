# How the desk fits together

**Market Data owns observations. Trade Action decides what was booked. Pricing decides
what it is worth.** Blotter combines those answers for readers. Books controls the portfolios
they belong to. Monitoring reports failures without participating in execution.

React uses one loopback nginx gateway for HTTP and server-sent events (SSE). Inside Compose,
services connect directly by name. Each runs one threaded Gunicorn worker. They share a
PostgreSQL database, with explicit [write responsibilities](data-model.md#writers-and-readers).

| Service | Owns | Reads or subscribes to |
|---|---|---|
| [Market Data](../services/market-data-service/src/market_data_service/quote_board.py) | Watchlist, provider budgets, quotes and curves | Provider APIs, watched and held instruments, benchmark |
| [Books](../services/books-service/src/books_service/repository.py) | Book name, asset class and active status | Active trades before deactivation |
| [Trade Action](../services/trade-action-service/src/trade_action_service/trade_handlers.py) | Order decisions, trade lifecycle and associated audit | Locked books and instruments, stored market inputs |
| [Pricing](../services/pricing-service/src/pricing_service/valuation_engine.py) | Previews, marks, P&L, final valuations and risk | Market and trade streams, startup snapshot |
| [Blotter](../services/blotter-service/src/blotter_service/service.py) | Trade lists, details and portfolio totals | Ledger, valuation stream, history and FX rates |
| [Monitoring](../services/monitoring-service/src/monitoring_service) | Health and diagnostics | HTTP probes, metrics, shared logs and audit rows |
| [Strategy](../services/strategy-service/src/strategy_service/engine/runner.py) | Strategies, their bar series, signals and stored bars; sends `LIVE` strategies' orders to Trade Action | Market Data stream, watchlist, capabilities, quote and bar history over HTTP; books and order status over HTTP |

## 1. Market inputs and valuation

```mermaid
sequenceDiagram
    participant F as Providers
    participant M as Market Data
    participant P as Pricing
    participant R as Blotter and UI
    M->>F: Poll within the provider budget
    F-->>M: Observations with source time
    M-->>P: market_tick or curve_tick
    P->>P: Revalue affected positions
    P-->>R: valuation_update
```

Arrows show data direction over already open streams. React also listens to Market Data.
Pricing routes quotes by **provider and symbol**, curves by name. Each position retains
its original source. Switching a ticket's source changes future requests only. A single
[reverse index](../services/pricing-service/src/pricing_service/state.py) maps each input
to affected trade IDs. A Black–Scholes option appears under both its underlying and its
discount curve. An intrinsic option only depends on the underlying.

Spot publication can precede the background database write. A burst can coalesce and a
crash can lose unwritten ticks. Curves are stored before publication. A [preview](../services/pricing-service/src/pricing_service/preview.py)
reads Pricing's cache. An expected revision mismatch returns 409 and the UI retries.
The displayed price is indicative until execution.

## 2. Commands and committed outcomes

```mermaid
sequenceDiagram
    participant C as Client
    participant T as Trade Action
    participant D as PostgreSQL
    participant P as Pricing
    C->>T: Command + request key
    T-->>C: 202 received in memory
    T->>D: Check prior outcome and current state
    T->>D: Commit decision, changes and audit together
    T-->>C: Outcome via SSE or status lookup
    T-->>P: Committed event via trade stream
```

One [FIFO worker](../services/trade-action-service/src/trade_action_service/worker.py)
processes orders serially. Trade Action uses [shared domain rules](../libs/desk-domain/src/desk_domain/term_schemas.py)
and persisted inputs. It can decide without a synchronous call to Pricing or Books.
The API validates request shape. The worker rechecks eligibility, age and price tolerance.
A business rejection records a reason with no position change.

On shutdown, [the order queue](../services/trade-action-service/src/trade_action_service/order_queue.py)
stops accepting requests. Python's `Queue.shutdown()` wakes an idle worker and lets it
process queued orders within the drain budget (10 seconds by default). At the deadline
the worker reports unprocessed keys in the logs. An in-flight database call can still
outlast that budget. A full SSE queue can be discarded immediately because its reader
can reconnect and recover the latest state.

The [event log](../libs/desk-runtime/src/desk_runtime/event_log.py) also carries book renames
from Books. A transaction lock orders appends across writers. The relay publishes committed
rows in ID order. An order commit wakes it via `threading.Event`. A periodic scan picks
up book changes from the other process. A lost response can be reconciled by request key.
See [retry semantics](api.md#submit-and-reconcile-an-order).

## 3. Final values and history

```mermaid
sequenceDiagram
    participant T as Trade Action
    participant P as Pricing
    participant D as PostgreSQL
    participant B as Blotter
    T-->>P: trade_closed after commit
    P->>D: Lock trade and commit final valuation
    P-->>B: Final update retires the live value
    B->>D: Read closed positions and history
    D-->>B: Stored results
```

Closing and final valuation are **two commits**. A closed position can briefly await its
realized result. The [live writer](../services/pricing-service/src/pricing_service/repository.py)
samples active trades, skipping locked, moved or closed rows. The final writer waits for the
lock and commits the valuation and completion marker together. Blotter prefers its live cache
for active trades and falls back to stored rows. Closed positions use stored results.
The browser gives a final valuation priority over older live messages.

Blotter reads books, active trades, final totals and any FX fixings in
[one database snapshot](../services/blotter-service/src/blotter_service/repository.py).
A concurrent close cannot count in both groups. The same rule keeps the trade page and
book counts consistent in one overview response. Streamed prices can still lag the ledger.
A matching trade and book are required before using a live value.

## Recovery by stream

| If a connection drops | Consumer action | What survives |
|---|---|---|
| Market Data → Pricing | Open SSE, get a snapshot, apply newer IDs within its stream, revalue active trades | Latest available state. Intermediate ticks can be lost. |
| Trade Action → Pricing | Resume after the last applied event ID. On startup or a handler failure, [rebuild](../services/pricing-service/src/pricing_service/trade_stream_client.py) from a consistent database snapshot, finish pending closes and replay later events. | Committed decisions. Pending in-memory work can disappear. |
| Market Data → Strategy | Reconnect. Each series fed by the stream then loads what it missed from quote or bar history. | Every closed bar, from history. A repeated observation is rejected as a duplicate. |
| Pricing → Blotter | Subscribe and [reload active values](../services/blotter-service/src/blotter_service/pricing_service_client.py) | Sampled history and final results in PostgreSQL. Risk windows warm up again after a Pricing restart. |

Only the trade stream supports replay. [HTTP and SSE contracts](api.md) list event names,
reconnect parameters and status codes.

## Strategies

[Strategy Service](strategy-service.md) describes the service's threads, warm-up, restart and
failure modes.

| Decision | Why |
|---|---|
| Strategies, signals and bars are stored | A restart brings each strategy back in the same state. The HTTP thread stores the strategy row before the runner sees the strategy, so every strategy the runner runs exists in the database. |
| Live data comes from the Market Data stream and history over HTTP, never from Market Data's tables | Market Data owns its storage and knows nothing about strategies. Finnhub quotes arrive as `market_tick`, Twelve Data minute bars as `market_bar`. |
| Twelve Data publishes the minute bars that each poll already returns | The time series a poll reads already holds the closed minute bars, so a one-minute series follows the poll at no extra credit. Polling every 60 seconds keeps those bars close to real time. The daily budget slows polling down, to 240 seconds with four symbols. |
| The provider's own bars, when it serves them | A provider bar is not rebuilt from minute closes. An AAPL hour starts at :30, its daily close is the official close, and an FX day starts at 07:00 in Sydney, which is 20:00 UTC in December and 21:00 UTC in July. Only the connector knows the provider's format and grid. So the connector computes each bar's start and end and leaves out a bar that is still running. |
| Provider bars are stored in Market Data | Bars survive a restart. A second strategy or a preview reads them without spending credits, and other consumers can read them too. Quotes keep their own table, so spot prices and quote history are unaffected. |
| Freshness from the bars' own grid, without a calendar | The next bar starts a whole number of intervals after the newest stored bar start. This holds for hours that start at :30 and for days. When bars are missing, Market Data asks the provider. While the market is open, it asks again every 30 seconds (Twelve Data publishes a minute bar 30 to 45 seconds after it ends). While the market is closed, it asks until a request brings no newer bar. Bar history marks a late bar or a holiday `UNCONFIRMED` or `MARKET_CLOSED` instead of retrying in a loop. |
| A preview tolerates one missing bar, creation none | Editing parameters re-runs the preview often, and a preview one bar behind costs no credit. Creation asks for every closed bar, so the new strategy starts from current data. |
| A new strategy on a live series warms up at once | The stream keeps a one-minute or quote series current, so the series' bars are the history the strategy needs. On a series that is still loading, or a series of provider bars of 5 minutes or longer, the strategy warms up on the next load instead. |
| Provider bars of 5 minutes or longer are requested after they close | The stream carries only one-minute bars. The next request waits until the next bar end on the newest bar's grid, plus 60 seconds for the provider's delay. The wait is at most an hour. |
| The stream waits while a series loads history | Bars enter a series in order of their end time. A stream observation newer than the history would make the history's bars late. So observations wait in the series (up to 5,000) and enter after the history. |
| One status from the ticket's freshness rule | The status is `LOADING` while history loads. Otherwise it is `STALE` or `LIVE`: `desk_domain.freshness.classify` applied to the pair's latest state from the stream or from Market Data's snapshot at connection, the same rule the trade ticket uses. The status depends on when it is read, so the API computes it from facts the runner keeps. A closed market is not stale. |
| Stale data holds a strategy at `WAIT`, with the provider's threshold as the only threshold | The series' status and the ticket share one freshness rule, `desk_domain.freshness.classify`, with the provider's threshold that Market Data sends with each event. A second threshold in Strategy could call data fresh that the ticket refuses, or the other way round. A decision on stale bars could trade on prices the desk no longer sees, so changes are only audited, and one `WAIT` with `STALE_DATA` tells subscribers once. The strategy's own state, chart, since-start results and `position` go on following the bars, but no order is sent, so an open trade stays open; a held-back change can later show as `POSITION_MISMATCH`. Responses show `WAIT` and `STALE_DATA` while the other fields keep their real values. Nothing is published when data returns: the next real change carries the strategy's own previous state. |
| A repeated quote on a closed market is not audited | After the close, each poll brings the provider's last quote again with the same provider time. Market Data publishes it as a newer receipt, and the bar builder rejects each repeat as `DUPLICATE`. An audit every second would only record that the market is closed. The count stays; a repeat while the market is open, and every `INVALID_PRICE` or `LATE`, is still audited. |
| Restart replays the series' own stored bars from the oldest anchor | Market Data's history is limited: Twelve Data returns only the newest bars, and Finnhub quotes go back 5,000 minutes. EMA and RSI depend on their first bar, and threshold strategies depend on earlier state. Only a replay from the same first bar, the anchor, gives the same state, chart, positions and simulation. Newer bars come from Market Data. A gap longer than Market Data's history stays a gap, with a log line. |
| A parameter change replays from the anchor | The new parameters give a different state from the same bars, and EMA and RSI depend on their first bar. Replaying the stored bars from the anchor, then the series' newer bars, gives the state, chart, positions and simulation a restart with the new parameters would give, so a later restart changes nothing. The series takes a new ID for that load, so a result asked for earlier, without stored bars, cannot finish the warm-up. |
| Warm-up is silent, also after a restart | A signal is a change seen as it happens. Bars replayed during a warm-up or a restart publish nothing; only the state after them counts. |
| A signal's ID comes from the strategy and the bar | With `uuid5(strategy_id, bar_time)`, a signal published again after a restart, or written twice, maps to the same row. |
| Records are written by one background writer | The runner puts bars, signals, anchors and audits on the shared bounded `BackgroundWriter` and never waits for the database. The writer flushes every 0.2 seconds and retries while the database is down. When full, it drops records and counts them. A `PERSISTENCE_QUEUE_BACKLOG` audit marks a backlog above `STRATEGY_PERSISTENCE_BACKLOG_THRESHOLD`. A crash loses at most the last flush interval. |
| Latency is measured inside the service | `latency_us` runs from receipt of the event (or the history response) to publication, on one monotonic clock. Container clocks differ, so Market Data's `received_at` is not part of it. |
| One `/metrics` shape for every service, plus named sections | Monitoring reads `latency_ms.p95` the same way from every service. What only one service knows goes into a section it registers with `desk_runtime.metrics.add_section`, so Strategy's `signals` sits next to its HTTP figures without a second endpoint, and the other services' bodies stay as they are. Both use one nearest-rank percentile function. |
| Signal percentiles are computed when `/metrics` is read | The runner only counts and appends to two bounded deques, without a lock. The HTTP thread copies the deques before it sorts them, so reading never stalls the loop. |
| Monitoring judges Strategy by its signal p95 | HTTP p95 measures request handling, not the path from an observation to a signal, which is Strategy's real work. A service whose `/metrics` has a `signals` section is `DEGRADED` when its `latency_us` p95 is above `DEGRADED_SIGNAL_P95_MS` (10 ms), besides the HTTP rule; no service name is special-cased. The window counts signals, not minutes, so a slow period stays in the p95 until enough newer signals follow. |
| A replay runs in the request thread and reads its body itself | Like the preview, it uses a new strategy instance the runner never sees, so it cannot change a running strategy. It still runs in the Strategy process, so a large replay can raise `latency_us` while it runs. Bottle's `request.json` refuses bodies over 100 KB, about 10,000 prices, so the replay parses the body up to 32 MiB and checks the 1,000,000-price limit itself. |
| Signal and position are separate | Replaying history and then continuing gives the same signals as one unbroken run, so the signal carries over. A position needs a decision made after start, so it opens on the next change to `LONG`. |
| The historical simulation covers the bars that ended by the start | The simulation describes the bars before start; positions since start are counted separately. A bar that ended before start but closed after it still joins the simulation. That way a restart, which replays that bar before start, gives the same result. A `LONG` still running at start is `UNFINISHED` and stays out of the hit rate. |
| History starts 4,990 minutes back, measured before each attempt | Market Data rejects a `from` older than 5,000 minutes by its own clock. A start fixed at the first attempt would fall outside that window on a later retry. |
| One bar series per provider, symbol and interval | Strategies on the same key see the same bars. Deleting the last strategy removes the series and its stored bars. |
| One runner thread owns series and strategies, in one process | Bottle, the history loader and the stream client send messages to one queue. After each message the runner replaces a snapshot, which Bottle reads. The runner takes no locks and does no I/O. It ignores a history result for a series deleted in the meantime. Gunicorn runs one worker, so there is one runner. |
| Warm-up on the last 300 closed bars | Memory per series stays bounded. EMA and RSI depend on their starting bar, so they match a replay of those bars, not of the whole history. |
| Signal results come from the service | `/bars` and the preview share one simulation function, so both report the same signals and summary. The browser only draws the results. |
| The order price is the signal bar's close; Trade Action sets the trade price | The close is the price the signal saw, sent as `client_seen_price`. Trade Action executes at its current quote and rejects a move over its tolerance, the same rule a manual order meets. |
| A close takes its trade ID from the open order's status in Trade Action | The `202` for an open only says the order was received. Trade Action's status for the open's `client_request_id` names the trade once it is executed, so Strategy keeps no copy of trades. |
| Orders have their own worker thread and bounded queue | The runner never waits for HTTP. A slow or unavailable Trade Action delays orders, not signals; a full queue drops the order with an audit instead of stopping the runner. |
| `open_order_id` is written before the order is sent, and kept when Trade Action does not answer | The order's `client_request_id` is the signal's ID, and a repeated ID never opens a second trade. Writing it first means a sent open is always known, so a crash after sending cannot open a second trade on the next `LONG`; a mismatch is audited instead. An unanswered open may still be queued in Trade Action, so the next close asks its status: `EXECUTED` closes the trade, unknown clears the field. Only a refused open (400) clears it at once. |
| A preview replays history in the request thread | It runs the warm-up code on a new strategy and series that the runner never sees, so a preview cannot change a running strategy. The form waits 400 ms after the last change. |

## Design decisions in Python

| Constraint | Implementation | Consequence |
|---|---|---|
| Different products share one pricing path | [FinancialInstrument](../libs/desk-domain/src/desk_domain/instruments.py) defines an abstract pricing operation. The [option model table](../libs/desk-domain/src/desk_domain/pricing.py) selects a function. | A contract holds its terms once. Changing the option formula requires no new product class. |
| A trade may move during pricing | [TradeRecord](../libs/desk-domain/src/desk_domain/trade_records.py) detaches values from the ORM or event. A move or rename replaces the frozen record. | Computation runs outside the lock. Pricing accepts the result only if the original object is still current, even after a move back to the same book. |
| Live and final results must agree on units | [ValuationRecord.create](../libs/desk-domain/src/desk_domain/valuation_records.py) applies quantity, side and multiplier once. Slotted records hold a typed timestamp and amounts. | A close changes the price input and assigns the result to realized P&L. Serialization stays at the boundary. |
| Reads span several queries | [snapshot_session](../libs/desk-runtime/src/desk_runtime/db.py) uses a transaction context manager with PostgreSQL repeatable read. | Pricing recovers the event offset and matching ledger together. A failed recovery rolls back and the consumer retries. |
| Slow clients must not stall publishers | [EventHub.subscribe](../libs/desk-runtime/src/desk_runtime/streams.py) is a generator with one bounded queue per reader. | Registration precedes replay. Closing the generator removes the reader in `finally`. Overflow forces a reconnect. |

[Market settings](../libs/desk-runtime/src/desk_runtime/config.py) use `@cache` because they
stay fixed for the process lifetime. A change to the benchmark requires restarting the
consumers. [Quote adapters](../services/market-data-service/src/market_data_service/symbol_quote_feed.py)
share the budget and publication path. Finnhub polls one symbol at a time. Twelve Data
batches symbols. Binding each request with `functools.partial` keeps the selected entries
with that call when the polling loop advances.

## Pricing conventions

[Pure models](../libs/desk-pricing/src/desk_pricing) take explicit inputs. Spot execution uses
ask for buys and bid for sells when available, otherwise mid. A last-only feed supplies last
as mid. Bonds display price per 100 face. Swaps show net present value by fixed-leg direction.
European option premiums are per share. The ticket defaults to one share per contract and
allows an explicit multiplier. Black–Scholes uses the displayed volatility and discount
curve. Intrinsic value omits both.

Position value = unit mark × quantity × multiplier. P&L = (mark − entry) × signed quantity ×
multiplier. Closing replaces the mark with the exit price. Curve rates arrive as percentages
and models locate adjacent sorted tenors with `bisect_left` and interpolate decimal zero rates
with flat ends. [One payment schedule](../libs/desk-pricing/src/desk_pricing/curves.py)
provides the discounted coupon weights (annuity) and the final discount factor DF, including
a short last period. A bond pays both coupons and principal. A swap exchanges the fixed leg
against a floating leg worth `notional × (1 − DF)`. This simplification assumes the same
curve for projection and discounting. At the par rate `(1 − DF) / annuity` the legs balance.

[Book risk](../services/pricing-service/src/pricing_service/book_risk.py) uses live benchmark
ticks and changes in USD P&L scaled by configured capital. A fixed-length `deque` keeps
only the most recent return pairs. A later receipt of the same
provider timestamp adds no return. A new, unexpired observation at the same price adds
a zero benchmark return. Beta is covariance divided by benchmark variance. Alpha is mean
book return minus beta times mean benchmark return. Missing FX conversion resets the
affected book and portfolio windows. Each benchmark observation replaces the complete risk
snapshot, dropping books with neither active marks nor realized amounts. Reporting currency
affects presentation.

## Provider inputs

Only [Market Data](../services/market-data-service/src/market_data_service/providers) calls providers.
Get keys from the corresponding developer accounts and put them in the local `.env`.
The adapters retain provider and observation time separately from the time of receipt.
A provider error or exhausted budget can delay an update. A position keeps its original source.

| Adapter | Inputs used |
|---|---|
| Finnhub | JSON `/quote` for last price and previous close, `/search` and `/stock/market-status` for US listings |
| Twelve Data | JSON `/time_series` for quotes (one-minute closes stamped at minute end) and for closed bars from 1 min to 1 day, `/market_state`, `/symbol_search`. Each poll stores and publishes the new closed one-minute bars it already holds, at no extra credit. |
| NBP | JSON `/exchangerates/tables/a` for PLN per currency and `/cenyzlota` for gold |
| ECB | CSV `/data/EXR/D.<currencies>.EUR.SP00.A` for EUR fixings, `/data/YC/B.U2.EUR.4F.<dataset>.SV_C_YM.<tenors>` for EUR curves |
| FRED | JSON `/series/observations` for [DGS1MO through DGS30](../services/market-data-service/src/market_data_service/providers/fred/curves.py) mapped to Treasury tenors |
| EIOPA | Published risk-free term structure files for discount curves |

## WSGI and ASGI

**Decision.** Keep Bottle on WSGI. The desk replaced its `wsgiref` development server with
Gunicorn `gthread`, one worker per service, configurable thread pools and a five-second SSE
heartbeat. The September 2026 measurements below predate the current order queue and gateway.

**What changed on WSGI.** A [Books sample](../benchmark/results/summary.md) tested HTTP overhead, a 50 ms downstream wait, CPU,
PostgreSQL and requests alongside open streams. `oha` used 1–200 concurrent requests, 10 s of
warm-up and 30 s of measurement. The [thread comparison](../benchmark/results/threads-check/summary.md) used one run per configuration.
The first row comes from the sample. The other rows come from the running services.

| Measurement | Before · wsgiref | After · Gunicorn |
|---|---:|---:|
| Downstream wait, 50 concurrent requests, p99 | 1,094 ms | 61.7 ms (256 threads) |
| Market Data with 200 open streams, HTTP p95 | 12.7 ms | 2.4 ms |
| HTTP throughput alongside those streams | 1,121 req/s | 6,393 req/s |
| Container stop without open streams | 10.23 s, forced | 0.41–0.83 s, graceful |

Gunicorn used 10–13 MB more per container. A disconnected stream released its thread within
five seconds. Each connected stream still occupies a thread.

### Part 2 experiment and decision criteria

Could FastAPI meet a target that Gunicorn missed, or meet the same target with less CPU?
We [recorded the criteria](decision_criteria.md#part-2-the-desks-core-flows) before the
[measured runs](../benchmark/README.md#experiment-history). After smoke tests, we replaced
fixed percentage thresholds with the observed variation between runs. A shared `httpx`
pool proved expensive in both variants, so each used its own HTTP client.

Both samples ran in Docker on an Apple M3 with one worker on a dedicated CPU,
15 database connections and one million positions across 100 books. Bottle on Gunicorn
used 40 request threads plus one per stream, `urllib3` and synchronous database calls.
FastAPI on Uvicorn used `aiohttp` and asynchronous database calls. Both allowed 1,250
concurrent requests to a simulated provider with a fixed 200 ms delay.

The [runner](../benchmark/run_core.sh) alternated servers at each load, starting a fresh
server for each measurement. Each flow ran in isolation. After 10 s of warm-up plus
one refresh cycle for market data, measurements lasted 60 s for market data and 30 s
for orders and streams.

| Flow | Loads (target in bold) | Budget |
|---|---|---|
| Refresh 10,000 symbols every T seconds | 10 / **5** / 2 s | ≥98% of scheduled refreshes completed, quote age p95 ≤ T + 1 s |
| Insert an order and update its position in one transaction | 10 / **50** / 200 concurrent requests | Transaction p95 ≤500 ms |
| Send 50 valuations per second to each subscriber | 50 / **200** / 500 subscribers | Delivery p95 ≤1 s |

The [analysis](../benchmark/analyze_core.py) used the median of three runs. An error rate
above 1% failed the budget. A flow earned **GO** if only FastAPI met the target, or if both
met it and FastAPI saved more CPU per operation than the larger of the two run-to-run
ranges (maximum minus minimum). All other outcomes meant **NO-GO**.

### Results and server choice

Both stacks met all three targets. CPU changes below compare FastAPI with Gunicorn at
the target load, using unrounded medians.

| Flow | Gunicorn | FastAPI | CPU per operation | Rule |
|---|---:|---:|---:|---|
| Market data | 100%, 4.76 s | 100%, 4.76 s | −33% | GO |
| Order entry | 85.0 ms | 96.8 ms | +41% | NO-GO |
| Valuation delivery | 6.52 ms | 6.74 ms | −50% | GO |

**Why keep Gunicorn?** Market data and valuation delivery qualified for a partial
migration. Together their measured savings amounted to about 0.2 CPU cores. That saving
did not justify porting 22 endpoints and maintaining two frameworks. Orders cost more
CPU on FastAPI. At 200 concurrent orders, p95 reached 617 ms on FastAPI and 147 ms on
Gunicorn, exceeding the 500 ms budget on FastAPI alone.

Revisit the decision if refresh or subscriber demand grows. The samples kept quotes and
valuations in memory and measured each flow separately. The order test excluded queueing
and downstream valuation. For today's desk, measure POST to 202 and POST to first
valuation separately.

[Reproduce the experiment](../benchmark/README.md) · [Measurements and ranges](../benchmark/results/core/summary.md) · [Original report](report.md) · [PDF](report.pdf)

## What would change before real execution?

| Current assumption | Consequence | Change before relying on it |
|---|---|---|
| A local price check decides execution | No external fills, partial fills, settlement or margin | Separate order state from fills. Book confirmed fills and reconcile with the venue. |
| One consumer and an in-memory queue | Restart can lose accepted work. A slow command blocks the next. | Persist acceptance with a unique request key before acknowledging it. Bound retries and recovery time. |
| One process per service and shared tables | More processes would split live caches. Schema changes affect readers. | Define ownership, permissions and replay boundaries before adding replicas. Test recovery under load. |
| Loopback access and simulated market hours policy | No user permissions or pre-trade exposure limits | Require authenticated, authorized commands, enforce limits and retain attributable audit records. |

A broker, additional replicas and a new web framework each solve different problems.
Measure queue age, end-to-end valuation latency and stream reconnects before changing capacity.
