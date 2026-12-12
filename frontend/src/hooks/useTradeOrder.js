import { useEffect, useRef, useState } from 'react'
import { useTradeFeedContext } from '../providers/feedContext.js'
import { submitOrder } from '../services/tradeOrders.js'

const TERMINAL = ['EXECUTED', 'REJECTED']

// Holds one client_request_id until the order reaches a terminal outcome, so every resend
// after an unknown outcome reuses it and the service can recognise the repeat. The service
// does not compare payloads, so the intent first sent under the key is held and every resend
// sends it again: one key is one order.
export function useTradeOrder(newRequestId) {
  const tradeFeed = useTradeFeedContext()
  const [requestId, setRequestId] = useState(newRequestId)
  const [held, setHeld] = useState(null)
  const [phase, setPhase] = useState(null)
  const controllerRef = useRef(null)

  useEffect(() => () => controllerRef.current?.abort(), [])

  function renew() {
    setHeld(null)
    setRequestId(newRequestId())
  }

  // Sends the held intent when there is one, otherwise intent. Resolves with the outcome, or
  // null when the send was superseded or the caller unmounted.
  async function send(intent) {
    const sent = held ?? intent
    setHeld(sent)
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    setPhase('SENDING')
    let outcome
    try {
      outcome = await submitOrder(sent, tradeFeed, {
        signal: controller.signal,
        onAccepted: () => setPhase('ACCEPTED'),
      })
    } catch (error) {
      if (controller.signal.aborted) return null
      throw error
    }
    setPhase(null)
    if (TERMINAL.includes(outcome.status)) renew()
    return outcome
  }

  // Abandons the held order; a later send starts a new one under a new key.
  function reset() {
    controllerRef.current?.abort()
    setPhase(null)
    renew()
  }

  return { requestId, held, phase, send, reset }
}
