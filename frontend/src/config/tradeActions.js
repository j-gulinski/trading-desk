export const FEED_POLL_INTERVAL_MS = 3000

export const FEED_LIMIT = 50
export const TRADE_QUANTITY_BOUNDS = { min: 1, max: 1000000 }

export const FEED_SERVICE = 'trade-action-service'
export const FEED_EVENT_TYPES = [
  'TRADE_CREATED',
  'TRADE_CLOSED',
  'TRADE_REASSIGNED',
  'ACTION_REJECTED',
  'ACTION_FAILED',
]

// After a 202 the outcome is awaited on the trade stream; the status read covers events
// missed while the stream was disconnected.
export const ORDER_EVENT_GRACE_MS = 2000

export const ORDER_STATUS_POLL_MS = 1000

export const ORDER_WAIT_MS = 15000
