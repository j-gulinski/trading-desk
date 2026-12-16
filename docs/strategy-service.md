# Strategy Service

Strategy turns Market Data observations into bars, runs strategies on those bars and publishes
every change of a strategy's signal. This page shows how the service works inside.
[Architecture](architecture.md#strategies) explains why it works this way, and
[API](api.md#strategies) gives the HTTP and stream contract.

## Threads and queues

Strategy runs as one Gunicorn process with one worker and several threads. Only the runner
thread changes the bar series and the strategies. The other threads send the runner messages
through one queue, or read the snapshot that the runner replaces after each message.

```mermaid
flowchart LR
    MD[Market Data] -->|SSE market_tick, market_bar| SC[stream client]
    MD -->|HTTP quote and bar history| HL[history loader]
    DB[(PostgreSQL)] -->|stored bars| HL
    SC -->|Observed, Reconnected| IN[[inbox]]
    HL -->|HistoryLoaded, HistoryFailed| IN
    HTTP[HTTP threads] -->|Create, Delete, SetPaused| IN
    IN --> R[runner]
    R -->|history request| HL
    R -->|snapshot| HTTP
    R -->|signal_update| HUB[EventHub]
    HUB -->|SSE /signals/stream| CL[subscribers]
    R -->|bars, signals, anchors, audits| W[[strategy-writer]]
    W -->|every 0.2 s| DB
    HTTP -->|strategy row, then Create| DB
    HTTP -->|LIVE: the book| BK[Books]
    R -->|LIVE: open, close| OQ[[order queue]]
    OQ --> OW[order-worker]
    OW -->|open_order_id| DB
    OW -->|POST and status| TA[Trade Action]
    OW -->|audits| W
```

| Thread | Does | Talks to the runner by |
|---|---|---|
| runner | Changes series and strategies, publishes signals | its inbox |
| stream client | Reads `/market-data/stream`, parses each event once and records when it arrived (`t0`) | `Observed` per event, `Reconnected` per new connection |
| history loader | Fetches history from Market Data and the series' stored bars | `HistoryLoaded` or `HistoryFailed` |
| HTTP threads | Check a `LIVE` strategy's book in Books, store, change or delete the strategy row, read the snapshot. Changes and deletes take turns, so the runner gets their messages in commit order. | `Create`, `Delete`, `SetPaused` with a reply |
| strategy-writer | Writes records in batches, retries while the database is down | nothing back |
| order-worker | Sends `LIVE` strategies' orders to Trade Action from its own bounded queue (1,000), keeps `open_order_id` | nothing back |

Each process has one runner, one stream client, one order worker and one writer. A second
Gunicorn worker would
run a second runner on the same strategies and publish every signal twice, so the service keeps
`workers=1`.

## From an observation to a signal

```mermaid
sequenceDiagram
    participant MD as Market Data
    participant SC as stream client
    participant R as runner
    participant HUB as EventHub
    participant W as writer
    MD->>SC: market_tick or market_bar
    SC->>R: Observed(event, t0)
    R->>R: update the pair's freshness facts
    R->>R: BarBuilder adds the observation
    alt a bar closed
        R->>R: every strategy on the series takes the bar (t1)
        R->>HUB: signal_update for each changed state (t2, latency_us = t2 - t0)
        R->>W: signal and SIGNAL_STATE_CHANGED audit
        R->>W: the bar
    end
    R->>R: replace the snapshot
```

A quote series takes `market_tick` events. A series of one-minute provider bars takes
`market_bar` events of its interval. Any other event for the same pair only updates the
pair's freshness facts. The runner keeps these facts per pair, so a series created later
starts from them. On each connection the stream client also reads them for every pair from
`/market-data/snapshot`. The runner keeps whichever facts were received later.

A quote that falls in a later interval closes the open bar. A provider bar arrives already
closed.

The runner rejects an observation that is not newer than the last one as `DUPLICATE` or `LATE`,
and one without a usable price as `INVALID_PRICE`. Once a second it writes one `QUOTE_REJECTED`
audit per series with the new counts. When a series' only new rejections are `DUPLICATE` and its
pair's market is closed (`market_open` false), it writes no audit; the rejections stay counted.

## A LIVE order

- A `LIVE` strategy orders on a state change after warm-up: a change to `LONG` opens a BUY
  trade, `LONG` to `FLAT` closes it.
- `WAIT` to `FLAT`, warm-up and a restart replay order nothing.
- The runner only puts the order on the worker's queue.

```mermaid
sequenceDiagram
    participant R as runner
    participant OW as order-worker
    participant DB as strategies row
    participant TA as Trade Action
    R->>OW: open(signal_id, bar close, book, quantity)
    OW->>DB: read open_order_id
    alt empty
        OW->>DB: open_order_id = signal_id
        OW->>TA: POST OPEN_TRADE (client_request_id = signal_id)
        TA-->>OW: 202 RECEIVED
    else set
        OW->>OW: POSITION_MISMATCH audit
    end
    R->>OW: close(signal_id, bar close)
    OW->>DB: read open_order_id
    OW->>TA: GET status of open_order_id
    TA-->>OW: EXECUTED, trade_id
    OW->>TA: POST CLOSE_TRADE (trade_id, client_request_id = signal_id)
    TA-->>OW: 202 RECEIVED
    OW->>DB: open_order_id = empty
```

| Case | What the worker does | `open_order_id` |
|---|---|---|
| Open accepted | `TRADE_ACTION_SENT` | the open's `signal_id` |
| Open with `open_order_id` set | sends nothing, `POSITION_MISMATCH` | kept |
| Open refused (400) | `TRADE_ACTION_FAILED` with Trade Action's reason | cleared |
| Open unanswered (no answer, timeout or 503 after 3 tries 1 s apart, or the service stops) | `TRADE_ACTION_FAILED`; Trade Action may have queued it, so the next close asks its status | kept |
| Close with `open_order_id` empty | sends nothing, `POSITION_MISMATCH` | empty |
| Open order `RECEIVED` | asks again, 5 times 1 s apart, then `TRADE_ACTION_FAILED` | kept |
| Open order `REJECTED` or unknown (404) | `TRADE_ACTION_FAILED` with the reason | cleared |
| Close accepted | `TRADE_ACTION_SENT` | cleared |
| Close not accepted after the tries | `TRADE_ACTION_FAILED`; the trade stays open for the next close | kept |
| Order queue full | the runner's order is dropped, counted, `TRADE_ACTION_FAILED` | unchanged |
| Any other error in a task | logged, `TRADE_ACTION_FAILED`, the worker goes on | unchanged |

- The order worker's audits carry the order's `client_request_id` (the `signal_id`) as
  `correlation_id`, the same ID Trade Action's audits of that order carry.
- A stored signal's `trade_client_request_id` is its `signal_id` when the runner handed its
  order to the worker.

## The runner loop

The runner handles one message at a time and finishes it, bar by bar, before it takes the next.
Once a second it also checks each series' data status, checks the writer's backlog and reports
rejected observations.

| Message | From | What the runner does |
|---|---|---|
| `Create` | HTTP, or startup for each stored strategy | Adds the strategy to its series, or replaces the running strategy with the same ID after a parameter change. If the series is live and fed by the stream and the strategy has no anchor, it warms up at once. Otherwise the series loads history. |
| `Delete` | HTTP | Removes the strategy. Removing the last strategy of a series also removes the series. |
| `SetPaused` | HTTP | Pauses or resumes the strategy and replaces its view. |
| `Observed` | stream client | Updates freshness. While the series loads history, the observation waits in the series; otherwise it goes to the bar builder. |
| `Reconnected` | stream client | Takes each pair's freshness from Market Data's snapshot. Each series fed by the stream loads the history it missed while the stream was down. |
| `HistoryLoaded` | history loader | Adds the stored bars, then the newer history, then the waiting observations, and warms up the waiting strategies. |
| `HistoryFailed` | history loader | Retries with backoff while a strategy waits for warm-up. If a top-up fails, the stream goes on and the series keeps a gap. |

Every change keeps these rules:

1. Only the runner thread changes series and strategies.
2. The loop does no I/O. It sends history requests to the loader, records to the writer's queue,
   orders to the order worker's queue and signals to the in-memory hub. It logs at DEBUG level
   only.
3. One `BarBuilder` class builds bars for history, the stream, restart and the preview.
4. Bars enter a series in order of their end time. The stream waits for history.
5. A warm-up publishes nothing, also after a restart or a parameter change. After warm-up, every
   change of state on a new bar of an active strategy on a series that is not `STALE` publishes
   one signal. The signal ID depends only on the strategy and the bar.
6. Every closed bar that enters a series is stored, whichever way it arrived.
7. `t0` arrives with the observation, `t1` is taken after the strategies update and `t2` after
   publication, all on one monotonic clock.

The three times surface in two places:

- `t2 - t0` is each signal's `latency_us`, in `signal_update` and in `strategy_signals`. For a bar
  closed by a history response, `t0` is when that response arrived.
- `GET /metrics` adds a `signals` section with the percentiles of `t2 - t0` (`latency_us`) and
  of `t1 - t0` (`strategy_update_us`) over the last `STRATEGY_METRICS_WINDOW` signals from the
  stream. A signal whose observation waited through a history load stays out of the window,
  since its time includes the load; its own `latency_us` is still the time since arrival. These
  figures sit next to the runner's counters, the queue depths and the stream's state. The runner
  only counts and appends to two bounded deques; an HTTP thread copies them and computes the
  percentiles when `/metrics` is read. Monitoring marks the service `DEGRADED` when that
  `latency_us` p95 is above `DEGRADED_SIGNAL_P95_MS`.

`POST /replay` and `POST /strategies/<id>/replay` run a new strategy instance over a list of
prices in the HTTP thread, like the preview: nothing reaches the runner, the stream or the
database.

## Warm-up and restart

The anchor is the first bar a strategy counted from. It is the oldest of the up to 300 bars the
strategy warmed up on, or the strategy's first bar if it warmed up on none. The writer stores
the anchor once in `strategies.anchor_bar_time`.

```mermaid
flowchart TD
    A[Create] --> B{series live and fed by the stream?}
    B -->|yes, new strategy| C[warm up on the series' bars]
    B -->|no| D[load history]
    D --> E[stored bars from the oldest anchor]
    E --> F[newer bars or quotes from Market Data]
    F --> G[waiting stream observations]
    E -.->|strategies with an anchor take them quietly| H[warmed strategies]
    F -.->|stored; new strategies take the last 300 quietly| H
    C --> H
    G --> I[signals]
```

At startup, before any thread starts, Strategy reads the strategies that are not deleted and
queues one `Create` for each, with its ID, creation time, anchor and whether it is paused. Each
series then loads like a new one:

1. its own stored bars, from the oldest anchor of its strategies;
2. newer bars from Market Data: Twelve Data bars, or Finnhub quotes from the end of the last
   stored bar;
3. the waiting stream observations, after which the series is live.

Each strategy replays from its own anchor without publishing. The historical simulation is taken
when the replay passes the strategy's creation time.

If a strategy's anchor never reached the database, the strategy warms up like a new one and the
log shows a warning.

A parameter change replaces the running strategy with one built from the new parameters and
replays it like a restart:

1. the HTTP thread stores the params and sends `Create` with the row's anchor, creation time,
   execution settings and status;
2. the series takes a new series ID, so it drops any history result asked for before the change
   (a top-up, a refresh, another strategy's load), and loads its stored bars from the oldest
   anchor and Market Data from the newest stored bar; the stream waits meanwhile;
3. stored bars the series already holds go only to the replaying strategy, quietly;
4. then the series' bars newer than the strategy's last bar, which covers bars the writer has not
   flushed yet;
5. the other strategies on the series take no bar twice.

A replaced strategy without an anchor warms up on the series' bars like a new one.

## Pause

- A paused strategy takes every bar: indicators, state, chart and "since start" go on.
- On a change of state it publishes no `signal_update`, stores no signal, writes no
  `SIGNAL_STATE_CHANGED` audit and hands no order.
- Resume catches nothing up: the next change of state is published, with the chart's previous
  state as `previous_state`.
- `Create` carries the row's status, so a paused strategy restarts paused.

## Stale data

A strategy does not act on stale data. The series' status comes from `data_status`, the
ticket's freshness rule with the provider's threshold from Market Data. `LOADING` is not `STALE`,
and a closed market is `LIVE`.

```mermaid
stateDiagram-v2
    LIVE --> STALE: check finds the series STALE
    STALE --> STALE: bar changes state
    STALE --> LIVE: data returns
    note right of STALE
        on entry: signal_update WAIT / STALE_DATA
        and SIGNAL_SUPPRESSED per strategy
        each held change: SIGNAL_SUPPRESSED only
    end note
```

- When the once-a-second check finds a series `STALE` and its pair has freshness facts, it
  publishes, for each warmed, active strategy with a bar, one `signal_update` with `state`
  `WAIT` and `reason` `STALE_DATA` on its last bar, writes one `SIGNAL_SUPPRESSED` audit
  (`WARNING`, with the event's `previous_state`, `state` and `reason`) and makes it the
  strategy's last signal.
- The series remembers its status from the last check while it is not loading, so the next
  checks, and a history load in between, publish nothing until it is no longer `STALE`. A
  strategy resumed, warmed up or added during the stale period gets no event. While the pair
  has no freshness facts, as after a restart before Market Data's first snapshot, nothing is
  published; the event comes once the facts show the series is `STALE`.
- The event is not stored as a signal, sends no order and is not counted in the latency
  percentiles.
- While the series is `STALE` at the moment a bar closes, a change of state is not published,
  stored or ordered; one `SIGNAL_SUPPRESSED` audit (`WARNING`) names the change held back with
  its `previous_state`, `state` and `reason`. A series that is loading is not `STALE`, so the bars
  of a history load are handled as usual.
- The strategy's own state, indicators, chart, "since start" and `position` go on following the
  bars. No order is sent, so an open trade stays open. A held-back open or close can later
  show as `POSITION_MISMATCH` on the next order.
- When data returns nothing is published. The next change of state is published with the
  strategy's own `previous_state`.
- While the API reads the status as `STALE`, its responses show `state` `WAIT` and `reason`
  `STALE_DATA`; the other fields keep their real values.

## When something fails

```mermaid
flowchart LR
    X1[Strategy stops] --> Y1[on start: replay from anchors, top up from Market Data]
    X2[database down] --> Y2[runner goes on; writer holds and retries; full writer drops and counts]
    X3[stream drops] --> Y3[reconnect; series top up; repeats rejected as duplicates]
    X4[Market Data down] --> Y4[history retries with backoff; status turns STALE]
```

| Failure | What happens | What is lost |
|---|---|---|
| Strategy stops or crashes | Startup replays every strategy from its anchor and tops up from Market Data. | Records not yet flushed: at most 0.2 seconds of them. A signal on a bar that closed while the service was down is not published. |
| Database unavailable | Signals continue and the readiness check fails. The writer keeps records and retries. Above `STRATEGY_PERSISTENCE_BACKLOG_THRESHOLD` (5,000), the runner queues one `PERSISTENCE_QUEUE_BACKLOG` audit. When the writer is full (10,000), it drops records and counts them. | Dropped records only. Creating, changing or deleting a strategy returns 503. |
| Stream drops | `STREAM_DISCONNECTED`, then `STREAM_RECONNECTED`, and each series fed by the stream tops up from history. | Nothing that history still holds. |
| Market Data unavailable | The stream reconnects every 5 seconds. History requests retry from 5 seconds up to 15 minutes. The status turns `STALE` when the provider's threshold passes, and its strategies hold at `WAIT`. | After a long outage, bars older than Market Data's history stay a gap, with a log line. |
| Writer loses a bar | The next restart replays the series without that bar. | That bar in later replays. |
| Trade Action unavailable | The order worker tries 3 times, 1 s apart, then audits `TRADE_ACTION_FAILED` and keeps `open_order_id`. The next close asks the open order's status: `EXECUTED` closes the trade, 404 clears `open_order_id`. Signals go on. | The order. Trade Action keeps orders still `RECEIVED` only in memory; after its restart such an open answers 404 and the close clears `open_order_id`. |
| Strategy stops with orders queued | The queued orders are not sent; a restart sends no orders for replayed signals. | Those orders. |
| Trade Action accepts a close and then rejects it | `open_order_id` is already cleared, so the trade stays open. Trade Action's audit shows the rejection. | The close. |

Health shows `market_data_stream` (connection, reconnects, time of the last event),
`strategy_writer` (`depth` waiting, `written`, `dropped`) and `strategy_orders` (`depth`
waiting, `sent`, `failed`, `dropped`). Readiness needs both the stream and the
database.
