import { formatAmount, formatNumber } from '../../domain/formatting.js'
import StatusPill from '../status/StatusPill.jsx'

export default function ServiceCard({ service }) {
  const { stream } = service
  const signals = service.signalP95Ms !== undefined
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
      {(signals || stream != null) && (
        <div className="service-card__extra">
          {signals && (
            <span>
              signal p95 <strong>{service.signalP95Ms == null ? '—' : `${formatAmount(service.signalP95Ms, 1)} ms`}</strong>
            </span>
          )}
          {stream != null && (
            <span className="service-card__stream">
              <StatusPill
                level={stream.connected ? 'healthy' : 'down'}
                label={stream.connected ? 'stream connected' : 'stream disconnected'}
                compact
              />
              {stream.reconnects != null && (
                <>{formatNumber(stream.reconnects)} {stream.reconnects === 1 ? 'reconnect' : 'reconnects'}</>
              )}
            </span>
          )}
        </div>
      )}
    </div>
  )
}
