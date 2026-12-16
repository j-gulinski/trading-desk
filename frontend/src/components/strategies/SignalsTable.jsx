import DataTable from '../tables/DataTable.jsx'
import EmptyState from '../EmptyState.jsx'
import { formatUnitPrice } from '../../domain/formatting.js'
import { formatResult, isOpen, quoteTimeLabel, resultTone } from '../../domain/strategies.js'
import { SIGNAL_COLUMNS } from '../../config/strategies.js'

// Rows are numbered from `firstNumber`, matching the chart's spans.
export default function SignalsTable({ signals, firstNumber = 1, empty, caption, assetClass, highlight, onHighlight }) {
  if (signals.length === 0) return <EmptyState message={empty} />
  const rows = signals.map((signal, index) => ({ ...signal, number: firstNumber + index })).reverse()

  function renderCell(column, row) {
    switch (column.id) {
      case 'entry':
        return quoteTimeLabel(row.entry_time)
      case 'entryPrice':
        return formatUnitPrice(row.entry_price, assetClass)
      case 'exit':
        return isOpen(row)
          ? <span className="strategy-open">{row.status.toLowerCase()}</span>
          : quoteTimeLabel(row.exit_time)
      case 'exitPrice':
        return isOpen(row) ? '—' : formatUnitPrice(row.exit_price, assetClass)
      case 'bars':
        return row.bars
      case 'result':
        return (
          <span className={`strategy-result strategy-result--${resultTone(row.return)}`}>
            {formatResult(row.return)}
          </span>
        )
      default:
        return null
    }
  }

  return (
    <DataTable
      columns={SIGNAL_COLUMNS}
      rows={rows}
      rowKey={(row) => row.number}
      renderCell={renderCell}
      rowClassName={(row) => (row.number === highlight ? 'data-table__row--selected' : null)}
      onRowMouseEnter={(row) => onHighlight(row.number)}
      onRowMouseLeave={() => onHighlight(null)}
      caption={caption}
      wrapClassName="data-table-wrap--scroll"
      minWidth={520}
    />
  )
}
