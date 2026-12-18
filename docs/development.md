# Development

Start with the [system map](../README.md#read-the-system). For one local check of the
full trade lifecycle, use a bond. Public curves work without provider keys.

## First run

Follow [Run locally](../README.md#run-locally). Compose applies migrations first.
`tools/check_stack.py` checks seven services, four streams and a read-only strategy replay.
An empty desk can pass with zero positions.

1. **Market Data** — find a discount curve, for example EIOPA USD. The first download
   needs internet access. With no curve yet, use the [offline checks](#local-development).
2. **Books** — create a book with the Bond asset class.
3. **New trade** — select the book and the curve’s currency. Try 10,000 face, 4.25%
   coupon, 5 years and two payments per year. The full value should be 100 times
   the quote per 100 face, allowing for rounding.
4. **Use par** — expect a quote of 100. Restore the 4.25% coupon and choose **Buy bond**.
5. **Trade Actions** — check execution. Open the ID in **Trades & PnL** to compare
   the curve date, valuation history and audit.
6. **Close** — the active valuation disappears and the final record remains.
   With an unchanged curve, realized P&L should be zero.

### Separate demo database

For a separate database, start from a configured `.env` and use an unused project name and port.
Run the last command when you finish. It keeps the database volume.

```sh
GATEWAY_PORT=3100 docker compose -p desk-demo up -d --build --wait
python3 tools/check_stack.py --gateway http://127.0.0.1:3100
docker compose -p desk-demo down
```

## Local development

Use Python 3.14 and Node 20.19+ in the 20.x line, 22.13+ in the 22.x line, or 23.5+.
Run from the repository root. Development requirements include runtime pins, editable
packages and test tools. The checks run without a database or API keys.

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pip check
.venv/bin/python -m compileall -q libs services db tests tools benchmarks
.venv/bin/ruff check libs services db tests tools benchmarks
.venv/bin/python -m pytest -q
(cd frontend && npm ci && npm run check)
```

### Focused checks

- **Orders, valuations and risk** — `.venv/bin/python -m pytest -q tests/test_desk.py`.
- **Strategy** — `.venv/bin/python -m pytest -q tests/strategy` covers indicators, runner,
  replay and order handling. Long series use independent reference calculations.
  See [Strategy benchmarks](benchmarks.md#reproduction) for latency and throughput checks.
- **Frontend** — `npm run check` builds the app and runs oxlint and knip. For hot reload,
  run `npm run dev` in `frontend`. Set `API_GATEWAY_URL` if the gateway differs from `http://localhost:3000`.
- **Running services** — rebuild after backend edits with `docker compose up -d --build --wait`.
  Keep the same project and port. Rebuild consumers of changed libraries together.
  Run `python3 tools/check_stack.py` and exercise the affected screen.

## Where to make a change

Each service starts at `main.py`. Follow a request through its HTTP handler, operation
and repository. The [shared libraries](shared-libraries.md) cover contracts, numerical
models and infrastructure.

| Change | Start with | Check |
| --- | --- | --- |
| Product or formula | [Shared libraries](shared-libraries.md#where-a-change-belongs) | Compare preview, live mark and final amount in the displayed units. |
| Quote source | [Market Data](market-data-service.md) | Compare provider and receipt times. Try duplicate and stale prices. |
| Execution rule | [Trade Action](trade-action-service.md) | Repeat a request ID after restart. Check that only one trade exists. |
| Portfolio total | [Pricing](pricing-service.md) and [Blotter](blotter-service.md) | Move an active trade. Compare both books and missing FX handling. |
| View or event | [React](frontend.md) and [API](api.md) | Check snapshot and reconnect on desktop and narrow screens. |
| Indicator | [Strategy](strategy-service.md) | Feed closes in order. Compare warm-up, first signal and replay. |

Keep shared settings in [runtime config](../libs/desk-runtime/src/desk_runtime/config.py) and
service defaults in its `config.py`. Declare dependencies in each package's `pyproject.toml`
and pin external libraries in `requirements.txt`. Compose passes the variables listed in
[docker-compose.yml](../docker-compose.yml). Only Market Data receives provider keys.

## If the screen looks wrong

- **No price.** Read `/api/market-data/providers` and `/api/market-data/snapshot`. Look for an
  enabled source, a matching symbol, available credits and a current observation.
- **Order pending.** Look up the request key using [order status](api.md#submit-and-reconcile-an-order).
  The default queue holds 1,000 waiting orders. Opens and closes expire after 30 seconds.
- **Order executed, no value.** Follow the trade ID through `/api/pricing/valuations` and
  `/api/blotter/trades/<id>`. Inspect `docker compose logs --tail=50 pricing-service blotter-service`.
  Only Blotter serves history after close.
- **No risk metric.** Check live benchmark observations, FX fixings and the warm-up window
  after a restart. `MISSING_FX` means that the USD total is incomplete.
- **Slow response.** `/metrics` `latency_ms` covers HTTP through response start for up to 1,000
  recent requests in five minutes. It excludes health, metrics and SSE. Sections such as
  Strategy's `signals` add the service's own figures. Measure execution and first valuation
  independently. [Historical server benchmarks](architecture.md#wsgi-and-asgi) cover different workloads.
