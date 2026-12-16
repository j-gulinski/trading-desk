import DataTable from '../tables/DataTable.jsx'
import ModeBadge from './ModeBadge.jsx'
import StateChange from './StateChange.jsx'
import { formatShortId, formatUnitPrice } from '../../domain/formatting.js'
import {
  formatLatency,
  marketLabel,
  paramsLabel,
  quoteTimeLabel,
  reasonLabel,
  typeLabel,
} from '../../domain/strategies.js'
import { PAUSED } from '../../config/strategies.js'

// `strategyOf` gives the signal's strategy, null for a deleted one, undefined while unknown.
export default function SignalEventsTable({ signals, columns, strategyOf, caption, minWidth }) {
  function renderCell(column, signal) {
    const strategy = strategyOf(signal)
    switch (column.id) {
      case 'time':
        return quoteTimeLabel(signal.emitted_at, { exact: false })
      case 'strategy': {
        if (strategy === null) return formatShortId(signal.strategy_id)
        const type = strategy?.type ?? signal.type
        return (
          <a className="strategy-link" href={`#/strategies/${signal.strategy_id}`}>
            <strong>{type == null ? formatShortId(signal.strategy_id) : typeLabel(type)}</strong>
            {strategy != null && <span>{paramsLabel(strategy.params)}</span>}
          </a>
        )
      }
      case 'market':
        return marketLabel(signal)
      case 'mode':
        return <ModeBadge mode={strategy?.execution_mode} paused={strategy?.status === PAUSED} />
      case 'change':
        return <StateChange from={signal.previous_state} to={signal.state} />
      case 'reason':
        return reasonLabel(signal.reason)
      case 'price':
        return signal.price == null ? '—' : formatUnitPrice(signal.price, strategy?.asset_class)
      case 'latency':
        return formatLatency(signal.latency_us)
      case 'order':
        return formatShortId(signal.trade_client_request_id)
      default:
        return null
    }
  }

  return (
    <DataTable
      columns={columns}
      rows={signals}
      rowKey={(signal) => signal.signal_id}
      renderCell={renderCell}
      caption={caption}
      wrapClassName="data-table-wrap--scroll"
      minWidth={minWidth}
    />
  )
}
