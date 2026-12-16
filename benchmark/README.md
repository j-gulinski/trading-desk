# WSGI and ASGI experiment

**The desk uses Bottle with Gunicorn.** Both stacks met the three target loads.
FastAPI saved about 0.2 CPU cores across market data and valuation delivery, while
order processing cost more CPU. The savings did not justify maintaining two frameworks.

## What changed with Gunicorn

In the [original desk test](../docs/report.md), Market Data served HTTP requests
alongside 200 open price streams. Switching from `wsgiref` to Gunicorn raised throughput
from 1,121 to 6,393 requests/s and reduced p95 from 12.7 to 2.4 ms. Each configuration
ran once. The threaded server used 10–13 MB more memory per container.

## Target loads

| Workload | Bottle + Gunicorn | FastAPI + Uvicorn | CPU per operation on FastAPI |
| --- | ---: | ---: | ---: |
| [10,000 symbols every 5 s](results/core/market_data.jsonl) · quote age p95 | 4.76 s | 4.76 s | −33% |
| [50 concurrent orders](results/core/orders.jsonl) · transaction p95 | 85.0 ms | 96.8 ms | +41% |
| [200 subscribers](results/core/valuation_stream.jsonl) · delivery p95 | 6.52 ms | 6.74 ms | −50% |

- **Market Data** — both completed 100% of scheduled refreshes. The table shows the worst one-second sample of p95 age.
- **Orders** — at 200 concurrent requests, Gunicorn reached 147 ms and FastAPI reached 617 ms against a 500 ms budget.
- **Streams** — each subscriber received 50 valuations per second. Five sampled latency and all counted updates.

## What was measured

Both servers ran the [same three workloads](core_sample/core.py) at three loads each.
The [analysis](analyze_core.py) reports medians and ranges from three runs per combination,
54 runs in total. The CPU column compares cost per operation with Gunicorn.

These are isolated measurements of the published samples. The order benchmark inserts
an order and updates a position in one transaction. The [current desk](../docs/architecture.md#commands-and-committed-outcomes)
also queues requests and values trades separately.

[Criteria](../docs/decision_criteria.md) · [Measurements and ranges](results/core/summary.md) · [Report](../docs/report.md) · [PDF](../docs/report.pdf)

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

## Experiment history

- [HTTP, database and stream samples](results/summary.md)
- [Thread pool comparison](results/threads-check/summary.md)
- [Published benchmark revision](https://github.com/j-gulinski/trading-desk/tree/11865e6e91dc5e1b820ecc4a9a83d56a0d8ad2bb)
