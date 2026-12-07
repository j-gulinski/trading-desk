import { useEffect, useState } from 'react'
import { apiGet } from '../services/apiClient.js'
import { endpoints } from '../services/endpoints.js'

const EMPTY = {
  key: null,
  rows: [],
  hasBars: false,
  loading: false,
  error: null,
}

function messageOf(error) {
  return error?.body?.error ?? error?.message ?? 'Could not load quote history'
}

export function useQuoteHistory(instrument, kind = 'quotes') {
  const [state, setState] = useState(EMPTY)
  const key = instrument?.id ? `${instrument.id}|${kind}` : null
  const provider = instrument?.provider ?? null
  const symbol = instrument?.symbol ?? null
  const includeRaw = instrument?.grade === 'REFERENCE'
  const priceVersion = [instrument?.bid, instrument?.ask, instrument?.last, instrument?.value]
    .map((value) => value ?? '')
    .join('|')

  useEffect(() => {
    if (!key || !provider || !symbol) {
      setState(EMPTY)
      return undefined
    }

    const controller = new AbortController()
    setState((previous) =>
      previous.key === key
        ? { ...previous, error: null }
        : { ...EMPTY, key, loading: true },
    )

    apiGet(endpoints.marketData.quoteHistory(provider, symbol, 60, includeRaw, kind), {
      signal: controller.signal,
    })
      .then((payload) => {
        if (controller.signal.aborted) return
        setState({
          key,
          rows: Array.isArray(payload?.rows) ? payload.rows : [],
          hasBars: payload?.has_bars === true,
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

    return () => controller.abort()
  }, [key, provider, symbol, priceVersion, includeRaw, kind])

  if (state.key !== key) {
    return { ...EMPTY, key, loading: key != null }
  }
  return state
}
