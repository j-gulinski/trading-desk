import StatusPill from '../status/StatusPill.jsx'
import { STATE_LEVELS } from '../../config/strategies.js'

function State({ state }) {
  return <StatusPill level={STATE_LEVELS[state] ?? 'unknown'} label={state ?? '—'} compact />
}

export default function StateChange({ from, to }) {
  return (
    <span className="strategy-change">
      <State state={from} />
      <span className="strategy-change__arrow" aria-hidden="true">→</span>
      <State state={to} />
    </span>
  )
}
