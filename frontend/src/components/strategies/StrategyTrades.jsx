import Panel from '../Panel.jsx'
import EmptyState from '../EmptyState.jsx'
import LoadingSkeleton from '../LoadingSkeleton.jsx'
import DataTable from '../tables/DataTable.jsx'
import MoneyCell from '../tables/MoneyCell.jsx'
import StatusPill from '../status/StatusPill.jsx'
import { useStrategyTrades } from '../../hooks/useStrategies.js'
import { directionOf, formatUnitPrice } from '../../domain/formatting.js'
import { quoteTimeLabel } from '../../domain/strategies.js'
import { toNum } from '../../domain/values.js'
import { STRATEGY_TRADE_COLUMNS, TRADE_STATUS_PILLS } from '../../config/strategies.js'

function pnlOf(trade) {
  return toNum(trade.latest_valuation?.total_pnl)
}

function renderCell(column, trade) {
  switch (column.id) {
    case 'opened':
      return quoteTimeLabel(trade.opened_at, { exact: false })
    case 'entryPrice':
      return formatUnitPrice(toNum(trade.trade_price), trade.asset_class)
    case 'closed':
      return quoteTimeLabel(trade.closed_at, { exact: false })
    case 'exitPrice':
      return formatUnitPrice(toNum(trade.close_price), trade.asset_class)
    case 'status': {
      const pill = TRADE_STATUS_PILLS[trade.status] ?? { label: trade.status ?? '—', level: 'unknown' }
      return <StatusPill level={pill.level} label={pill.label} compact />
    }
    case 'pnl':
      return (
        <MoneyCell
          value={pnlOf(trade)}
          currency={trade.latest_valuation?.currency ?? trade.currency}
          signed
        />
      )
    default:
      return null
  }
}

function cellClassName(column, trade) {
  return column.id === 'pnl' ? `delta delta--${directionOf(pnlOf(trade))}` : null
}

export default function StrategyTrades({ orderIds, signalsLoading }) {
  const trades = useStrategyTrades(orderIds)
  const rows = Array.isArray(trades.data) ? trades.data : []

  let content
  if (trades.loading || (signalsLoading && rows.length === 0)) {
    content = <LoadingSkeleton variant="list" rows={3} label="Loading trades" />
  } else if (trades.error != null && trades.data == null) {
    content = <EmptyState message="Blotter service unavailable — retrying." />
  } else if (rows.length === 0) {
    content = <EmptyState message="No trades opened by this strategy yet." />
  } else {
    content = (
      <DataTable
        columns={STRATEGY_TRADE_COLUMNS}
        rows={rows}
        rowKey={(trade) => trade.trade_id}
        renderCell={renderCell}
        cellClassName={cellClassName}
        caption="Trades opened by this strategy"
        wrapClassName="data-table-wrap--scroll"
        minWidth={540}
      />
    )
  }

  return (
    <Panel title="TRADES" meta={trades.data == null ? null : `${rows.length} ${rows.length === 1 ? 'trade' : 'trades'}`}>
      {content}
    </Panel>
  )
}
