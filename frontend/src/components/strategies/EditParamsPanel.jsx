import { useState } from 'react'
import SidePanel from '../panel/SidePanel.jsx'
import EmptyState from '../EmptyState.jsx'
import LoadingSkeleton from '../LoadingSkeleton.jsx'
import ParamFields from './ParamFields.jsx'
import { apiPut } from '../../services/apiClient.js'
import { endpoints } from '../../services/endpoints.js'
import { describeApiError } from '../../domain/apiErrors.js'
import {
  describeStrategyRefusal,
  marketLabel,
  paramTextsOf,
  paramValuesOf,
  typeLabel,
} from '../../domain/strategies.js'

function ParamsForm({ strategy, entry, onSaved, onClose }) {
  const [params, setParams] = useState(() => paramTextsOf(entry, strategy.params))
  const [pending, setPending] = useState(false)
  const [submitError, setSubmitError] = useState(null)

  async function handleSubmit(event) {
    event.preventDefault()
    setPending(true)
    setSubmitError(null)
    try {
      onSaved(await apiPut(endpoints.strategy.strategy(strategy.strategy_id), { params: paramValuesOf(params) }))
    } catch (err) {
      setSubmitError(describeStrategyRefusal(err, 'Not changed'))
      setPending(false)
    }
  }

  return (
    <form className="panel-form__form strategy-form" onSubmit={handleSubmit} noValidate>
      <ParamFields type={strategy.type} params={params} onChange={setParams} />

      {submitError && <div className="panel-form__submit-error" role="alert">{submitError}</div>}

      <div className="panel-form__actions">
        <button type="button" className="panel-form__cancel" onClick={onClose}>Cancel</button>
        <button type="submit" className="panel-form__submit" disabled={pending}>
          {pending ? 'Saving…' : 'Save parameters'}
        </button>
      </div>
    </form>
  )
}

export default function EditParamsPanel({ strategy, catalog, catalogError, onSaved, onClose }) {
  const entry = catalog?.find((candidate) => candidate.type === strategy.type)

  let content
  if (catalog == null && catalogError != null) {
    content = <EmptyState message={describeApiError(catalogError, {
      service: 'Strategy service',
      outcome: 'the parameters could not be loaded.',
    })} />
  } else if (catalog == null) {
    content = <LoadingSkeleton variant="panel" rows={3} label="Loading parameters" />
  } else if (entry == null) {
    content = <EmptyState message={`Parameters for ${typeLabel(strategy.type)} are not available.`} />
  } else {
    content = <ParamsForm strategy={strategy} entry={entry} onSaved={onSaved} onClose={onClose} />
  }

  return (
    <SidePanel
      eyebrow="STRATEGY"
      title="Edit parameters"
      subtitle={`${typeLabel(strategy.type)} · ${marketLabel(strategy)}`}
      onClose={onClose}
    >
      {content}
    </SidePanel>
  )
}
