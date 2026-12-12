import { formatAmount, formatSignedAmount, formatUnitPrice } from './formatting.js'

export function catalogueFieldsOf(data) {
  return {
    ticketKind: data.ticket_kind ?? data.ticketKind ?? null,
    label: data.label ?? null,
  }
}

export function ticketKindOf(item) {
  return item?.ticketKind ?? item?.ticket_kind ?? item?.schema?.ticket_kind ?? null
}

export function assetClassLabel(assetClass, schemas) {
  return schemas?.[assetClass]?.label ?? String(assetClass ?? '').replaceAll('_', ' ')
}

export function classLabelOf(item, schemas) {
  if (item && typeof item === 'object') {
    return item.label ?? assetClassLabel(item.assetClass, schemas)
  }
  return assetClassLabel(item, schemas)
}

export function catalogueAssetClasses(schemas) {
  return Object.keys(schemas ?? {}).sort()
}

// value is a quoted price from the backend (per 100 face for bonds).
export function formatMarkAmount(item, value) {
  if (ticketKindOf(item) === 'swap') return formatSignedAmount(value)
  if (ticketKindOf(item) === 'premium') return formatAmount(value, 4)
  return formatUnitPrice(value, item.assetClass)
}

export function sizeLabelOf(item) {
  switch (ticketKindOf(item)) {
    case 'swap':
      return 'Notional'
    case 'bond':
      return 'Face amount'
    default:
      return 'Quantity'
  }
}

export function valueLabelOf(item, prefix) {
  switch (ticketKindOf(item)) {
    case 'bond':
      return `${prefix} / 100 face`
    case 'swap':
      return `${prefix} NPV`
    case 'premium':
      return `${prefix} premium / share`
    default:
      return item.assetClass === 'FX' ? `${prefix} rate` : `${prefix} price`
  }
}

export function positionValueLabelsOf(item) {
  switch (ticketKindOf(item)) {
    case 'swap':
      return ['ENTRY NPV', 'CURRENT NPV']
    case 'bond':
      return ['ENTRY / 100', 'CURRENT / 100']
    case 'premium':
      return ['ENTRY / SHARE', 'PREMIUM / SHARE']
    default:
      return item.assetClass === 'FX'
        ? ['AVG ENTRY RATE', 'MARK RATE']
        : ['AVG ENTRY', 'MARK']
  }
}

export function netSizeLabelOf(item) {
  switch (ticketKindOf(item)) {
    case 'swap':
      return 'NOTIONAL'
    case 'bond':
      return 'FACE'
    case 'premium':
      return 'NET CONTRACTS'
    default:
      if (item.assetClass === 'EQUITY') return 'NET SHARES'
      if (item.assetClass === 'FX') return 'NET NOTIONAL'
      return 'NET UNITS'
  }
}

export function priceDriverLabelOf(item) {
  switch (ticketKindOf(item)) {
    case 'bond':
      return 'Bond price move'
    case 'swap':
      return 'Model NPV move'
    case 'premium':
      return 'Premium move'
    default:
      if (item.assetClass === 'FX') return 'FX rate move'
      if (item.assetClass === 'EQUITY') return 'Share price move'
      return 'Spot price move'
  }
}
