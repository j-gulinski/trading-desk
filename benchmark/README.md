# WSGI and ASGI experiment

**The desk kept Bottle and switched from wsgiref to Gunicorn.** The final comparison
found that both stacks met the target loads. FastAPI used less CPU for market data and
valuation delivery, and 41% more per order. The [architecture guide](../docs/architecture.md#wsgi-and-asgi)
explains the decision and what the current queue changes.

[Decision criteria](../docs/decision_criteria.md) · [Original report](../docs/report.md) · [PDF](../docs/report.pdf) · [Final measurements](results/core/summary.md)

## Experiment history

The September 2026 experiment compared a Books sample first, then tested the three
workloads that mattered to the desk. The commits below preserve the order of the work.

| Stage | What changed | Evidence |
|---|---|---|
| 23–24 September | Defined four migration criteria, then measured HTTP overhead, I/O, CPU, database writes and open streams. FastAPI missed the CPU latency criterion. | [Criteria and samples](https://github.com/j-gulinski/trading-desk/commit/174eb351700b3fec30dff70c421b1ac1e7980609) · [First measurements](https://github.com/j-gulinski/trading-desk/commit/0ceaedf2f22719947b4be1473afb4cd571d50f79) · [Results](results/summary.md) |
| 24–29 September | Compared wsgiref with 256 Gunicorn threads and asynchronous FastAPI. The larger thread pool handled open streams, so all six services moved to Gunicorn. | [Thread comparison](results/threads-check/summary.md) · [Server change](https://github.com/j-gulinski/trading-desk/commit/f92c4d3213623e8fa3a7d6eab6b060f71025aecd) |
| 29 September | Set targets for core flows, tested provider clients and finalized the rule for comparing CPU costs before recording the measurements. | [Initial criteria](https://github.com/j-gulinski/trading-desk/commit/5eb1c6c7c88d787bd4ac72ea9c47e5236817a4fc) · [Runner and samples](https://github.com/j-gulinski/trading-desk/commit/b0ea4f4eae2b74b05092f44e6f97366a62fd1897) · [Final criteria](https://github.com/j-gulinski/trading-desk/blob/34fc62cfb8447c2cea18370df23bb09ca0a8fe78/docs/decision_criteria.md#part-2-the-desks-core-flows) |
| 30 September–1 October | Recorded 54 measurements and published the decision, risks and results. | [Raw data commit](https://github.com/j-gulinski/trading-desk/commit/df7b4eab74d4be1c4c83a8049b91822559cc2978) · [Published code and report](https://github.com/j-gulinski/trading-desk/tree/11865e6e91dc5e1b820ecc4a9a83d56a0d8ad2bb) |

## Read the final measurements

[Gunicorn](core_sample/wsgi_app.py) and [Uvicorn](core_sample/asgi_app.py) ran the
[same workloads](core_sample/core.py) at three loads each, with three repetitions per
server and load. Each line in a data file contains one run, its load, server, result
and CPU samples. [Analysis](analyze_core.py) computes the medians and ranges.

| Raw data | What to check at the target load |
|---|---|
| [Market data](results/core/market_data.jsonl) | For 10,000 symbols refreshed every 5 s, the worst one-second sample of p95 quote age was 4.76 s on both stacks. Completed refreshes divided by scheduled refreshes can exceed 100% in short runs when requests cross the warm-up boundary. |
| [Orders](results/core/orders.jsonl) | With 50 concurrent requests, transaction p95 was 85.0 ms on Gunicorn and 96.8 ms on FastAPI. The transaction inserts an order and updates its position. |
| [Valuation streams](results/core/valuation_stream.jsonl) | With 200 subscribers, delivery p95 was 6.52 ms and 6.74 ms respectively. Five subscribers measured latency and all counted updates. |

[Latency](results/core/charts/latency.png) · [Throughput](results/core/charts/throughput.png) · [CPU per operation](results/core/charts/cpu.png)

## Reproduce the measurements

Run from the repository root with Bash, a full Git clone and Docker Compose. Allocate
at least eight CPUs to Docker. The original host was an Apple M3 with 16 GB RAM and an
eight-CPU, 8 GB Docker VM. The [image](infra/Dockerfile) uses Python 3.14.7 and oha 1.16.0.
[Package pins](infra/requirements.txt) include Bottle 0.13.4, Gunicorn 26.2.0,
FastAPI 0.141.1 and Uvicorn 0.53.0. [Compose](infra/compose.yml) runs PostgreSQL 18.6.

Each command runs the local benchmark code against the libraries, Books service and
database migrations from the published revision. [Setup](infra/prepare.sh) extracts
those files from Git into a fresh directory under `benchmark/runs/`. It prints the
output path and removes the isolated containers and database on exit. The recorded
[results](results/) stay untouched. No API keys or running desk are required.

**Part 2** takes about an hour. For a quick functional check, run the second command
instead. One short run cannot establish a performance difference.

```sh
benchmark/run_core.sh

RUNS=1 PAUSE=0 WARMUP=2 DURATION=4 INGEST_DURATION=6 \
  PERIODS=5 ORDER_LEVELS=50 SUBSCRIBER_LEVELS=200 benchmark/run_core.sh
```

**Part 1** takes about 2 h 45 min for the main grid. The second command repeats the
separate thread comparison. The [analysis](analyze.py) pairs each JSON response
summary with its CPU and memory samples in `.usage.csv` and open stream counts in `.streams`.

```sh
benchmark/run_benchmark.sh

RUNS=1 RESULTS=results/threads-check \
  VARIANTS="bottle-wsgiref bottle-threads-256 fastapi-async" \
  STREAM_VARIANTS="bottle-wsgiref bottle-threads-256 fastapi-async" \
  benchmark/run_benchmark.sh
```
