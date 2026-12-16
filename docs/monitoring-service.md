# Monitoring Service

Monitoring answers three questions. Is the service responding? Is it slow?
Which events explain what happened?

![Health checks, logs and audit records in Monitoring](monitoring-service.svg)

## From a health check to System Overview

1. A separate watcher checks each peer’s `/health` every 5 seconds. PostgreSQL has its own check.
2. For a healthy service, read `/metrics` and compare p95 latency with the configured thresholds.
3. Save the latest result in memory. Monitoring reports its own status from local metrics.
4. **System Overview** reads the combined status over HTTP.

| Signal | Default behavior |
| --- | --- |
| HTTP p95 above 1,000 ms | Mark the service `DEGRADED`. |
| Signal p95 above 10 ms | Mark the service `DEGRADED` even if HTTP requests are fast. |
| Metrics request fails | Show the metrics error separately from the health result. |
| Three consecutive probe errors | Queue a `DEPENDENCY_DOWN` audit. Record recovery when the target responds again. |

**Example.** Strategy can serve the list quickly while quotes wait in the runner’s
inbox. Signal latency exposes that delay. A slow response alone does not count as a failed probe.

## Logs and audits

- **Logs** — the collector tails service files, keeps up to 10,000 lines per service in
  memory and publishes new lines over SSE. A restart reloads a short tail from each file.
- **Audits** — services write structured business events to PostgreSQL. Look up a
  correlation ID to follow an order or filter by entity to inspect a strategy.
- **Recovery** — status and log buffers rebuild after restart. Stored audits survive.

[Monitoring API](api.md#monitoring) · [Stream events](api.md#server-sent-events)
