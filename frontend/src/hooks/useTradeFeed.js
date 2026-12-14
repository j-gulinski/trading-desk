import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { endpoints } from '../services/endpoints.js'
import { useSseStream } from './useSseStream.js'
import { TRADE_REFETCH_MIN_MS, TRADE_STREAM_EVENTS } from '../config/trades.js'

const OUTCOME_LIMIT = 200

export function useTradeFeed(enabled) {
  const [tradeVersion, setTradeVersion] = useState(0)
  const outcomesRef = useRef(new Map())
  const listenersRef = useRef(new Set())
  const publishedAtRef = useRef(-Infinity)
  const timerRef = useRef(null)

  // A change inside the window schedules one publish at its end, so the last event of a
  // burst still reaches consumers.
  const bump = useCallback(() => {
    if (timerRef.current != null) return
    const publish = () => {
      timerRef.current = null
      publishedAtRef.current = Date.now()
      setTradeVersion((version) => version + 1)
    }
    const waitMs = publishedAtRef.current + TRADE_REFETCH_MIN_MS - Date.now()
    if (waitMs <= 0) publish()
    else timerRef.current = setTimeout(publish, waitMs)
  }, [])

  useEffect(() => () => {
    clearTimeout(timerRef.current)
    timerRef.current = null
  }, [])

  const { status } = useSseStream(enabled ? endpoints.tradeAction.stream : null, {
    events: TRADE_STREAM_EVENTS,
    onOpen: bump,
    onEvent: (type, data) => {
      const clientRequestId = data?.client_request_id
      if (clientRequestId != null) {
        const outcomes = outcomesRef.current
        outcomes.delete(clientRequestId)
        outcomes.set(clientRequestId, { type, data })
        if (outcomes.size > OUTCOME_LIMIT) outcomes.delete(outcomes.keys().next().value)
        for (const listener of listenersRef.current) listener(type, data)
      }
      // A rejection changes no trade.
      if (type !== 'trade_action_rejected') bump()
    },
  })

  const outcomeFor = useCallback(
    (clientRequestId) => outcomesRef.current.get(clientRequestId) ?? null,
    [],
  )

  const subscribe = useCallback((listener) => {
    listenersRef.current.add(listener)
    return () => listenersRef.current.delete(listener)
  }, [])

  return useMemo(
    () => ({ tradeVersion, status, outcomeFor, subscribe }),
    [tradeVersion, status, outcomeFor, subscribe],
  )
}
