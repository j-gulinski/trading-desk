import { useEffect, useRef, useState } from 'react'
import { timeMs } from '../../domain/strategies.js'

const DEFAULT_WIDTH = 640
const MARGIN = { top: 10, right: 68, bottom: 24, left: 8 }
const TIME_TICK_SPACING = 130

function domainOf(lines, fixed) {
  if (fixed) return fixed
  const values = lines.flatMap((line) => line.values).filter(Number.isFinite)
  if (values.length === 0) return [0, 1]
  const low = Math.min(...values)
  const high = Math.max(...values)
  const pad = Math.max((high - low) * 0.08, Math.abs(high) * 1e-4, 1e-9)
  return [low - pad, high + pad]
}

function pathOf(values, xOf, yOf) {
  let path = ''
  let drawing = false
  values.forEach((value, index) => {
    if (!Number.isFinite(value)) {
      drawing = false
      return
    }
    path += `${drawing ? 'L' : 'M'}${xOf(index).toFixed(1)} ${yOf(value).toFixed(1)}`
    drawing = true
  })
  return path
}

const pad2 = (n) => String(n).padStart(2, '0')

function axisTime(ms, withDay) {
  const d = new Date(ms)
  const clock = `${pad2(d.getHours())}:${pad2(d.getMinutes())}`
  return withDay ? `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${clock}` : clock
}

function timeTicks(bars, innerWidth) {
  if (bars.length < 2) return []
  const count = Math.max(2, Math.floor(innerWidth / TIME_TICK_SPACING))
  const indexes = [...new Set(
    Array.from({ length: count }, (_, i) => Math.round((i * (bars.length - 1)) / (count - 1))),
  )]
  let previousDay = null
  return indexes.map((index) => {
    const ms = timeMs(bars[index].bar_time)
    const day = new Date(ms).toDateString()
    const label = axisTime(ms, day !== previousDay)
    previousDay = day
    return { index, label }
  })
}

function useWidth(ref) {
  const [width, setWidth] = useState(DEFAULT_WIDTH)
  useEffect(() => {
    const element = ref.current
    if (element == null) return undefined
    const update = () => {
      const next = Math.max(280, Math.round(element.getBoundingClientRect().width))
      setWidth((previous) => (previous === next ? previous : next))
    }
    update()
    const observer = new ResizeObserver(update)
    observer.observe(element)
    return () => observer.disconnect()
  }, [ref])
  return width
}

function spanTone(span) {
  if (span.signal.status !== 'CLOSED') return 'open'
  return span.signal.return >= 0 ? 'win' : 'loss'
}

export default function StrategyChart({
  bars,
  lines,
  label,
  height = 300,
  fixedDomain,
  guides = [],
  decimals = 2,
  spans = [],
  startIndex = null,
  highlight = null,
  hoverIndex = null,
  onHover = () => {},
  renderTooltip = null,
  showTime = true,
  showMarkers = true,
}) {
  const wrapRef = useRef(null)
  const width = useWidth(wrapRef)
  const bottom = showTime ? MARGIN.bottom : 6
  const innerWidth = width - MARGIN.left - MARGIN.right
  const innerHeight = height - MARGIN.top - bottom
  const count = Math.max(bars.length, 2)
  const step = innerWidth / (count - 1)
  const [low, high] = domainOf(lines, fixedDomain)
  const xOf = (index) => MARGIN.left + index * step
  const yOf = (value) => MARGIN.top + (1 - (value - low) / (high - low)) * innerHeight
  const right = width - MARGIN.right

  const paths = lines.map((line) => ({ ...line, d: pathOf(line.values, xOf, yOf) }))
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((share) => low + share * (high - low))
  const times = showTime ? timeTicks(bars, innerWidth) : []
  const main = lines[0]
  const lastValue = main?.values.findLast(Number.isFinite)
  const hovered = hoverIndex != null && hoverIndex < bars.length ? hoverIndex : null
  const hoveredValue = hovered == null ? null : main?.values[hovered]

  function indexAt(clientX) {
    const box = wrapRef.current.getBoundingClientRect()
    const x = ((clientX - box.left) / box.width) * width
    return Math.min(bars.length - 1, Math.max(0, Math.round((x - MARGIN.left) / step)))
  }

  function handleKeyDown(event) {
    const moves = { ArrowLeft: -1, ArrowRight: 1, PageUp: -10, PageDown: 10 }
    if (event.key === 'Escape') return onHover(null)
    if (event.key === 'Home') return onHover(0)
    if (event.key === 'End') return onHover(bars.length - 1)
    if (!(event.key in moves)) return undefined
    event.preventDefault()
    const from = hovered ?? bars.length - 1
    return onHover(Math.min(bars.length - 1, Math.max(0, from + moves[event.key])))
  }

  const tooltipLeft = hovered == null ? 0 : (xOf(hovered) / width) * 100

  return (
    <div ref={wrapRef} className="strategy-chart-wrap">
      <svg
        className="strategy-chart"
        viewBox={`0 0 ${width} ${height}`}
        style={{ height }}
        role="img"
        aria-label={label}
        tabIndex={bars.length > 0 ? 0 : undefined}
        onPointerMove={(event) => bars.length > 0 && onHover(indexAt(event.clientX))}
        onPointerDown={(event) => bars.length > 0 && onHover(indexAt(event.clientX))}
        onPointerLeave={(event) => event.pointerType === 'mouse' && onHover(null)}
        onKeyDown={handleKeyDown}
        onBlur={() => onHover(null)}
      >
        {spans.map((span) => (
          <rect
            key={span.number}
            className={`strategy-chart__span strategy-chart__span--${spanTone(span)}${
              highlight === span.number ? ' strategy-chart__span--active' : ''
            }`}
            x={xOf(span.start)}
            y={MARGIN.top}
            width={Math.max(2, xOf(span.end) - xOf(span.start))}
            height={innerHeight}
          />
        ))}
        {startIndex != null && (
          <line
            className="strategy-chart__start"
            x1={xOf(startIndex)}
            x2={xOf(startIndex)}
            y1={MARGIN.top}
            y2={MARGIN.top + innerHeight}
          />
        )}
        {ticks.map((tick) => (
          <g key={tick}>
            <line className="strategy-chart__grid" x1={MARGIN.left} x2={right} y1={yOf(tick)} y2={yOf(tick)} />
            <text className="strategy-chart__tick" x={right + 6} y={yOf(tick) + 3}>
              {tick.toFixed(decimals)}
            </text>
          </g>
        ))}
        {times.map((tick) => (
          <text
            key={tick.index}
            className="strategy-chart__tick"
            x={xOf(tick.index)}
            y={height - 7}
            textAnchor={tick.index === 0 ? 'start' : tick.index === bars.length - 1 ? 'end' : 'middle'}
          >
            {tick.label}
          </text>
        ))}
        {guides.map((guide) => (
          <line key={guide} className="strategy-chart__guide" x1={MARGIN.left} x2={right} y1={yOf(guide)} y2={yOf(guide)} />
        ))}
        {paths.map((line) => (
          <path
            key={line.key}
            className="strategy-chart__line"
            d={line.d}
            style={{ stroke: line.color, strokeWidth: line.width ?? 1.3 }}
          />
        ))}
        {showMarkers && spans.map((span) => {
          const entry = main.values[span.start]
          const exit = span.signal.status === 'CLOSED' ? main.values[span.end] : null
          return (
            <g key={`m${span.number}`}>
              {Number.isFinite(entry) && (
                <path
                  className="strategy-chart__marker strategy-chart__marker--entry"
                  d={`M${xOf(span.start)} ${yOf(entry) + 5}l5 8h-10z`}
                />
              )}
              {Number.isFinite(exit) && (
                <path
                  className="strategy-chart__marker strategy-chart__marker--exit"
                  d={`M${xOf(span.end)} ${yOf(exit) - 5}l5 -8h-10z`}
                />
              )}
            </g>
          )
        })}
        {Number.isFinite(lastValue) && fixedDomain == null && (
          <g className="strategy-chart__last">
            <line x1={MARGIN.left} x2={right} y1={yOf(lastValue)} y2={yOf(lastValue)} />
            <rect x={right + 2} y={yOf(lastValue) - 8} width={MARGIN.right - 4} height={16} rx={3} />
            <text x={right + 6} y={yOf(lastValue) + 4}>{lastValue.toFixed(decimals)}</text>
          </g>
        )}
        {hovered != null && (
          <g className="strategy-chart__cursor">
            <line x1={xOf(hovered)} x2={xOf(hovered)} y1={MARGIN.top} y2={MARGIN.top + innerHeight} />
            {Number.isFinite(hoveredValue) && (
              <>
                <line x1={MARGIN.left} x2={right} y1={yOf(hoveredValue)} y2={yOf(hoveredValue)} />
                <rect x={right + 2} y={yOf(hoveredValue) - 8} width={MARGIN.right - 4} height={16} rx={3} />
                <text x={right + 6} y={yOf(hoveredValue) + 4}>{hoveredValue.toFixed(decimals)}</text>
              </>
            )}
            {paths.map((line) => {
              const value = line.values[hovered]
              return Number.isFinite(value) ? (
                <circle key={line.key} cx={xOf(hovered)} cy={yOf(value)} r={3} style={{ fill: line.color }} />
              ) : null
            })}
          </g>
        )}
      </svg>
      {hovered != null && renderTooltip && (
        <div
          className={`strategy-tooltip${tooltipLeft > 55 ? ' strategy-tooltip--left' : ''}`}
          style={{ '--x': `${tooltipLeft}%` }}
          role="status"
        >
          {renderTooltip(hovered)}
        </div>
      )}
    </div>
  )
}
