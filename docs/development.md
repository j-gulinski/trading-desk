# Development

Start with the [service map](../README.md#read-the-system). Read the [three sequences](architecture.md)
when you need to trace a request. The [API](api.md) describes the wire format and the
[database guide](data-model.md#writers-and-readers) identifies who can change each table.

## First run

Follow [Run locally](../README.md#run-locally). Compose runs Alembic before starting the services.
`tools/check_stack.py` reads readiness, metrics, four streams and response shapes, and posts a
Strategy replay, which creates nothing. An empty
database can pass with zero positions. **System Overview** shows seven services plus PostgreSQL.

1. In **Market Data**, find a published discount curve. Try USD risk-free from EIOPA. The
   first download needs internet access. With no curve yet, use the offline checks below.
2. In **Books**, choose **+ Create book**, give it a name and select **Bond**. In **New trade**,
   select that book. Try USD, 10,000 face, 4.25% coupon, 5 years and 2 payments per year.
   Use the curve's currency if different. The ticket shows the price per 100 face and the
   full amount. Their ratio is 100 here, subject to display rounding. As an independent
   check, **Use par** should bring the quote to 100. It applies the full curve rate even
   though the button rounds it. Set the coupon back to 4.25% for the following steps.
3. Choose **Buy bond**. In **Trade Actions**, look for the executed order. In **Trades & PnL**,
   open the trade ID and compare the curve date, valuation history and audit. The valuation
   can arrive just after the order result.
4. Close the simulated position. Its final result stays in **Trades & PnL** and the active
   valuation disappears. With an unchanged curve the realized P&L should be zero.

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
.venv/bin/python -m compileall -q libs services db tests tools
.venv/bin/ruff check libs services db tests tools
.venv/bin/python -m pytest -q
(cd frontend && npm ci && npm run check)
```

Use `.venv/bin/python -m pytest -q tests/test_desk.py` for order, valuation and risk regressions.
[Indicator tests](../tests/strategy) check warm-up and every value. On the 300,000-bar series,
standard deviation and Bollinger bands use a fresh two-pass window as the reference. The
rolling pandas calculation can drift after extreme changes in price scale.
`npm run check` runs the build, oxlint and knip. For hot reload, run `npm run dev` in `frontend`.
Set `API_GATEWAY_URL` to your gateway if different from `http://localhost:3000`.

After backend edits run `docker compose up -d --build --wait` again, with the same project and
port. Rebuild consumers of a changed library together. Rerun the smoke check and exercise the
affected flow in the browser. A host-side editable install does not update a running image.

## Where to make a change

Each running service starts at `main.py`. Its `api.py` handles HTTP. Follow a call into
the service operation, then the repository. Shared code lives in three packages.
[desk-domain](../libs/desk-domain/src/desk_domain) holds contracts, business rules and ORM
mappings. [desk-pricing](../libs/desk-pricing/src/desk_pricing) takes explicit numerical inputs.
[desk-runtime](../libs/desk-runtime/src/desk_runtime) handles settings, sessions, streams and
the process lifecycle.

| Change | Start here | Check |
|---|---|---|
| Product or formula | [Instrument catalogue](../libs/desk-domain/src/desk_domain/instruments.py) for contract terms and units, [desk-pricing](../libs/desk-pricing/src/desk_pricing) for pure math | Pass explicit market inputs. Compare the preview, live mark and final amount, including the multiplier. |
| Quote source | [Feed registration](../services/market-data-service/src/market_data_service/feeds.py) and [SymbolQuoteFeed](../services/market-data-service/src/market_data_service/symbol_quote_feed.py) | Compare provider time with receipt time. Check a duplicate, a missing quote and the freshness deadline. |
| Execution rule | [Validation](../services/trade-action-service/src/trade_action_service/trade_validation.py), [handlers](../services/trade-action-service/src/trade_action_service/trade_handlers.py) and the [worker](../services/trade-action-service/src/trade_action_service/worker.py) that owns the transaction | Submit an invalid intent and repeat a valid key. A committed result must survive restart without a second trade. |
| Portfolio total | [Pricing state](../services/pricing-service/src/pricing_service/state.py) and [Blotter](../services/blotter-service/src/blotter_service/service.py) | Move an active trade and compare book counts. Keep currencies separate until a fixing is available. |
| View or event | [React views](../frontend/src/views) and [hooks](../frontend/src/hooks) | Compare snapshot and reconnect at desktop and phone widths. Keep financial rules in Python. |
| Indicator | [Incremental calculations](../services/strategy-service/src/strategy_service/indicators) | Feed closes in order. `None` marks warm-up. Donchian uses the previous window. There is no running strategy consumer. |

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
