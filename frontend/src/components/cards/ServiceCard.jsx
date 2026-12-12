import { formatAmount } from '../../domain/formatting.js'
import StatusPill from '../status/StatusPill.jsx'

export default function ServiceCard({ service }) {
  return (
    <div className={`service-card service-card--${service.level}`} role="listitem">
      <span className="service-card__name">{service.label}</span>
      <StatusPill level={service.level} compact />
      <div className="service-card__latency">
        <span className="service-card__latency-label">p95</span>
        <span className="service-card__latency-value">
          {service.p95Ms != null ? (
            <>
              {formatAmount(service.p95Ms, 1)}
              <span className="unit">ms</span>
            </>
          ) : (
            '—'
          )}
        </span>
      </div>
    </div>
  )
}
