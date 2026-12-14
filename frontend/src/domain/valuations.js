import { catalogueFieldsOf } from './catalogue.js'
import { groupOptions } from './filters.js'
import { instrumentLabelOf } from './contracts.js'
import { formatShortId } from './formatting.js'
import { sortRows } from './tableSort.js'
import { toNum, toTime } from './values.js'

const STATUS_RANK = { LIVE: 3, MARKET_CLOSED: 2, STALE: 1, CLOSED: 0 }

export function valuationOf(data) {
  if (!data || typeof data.trade_id !== 'string' || data.trade_id.length === 0) return null
  const payload = data.valuation_payload ?? {}
  const valuationTime = Date.parse(data.valuation_time ?? '')

  const signedQuantity = toNum(data.quantity)
  const entryPrice = toNum(data.trade_price)

  return {
    id: data.trade_id,
    tradeRef: formatShortId(data.trade_id),
    bookId: data.book_id ?? null,
    bookName: data.book_name ?? null,
    assetClass: data.asset_class ?? 'UNKNOWN',
    ...catalogueFieldsOf(data),
    symbol: data.symbol ?? null,
    currency: data.currency ?? null,
    signedQuantity,
    entryPrice,
    notional: toNum(data.notional),
    fairValue: toNum(data.fair_value),
    unrealizedPnl: toNum(data.unrealized_pnl),
    realizedPnl: toNum(data.realized_pnl),
    returnPercent: toNum(data.return_percent),
    price: toNum(payload.current_price ?? payload.close_price),
    quotedPrice: toNum(data.quoted_price),
    closed: payload.final === true,
    marketDataProvider: data.market_data_provider ?? null,
    marketDataTimestampMs: toTime(data.market_data_timestamp),
    discountCurve: payload.discount_curve ?? null,
    curveAsOf: payload.curve_as_of ?? null,
    curveReceivedAtMs: toTime(payload.curve_received_at),
    maturityRatePercent: toNum(payload.pricing_provenance?.curves?.discount?.maturity_rate_percent),
    curveMoveBps: toNum(payload.curve_move_bps),
    status: typeof payload.status === 'string' ? payload.status : null,
    staleAtMs: toTime(payload.stale_at),
    contractTerms: payload.contract_terms && typeof payload.contract_terms === 'object'
      ? payload.contract_terms
      : null,
    underlyingSymbol: payload.underlying_symbol ?? null,
    valuationTimeMs: Number.isFinite(valuationTime) ? valuationTime : null,
  }
}

export function bookRiskOf(data) {
  if (!data || typeof data.book_id !== 'string') return null
  return {
    id: data.book_id,
    bookName: data.book_name ?? null,
    benchmark: data.benchmark ?? null,
    benchmarkProvider: data.benchmark_provider ?? null,
    benchmarkLevel: toNum(data.benchmark_level),
    benchmarkWindowReturn: toNum(data.benchmark_window_return),
    alpha: toNum(data.alpha),
    alphaWindowReturn: toNum(data.alpha_window_return),
    alphaWindowPnl: toNum(data.alpha_window_pnl),
    bookWindowReturn: toNum(data.book_window_return),
    bookWindowPnl: toNum(data.book_window_pnl),
    beta: toNum(data.beta),
    marketWindowReturn: toNum(data.market_window_return),
    marketWindowPnl: toNum(data.market_window_pnl),
    pnlPerPercent: toNum(data.pnl_per_percent),
    rSquared: toNum(data.r_squared),
    capitalBase: toNum(data.capital_base),
    observations: toNum(data.observations) ?? 0,
    minimumObservations: toNum(data.minimum_observations),
    window: toNum(data.window),
    status: data.status ?? 'INSUFFICIENT_DATA',
    calculatedAtMs: toTime(data.calculated_at),
  }
}

export function benchmarkOf(riskMetrics) {
  let chosen = riskMetrics?.PORTFOLIO ?? null
  if (chosen == null) {
    for (const metric of Object.values(riskMetrics)) {
      if (
        chosen == null ||
        (Number.isFinite(metric.calculatedAtMs) &&
          (!Number.isFinite(chosen.calculatedAtMs) || metric.calculatedAtMs > chosen.calculatedAtMs))
      ) {
        chosen = metric
      }
    }
  }
  if (!chosen) return null
  return {
    symbol: chosen.benchmark,
    provider: chosen.benchmarkProvider,
    level: chosen.benchmarkLevel,
    windowReturn: chosen.benchmarkWindowReturn,
    observations: chosen.observations,
    window: chosen.window,
  }
}

export function benchmarkDayChangeOf(instruments, benchmark) {
  if (benchmark?.symbol == null) return null
  const provider = benchmark.provider
  const instrument = instruments?.[`${provider}:${benchmark.symbol}`]
  const previousClose = toNum(instrument?.previousClose)
  const value = toNum(instrument?.value)
  if (previousClose == null || previousClose === 0 || value == null) return null
  return ((value - previousClose) / previousClose) * 100
}

export function bookRisksFromSeed(seed) {
  return (Array.isArray(seed) ? seed : []).map(bookRiskOf).filter(Boolean)
}

export function mergeBookRisks(previous, updates) {
  let result = previous
  for (const update of updates) {
    const current = result[update.id]
    if (
      current &&
      Number.isFinite(current.calculatedAtMs) &&
      Number.isFinite(update.calculatedAtMs) &&
      update.calculatedAtMs <= current.calculatedAtMs
    ) {
      continue
    }
    if (result === previous) result = { ...result }
    result[update.id] = update
  }
  return result
}

export function valuationsFromSeed(seed) {
  const receivedAtMs = Date.now()
  return (Array.isArray(seed) ? seed : [])
    .map(valuationOf)
    .filter(Boolean)
    .map((valuation) => ({ ...valuation, receivedAtMs }))
}

function mergeValuation(previous, update) {
  if (previous?.closed) return previous
  if (update.closed) return update

  const previousTime = previous?.valuationTimeMs
  const nextTime = update.valuationTimeMs
  if (Number.isFinite(previousTime) && Number.isFinite(nextTime) && nextTime <= previousTime) {
    return previous
  }
  return update
}

export function mergeValuations(previous, updates) {
  let valuations = previous
  let finalized = false

  for (const update of updates) {
    const current = valuations[update.id]
    const merged = mergeValuation(current, update)
    if (merged === current) continue
    if (valuations === previous) valuations = { ...valuations }
    if (merged.closed) delete valuations[update.id] // Keep finals in close order.
    valuations[update.id] = merged
    finalized ||= merged.closed
  }

  // A short tail bridges the close event and the Blotter refresh.
  if (finalized) {
    const finals = Object.values(valuations).filter((row) => row.closed)
    for (const row of finals.slice(0, -50)) delete valuations[row.id]
  }
  return valuations
}

export function statusOf(valuation, now) {
  if (valuation.closed) return 'CLOSED'
  if (Number.isFinite(valuation.staleAtMs) && now >= valuation.staleAtMs) return 'STALE'
  return valuation.status ?? 'STALE'
}

export function valuationRowsOf(valuations, now) {
  return valuations.filter((v) => !v.closed)
    .map((valuation) => ({ valuation, status: statusOf(valuation, now) }))
}

function accumulate(target, row) {
  target.open += 1
  if (row.status === 'LIVE') target.live += 1
  else if (row.status === 'MARKET_CLOSED') target.marketClosed += 1
  else if (row.status === 'STALE') target.stale += 1
}

export function summarizeValuations(rows) {
  const summary = {
    open: 0,
    live: 0,
    marketClosed: 0,
    stale: 0,
    books: new Set(),
    lastUpdateMs: null,
  }

  for (const row of rows) {
    accumulate(summary, row)
    const { valuation } = row
    if (valuation.bookId != null) summary.books.add(valuation.bookId)
    const seenAt = valuation.receivedAtMs
    if (seenAt != null && (summary.lastUpdateMs == null || seenAt > summary.lastUpdateMs)) {
      summary.lastUpdateMs = seenAt
    }
  }

  return { ...summary, books: summary.books.size }
}

export function bookRisksOf(rows, riskMetrics = {}) {
  const books = new Map()

  for (const row of rows) {
    const { valuation } = row
    const id = valuation.bookId ?? valuation.bookName
    if (id == null) continue

    let book = books.get(id)
    if (!book) {
      book = {
        id,
        name: valuation.bookName ?? formatShortId(valuation.bookId),
        assetClass: valuation.assetClass,
        ...riskMetrics[id],
        open: 0,
        live: 0,
        marketClosed: 0,
        stale: 0,
      }
      books.set(id, book)
    }

    if (book.assetClass !== valuation.assetClass) book.assetClass = 'MIXED'
    accumulate(book, row)
  }

  return Array.from(books.values()).sort((a, b) => a.name.localeCompare(b.name))
}

export function bookOptionsOf(rows) {
  return groupOptions(
    rows,
    (row) => row.valuation.bookId,
    (row) => row.valuation.bookName ?? formatShortId(row.valuation.bookId),
  )
}

function structuralValueOf(valuation, column) {
  if (column === 'trade') return valuation.tradeRef
  if (column === 'book') return valuation.bookName ?? valuation.bookId
  if (column === 'assetClass') return valuation.assetClass
  if (column === 'symbol') return instrumentLabelOf(valuation)
  if (column === 'provider') return valuation.marketDataProvider
  return undefined
}

function snapshotValueOf(row, column) {
  const { valuation } = row
  let value = null
  if (column === 'price') return valuation.quotedPrice
  if (column === 'fairValue') value = valuation.fairValue
  else if (column === 'notional') value = valuation.notional
  if (column === 'return') return valuation.returnPercent
  if (column === 'unrealized') value = valuation.unrealizedPnl
  if (column === 'updated') return valuation.valuationTimeMs
  if (column === 'valuation') return STATUS_RANK[row.status] ?? null
  return value == null ? null : [valuation.currency ?? '', value]
}

export function captureValuationSnapshot(rows, column) {
  const values = {}
  for (const row of rows) {
    values[row.valuation.id] = snapshotValueOf(row, column)
  }
  return values
}

export function sortValuationRows(rows, sort) {
  return sortRows(rows, sort, {
    valueOf: (row) => {
      const structural = structuralValueOf(row.valuation, sort.column)
      return structural === undefined ? (sort.snapshot?.[row.valuation.id] ?? null) : structural
    },
    tieBreak: (a, b) => a.valuation.tradeRef.localeCompare(b.valuation.tradeRef),
  })
}

export function pnlToneOf(value) {
  if (value == null) return 'default'
  return value >= 0 ? 'pos' : 'neg'
}
