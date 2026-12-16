import { providerLabel } from '../config/providers.js'
import { OSCILLATORS, REASON_LABELS, TYPE_LABELS } from '../config/strategies.js'
import { formatAmount, formatClockTime, formatDateTime, formatNumber, formatPercent, formatUnitPrice } from './formatting.js'
import { toNum, toTime } from './values.js'
import { describeApiError } from './apiErrors.js'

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
  const { data_status: status, market_closed: marketClosed, last_error: error, warmup } = strategy
  if (status === 'LOADING') {
    return error ? { label: 'Provider error', level: 'error' } : { label: 'Loading history', level: 'degraded' }
  }
  if (!warmup.ready) return { label: `${warmup.bars_seen}/${warmup.required_bars} bars`, level: 'degraded' }
  if (status === 'STALE') return { label: 'Stale', level: 'stale' }
  if (marketClosed) return { label: 'Market closed', level: 'closed' }
  return { label: 'Live', level: 'healthy' }
}

export function isOpen(signal) {
  return signal.status !== 'CLOSED'
}

export function typeLabel(type) {
  return TYPE_LABELS[type] ?? type
}

export function reasonLabel(reason) {
  return reason == null ? '—' : (REASON_LABELS[reason] ?? reason)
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
export function paramValuesOf(params) {
  const values = {}
  for (const [name, text] of Object.entries(params)) {
    const trimmed = text.trim()
    if (trimmed === '') continue
    const number = Number(trimmed)
    values[name] = Number.isFinite(number) ? number : trimmed
  }
  return values
}

export function strategyPayloadOf({ type, pair, interval, params }) {
  return {
    type,
    market_data_provider: pair.provider,
    symbol: pair.symbol,
    bar_interval_seconds: interval,
    params: paramValuesOf(params),
  }
}

// 400, 409 and 503 carry the service's reason: a bad parameter, an unwatched pair, a book or Market Data.
export function describeStrategyRefusal(error, outcome) {
  if ([400, 409, 503].includes(error?.status) && typeof error.body?.error === 'string') {
    return `${outcome} — ${error.body.error}.`
  }
  return describeApiError(error, { service: 'Strategy service', outcome: `${outcome.toLowerCase()}.` })
}

export function executionPayloadOf({ mode, bookId, quantity }) {
  if (mode !== 'LIVE') return { execution_mode: mode }
  return { execution_mode: mode, book_id: bookId, quantity: quantity.trim() }
}

export function liveBooksFor(books, assetClass) {
  return (books ?? []).filter((book) => book.isActive && book.assetClass === assetClass)
}

export function formatQuantity(quantity) {
  const value = toNum(quantity)
  return value == null ? '—' : formatNumber(value)
}

export function formatLatency(us) {
  const value = toNum(us)
  if (value == null) return '—'
  const micros = Math.round(value)
  return micros < 1000 ? `${micros} µs` : `${formatAmount(micros / 1000, 1)} ms`
}

function signalOrder(a, b) {
  return (toTime(b.emitted_at) ?? 0) - (toTime(a.emitted_at) ?? 0)
    || (toTime(b.bar_time) ?? 0) - (toTime(a.bar_time) ?? 0)
}

// Streamed and stored signals, newest first, one row per signal_id. The stored row wins: only
// it carries the order the signal handed over.
export function mergeSignals(streamed, stored) {
  const byId = new Map()
  for (const signal of streamed) byId.set(signal.signal_id, signal)
  for (const signal of Array.isArray(stored) ? stored : []) byId.set(signal.signal_id, signal)
  return [...byId.values()].sort(signalOrder)
}

export function openOrderIdsOf(signals) {
  return [...new Set(
    signals
      .filter((signal) => signal.state === 'LONG' && signal.trade_client_request_id != null)
      .map((signal) => signal.trade_client_request_id),
  )].sort()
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
