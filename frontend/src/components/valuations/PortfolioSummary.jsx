import StatCard from '../cards/StatCard.jsx'
import { formatAmount, formatNumber, formatSignedAmount } from '../../domain/formatting.js'
import { pnlToneOf } from '../../domain/valuations.js'

export default function PortfolioSummary({ portfolio, activeTrades, summary, href }) {
  const { currency, values, title } = portfolio.reported

  return (
    <div className="valuation-summary">
      <StatCard
        label={`TOTAL PNL · ${currency}`}
        value={formatSignedAmount(values.total)}
        sub={`${portfolio.bookCount} books · realized + unrealized`}
        tone={pnlToneOf(values.total)}
        title={title}
      />
      <StatCard
        label={`UNREALIZED PNL · ${currency}`}
        value={formatSignedAmount(values.unrealized)}
        sub={`${summary.open} of ${activeTrades} open positions valued`}
        tone={pnlToneOf(values.unrealized)}
        title={title}
        href={href}
      />
      <StatCard
        label={`REALIZED PNL · ${currency}`}
        value={formatSignedAmount(values.realized)}
        sub={`${formatNumber(portfolio.closedTrades)} closed positions`}
        tone={pnlToneOf(values.realized)}
        title={title}
      />
      <StatCard
        label={`OPEN GROSS ENTRY VALUE · ${currency}`}
        value={formatAmount(values.grossEntry)}
        sub={`${activeTrades} open positions`}
        title={title}
      />
    </div>
  )
}
