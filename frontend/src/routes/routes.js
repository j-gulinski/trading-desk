import SystemOverview from '../views/SystemOverview/SystemOverview.jsx'
import TradeActions from '../views/TradeActions/TradeActions.jsx'
import Logs from '../views/Logs/Logs.jsx'
import BusinessOverview from '../views/BusinessOverview/BusinessOverview.jsx'
import MarketData from '../views/MarketData/MarketData.jsx'
import Valuations from '../views/Valuations/Valuations.jsx'
import Books from '../views/Books/Books.jsx'
import Trades from '../views/Trades/Trades.jsx'
import Strategies from '../views/Strategies/Strategies.jsx'
import Signals from '../views/Signals/Signals.jsx'

export const ROUTES = [
  { path: '', label: 'System Overview', subtitle: 'service health, streams & errors', group: 'SYSTEM', component: SystemOverview },
  { path: 'trade-actions', label: 'Trade Actions', subtitle: 'opened, closed, moved & rejected actions', group: 'SYSTEM', component: TradeActions },
  { path: 'signals', label: 'Signals', subtitle: 'signal latency, strategy counters & live signals', group: 'SYSTEM', component: Signals },
  { path: 'logs', label: 'Logs', subtitle: 'central log stream — live tail across services', group: 'SYSTEM', component: Logs },

  { path: 'business-overview', label: 'Business Overview', subtitle: 'top-level PnL, book risk & valuation freshness', group: 'TRADING', component: BusinessOverview },
  { path: 'market-data', label: 'Market Data', subtitle: 'provider watchlist and live quotes', group: 'TRADING', component: MarketData },
  { path: 'valuations', label: 'Valuations & Risk', subtitle: 'position value, PnL, alpha & beta', group: 'TRADING', component: Valuations },
  { path: 'books', label: 'Books', subtitle: 'manage trading books', group: 'TRADING', component: Books },
  { path: 'trades', label: 'Trades & PnL', subtitle: 'operational blotter — trades, valuations & audit', group: 'TRADING', component: Trades },
  { path: 'strategies', label: 'Strategies', subtitle: 'bar series, indicators & signal states', group: 'TRADING', component: Strategies },
]

export const GROUP_ORDER = ['SYSTEM', 'TRADING']

export function findRoute(path) {
  return ROUTES.find((r) => r.path === path) ?? ROUTES[0]
}
