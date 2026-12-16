import { STALE_AFTER_MS } from '../config/monitoring.js'

const MONITORING_SERVICE = 'monitoring-service'

const DISPLAY_ORDER = [
  'monitoring-service',
  'postgres',
  'market-data-service',
  'pricing-service',
  'books-service',
  'blotter-service',
  'trade-action-service',
  'strategy-service',
]

function levelFor(info) {
  if (!info || !info.status) return 'unknown'
  if (info.status === 'DOWN') return 'down'
  if (info.status === 'DEGRADED') return 'degraded'
  if (info.status !== 'UP') return 'unknown'
  return 'healthy'
}

function labelFor(name) {
  return name
    .replace(/-service$/, '')
    .split('-')
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ')
}

function normalizedLevel(
  id,
  info,
  { freshnessKnown, stale, monitoringUnavailable },
) {
  if (monitoringUnavailable && id === MONITORING_SERVICE) return 'down'
  if (!freshnessKnown) return 'unknown'
  if (stale) return 'stale'
  return levelFor(info)
}

function streamOf(stream) {
  if (stream == null || typeof stream.connected !== 'boolean') return null
  return { connected: stream.connected, reconnects: stream.reconnects ?? null }
}

export function normalizeServiceStatus(
  raw,
  { now = Date.now(), monitoringUnavailable = false } = {},
) {
  const extraIds = Object.keys(raw ?? {}).filter((id) => !DISPLAY_ORDER.includes(id))

  return [...DISPLAY_ORDER, ...extraIds].map((id) => {
    const info = raw?.[id]
    const checkedAtMs = Date.parse(info?.last_checked ?? '')
    const ageMs = Number.isNaN(checkedAtMs) ? null : Math.max(0, now - checkedAtMs)
    const freshnessKnown = ageMs != null
    const stale = freshnessKnown && ageMs > STALE_AFTER_MS
    const monitoringDown = monitoringUnavailable && id === MONITORING_SERVICE

    return {
      id,
      label: labelFor(id),
      level: normalizedLevel(id, info, {
        freshnessKnown,
        stale,
        monitoringUnavailable,
      }),
      status: info?.status ?? 'UNKNOWN',
      p95Ms: stale || monitoringDown ? null : (info?.p95_ms ?? null),
      // Only the services that report signals carry the key; a null value still shows as a dash.
      signalP95Ms: info?.signal_p95_ms === undefined ? undefined : (stale || monitoringDown ? null : info.signal_p95_ms),
      stream: streamOf(info?.stream),
      ageMs,
      stale,
      error: info?.error ?? null,
    }
  })
}

export function summarize(list) {
  return {
    total: list.length,
    healthy: list.filter((s) => s.level === 'healthy').length,
    degraded: list.filter((s) => s.level === 'degraded').length,
    stale: list.filter((s) => s.level === 'stale').length,
    down: list.filter((s) => s.level === 'down').length,
    unknown: list.filter((s) => s.level === 'unknown').length,
  }
}
