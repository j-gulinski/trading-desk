import { useMarketFeed } from '../hooks/useMarketFeed.js'
import { useSignalFeed } from '../hooks/useSignalFeed.js'
import { useValuationFeed } from '../hooks/useValuationFeed.js'
import { MarketFeedContext, SignalFeedContext, ValuationFeedContext } from './feedContext.js'

export function FeedProvider({ children }) {
  const marketFeed = useMarketFeed()
  const valuationFeed = useValuationFeed()
  const signalFeed = useSignalFeed()

  return (
    <MarketFeedContext.Provider value={marketFeed}>
      <ValuationFeedContext.Provider value={valuationFeed}>
        <SignalFeedContext.Provider value={signalFeed}>
          {children}
        </SignalFeedContext.Provider>
      </ValuationFeedContext.Provider>
    </MarketFeedContext.Provider>
  )
}
