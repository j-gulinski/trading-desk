import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { apiGet, apiPost } from '../services/apiClient.js'
import { endpoints } from '../services/endpoints.js'
import { useSignalFeedContext } from '../providers/feedContext.js'
import { usePolling } from './usePolling.js'
import { mergeSignals, watchlistPairsOf } from '../domain/strategies.js'
import { bookSummariesOf } from '../domain/books.js'
import { WATCHLIST_POLL_INTERVAL_MS } from '../config/marketData.js'
import { BOOK_SUMMARY_POLL_INTERVAL_MS } from '../config/books.js'
import { STREAM_STATUS } from '../config/stream.js'
import {
  BARS_POLL_INTERVAL_MS,
  HISTORY_POLL_INTERVAL_MS,
  METRICS_POLL_INTERVAL_MS,
  ORDER_OUTCOMES,
  ORDERS_LIMIT,
  PREVIEW_DEBOUNCE_MS,
  PREVIEW_TIMEOUT_MS,
  STRATEGIES_POLL_INTERVAL_MS,
} from '../config/strategies.js'

export function useStrategies() {
  return usePolling(
    ({ signal }) => apiGet(endpoints.strategy.list, { signal }),
    { intervalMs: STRATEGIES_POLL_INTERVAL_MS },
  )
}

// `apply` shows a state the service returned at once; a poll sent after it replaces it.
export function useStrategy(strategyId) {
  const polled = usePolling(
    async ({ signal }) => {
      const requestedAt = Date.now()
      const state = await apiGet(endpoints.strategy.state(strategyId), { signal })
      return { state, requestedAt }
    },
    { intervalMs: STRATEGIES_POLL_INTERVAL_MS },
  )
  const [applied, setApplied] = useState(null)
  const { refetch } = polled
  const apply = useCallback((state) => {
    setApplied({ state, at: Date.now() })
    refetch()
  }, [refetch])

  const polledAt = polled.data?.requestedAt ?? -Infinity
  const data = applied != null && applied.at > polledAt ? applied.state : (polled.data?.state ?? null)
  return { data, error: polled.error, loading: polled.loading, apply }
}

// Stored signals joined with the app-wide stream. The stream is live only, so the stored
// signals are read again whenever it (re)connects.
export function useSignalHistory({ strategyId = null, limit, intervalMs = null }) {
  const feed = useSignalFeedContext()
  const stored = usePolling(
    ({ signal }) => apiGet(endpoints.strategy.signals({ strategy_id: strategyId, limit }), { signal }),
    { intervalMs },
  )
  const { refetch } = stored
  const lastStatus = useRef(feed.status)
  useEffect(() => {
    const previous = lastStatus.current
    lastStatus.current = feed.status
    if (previous !== STREAM_STATUS.connected && feed.status === STREAM_STATUS.connected) refetch()
  }, [feed.status, refetch])

  const signals = useMemo(() => {
    const streamed = strategyId == null
      ? feed.signals
      : feed.signals.filter((signal) => signal.strategy_id === strategyId)
    return mergeSignals(streamed, stored.data)
  }, [feed.signals, stored.data, strategyId])

  return { signals, loading: stored.loading, error: stored.error, status: feed.status }
}

export function useStrategyOrders(strategyId) {
  return usePolling(
    ({ signal }) => apiGet(
      endpoints.monitoring.audits({
        service: 'strategy-service',
        entity_id: strategyId,
        event_type: Object.keys(ORDER_OUTCOMES),
        limit: ORDERS_LIMIT,
      }),
      { signal },
    ),
    { intervalMs: STRATEGIES_POLL_INTERVAL_MS },
  )
}

// Without an order id there is nothing to ask the Blotter for.
export function useStrategyTrades(orderIds) {
  const key = orderIds.join(',')
  const trades = usePolling(
    ({ signal }) => (key === ''
      ? Promise.resolve([])
      : apiGet(endpoints.blotter.trades({ client_request_id: key }), { signal })),
    { intervalMs: HISTORY_POLL_INTERVAL_MS },
  )
  const { refetch } = trades
  const lastKey = useRef(key)
  useEffect(() => {
    if (lastKey.current === key) return
    lastKey.current = key
    refetch()
  }, [key, refetch])
  return trades
}

export function useSignalMetrics() {
  return usePolling(
    ({ signal }) => apiGet(endpoints.strategy.metrics, { signal }),
    { intervalMs: METRICS_POLL_INTERVAL_MS },
  )
}

// Polls the bars and reloads them as soon as the strategy has processed new ones.
export function useStrategyBars(strategyId, barsSeen) {
  const bars = usePolling(
    ({ signal }) => apiGet(endpoints.strategy.bars(strategyId), { signal }),
    { intervalMs: BARS_POLL_INTERVAL_MS },
  )
  const { refetch } = bars
  const lastSeen = useRef(barsSeen)
  useEffect(() => {
    if (lastSeen.current === barsSeen) return
    lastSeen.current = barsSeen
    refetch()
  }, [barsSeen, refetch])
  return bars
}

// Loaded with the Strategies view, so the form opens filled in; books name a LIVE strategy's book.
export function useStrategyFormData() {
  const catalog = usePolling(({ signal }) => apiGet(endpoints.strategy.catalog, { signal }), {})
  const intervals = usePolling(({ signal }) => apiGet(endpoints.strategy.intervals, { signal }), {})
  const watchlist = usePolling(
    ({ signal }) => apiGet(endpoints.marketData.watchlist, { signal }),
    { intervalMs: WATCHLIST_POLL_INTERVAL_MS },
  )
  const books = usePolling(
    ({ signal }) => apiGet(endpoints.books.list, { signal }),
    { intervalMs: BOOK_SUMMARY_POLL_INTERVAL_MS },
  )
  const pairs = useMemo(
    () => (watchlist.data == null ? null : watchlistPairsOf(watchlist.data)),
    [watchlist.data],
  )
  const bookList = useMemo(
    () => (books.data == null ? null : bookSummariesOf(books.data)),
    [books.data],
  )
  return {
    catalog: catalog.data,
    intervals: intervals.data,
    pairs,
    books: bookList,
    booksError: books.data == null ? books.error : null,
    error: catalog.error ?? intervals.error ?? (watchlist.data == null ? watchlist.error : null),
  }
}

// The latest preview for `payload`; the previous result stays visible while a new one loads.
export function useStrategyPreview(payload) {
  const key = payload == null ? null : JSON.stringify(payload)
  const [result, setResult] = useState({ key: null, data: null, error: null })

  useEffect(() => {
    if (key == null) return undefined
    const controller = new AbortController()
    const timer = setTimeout(() => {
      apiPost(endpoints.strategy.preview, JSON.parse(key), {
        signal: controller.signal,
        timeoutMs: PREVIEW_TIMEOUT_MS,
      })
        .then((data) => setResult({ key, data, error: null }))
        .catch((error) => {
          if (!controller.signal.aborted) setResult((current) => ({ ...current, key, error }))
        })
    }, PREVIEW_DEBOUNCE_MS)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [key])

  return {
    data: result.data,
    error: result.key === key ? result.error : null,
    loading: key != null && result.key !== key,
  }
}
