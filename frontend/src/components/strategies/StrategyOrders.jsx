import Panel from '../Panel.jsx'
import EmptyState from '../EmptyState.jsx'
import LoadingSkeleton from '../LoadingSkeleton.jsx'
import DataTable from '../tables/DataTable.jsx'
import StatusPill from '../status/StatusPill.jsx'
import { useStrategyOrders } from '../../hooks/useStrategies.js'
import { normalizeAuditEvents } from '../../domain/auditEvents.js'
import { formatClockTime, formatShortId } from '../../domain/formatting.js'
import { ORDER_COLUMNS, ORDER_OUTCOMES } from '../../config/strategies.js'

function renderCell(column, order) {
  switch (column.id) {
    case 'time':
      return formatClockTime(order.createdAtMs, { day: true })
    case 'outcome':
      return <StatusPill level={order.tone} label={ORDER_OUTCOMES[order.eventType] ?? order.eventType} compact />
    case 'message':
      return order.message || '—'
    case 'order':
      return formatShortId(order.correlationId)
    default:
      return null
  }
}

export default function StrategyOrders({ strategyId }) {
  const orders = useStrategyOrders(strategyId)
  const rows = normalizeAuditEvents(orders.data)

  let content
  if (orders.loading) {
    content = <LoadingSkeleton variant="list" rows={3} label="Loading orders" />
  } else if (orders.error != null && orders.data == null) {
    content = <EmptyState message="Monitoring service unavailable — retrying." />
  } else if (rows.length === 0) {
    content = <EmptyState message="No orders sent yet." />
  } else {
    content = (
      <DataTable
        columns={ORDER_COLUMNS}
        rows={rows}
        rowKey={(order) => order.id}
        renderCell={renderCell}
        caption="Orders sent by this strategy"
        wrapClassName="data-table-wrap--scroll"
        minWidth={520}
      />
    )
  }

  return (
    <Panel title="ORDERS" meta={orders.data == null ? null : `${rows.length} recent`}>
      {content}
    </Panel>
  )
}
