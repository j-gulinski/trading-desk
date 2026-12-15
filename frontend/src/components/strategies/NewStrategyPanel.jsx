import { useMemo, useState } from 'react'
import SidePanel from '../panel/SidePanel.jsx'
import EmptyState from '../EmptyState.jsx'
import LoadingSkeleton from '../LoadingSkeleton.jsx'
import NumberField from '../trades/NumberField.jsx'
import StatusPill from '../status/StatusPill.jsx'
import StrategyCharts from './StrategyCharts.jsx'
import { apiPost } from '../../services/apiClient.js'
import { endpoints } from '../../services/endpoints.js'
import { describeApiError } from '../../domain/apiErrors.js'
import { providerLabel } from '../../config/providers.js'
import { useStrategyPreview } from '../../hooks/useStrategies.js'
import {
  formatResult,
  intervalFor,
  intervalLabel,
  paramTextsOf,
  resultTone,
  strategyPayloadOf,
  typeLabel,
} from '../../domain/strategies.js'
import {
  CREATE_TIMEOUT_MS,
  DEFAULT_BAR_INTERVAL,
  STATE_LEVELS,
} from '../../config/strategies.js'

// 400, 409 and 503 carry the service's reason: a bad parameter, an unwatched pair or Market Data.
function describeRefusal(error, outcome) {
  if ([400, 409, 503].includes(error?.status) && typeof error.body?.error === 'string') {
    return `${outcome} — ${error.body.error}.`
  }
  return describeApiError(error, { service: 'Strategy service', outcome: `${outcome.toLowerCase()}.` })
}

function Preview({ preview, assetClass, params, tick }) {
  const { data, error, loading } = preview
  const simulation = data?.historical_simulation
  const summary = simulation?.summary
  return (
    <section className={`strategy-preview${loading ? ' strategy-preview--loading' : ''}`} aria-busy={loading}>
      <header className="strategy-preview__head">
        <span>PREVIEW</span>
        <span>{loading ? 'Updating…' : !error && data?.bars.length ? `${summary.bars} ready bars` : ''}</span>
      </header>
      {error ? (
        <div className="strategy-preview__empty" role="alert">{describeRefusal(error, 'No preview')}</div>
      ) : data == null ? (
        <div className="strategy-preview__empty">Reading history from Market Data…</div>
      ) : data.bars.length === 0 ? (
        <div className="strategy-preview__empty">Market Data holds no history for this pair yet.</div>
      ) : (
        <>
          <StrategyCharts
            bars={data.bars}
            signals={simulation.signals}
            assetClass={assetClass}
            params={params}
            tick={tick}
            compact
          />
          <dl className="strategy-preview__summary">
            <div>
              <dt>Now</dt>
              <dd><StatusPill level={STATE_LEVELS[data.state] ?? 'unknown'} label={data.state} compact /></dd>
            </div>
            <div>
              <dt>Signals</dt>
              <dd>{summary.signals}</dd>
            </div>
            <div>
              <dt>Hit rate</dt>
              <dd>{summary.hit_rate == null ? '—' : `${Math.round(summary.hit_rate * 100)}%`}</dd>
            </div>
            <div>
              <dt>Strategy</dt>
              <dd className={`strategy-result strategy-result--${resultTone(summary.strategy_return)}`}>
                {summary.bars === 0 ? '—' : formatResult(summary.strategy_return)}
              </dd>
            </div>
            <div>
              <dt>Buy & hold</dt>
              <dd>{summary.bars === 0 ? '—' : formatResult(summary.buy_and_hold_return)}</dd>
            </div>
          </dl>
        </>
      )}
    </section>
  )
}

function StrategyForm({ catalog, intervals, pairs, preset, onCreated, onClose }) {
  const initialType = catalog.some((entry) => entry.type === preset?.type) ? preset.type : catalog[0].type
  const [type, setType] = useState(initialType)
  const [params, setParams] = useState(() =>
    paramTextsOf(catalog.find((entry) => entry.type === initialType), preset?.params),
  )
  const [pairId, setPairId] = useState(
    pairs.some((pair) => pair.id === preset?.pairId) ? preset.pairId : pairs[0].id,
  )
  const [barInterval, setBarInterval] = useState(preset?.interval ?? DEFAULT_BAR_INTERVAL)
  const [pending, setPending] = useState(false)
  const [submitError, setSubmitError] = useState(null)

  const pair = pairs.find((candidate) => candidate.id === pairId) ?? pairs[0]
  const intervalOptions = intervals[pair.provider] ?? []
  const interval = intervalFor(intervalOptions, barInterval, DEFAULT_BAR_INTERVAL)
  const payload = useMemo(
    () => strategyPayloadOf({ type, pair, interval, params }),
    [type, pair, interval, params],
  )
  const preview = useStrategyPreview(payload)
  const missingPreset = preset?.pairId != null && !pairs.some((candidate) => candidate.id === preset.pairId)

  function chooseType(next) {
    setType(next)
    setParams(paramTextsOf(catalog.find((entry) => entry.type === next)))
    setSubmitError(null)
  }

  async function handleSubmit(event) {
    event.preventDefault()
    setPending(true)
    setSubmitError(null)
    try {
      onCreated(await apiPost(endpoints.strategy.list, payload, { timeoutMs: CREATE_TIMEOUT_MS }))
    } catch (err) {
      setSubmitError(describeRefusal(err, 'Not created'))
      setPending(false)
    }
  }

  return (
    <form className="panel-form__form strategy-form" onSubmit={handleSubmit} noValidate>
      {missingPreset && (
        <div className="strategy-alert" role="status">
          {preset.pairId.replace(':', ' on ')} is not on the watchlist — choose a watched pair.
        </div>
      )}
      <div className="panel-form__field">
        <label className="panel-form__label" htmlFor="strategy-form-type">TYPE</label>
        <select
          id="strategy-form-type"
          className="panel-form__select"
          value={type}
          onChange={(event) => chooseType(event.target.value)}
        >
          {catalog.map((entry) => (
            <option key={entry.type} value={entry.type}>{typeLabel(entry.type)}</option>
          ))}
        </select>
      </div>

      <div className="strategy-form__row">
        {Object.keys(params).map((name) => (
          <div key={`${type}-${name}`} className="panel-form__field">
            <label className="panel-form__label" htmlFor={`strategy-form-${name}`}>{name.toUpperCase()}</label>
            <NumberField
              id={`strategy-form-${name}`}
              value={params[name]}
              onChange={(next) => setParams((current) => ({ ...current, [name]: next }))}
            />
          </div>
        ))}
      </div>

      <div className="strategy-form__row">
        <div className="panel-form__field">
          <label className="panel-form__label" htmlFor="strategy-form-pair">WATCHED PAIR</label>
          <select
            id="strategy-form-pair"
            className="panel-form__select"
            value={pair.id}
            onChange={(event) => setPairId(event.target.value)}
          >
            {pairs.map((candidate) => (
              <option key={candidate.id} value={candidate.id}>
                {candidate.symbol} · {providerLabel(candidate.provider)} · {candidate.assetClass}
              </option>
            ))}
          </select>
        </div>
        <div className="panel-form__field">
          <label className="panel-form__label" htmlFor="strategy-form-interval">BAR</label>
          <select
            id="strategy-form-interval"
            className="panel-form__select"
            value={interval}
            onChange={(event) => setBarInterval(Number(event.target.value))}
          >
            {intervalOptions.map((seconds) => (
              <option key={seconds} value={seconds}>{intervalLabel(seconds)}</option>
            ))}
          </select>
        </div>
      </div>

      <Preview preview={preview} assetClass={pair.assetClass} params={payload.params} tick={interval === 0} />

      {submitError && <div className="panel-form__submit-error" role="alert">{submitError}</div>}

      <div className="panel-form__actions">
        <button type="button" className="panel-form__cancel" onClick={onClose}>Cancel</button>
        <button type="submit" className="panel-form__submit" disabled={pending}>
          {pending ? 'Creating…' : 'Create strategy'}
        </button>
      </div>
    </form>
  )
}

export default function NewStrategyPanel({ formData, preset, onCreated, onClose }) {
  const { catalog, intervals, pairs, error } = formData
  const ready = catalog != null && intervals != null && pairs != null

  let content
  if (!ready && error != null) {
    content = <EmptyState message={describeApiError(error, {
      service: 'Strategy or Market Data service',
      outcome: 'strategy types and watched pairs could not be loaded.',
    })} />
  } else if (!ready) {
    content = <LoadingSkeleton variant="panel" rows={6} label="Loading strategy types" />
  } else if (pairs.length === 0) {
    content = <EmptyState message="No pairs on the watchlist — add one in Market Data first." />
  } else {
    content = <StrategyForm catalog={catalog} intervals={intervals} pairs={pairs} preset={preset} onCreated={onCreated} onClose={onClose} />
  }

  return (
    <SidePanel
      eyebrow="STRATEGIES"
      title={preset?.title ?? 'New strategy'}
      subtitle="type, parameters, watched pair & bar"
      wide
      onClose={onClose}
    >
      {content}
    </SidePanel>
  )
}
