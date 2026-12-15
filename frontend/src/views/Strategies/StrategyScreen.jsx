import { useState } from 'react'
import Panel from '../../components/Panel.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import LoadingSkeleton from '../../components/LoadingSkeleton.jsx'
import StatCard from '../../components/cards/StatCard.jsx'
import StatusPill from '../../components/status/StatusPill.jsx'
import StrategyCharts from '../../components/strategies/StrategyCharts.jsx'
import SignalsTable from '../../components/strategies/SignalsTable.jsx'
import { useStrategy, useStrategyBars } from '../../hooks/useStrategies.js'
import { formatAge, formatShortId, formatUnitPrice } from '../../domain/formatting.js'
import {
  dataStateOf,
  formatIndicator,
  formatResult,
  intervalLabel,
  marketLabel,
  paramsLabel,
  quoteTimeLabel,
  resultTone,
  typeLabel,
  warmupLabel,
} from '../../domain/strategies.js'
import { STATE_LEVELS } from '../../config/strategies.js'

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
  return (
    <StatCard
      label="Position"
      value={<StatusPill level={STATE_LEVELS[strategy.position] ?? 'unknown'} label={strategy.position} />}
      sub={open
        ? `in ${quoteTimeLabel(open.entry_time)} at ${formatUnitPrice(open.entry_price, strategy.asset_class)} · ${formatResult(open.return)}`
        : 'opens on the next change to LONG'}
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

export default function StrategyScreen({ strategyId, onDuplicate, onDelete }) {
  const { data: strategy, error, loading } = useStrategy(strategyId)
  const bars = useStrategyBars(strategyId, strategy?.warmup.bars_seen)
  const [highlight, setHighlight] = useState(null)

  const back = <a className="strategy-back" href="#/strategies">← Strategies</a>

  if (loading) {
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
          ? 'Strategy not found — it was deleted or the service restarted.'
          : 'Strategy service unavailable — retrying.'}
        />
      </section>
    )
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

  return (
    <section className="page strategy-screen">
      {back}
      <header className="strategy-head">
        <div className="strategy-head__title">
          <h1>
            {typeLabel(strategy.type)}
            <span>{marketLabel(strategy)}</span>
          </h1>
          <p>{intervalLabel(strategy.bar_interval_seconds)} bars · {paramsLabel(strategy.params)}</p>
        </div>
        <div className="strategy-head__actions">
          <button type="button" className="strategy-action" data-panel-trigger onClick={() => onDuplicate(strategy)}>
            Duplicate
          </button>
          <button
            type="button"
            className="strategy-action strategy-action--danger"
            data-panel-trigger
            onClick={() => onDelete(strategy)}
          >
            Delete
          </button>
        </div>
      </header>

      {error != null && (
        <div className="strategy-alert" role="status">Strategy service is not answering — showing the last state.</div>
      )}
      {strategy.last_error && <div className="strategy-alert" role="alert">{strategy.last_error}</div>}

      <div className="strategy-cards">
        <StatCard
          label="Signal"
          value={<StatusPill level={STATE_LEVELS[strategy.state] ?? 'unknown'} label={strategy.state} />}
          sub={strategy.reason ?? `warming up · ${warmupLabel(strategy.warmup)}`}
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
            {strategy.data_status === 'CATCHING_UP' ? 'Loading history…' : 'No closed bars yet.'}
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

      <div className="strategy-columns">
        <div className="strategy-tables">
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
        </div>

        <Panel title="DETAILS">
          <dl className="strategy-facts">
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
