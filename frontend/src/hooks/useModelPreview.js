import { useEffect, useRef, useState } from 'react'
import { apiPost } from '../services/apiClient.js'
import { endpoints } from '../services/endpoints.js'
import { describeApiError } from '../domain/apiErrors.js'

const PREVIEW_DEBOUNCE_MS = 500
const REVISION_RETRY_MS = 500
const MARKET_REFRESH_MIN_MS = 500

function amountOf(value) {
  if (value == null) return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

function previewOf(response) {
  const price = amountOf(response?.price)
  if (price == null) return null
  return {
    price,
    quotedPrice: amountOf(response?.quoted_price),
    positionValue: amountOf(response?.position_value),
    quantity: amountOf(response?.quantity),
    atMs: Date.now(),
    fixedLegValue: Number(response?.fixed_leg_pv),
    floatingLegValue: Number(response?.floating_leg_pv),
    parRate: response?.par_rate == null ? null : Number(response.par_rate),
  }
}

const IDLE = { inputKey: null, marketKey: null, preview: null, error: null }

// Ticket price from Pricing `/price`. `inputKey` names the ticket inputs: a change blanks the
// result and is debounced. `marketKey` names the market revisions the body expects: a change
// keeps the last result visible and refreshes it once the request in flight (if any) returns,
// at most once per MARKET_REFRESH_MIN_MS, always pricing the latest revisions. Pricing answers 409
// while its market state differs from the expected revisions; the request is then retried.
export function useModelPreview({ enabled, inputKey, marketKey, buildBody }) {
  const [state, setState] = useState(IDLE)
  const bodyRef = useRef(buildBody)
  bodyRef.current = buildBody
  const marketKeyRef = useRef(marketKey)
  marketKeyRef.current = marketKey
  const refreshRef = useRef(() => {})

  useEffect(() => {
    if (!enabled) {
      setState((current) => (current === IDLE ? current : IDLE))
      return undefined
    }
    const controller = new AbortController()
    let timer = null
    let inFlight = false
    let lastSentAt = -Infinity
    setState({ ...IDLE, inputKey })

    function schedule(delayMs) {
      if (timer != null || inFlight || controller.signal.aborted) return
      timer = window.setTimeout(send, delayMs)
    }

    function scheduleMarketRefresh() {
      schedule(Math.max(0, lastSentAt + MARKET_REFRESH_MIN_MS - Date.now()))
    }

    async function send() {
      timer = null
      inFlight = true
      lastSentAt = Date.now()
      const sentMarketKey = marketKeyRef.current
      let retryMs = 0
      try {
        const response = await apiPost(endpoints.pricing.price, bodyRef.current(), {
          signal: controller.signal,
        })
        setState({ inputKey, marketKey: sentMarketKey, preview: previewOf(response), error: null })
      } catch (err) {
        if (controller.signal.aborted) return
        const error = describeApiError(err, {
          service: 'Pricing service',
          outcome: 'no price yet.',
        })
        if (err?.status === 409) {
          // The last answer stays on screen, marked as refreshing, until the retry lands.
          setState((current) => ({ ...current, error: current.preview == null ? error : null }))
          retryMs = REVISION_RETRY_MS
        } else {
          setState({ inputKey, marketKey: sentMarketKey, preview: null, error })
        }
      } finally {
        inFlight = false
      }
      if (retryMs > 0) schedule(retryMs)
      else if (marketKeyRef.current !== sentMarketKey) scheduleMarketRefresh()
    }

    refreshRef.current = scheduleMarketRefresh
    schedule(PREVIEW_DEBOUNCE_MS)
    return () => {
      refreshRef.current = () => {}
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [enabled, inputKey])

  useEffect(() => {
    refreshRef.current()
  }, [marketKey])

  const current = enabled && state.inputKey === inputKey
  const preview = current ? state.preview : null
  const previewError = current ? state.error : null
  return {
    preview,
    previewError,
    previewLoading: enabled && preview == null && previewError == null,
    previewRefreshing: preview != null && state.marketKey !== marketKey,
  }
}
