# Development

Start the [local stack](../README.md#run-locally). Compose runs Alembic before the services.
For an independent database, use a unique project name and free gateway port. Use the same
project name when stopping it. `down` preserves volumes.

```sh
GATEWAY_PORT=3100 docker compose -p desk-demo up -d --build --wait
python3 tools/check_stack.py --gateway http://127.0.0.1:3100
docker compose -p desk-demo down
```

The smoke check reads readiness, metrics, three streams and a few response shapes. It sends
no trade. To verify a write, use the [local walkthrough](../README.md#read-the-system) in a demo project.

## Run checks locally

Use Python 3.14 and Node 20.20 or newer. From the repository root, run the following.

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt
for package in libs/* services/*; do .venv/bin/python -m pip install --no-deps -e "$package"; done
.venv/bin/python -m compileall -q libs services db tools tests
.venv/bin/python -m pytest -q
(cd frontend && npm ci && npm run check)
```

`npm run check` runs the build, oxlint and knip. For hot reload, run `npm run dev` in
`frontend` with the stack running. `API_GATEWAY_URL` overrides the default gateway.

## Where to make a change

| Change | Start here |
|---|---|
| A pricing formula | [desk-pricing](../libs/desk-pricing/src/desk_pricing) for pure calculations, [desk-domain](../libs/desk-domain/src/desk_domain) for instrument terms, validation and units |
| A feed | [Market Data](../services/market-data-service/src/market_data_service/feeds.py) for explicit provider registration and scheduling |
| An execution rule | [Trade validation](../services/trade-action-service/src/trade_action_service/trade_validation.py) for the execution quote, [handlers](../services/trade-action-service/src/trade_action_service/trade_handlers.py) for open, close and reassignment, [worker](../services/trade-action-service/src/trade_action_service/worker.py) for transaction boundaries |
| A view | [React views](../frontend/src/views) and [hooks](../frontend/src/hooks) for snapshots and events. Keep valuation and lifecycle rules in Python. |
| A signal calculation | [Indicators](../services/strategy-service/src/strategy_service/indicators) and [reference tests](../tests/strategy). Call `update(price)` in order. `None` indicates warm-up. Donchian uses the previous window. |

## If the screen looks wrong

- Check `/api/monitoring/status` and `docker compose logs --tail=50 <service>`. Readiness
  includes database access. A healthy service can still have a disabled provider or stale price.
- Check `/api/market-data/providers` for credentials, limits and cooldowns. Only Market Data
  receives provider keys. Use [the API](api.md) to compare provider timestamps with the ticket.
- Look up an uncertain order by key. Inspect the event and audit trail before retrying.
  The default queue holds 1,000 waiting orders. Opens and closes expire after 30 seconds.
- `MISSING_FX` indicates incomplete USD conversion. Check reference rates. Alpha and beta also
  need live benchmark ticks and a new observation window after restart.
- `/metrics` reports HTTP latency through response start for up to 1,000 recent requests
  in five minutes. It excludes health, metrics and SSE. Measure execution and first valuation
  independently when diagnosing slow orders.

Shared settings live in [runtime config](../libs/desk-runtime/src/desk_runtime/config.py).
Service-specific defaults live in each package’s `config.py`. Compose passes only variables
declared in [docker-compose.yml](../docker-compose.yml) to the containers.
