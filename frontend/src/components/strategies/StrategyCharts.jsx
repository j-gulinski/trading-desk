import { useState } from 'react'
import StrategyChart from './StrategyChart.jsx'
import StatusPill from '../status/StatusPill.jsx'
import { formatNumber, formatUnitPrice, unitPriceDecimals } from '../../domain/formatting.js'
import {
  formatIndicator,
  formatResult,
  indicatorKeysOf,
  isOpen,
  lastBarBefore,
  quoteTimeLabel,
  resultTone,
  signalSpansOf,
  spanAt,
} from '../../domain/strategies.js'
import { INDICATOR_COLORS, STATE_LEVELS } from '../../config/strategies.js'

function Row({ label, children }) {
  return (
    <div className="strategy-tooltip__row">
      <span>{label}</span>
      <strong>{children}</strong>
    </div>
  )
}

function Tooltip({ bar, span, assetClass, tick }) {
  const price = (value) => formatUnitPrice(value, assetClass)
  const signal = span?.signal
  return (
    <>
      <div className="strategy-tooltip__head">
        <time>{quoteTimeLabel(bar.bar_time, { day: true })}</time>
        <StatusPill level={STATE_LEVELS[bar.state] ?? 'unknown'} label={bar.state} compact />
      </div>
      {tick ? (
        <Row label="Price">{price(bar.close)}</Row>
      ) : (
        <>
          <Row label="Close">{price(bar.close)}</Row>
          <div className="strategy-tooltip__ohlc">
            O {price(bar.open)} · H {price(bar.high)} · L {price(bar.low)} · {formatNumber(bar.quotes)} quotes
          </div>
        </>
      )}
      {Object.entries(bar.indicators ?? {}).map(([key, value]) => (
        <Row key={key} label={key}>{formatIndicator(value, assetClass, key)}</Row>
      ))}
      {bar.reason && <div className="strategy-tooltip__reason">{bar.reason}</div>}
      {signal && (
        <div className="strategy-tooltip__signal">
          <div className="strategy-tooltip__signal-head">
            <span>#{span.number} · {signal.status.toLowerCase()}</span>
            <strong className={`strategy-result strategy-result--${resultTone(signal.return)}`}>
              {formatResult(signal.return)}
            </strong>
          </div>
          <div className="strategy-tooltip__ohlc">
            in {quoteTimeLabel(signal.entry_time)} at {price(signal.entry_price)}
          </div>
          <div className="strategy-tooltip__ohlc">
            {isOpen(signal)
              ? `marked at the last close${signal.status === 'UNFINISHED' ? ' before start' : ''} · ${signal.bars} bars`
              : `out ${quoteTimeLabel(signal.exit_time)} at ${price(signal.exit_price)} · ${signal.bars} bars`}
          </div>
        </div>
      )}
    </>
  )
}

export default function StrategyCharts({
  bars,
  signals,
  startedAt = null,
  assetClass,
  params,
  tick = false,
  compact = false,
  highlight = null,
  onHighlight = () => {},
}) {
  const [hoverIndex, setHoverIndex] = useState(null)
  const { overlays, oscillators } = indicatorKeysOf(bars)
  const decimals = unitPriceDecimals(assetClass)
  const spans = signalSpansOf(bars, signals, startedAt)
  const startIndex = startedAt == null ? null : lastBarBefore(bars, startedAt)
  const colorOf = (index) => INDICATOR_COLORS[index % INDICATOR_COLORS.length]
  const priceLines = [
    { key: 'close', color: 'var(--text-primary)', width: 1.5, values: bars.map((bar) => bar.close) },
    ...overlays.map((key, index) => ({
      key,
      color: colorOf(index),
      values: bars.map((bar) => bar.indicators?.[key] ?? null),
    })),
  ]
  const hoveredSpan = hoverIndex == null ? null : spanAt(spans, hoverIndex)
  const active = hoveredSpan?.number ?? highlight

  function hover(index) {
    setHoverIndex(index)
    onHighlight(index == null ? null : spanAt(spans, index)?.number ?? null)
  }

  const shared = {
    bars, spans, highlight: active, hoverIndex, onHover: hover,
    startIndex: startIndex != null && startIndex >= 0 ? startIndex : null,
  }

  return (
    <div className={`strategy-charts${compact ? ' strategy-charts--compact' : ''}`}>
      <div className="strategy-legend">
        {priceLines.map((line) => (
          <span key={line.key} className="strategy-legend__item">
            <span className="strategy-legend__swatch" style={{ background: line.color }} />
            {line.key}
          </span>
        ))}
        <span className="strategy-legend__item">
          <span className="strategy-legend__swatch strategy-legend__swatch--win" />
          signal gain
        </span>
        <span className="strategy-legend__item">
          <span className="strategy-legend__swatch strategy-legend__swatch--loss" />
          signal loss
        </span>
        {shared.startIndex != null && (
          <span className="strategy-legend__item">
            <span className="strategy-legend__swatch strategy-legend__swatch--start" />
            start
          </span>
        )}
      </div>
      <StrategyChart
        {...shared}
        lines={priceLines}
        label="Close price, indicators and signals"
        height={compact ? 150 : 340}
        decimals={decimals}
        showMarkers={!compact}
        showTime={oscillators.length === 0}
        renderTooltip={compact ? null : (index) => (
          <Tooltip bar={bars[index]} span={spanAt(spans, index)} assetClass={assetClass} tick={tick} />
        )}
      />
      {oscillators.map((key) => (
        <StrategyChart
          key={key}
          {...shared}
          lines={[{ key, color: colorOf(0), values: bars.map((bar) => bar.indicators?.[key] ?? null) }]}
          label={`${key} from 0 to 100`}
          height={compact ? 70 : 120}
          fixedDomain={[0, 100]}
          guides={[params?.oversold, params?.exit_at].filter(Number.isFinite)}
          decimals={0}
          showMarkers={false}
        />
      ))}
    </div>
  )
}
