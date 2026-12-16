import { useState } from 'react'
import Panel from '../../components/Panel.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import LoadingSkeleton from '../../components/LoadingSkeleton.jsx'
import StatCard from '../../components/cards/StatCard.jsx'
import StatusPill from '../../components/status/StatusPill.jsx'
import ModeBadge from '../../components/strategies/ModeBadge.jsx'
import SignalEventsTable from '../../components/strategies/SignalEventsTable.jsx'
import StrategyCharts from '../../components/strategies/StrategyCharts.jsx'
import StrategyOrders from '../../components/strategies/StrategyOrders.jsx'
import StrategyTrades from '../../components/strategies/StrategyTrades.jsx'
import SignalsTable from '../../components/strategies/SignalsTable.jsx'
import { useSignalHistory, useStrategy, useStrategyBars } from '../../hooks/useStrategies.js'
import { apiPut } from '../../services/apiClient.js'
import { endpoints } from '../../services/endpoints.js'
import { describeApiError } from '../../domain/apiErrors.js'
import { formatAge, formatShortId, formatUnitPrice } from '../../domain/formatting.js'
import {
  dataStateOf,
  formatIndicator,
  formatQuantity,
  formatResult,
  intervalLabel,
  marketLabel,
  openOrderIdsOf,
  paramsLabel,
  quoteTimeLabel,
  reasonLabel,
  resultTone,
  typeLabel,
  warmupLabel,
} from '../../domain/strategies.js'
import { STREAM_STATUS } from '../../config/stream.js'
import {
  HISTORY_POLL_INTERVAL_MS,
  ORDER_SIGNAL_COLUMN,
  PAUSED,
  STATE_LEVELS,
  STRATEGY_SIGNAL_COLUMNS,
  STRATEGY_SIGNALS_LIMIT,
} from '../../config/strategies.js'

const TONES = { up: 'pos', down: 'neg', flat: 'default' }

function Fact({ label, children }) {
  return (
    <div className="strategy-facts__item">
      <dt className="strategy-facts__label">{label}</dt>
      <dd className="strategy-facts__value">{children}</dd>
    </div>
  )
}

function hitRateOf(summary) {
  return summary.hit_rate == null ? '—' : `${Math.round(summary.hit_rate * 100)}%`
}

function PositionCard({ strategy, sinceStart }) {
  const open = sinceStart?.positions.findLast((position) => position.status === 'OPEN')
  const since = strategy.position_since == null ? null : `since ${quoteTimeLabel(strategy.position_since)}`
  let sub = since ?? 'opens on the next change to LONG'
  if (open) {
    const entry = since ?? `in ${quoteTimeLabel(open.entry_time)}`
    sub = `${entry} at ${formatUnitPrice(open.entry_price, strategy.asset_class)} · ${formatResult(open.return)}`
  }
  return (
    <StatCard
      label="Position"
      value={<StatusPill level={STATE_LEVELS[strategy.position] ?? 'unknown'} label={strategy.position} />}
      sub={sub}
    />
  )
}

function ResultCards({ barsData }) {
  const simulation = barsData?.historical_simulation
  const sinceStart = barsData?.since_start
  if (simulation == null || sinceStart == null) {
    return ['Since start', 'Historical simulation'].map((label) => (
      <StatCard key={label} label={label} value="—" sub="loading history" />
    ))
  }
  const now = sinceStart.summary
  const past = simulation.summary
  return (
    <>
      <StatCard
        label="Since start"
        value={now.signals === 0 ? '—' : formatResult(now.strategy_return)}
        tone={TONES[resultTone(now.strategy_return)]}
        sub={now.bars === 0
          ? 'no bar closed since start'
          : `${now.signals} positions · hold ${formatResult(now.buy_and_hold_return)} · ${now.bars} bars`}
      />
      <StatCard
        label="Historical simulation"
        value={past.bars === 0 ? '—' : formatResult(past.strategy_return)}
        tone={TONES[resultTone(past.strategy_return)]}
        sub={past.bars === 0
          ? 'no ready bars before start'
          : `hit rate ${hitRateOf(past)} · hold ${formatResult(past.buy_and_hold_return)} · ${past.bars} bars`}
      />
    </>
  )
}

function SignalsPanel({ strategy, history }) {
  const { signals, loading, error, status } = history
  const live = strategy.execution_mode === 'LIVE'
  const columns = live ? [...STRATEGY_SIGNAL_COLUMNS, ORDER_SIGNAL_COLUMN] : STRATEGY_SIGNAL_COLUMNS

  let content
  if (loading && signals.length === 0) {
    content = <LoadingSkeleton variant="list" rows={3} label="Loading signals" />
  } else if (error != null && signals.length === 0) {
    content = <EmptyState message="Strategy service unavailable — retrying." />
  } else if (signals.length === 0) {
    content = <EmptyState message="No signals yet." />
  } else {
    content = (
      <SignalEventsTable
        signals={signals}
        columns={columns}
        strategyOf={() => strategy}
        caption="Signals of this strategy, newest first"
        minWidth={live ? 540 : 480}
      />
    )
  }

  return (
    <Panel
      title="SIGNALS"
      className="strategy-grid__wide"
      meta={
        <>
          {status === STREAM_STATUS.reconnecting && <StatusPill level="degraded" label="RECONNECTING" compact />}
          <span>{signals.length} {signals.length === 1 ? 'signal' : 'signals'}</span>
        </>
      }
    >
      {content}
    </Panel>
  )
}

export default function StrategyScreen({ strategyId, books, onEdit, onDuplicate, onDelete }) {
  const { data: strategy, error, loading, apply } = useStrategy(strategyId)
  const bars = useStrategyBars(strategyId, strategy?.warmup.bars_seen)
  const history = useSignalHistory({
    strategyId,
    limit: STRATEGY_SIGNALS_LIMIT,
    intervalMs: strategy?.execution_mode === 'LIVE' ? HISTORY_POLL_INTERVAL_MS : null,
  })
  const [highlight, setHighlight] = useState(null)
  const [statusPending, setStatusPending] = useState(false)
  const [actionError, setActionError] = useState(null)

  const back = <a className="strategy-back" href="#/strategies">← Strategies</a>

  if (loading && strategy == null) {
    return (
      <section className="page strategy-screen">
        {back}
        <LoadingSkeleton variant="panel" rows={6} label="Loading strategy" />
      </section>
    )
  }
  if (strategy == null) {
    return (
      <section className="page strategy-screen">
        {back}
        <EmptyState message={error?.status === 404
          ? 'Strategy not found — it was deleted.'
          : 'Strategy service unavailable — retrying.'}
        />
      </section>
    )
  }

  const paused = strategy.status === PAUSED
  const live = strategy.execution_mode === 'LIVE'

  async function toggleStatus() {
    const next = paused ? 'ACTIVE' : PAUSED
    setStatusPending(true)
    setActionError(null)
    try {
      apply(await apiPut(endpoints.strategy.strategy(strategyId), { status: next }))
    } catch (err) {
      setActionError(describeApiError(err, {
        service: 'Strategy service',
        outcome: paused ? 'the strategy was not resumed.' : 'the strategy was not paused.',
      }))
    } finally {
      setStatusPending(false)
    }
  }

  const barsData = bars.data
  const simulation = barsData?.historical_simulation
  const sinceStart = barsData?.since_start
  const simulated = simulation?.signals ?? []
  const positions = sinceStart?.positions ?? []
  const data = dataStateOf(strategy)
  const lastData = strategy.last_data_time == null
    ? 'none yet'
    : `${quoteTimeLabel(strategy.last_data_time)} · received ${quoteTimeLabel(strategy.last_data_received_at)}`
  const book = books?.find((candidate) => candidate.id === strategy.book_id)

  return (
    <section className="page strategy-screen">
      {back}
      <header className="strategy-head">
        <div className="strategy-head__title">
          <h1>
            {typeLabel(strategy.type)}
            <span className="strategy-head__market">{marketLabel(strategy)}</span>
            <ModeBadge mode={strategy.execution_mode} paused={paused} compact={false} />
          </h1>
          <p>{intervalLabel(strategy.bar_interval_seconds)} bars · {paramsLabel(strategy.params)}</p>
        </div>
        <div className="strategy-head__actions">
          <button
            type="button"
            className="strategy-action"
            disabled={statusPending}
            onClick={toggleStatus}
          >
            {paused ? 'Resume' : 'Pause'}
          </button>
          <button
            type="button"
            className="strategy-action"
            data-panel-trigger
            disabled={statusPending}
            onClick={() => {
              setActionError(null)
              onEdit(strategy, apply)
            }}
          >
            Edit parameters
          </button>
          <button
            type="button"
            className="strategy-action"
            data-panel-trigger
            onClick={() => {
              setActionError(null)
              onDuplicate(strategy)
            }}
          >
            Duplicate
          </button>
          <button
            type="button"
            className="strategy-action strategy-action--danger"
            data-panel-trigger
            onClick={() => {
              setActionError(null)
              onDelete(strategy)
            }}
          >
            Delete
          </button>
        </div>
      </header>

      {actionError && <div className="strategy-alert" role="alert">{actionError}</div>}
      {error != null && (
        <div className="strategy-alert" role="status">Strategy service is not answering — showing the last state.</div>
      )}
      {strategy.last_error && <div className="strategy-alert" role="alert">{strategy.last_error}</div>}

      <div className="strategy-cards">
        <StatCard
          label="Signal"
          value={<StatusPill level={STATE_LEVELS[strategy.state] ?? 'unknown'} label={strategy.state} />}
          sub={strategy.reason == null
            ? `warming up · ${warmupLabel(strategy.warmup)}`
            : reasonLabel(strategy.reason)}
        />
        <PositionCard strategy={strategy} sinceStart={sinceStart} />
        <ResultCards barsData={barsData} />
        <StatCard
          label="Last close"
          value={strategy.last_price == null ? '—' : formatUnitPrice(strategy.last_price, strategy.asset_class)}
          sub={`bar ${quoteTimeLabel(strategy.last_bar_time)}`}
        />
      </div>

      <Panel
        title="PRICE & SIGNALS"
        meta={barsData?.bars.length
          ? `${quoteTimeLabel(barsData.bars[0].bar_time)} – ${quoteTimeLabel(barsData.bars.at(-1).bar_time)}`
          : null}
        className="strategy-chart-panel"
      >
        {barsData == null ? (
          <div className="strategy-chart-placeholder">
            {bars.error ? 'Bars unavailable — retrying.' : 'Loading bars…'}
          </div>
        ) : barsData.bars.length === 0 ? (
          <div className="strategy-chart-placeholder">
            {strategy.data_status === 'LOADING' ? 'Loading history…' : 'No closed bars yet.'}
          </div>
        ) : (
          <StrategyCharts
            bars={barsData.bars}
            signals={[...simulated, ...positions]}
            startedAt={strategy.created_at}
            assetClass={strategy.asset_class}
            params={strategy.params}
            tick={strategy.bar_interval_seconds === 0}
            highlight={highlight}
            onHighlight={setHighlight}
          />
        )}
      </Panel>

      <div className="strategy-grid">
        <SignalsPanel strategy={strategy} history={history} />
        {live && <StrategyOrders strategyId={strategyId} />}
        {live && (
          <StrategyTrades
            orderIds={openOrderIdsOf(history.signals)}
            signalsLoading={history.loading}
          />
        )}

        <Panel title="SINCE START" meta={`from ${quoteTimeLabel(strategy.created_at, { exact: false })} · close to close, no costs`}>
          <SignalsTable
            signals={positions}
            firstNumber={simulated.length + 1}
            empty="No position since start — one opens on the next change to LONG."
            caption="Positions since start"
            assetClass={strategy.asset_class}
            highlight={highlight}
            onHighlight={setHighlight}
          />
        </Panel>
        <Panel title="HISTORICAL SIMULATION" meta="bars before start · close to close, no costs">
          <SignalsTable
            signals={simulated}
            empty={simulation == null ? 'Loading history…' : 'No LONG signal in the bars before start.'}
            caption="Historical simulation"
            assetClass={strategy.asset_class}
            highlight={highlight}
            onHighlight={setHighlight}
          />
        </Panel>

        <Panel title="DETAILS" className="strategy-grid__wide">
          <dl className="strategy-facts">
            <Fact label="MODE">
              <ModeBadge mode={strategy.execution_mode} />
            </Fact>
            <Fact label="STATUS">{strategy.status ?? '—'}</Fact>
            {live && (
              <>
                <Fact label="BOOK">{book?.name ?? formatShortId(strategy.book_id)}</Fact>
                <Fact label="QUANTITY">{formatQuantity(strategy.quantity)}</Fact>
              </>
            )}
            <Fact label="DATA">
              <StatusPill level={data.level} label={data.label} compact />
            </Fact>
            <Fact label="LAST DATA">{lastData}</Fact>
            <Fact label="DATA AGE">{formatAge((strategy.last_data_age_seconds ?? NaN) * 1000)}</Fact>
            <Fact label="WARM-UP">
              {warmupLabel(strategy.warmup)} · {strategy.warmup.bars_seen} seen · {strategy.warmup.required_bars} needed
            </Fact>
            {Object.entries(strategy.indicators ?? {}).map(([key, value]) => (
              <Fact key={key} label={key.toUpperCase()}>{formatIndicator(value, strategy.asset_class, key)}</Fact>
            ))}
            <Fact label="ASSET CLASS">{strategy.asset_class}</Fact>
            <Fact label="CREATED">{quoteTimeLabel(strategy.created_at, { date: true })}</Fact>
            <Fact label="ID">{formatShortId(strategy.strategy_id)}</Fact>
          </dl>
        </Panel>
      </div>
    </section>
  )
}
