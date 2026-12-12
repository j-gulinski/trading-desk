function elapsedUnits(ms) {
  const s = Math.max(0, Math.floor(ms / 1000))
  const m = Math.floor(s / 60)
  return { s, m, h: Math.floor(m / 60) }
}

export function formatElapsedTime(ms) {
  if (ms == null || Number.isNaN(ms)) return '—'
  const { s, m, h } = elapsedUnits(ms)
  if (s < 60) return `${s}s ago`
  if (m < 60) return `${m}m ago`
  return `${h}h ago`
}

export function formatAge(ms) {
  if (!Number.isFinite(ms)) return '—'
  const { s, m, h } = elapsedUnits(ms)
  if (s < 60) return `${s}s`
  if (m < 60) return `${m}m ${s % 60}s`
  return `${h}h ${m % 60}m`
}

const pad = (n, width = 2) => String(n).padStart(width, '0')

export function formatClockTime(ms, { millis = false, day = false } = {}) {
  if (!Number.isFinite(ms)) return '—'
  const d = new Date(ms)
  const clock = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
  const stamped = millis ? `${clock}.${pad(d.getMilliseconds(), 3)}` : clock
  return day ? `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${stamped}` : stamped
}

export function formatDateTime(ms, { millis = false } = {}) {
  if (!Number.isFinite(ms)) return '—'
  const d = new Date(ms)
  const date = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
  return `${date} ${formatClockTime(ms, { millis })}`
}

const GROUP_SEPARATOR = ' '

function groupDigits(text) {
  return text.replace(/,/g, GROUP_SEPARATOR)
}

export function formatNumber(n) {
  if (n == null || Number.isNaN(n)) return '—'
  return groupDigits(new Intl.NumberFormat('en-US').format(n))
}

const MONTHS = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
]

export function formatLongDate(isoDate) {
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate ?? '')
  if (parts == null) return isoDate ?? '—'
  const [, year, month, day] = parts
  return `${Number(day)} ${MONTHS[Number(month) - 1]} ${year}`
}

export function formatShortId(id) {
  return typeof id === 'string' && id.length > 0 ? id.slice(0, 8).toUpperCase() : '—'
}

export function directionOf(delta) {
  if (!Number.isFinite(delta) || delta === 0) return 'flat'
  return delta > 0 ? 'pos' : 'neg'
}

function amountDecimals(value) {
  return Math.abs(value) >= 10000 ? 0 : 2
}

export function formatAmount(value, decimals = amountDecimals(value)) {
  if (!Number.isFinite(value)) return '—'
  return groupDigits(new Intl.NumberFormat('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(value))
}

export function formatSignedAmount(value, decimals = amountDecimals(value)) {
  if (!Number.isFinite(value)) return '—'
  const rounded = Number(value.toFixed(decimals))
  if (rounded === 0) return formatAmount(0, decimals)
  return `${rounded > 0 ? '+' : '−'}${formatAmount(Math.abs(rounded), decimals)}`
}
const UNIT_PRICE_DECIMALS = { FX: 5 }

export function unitPriceDecimals(assetClass) {
  return UNIT_PRICE_DECIMALS[assetClass] ?? 2
}

export function formatUnitPrice(value, assetClass) {
  return formatAmount(value, unitPriceDecimals(assetClass))
}

export function formatPercent(value, decimals = 2) {
  if (!Number.isFinite(value)) return '—'
  const rounded = Number(value.toFixed(decimals))
  if (rounded === 0) return `${(0).toFixed(decimals)}%`
  return `${rounded > 0 ? '+' : '−'}${Math.abs(rounded).toFixed(decimals)}%`
}

export function formatRate(rate) {
  return rate.toFixed(4)
}
