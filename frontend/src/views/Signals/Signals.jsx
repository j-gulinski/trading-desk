import { useMemo } from 'react'
import Panel from '../../components/Panel.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import LoadingSkeleton from '../../components/LoadingSkeleton.jsx'
import StatCard from '../../components/cards/StatCard.jsx'
import StatusPill from '../../components/status/StatusPill.jsx'
import SignalEventsTable from '../../components/strategies/SignalEventsTable.jsx'
import { useSignalHistory, useSignalMetrics, useStrategies } from '../../hooks/useStrategies.js'
import { formatClockTime, formatNumber } from '../../domain/formatting.js'
import { toTime } from '../../domain/values.js'
import { formatLatency } from '../../domain/strategies.js'
import { streamStatusLevel } from '../../config/stream.js'
import { LIVE_SIGNAL_COLUMNS, SIGNALS_SEED_LIMIT } from '../../config/strategies.js'

function percentilesOf(timings) {
  return `p50 ${formatLatency(timings?.p50)} · p99 ${formatLatency(timings?.p99)} · max ${formatLatency(timings?.max)}`
}

function upstreamOf(stream) {
  if (stream?.connected == null) return { level: 'unknown', label: '—' }
  return stream.connected
    ? { level: 'healthy', label: 'CONNECTED' }
    : { level: 'down', label: 'DISCONNECTED' }
}

function Metrics({ metrics }) {
  const section = metrics.data?.signals
  const upstream = upstreamOf(section?.stream)
  const reconnects = section?.stream?.reconnects

  let meta = null
  if (metrics.error != null) meta = <StatusPill level="down" label="UNAVAILABLE" compact />
  else if (section?.samples != null) {
    meta = `${formatNumber(section.samples)} of the last ${formatNumber(section.window)} signals`
  }

  return (
    <Panel title="METRICS" meta={meta} className="signals-metrics-panel">
      <div className="signals-metrics">
        <StatCard
          label="Signal latency p95"
          value={formatLatency(section?.latency_us?.p95)}
          sub={percentilesOf(section?.latency_us)}
        />
        <StatCard
          label="Strategy update p95"
          value={formatLatency(section?.strategy_update_us?.p95)}
          sub={percentilesOf(section?.strategy_update_us)}
        />
        <StatCard
          label="Observations"
          value={formatNumber(section?.observations_received)}
          sub={`${formatNumber(section?.observations_rejected)} rejected`}
        />
        <StatCard
          label="Bars closed"
          value={formatNumber(section?.bars_closed)}
          sub={`${formatNumber(section?.signals_emitted)} signals emitted`}
        />
        <StatCard
          label="Active strategies"
          value={formatNumber(section?.strategies_active)}
        />
        <StatCard
          label="Queues"
          value={`${formatNumber(section?.persistence_queue_depth)} / ${formatNumber(section?.order_queue_depth)}`}
          sub="persistence / orders"
        />
        <StatCard
          label="Market data stream"
          value={<StatusPill level={upstream.level} label={upstream.label} />}
          sub={`${formatNumber(reconnects)} ${reconnects === 1 ? 'reconnect' : 'reconnects'} · last event ${
            formatClockTime(toTime(section?.stream?.last_event_at))
          }`}
        />
      </div>
    </Panel>
  )
}

export default function Signals() {
  const metrics = useSignalMetrics()
  const strategies = useStrategies()
  const history = useSignalHistory({ limit: SIGNALS_SEED_LIMIT })
  const { signals, loading, error, status } = history

  const strategyById = useMemo(
    () => new Map((strategies.data ?? []).map((strategy) => [strategy.strategy_id, strategy])),
    [strategies.data],
  )

  let content
  if (loading && signals.length === 0) {
    content = <LoadingSkeleton variant="list" label="Loading signals" />
  } else if (error != null && signals.length === 0) {
    content = <EmptyState message="Strategy service unavailable — retrying." />
  } else if (signals.length === 0) {
    content = <EmptyState message="No signals yet." />
  } else {
    content = (
      <SignalEventsTable
        signals={signals}
        columns={LIVE_SIGNAL_COLUMNS}
        strategyOf={(signal) => (strategies.data == null ? undefined : (strategyById.get(signal.strategy_id) ?? null))}
        caption="Signals of all strategies, newest first"
        minWidth={900}
      />
    )
  }

  return (
    <section className="page signals-screen">
      <Metrics metrics={metrics} />
      <Panel
        title="LIVE SIGNALS"
        className="signals-screen__live"
        meta={
          <>
            {status != null && <StatusPill level={streamStatusLevel(status)} label={status} compact />}
            <span>{signals.length} {signals.length === 1 ? 'signal' : 'signals'}</span>
          </>
        }
      >
        {content}
      </Panel>
    </section>
  )
}
