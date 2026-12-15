import { useEffect, useMemo, useRef, useState } from 'react'
import { apiGet, apiPost } from '../services/apiClient.js'
import { endpoints } from '../services/endpoints.js'
import { usePolling } from './usePolling.js'
import { watchlistPairsOf } from '../domain/strategies.js'
import { WATCHLIST_POLL_INTERVAL_MS } from '../config/marketData.js'
import {
  BARS_POLL_INTERVAL_MS,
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

export function useStrategy(strategyId) {
  return usePolling(
    ({ signal }) => apiGet(endpoints.strategy.state(strategyId), { signal }),
    { intervalMs: STRATEGIES_POLL_INTERVAL_MS },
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

// Loaded with the Strategies view, so the form opens filled in.
export function useStrategyFormData() {
  const catalog = usePolling(({ signal }) => apiGet(endpoints.strategy.catalog, { signal }), {})
  const intervals = usePolling(({ signal }) => apiGet(endpoints.strategy.intervals, { signal }), {})
  const watchlist = usePolling(
    ({ signal }) => apiGet(endpoints.marketData.watchlist, { signal }),
    { intervalMs: WATCHLIST_POLL_INTERVAL_MS },
  )
  const pairs = useMemo(
    () => (watchlist.data == null ? null : watchlistPairsOf(watchlist.data)),
    [watchlist.data],
  )
  return {
    catalog: catalog.data,
    intervals: intervals.data,
    pairs,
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
