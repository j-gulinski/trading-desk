import { useMemo, useRef, useState } from 'react'
import { apiGet } from '../services/apiClient.js'
import { endpoints } from '../services/endpoints.js'
import { useBufferedUpdates } from './useBufferedUpdates.js'
import { useSseStream } from './useSseStream.js'
import { useStreamSeed } from './useStreamSeed.js'
import { BOOK_RISK_EVENT, VALUATION_EVENT } from '../config/valuations.js'
import {
  bookRiskOf,
  bookRisksFromSeed,
  mergeBookRisks,
  mergeValuations,
  valuationOf,
  valuationsFromSeed,
} from '../domain/valuations.js'

export function useValuationFeed() {
  const [valuations, setValuations] = useState({})
  const [bookRisk, setBookRisk] = useState({})

  const duringSeed = useRef(null)
  const { push: pushUpdate, drop, clear } = useBufferedUpdates((pending) => {
    setValuations((previous) => mergeValuations(previous, pending))
  })

  const { status, reconnect } = useSseStream(endpoints.pricing.stream, {
    events: [VALUATION_EVENT, BOOK_RISK_EVENT],
    onEvent: (name, data) => {
      if (name === BOOK_RISK_EVENT) {
        const metric = bookRiskOf(data)
        if (!metric) return
        duringSeed.current?.risk.set(metric.id, metric)
        setBookRisk((previous) => mergeBookRisks(previous, [metric]))
        return
      }
      const update = valuationOf(data)
      if (!update) return

      const received = { ...update, receivedAtMs: Date.now() }
      duringSeed.current?.valuations.set(received.id, received)
      if (received.closed) {
        drop([received.id])
        setValuations((previous) => mergeValuations(previous, [received]))
        return
      }
      pushUpdate(received.id, received)
    },
  })

  const seedStatus = useStreamSeed(status, async (signal) => {
    // Rebuild both caches from this connection, including updates received during the reads.
    clear()
    const pending = { valuations: new Map(), risk: new Map() }
    duringSeed.current = pending
    try {
      const [valuationSeed, riskSeed] = await Promise.all([
        apiGet(endpoints.pricing.valuations, { signal, timeoutMs: 10000 }),
        apiGet(endpoints.pricing.bookRisk, { signal, timeoutMs: 10000 }),
      ])
      if (signal.aborted) return
      const current = mergeValuations({}, valuationsFromSeed(valuationSeed))
      setValuations(mergeValuations(current, pending.valuations.values()))
      const metrics = mergeBookRisks({}, bookRisksFromSeed(riskSeed))
      setBookRisk(mergeBookRisks(metrics, pending.risk.values()))
    } finally {
      if (duringSeed.current === pending) duringSeed.current = null
    }
  }, { reconnect, initial: false })

  return useMemo(
    () => ({ valuations, bookRisk, status, seedStatus }),
    [valuations, bookRisk, status, seedStatus],
  )
}
