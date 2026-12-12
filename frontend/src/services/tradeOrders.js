import { apiGet, apiPost } from './apiClient.js'
import { endpoints } from './endpoints.js'
import {
  ORDER_EVENT_GRACE_MS,
  ORDER_STATUS_POLL_MS,
  ORDER_WAIT_MS,
} from '../config/tradeActions.js'

const EXECUTED_EVENTS = ['trade_opened', 'trade_closed', 'trades_reassigned']

function outcomeOfEvent(type, data) {
  if (EXECUTED_EVENTS.includes(type)) return { status: 'EXECUTED', result: data.result }
  if (type === 'trade_action_rejected') return { status: 'REJECTED', reason: data.reason }
  return null
}

function outcomeOfStatus(body) {
  if (body?.order_status === 'EXECUTED') return { status: 'EXECUTED', result: body.result }
  if (body?.order_status === 'REJECTED') return { status: 'REJECTED', reason: body.reject_reason }
  return null
}

function abortError(signal) {
  return signal.reason ?? new DOMException('Aborted', 'AbortError')
}

// Resolves with EXECUTED {result}, REJECTED {reason}, NOT_RECEIVED (the service no longer
// knows the key) or PENDING (no outcome within ORDER_WAIT_MS); rejects when signal aborts.
function awaitOrderOutcome(clientRequestId, tradeFeed, { signal } = {}) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(abortError(signal))
      return
    }
    const deadline = Date.now() + ORDER_WAIT_MS
    const reads = new AbortController()
    let pollTimer = null
    let settled = false

    function settle(finish) {
      if (settled) return
      settled = true
      clearTimeout(pollTimer)
      clearTimeout(limitTimer)
      unsubscribe()
      reads.abort()
      signal?.removeEventListener('abort', onAbort)
      finish()
    }

    function finish(outcome) {
      if (outcome != null) settle(() => resolve(outcome))
    }

    function onAbort() {
      settle(() => reject(abortError(signal)))
    }

    async function poll() {
      try {
        const body = await apiGet(endpoints.tradeAction.order(clientRequestId), {
          signal: reads.signal,
          timeoutMs: Math.max(deadline - Date.now(), 1),
        })
        finish(outcomeOfStatus(body))
      } catch (error) {
        if (error?.status === 404) finish({ status: 'NOT_RECEIVED' })
      }
      if (!settled) pollTimer = setTimeout(poll, ORDER_STATUS_POLL_MS)
    }

    const unsubscribe = tradeFeed.subscribe((type, data) => {
      if (data?.client_request_id === clientRequestId) finish(outcomeOfEvent(type, data))
    })
    const limitTimer = setTimeout(() => finish({ status: 'PENDING' }), ORDER_WAIT_MS)
    signal?.addEventListener('abort', onAbort)
    pollTimer = setTimeout(poll, ORDER_EVENT_GRACE_MS)

    // The outcome may have streamed before the 202 arrived, or before this resend.
    const known = tradeFeed.outcomeFor(clientRequestId)
    if (known != null) finish(outcomeOfEvent(known.type, known.data))
  })
}

// Sends the intent and waits for its outcome. A failed send other than a 4xx leaves the
// outcome unknown: BUSY, and the caller resends with the same client_request_id.
export async function submitOrder(intent, tradeFeed, { signal, onAccepted } = {}) {
  try {
    await apiPost(endpoints.tradeAction.submit, intent, { signal })
  } catch (error) {
    if (signal?.aborted) throw abortError(signal)
    if (error?.status == null || error.status >= 500) return { status: 'BUSY' }
    const reason = typeof error.body?.error === 'string' ? error.body.error : 'order not accepted'
    return { status: 'REJECTED', reason }
  }
  onAccepted?.()
  return awaitOrderOutcome(intent.client_request_id, tradeFeed, { signal })
}
