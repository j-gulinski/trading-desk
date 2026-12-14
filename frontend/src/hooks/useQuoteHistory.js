import { useEffect, useRef, useState } from 'react'
import { apiGet } from '../services/apiClient.js'
import { endpoints } from '../services/endpoints.js'

// Market Data writes quote history in batches every 250 ms after it streams a tick, so the
// history read for a new price of the same instrument waits for that batch.
const HISTORY_AFTER_TICK_MS = 1000

const EMPTY = {
  key: null,
  rows: [],
  loading: false,
  error: null,
}

function messageOf(error) {
  return error?.body?.error ?? error?.message ?? 'Could not load quote history'
}

export function useQuoteHistory(instrument) {
  const [state, setState] = useState(EMPTY)
  const loadedKeyRef = useRef(null)
  const key = instrument?.id ?? null
  const provider = instrument?.provider ?? null
  const symbol = instrument?.symbol ?? null
  const includeRaw = instrument?.grade === 'REFERENCE'
  const priceVersion = [instrument?.bid, instrument?.ask, instrument?.last, instrument?.value]
    .map((value) => value ?? '')
    .join('|')

  useEffect(() => {
    if (!key || !provider || !symbol) {
      loadedKeyRef.current = null
      setState(EMPTY)
      return undefined
    }

    const controller = new AbortController()
    setState((previous) =>
      previous.key === key
        ? { ...previous, error: null }
        : { ...EMPTY, key, loading: true },
    )

    const delay = loadedKeyRef.current === key ? HISTORY_AFTER_TICK_MS : 0
    const timer = setTimeout(() => {
      loadedKeyRef.current = key
      apiGet(endpoints.marketData.quoteHistory(provider, symbol, 60, includeRaw), {
        signal: controller.signal,
      })
        .then((payload) => {
          if (controller.signal.aborted) return
          setState({
            key,
            rows: Array.isArray(payload?.rows) ? payload.rows : [],
            loading: false,
            error: null,
          })
        })
        .catch((error) => {
          if (controller.signal.aborted) return
          setState((previous) => ({
            ...previous,
            key,
            loading: false,
            error: messageOf(error),
          }))
        })
    }, delay)

    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [key, provider, symbol, priceVersion, includeRaw])

  if (state.key !== key) {
    return { ...EMPTY, key, loading: key != null }
  }
  return state
}
