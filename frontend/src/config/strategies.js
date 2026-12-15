export const STRATEGIES_POLL_INTERVAL_MS = 2000
export const BARS_POLL_INTERVAL_MS = 5000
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

export const STRATEGY_COLUMNS = [
  { id: 'type', label: 'Strategy' },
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

export const STATE_LEVELS = { LONG: 'healthy', FLAT: 'info', WAIT: 'warning' }

// Indicators on a 0–100 scale get their own chart below the price.
export const OSCILLATORS = ['rsi']
export const INDICATOR_COLORS = ['var(--accent)', 'var(--info)', 'var(--warn)']
