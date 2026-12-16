export const STRATEGIES_POLL_INTERVAL_MS = 2000
export const BARS_POLL_INTERVAL_MS = 5000
// A LIVE strategy's stored signals are read again on this interval: a streamed signal carries no order id.
export const HISTORY_POLL_INTERVAL_MS = 5000
export const METRICS_POLL_INTERVAL_MS = 5000
// Creating a strategy checks the watchlist in Market Data before the runner answers.
export const CREATE_TIMEOUT_MS = 12000
// A preview can wait for Market Data to fetch the pair's bars from the provider.
export const PREVIEW_TIMEOUT_MS = 30000
export const PREVIEW_DEBOUNCE_MS = 400

// The bar each provider offers is listed by the Strategy service; this one is chosen first.
export const DEFAULT_BAR_INTERVAL = 60

export const TYPE_LABELS = {
  sma_crossover: 'SMA crossover',
  ema_crossover: 'EMA crossover',
  donchian_breakout: 'Donchian breakout',
  bollinger_reversion: 'Bollinger reversion',
  rsi_reversion: 'RSI reversion',
}

export const EXECUTION_MODES = ['PAPER', 'LIVE']
export const EXECUTION_MODE_LEVELS = { LIVE: 'final', PAPER: 'unknown' }
export const PAUSED = 'PAUSED'

export const REASON_LABELS = { STALE_DATA: 'Stale data' }

export const SIGNAL_FEED_LIMIT = 200
export const STRATEGY_SIGNALS_LIMIT = 50
export const SIGNALS_SEED_LIMIT = 100
export const ORDERS_LIMIT = 50

export const ORDER_OUTCOMES = {
  TRADE_ACTION_SENT: 'sent',
  TRADE_ACTION_FAILED: 'failed',
  POSITION_MISMATCH: 'position mismatch',
}

export const STRATEGY_COLUMNS = [
  { id: 'type', label: 'Strategy' },
  { id: 'mode', label: 'Mode' },
  { id: 'market', label: 'Market' },
  { id: 'bar', label: 'Bar' },
  { id: 'state', label: 'Signal' },
  { id: 'position', label: 'Position' },
  { id: 'reason', label: 'Reason' },
  { id: 'warmup', label: 'Warm-up', numeric: true },
  { id: 'lastClose', label: 'Last close', numeric: true },
  { id: 'barTime', label: 'Bar time' },
  { id: 'data', label: 'Data' },
]

export const SIGNAL_COLUMNS = [
  { id: 'entry', label: 'Entry' },
  { id: 'entryPrice', label: 'Entry price', numeric: true },
  { id: 'exit', label: 'Exit' },
  { id: 'exitPrice', label: 'Exit price', numeric: true },
  { id: 'bars', label: 'Bars', numeric: true },
  { id: 'result', label: 'Result', numeric: true },
]

export const STRATEGY_SIGNAL_COLUMNS = [
  { id: 'time', label: 'Time' },
  { id: 'change', label: 'State' },
  { id: 'reason', label: 'Reason' },
  { id: 'price', label: 'Price', numeric: true },
  { id: 'latency', label: 'Latency', numeric: true },
]

export const ORDER_SIGNAL_COLUMN = { id: 'order', label: 'Order' }

export const LIVE_SIGNAL_COLUMNS = [
  { id: 'time', label: 'Time' },
  { id: 'strategy', label: 'Strategy' },
  { id: 'market', label: 'Market' },
  { id: 'mode', label: 'Mode' },
  { id: 'change', label: 'State' },
  { id: 'reason', label: 'Reason' },
  { id: 'price', label: 'Price', numeric: true },
  { id: 'latency', label: 'Latency', numeric: true },
]

export const ORDER_COLUMNS = [
  { id: 'time', label: 'Time' },
  { id: 'outcome', label: 'Outcome' },
  { id: 'message', label: 'Message', cellClass: 'data-table__cell--wrap' },
  { id: 'order', label: 'Order' },
]

export const STRATEGY_TRADE_COLUMNS = [
  { id: 'opened', label: 'Opened' },
  { id: 'entryPrice', label: 'Entry price', numeric: true },
  { id: 'closed', label: 'Closed' },
  { id: 'exitPrice', label: 'Exit price', numeric: true },
  { id: 'status', label: 'Status' },
  { id: 'pnl', label: 'PnL', numeric: true },
]

export const TRADE_STATUS_PILLS = {
  ACTIVE: { label: 'OPEN', level: 'info' },
  CLOSED: { label: 'CLOSED', level: 'closed' },
  CANCELLED: { label: 'CANCELLED', level: 'warning' },
}

export const STATE_LEVELS = { LONG: 'healthy', FLAT: 'info', WAIT: 'warning' }

// Indicators on a 0–100 scale get their own chart below the price.
export const OSCILLATORS = ['rsi']
export const INDICATOR_COLORS = ['var(--accent)', 'var(--info)', 'var(--warn)']
