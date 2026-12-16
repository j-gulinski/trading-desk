export const BLOTTER_POLL_INTERVAL_MS = 60000

export const TRADE_REFETCH_MIN_MS = 2000

export const TRADE_STREAM_EVENTS = [
  'trade_opened',
  'trade_closed',
  'trades_reassigned',
  'trade_action_rejected',
  'book_updated',
]

export const TRADE_PAGE_SIZE = 50

export const TRADE_HISTORY_FETCH_LIMIT = 250

export const TRADE_COLUMNS = [
  {
    id: 'trade',
    label: 'Trade',
    required: true,
    sortable: true,
    defaultDirection: 'asc',
    cellClass: 'data-table__cell--key',
  },
  { id: 'book', label: 'Book', required: true, sortable: true, defaultDirection: 'asc' },
  { id: 'source', label: 'Source', sortable: true, defaultDirection: 'asc' },
  { id: 'assetClass', label: 'Class', sortable: true, defaultDirection: 'asc' },
  { id: 'symbol', label: 'Instrument', sortable: true, defaultDirection: 'asc' },
  { id: 'side', label: 'Position', sortable: true, defaultDirection: 'asc' },
  {
    id: 'quantity',
    label: 'Size',
    sortable: true,
    defaultDirection: 'desc',
    numeric: true,
  },
  {
    id: 'entry',
    label: 'Entry value',
    sortable: true,
    defaultDirection: 'desc',
    numeric: true,
  },
  {
    id: 'provider',
    label: 'Pricing source',
    sortable: true,
    defaultDirection: 'asc',
  },
  {
    id: 'price',
    label: 'Current value',
    sortable: true,
    snapshot: true,
    defaultDirection: 'desc',
    numeric: true,
  },
  {
    id: 'fairValue',
    label: 'Position value',
    required: true,
    sortable: true,
    snapshot: true,
    defaultDirection: 'desc',
    numeric: true,
    headerNote: 'native currency',
  },
  {
    id: 'pnl',
    label: 'PnL',
    required: true,
    sortable: true,
    snapshot: true,
    defaultDirection: 'desc',
    numeric: true,
    headerNote: 'native currency',
  },
  {
    id: 'return',
    label: 'Return',
    sortable: true,
    snapshot: true,
    defaultDirection: 'desc',
    numeric: true,
  },
  {
    id: 'opened',
    label: 'Opened',
    sortable: true,
    defaultDirection: 'desc',
    numeric: true,
    headerClass: 'data-table__cell--time',
    cellClass: 'data-table__cell--time',
  },
  {
    id: 'updated',
    label: 'Valued at',
    sortable: true,
    snapshot: true,
    defaultDirection: 'desc',
    numeric: true,
    headerClass: 'data-table__cell--time',
    cellClass: 'data-table__cell--time',
  },
  {
    id: 'valuation',
    label: 'Valuation status',
    required: true,
    sortable: true,
    snapshot: true,
    defaultDirection: 'desc',
  },
]

export const DEFAULT_TRADE_COLUMNS = [
  'trade',
  'book',
  'source',
  'symbol',
  'side',
  'quantity',
  'entry',
  'provider',
  'price',
  'fairValue',
  'pnl',
  'valuation',
]

export const TRADE_SOURCE_LABELS = {
  TRADING_TICKET: 'Ticket',
  STRATEGY_SERVICE: 'Strategy',
}

export const DEFAULT_TRADE_SORT = { column: 'pnl', direction: 'desc' }

export const TRADE_FALLBACK_SORT = { column: 'trade', direction: 'asc' }
