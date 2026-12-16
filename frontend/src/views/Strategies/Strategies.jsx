import { useEffect, useState } from 'react'
import { useStrategies, useStrategyFormData } from '../../hooks/useStrategies.js'
import { apiDelete } from '../../services/apiClient.js'
import { endpoints } from '../../services/endpoints.js'
import { describeApiError } from '../../domain/apiErrors.js'
import { formatNumber, formatUnitPrice } from '../../domain/formatting.js'
import {
  createRequestOf,
  dataStateOf,
  intervalLabel,
  marketLabel,
  pairIdOf,
  paramsLabel,
  quoteTimeLabel,
  reasonLabel,
  typeLabel,
  warmupLabel,
} from '../../domain/strategies.js'
import { PAUSED, STATE_LEVELS, STRATEGY_COLUMNS } from '../../config/strategies.js'
import Panel from '../../components/Panel.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import LoadingSkeleton from '../../components/LoadingSkeleton.jsx'
import DataTable from '../../components/tables/DataTable.jsx'
import StatusPill from '../../components/status/StatusPill.jsx'
import ConfirmPanel from '../../components/panel/ConfirmPanel.jsx'
import ModeBadge from '../../components/strategies/ModeBadge.jsx'
import NewStrategyPanel from '../../components/strategies/NewStrategyPanel.jsx'
import EditParamsPanel from '../../components/strategies/EditParamsPanel.jsx'
import StrategyScreen from './StrategyScreen.jsx'
import { PANEL_ID, usePanelCoordinator } from '../../layout/panelContext.js'

function renderCell(column, strategy) {
  switch (column.id) {
    case 'type':
      return (
        <a className="strategy-link" href={`#/strategies/${strategy.strategy_id}`} tabIndex={-1}>
          <strong>{typeLabel(strategy.type)}</strong>
          <span>{paramsLabel(strategy.params)}</span>
        </a>
      )
    case 'mode':
      return <ModeBadge mode={strategy.execution_mode} paused={strategy.status === PAUSED} />
    case 'market':
      return marketLabel(strategy)
    case 'bar':
      return intervalLabel(strategy.bar_interval_seconds)
    case 'state':
      return <StatusPill level={STATE_LEVELS[strategy.state] ?? 'unknown'} label={strategy.state} compact />
    case 'reason':
      return reasonLabel(strategy.reason)
    case 'warmup':
      return warmupLabel(strategy.warmup)
    case 'lastClose':
      return strategy.last_price == null ? '—' : formatUnitPrice(strategy.last_price, strategy.asset_class)
    case 'barTime':
      return quoteTimeLabel(strategy.last_bar_time)
    case 'position':
      return <StatusPill level={STATE_LEVELS[strategy.position] ?? 'unknown'} label={strategy.position} compact />
    case 'data': {
      const data = dataStateOf(strategy)
      return <StatusPill level={data.level} label={data.label} title={strategy.last_error ?? undefined} compact />
    }
    default:
      return null
  }
}

function presetOf(strategy) {
  return {
    title: 'Duplicate strategy',
    type: strategy.type,
    params: strategy.params,
    pairId: pairIdOf(strategy.market_data_provider, strategy.symbol),
    interval: strategy.bar_interval_seconds,
    mode: strategy.execution_mode,
    bookId: strategy.book_id ?? '',
    quantity: strategy.quantity ?? '',
  }
}

function openStrategy(strategyId) {
  window.location.hash = `/strategies/${strategyId}`
}

export default function Strategies({ subpath }) {
  const strategyId = subpath || null
  const strategies = useStrategies()
  const formData = useStrategyFormData()
  const { activePanel, openPanel, closePanel: closeActivePanel } = usePanelCoordinator()
  const [panel, setPanel] = useState(null)

  const rows = strategies.data ?? []
  const unavailable = strategies.error != null && strategies.data == null

  function open(next) {
    setPanel(next)
    openPanel(PANEL_ID.strategies)
  }

  function close() {
    setPanel(null)
    closeActivePanel(PANEL_ID.strategies)
  }

  useEffect(() => {
    if (panel != null && activePanel !== PANEL_ID.strategies) setPanel(null)
  }, [activePanel, panel])

  // A panel belongs to the page it was opened on: moving between the list and a strategy closes it.
  useEffect(() => {
    setPanel(null)
    closeActivePanel(PANEL_ID.strategies)
  }, [strategyId, closeActivePanel])

  // Market Data links here with ?create=PROVIDER:SYMBOL to start a strategy on that pair.
  useEffect(() => {
    const pairId = createRequestOf(window.location.hash)
    if (pairId == null) return
    window.history.replaceState(null, '', '#/strategies')
    setPanel({ type: 'create', preset: { pairId } })
    openPanel(PANEL_ID.strategies)
  }, [openPanel])

  let content
  if (strategies.loading) {
    content = <LoadingSkeleton variant="list" label="Loading strategies" />
  } else if (unavailable) {
    content = <EmptyState message="Strategy service unavailable — retrying." />
  } else if (rows.length === 0) {
    content = (
      <div className="strategies-empty">
        <p>No strategies yet.</p>
        <button type="button" className="strategies-button" data-panel-trigger onClick={() => open({ type: 'create' })}>
          Create the first strategy
        </button>
      </div>
    )
  } else {
    content = (
      <DataTable
        columns={STRATEGY_COLUMNS}
        rows={rows}
        rowKey={(row) => row.strategy_id}
        renderCell={renderCell}
        onRowClick={(row) => openStrategy(row.strategy_id)}
        caption="Strategies"
        tableClassName="strategies-table"
        minWidth={980}
      />
    )
  }

  return (
    <>
      {strategyId == null ? (
        <section className="page">
          <div className="strategies-header">
            <span className="strategies-header__meta">
              {formatNumber(rows.length)} {rows.length === 1 ? 'strategy' : 'strategies'}
            </span>
            <button
              type="button"
              className="strategies-button"
              data-panel-trigger
              onClick={() => open({ type: 'create' })}
            >
              + New strategy
            </button>
          </div>
          <Panel title="STRATEGIES">{content}</Panel>
        </section>
      ) : (
        <StrategyScreen
          key={strategyId}
          strategyId={strategyId}
          books={formData.books}
          onEdit={(strategy, onSaved) => open({ type: 'edit', strategy, onSaved })}
          onDuplicate={(strategy) => open({ type: 'create', preset: presetOf(strategy) })}
          onDelete={(strategy) => open({ type: 'delete', strategy })}
        />
      )}

      {panel?.type === 'create' && (
        <NewStrategyPanel
          key={JSON.stringify(panel.preset ?? null)}
          formData={formData}
          preset={panel.preset}
          onCreated={(created) => {
            strategies.refetch()
            close()
            openStrategy(created.strategy_id)
          }}
          onClose={close}
        />
      )}
      {panel?.type === 'edit' && (
        <EditParamsPanel
          strategy={panel.strategy}
          catalog={formData.catalog}
          catalogError={formData.error}
          onSaved={(saved) => {
            panel.onSaved(saved)
            strategies.refetch()
            close()
          }}
          onClose={close}
        />
      )}
      {panel?.type === 'delete' && (
        <ConfirmPanel
          eyebrow="STRATEGY"
          title="Delete strategy"
          subtitle={`${typeLabel(panel.strategy.type)} · ${marketLabel(panel.strategy)}`}
          message="The strategy and its state are removed."
          confirmLabel="Delete strategy"
          onConfirm={async () => {
            await apiDelete(endpoints.strategy.strategy(panel.strategy.strategy_id))
            strategies.refetch()
            window.location.hash = '/strategies'
          }}
          describeError={(error) => describeApiError(error, {
            service: 'Strategy service',
            outcome: 'the strategy was not deleted.',
          })}
          onClose={close}
        />
      )}
    </>
  )
}
