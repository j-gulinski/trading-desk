import { useMemo, useState } from 'react'
import { endpoints } from '../services/endpoints.js'
import { useSseStream } from './useSseStream.js'
import { SIGNAL_FEED_LIMIT } from '../config/strategies.js'

export function useSignalFeed() {
  const [signals, setSignals] = useState([])

  const { status } = useSseStream(endpoints.strategy.signalsStream, {
    events: ['signal_update'],
    onEvent: (_name, data) => {
      if (typeof data?.signal_id !== 'string') return
      setSignals((previous) => [
        data,
        ...previous.filter((signal) => signal.signal_id !== data.signal_id),
      ].slice(0, SIGNAL_FEED_LIMIT))
    },
  })

  return useMemo(() => ({ signals, status }), [signals, status])
}
