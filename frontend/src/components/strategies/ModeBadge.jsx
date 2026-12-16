import StatusPill from '../status/StatusPill.jsx'
import { EXECUTION_MODE_LEVELS, PAUSED } from '../../config/strategies.js'

export default function ModeBadge({ mode, paused = false, compact = true }) {
  if (mode == null) return '—'
  return (
    <span className="strategy-mode">
      <StatusPill level={EXECUTION_MODE_LEVELS[mode] ?? 'unknown'} label={mode} compact={compact} />
      {paused && <StatusPill level="warning" label={PAUSED} compact={compact} />}
    </span>
  )
}
