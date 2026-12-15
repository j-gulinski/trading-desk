import { providerLabel } from '../config/providers.js'
import { OSCILLATORS, TYPE_LABELS } from '../config/strategies.js'
import { formatClockTime, formatDateTime, formatPercent, formatUnitPrice } from './formatting.js'

export function intervalLabel(seconds) {
  if (seconds === 0) return 'Tick'
  if (seconds % 86400 === 0) return seconds === 86400 ? '1 day' : `${seconds / 86400} days`
  if (seconds % 3600 === 0) return `${seconds / 3600} h`
  if (seconds % 60 === 0) return `${seconds / 60} min`
  return `${seconds} s`
}

// The bar chosen in the form when the provider offers it, else the provider's first.
export function intervalFor(options, chosen, fallback) {
  if (options.includes(chosen)) return chosen
  return options.includes(fallback) ? fallback : (options[0] ?? fallback)
}

// What the strategy's market data allows right now, for one status pill.
export function dataStateOf(strategy) {
  const { data_status: status, data_freshness: freshness, last_error: error, warmup } = strategy
  if (status === 'CATCHING_UP') {
    return error ? { label: 'Provider error', level: 'error' } : { label: 'Loading history', level: 'degraded' }
  }
  if (!warmup.ready) return { label: `${warmup.bars_seen}/${warmup.required_bars} bars`, level: 'degraded' }
  if (error || freshness === 'STALE') return { label: 'Stale', level: 'stale' }
  if (freshness === 'MARKET_CLOSED') return { label: 'Market closed', level: 'closed' }
  if (freshness === 'UNCONFIRMED') return { label: 'Awaiting bar', level: 'degraded' }
  return { label: 'Ready', level: 'healthy' }
}

export function isOpen(signal) {
  return signal.status !== 'CLOSED'
}

export function typeLabel(type) {
  return TYPE_LABELS[type] ?? type
}

export function marketLabel(strategy) {
  return `${strategy.symbol} · ${providerLabel(strategy.market_data_provider)}`
}

export function paramsLabel(params) {
  return Object.entries(params ?? {}).map(([key, value]) => `${key} ${value}`).join(' · ')
}

export function warmupLabel(warmup) {
  if (warmup.ready) return 'Ready'
  return `${Math.min(warmup.bars_seen, warmup.required_bars)}/${warmup.required_bars}`
}

export function timeMs(iso) {
  return iso == null ? null : Date.parse(iso)
}

// Milliseconds appear only when the source time carries them and `exact` asks for them.
export function quoteTimeLabel(iso, { day = true, date = false, exact = true } = {}) {
  const ms = timeMs(iso)
  if (!Number.isFinite(ms)) return '—'
  const millis = exact && ms % 1000 !== 0
  return date ? formatDateTime(ms, { millis }) : formatClockTime(ms, { millis, day })
}

// Every pair the watchlist quotes, one option per provider that serves it.
export function watchlistPairsOf(watchlist) {
  return (watchlist ?? []).flatMap((item) =>
    Object.entries(item.providers ?? {})
      .filter(([, watched]) => watched)
      .map(([provider]) => ({
        id: pairIdOf(provider, item.symbol),
        provider,
        symbol: item.symbol,
        assetClass: item.asset_class,
      })),
  )
}

export function pairIdOf(provider, symbol) {
  return `${provider}:${symbol}`
}

export function paramTextsOf(entry, values) {
  return Object.fromEntries(
    Object.entries(entry?.params ?? {}).map(([name, spec]) => [name, String(values?.[name] ?? spec.default)]),
  )
}

// Form text to request values; the service validates the parameters.
export function strategyPayloadOf({ type, pair, interval, params }) {
  const values = {}
  for (const [name, text] of Object.entries(params)) {
    const trimmed = text.trim()
    if (trimmed === '') continue
    const number = Number(trimmed)
    values[name] = Number.isFinite(number) ? number : trimmed
  }
  return {
    type,
    market_data_provider: pair.provider,
    symbol: pair.symbol,
    bar_interval_seconds: interval,
    params: values,
  }
}

export function indicatorKeysOf(bars) {
  const keys = new Set()
  for (const bar of bars) {
    for (const key of Object.keys(bar.indicators ?? {})) keys.add(key)
  }
  return {
    overlays: [...keys].filter((key) => !OSCILLATORS.includes(key)),
    oscillators: [...keys].filter((key) => OSCILLATORS.includes(key)),
  }
}

// Index of the last bar closed by `iso`, or -1.
export function lastBarBefore(bars, iso) {
  const limit = timeMs(iso)
  return bars.findLastIndex((bar) => timeMs(bar.end_time) <= limit)
}

// Bar indexes of each signal's entry and exit. A position still open runs to the last bar; a
// simulated signal unfinished at the start runs to the last bar before it.
export function signalSpansOf(bars, signals, startedAt) {
  const indexOf = new Map(bars.map((bar, index) => [bar.bar_time, index]))
  const lastBefore = lastBarBefore(bars, startedAt)
  return (signals ?? []).flatMap((signal, number) => {
    const start = indexOf.get(signal.entry_time)
    if (start == null) return []
    let end = indexOf.get(signal.exit_time)
    if (signal.status === 'OPEN') end = bars.length - 1
    if (signal.status === 'UNFINISHED') end = lastBefore
    return end == null || end < start ? [] : [{ signal, number: number + 1, start, end }]
  })
}

export function spanAt(spans, index) {
  return spans.find((span) => index >= span.start && index <= span.end) ?? null
}

// The pair a link such as #/strategies?create=TWELVE_DATA:EURUSD asks to prefill.
export function createRequestOf(hash) {
  const query = new URLSearchParams(hash.split('?')[1] ?? '')
  return query.get('create')
}

export function formatIndicator(value, assetClass, key) {
  if (!Number.isFinite(value)) return '—'
  return key === 'rsi' ? value.toFixed(2) : formatUnitPrice(value, assetClass)
}

export function formatResult(fraction) {
  return formatPercent(fraction * 100, 3)
}

export function resultTone(fraction) {
  if (!Number.isFinite(fraction) || fraction === 0) return 'flat'
  return fraction > 0 ? 'up' : 'down'
}
