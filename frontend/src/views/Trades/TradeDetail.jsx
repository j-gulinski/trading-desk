import { useEffect, useRef, useState } from 'react'
import { usePolling } from '../../hooks/usePolling.js'
import { useTradeOrder } from '../../hooks/useTradeOrder.js'
import { useTradeFeedContext, useValuationFeedContext } from '../../providers/feedContext.js'
import { apiGet } from '../../services/apiClient.js'
import { endpoints } from '../../services/endpoints.js'
import { normalizeAuditEvents } from '../../domain/auditEvents.js'
import { tradeDetailOf } from '../../domain/trades.js'
import {
  buildCloseTradeIntent,
  newCloseTradeRequestId,
  orderNoteOf,
} from '../../domain/tradeActions.js'
import { BLOTTER_POLL_INTERVAL_MS } from '../../config/trades.js'
import TradeDetailPanel from '../../components/trades/TradeDetailPanel.jsx'

export default function TradeDetail({ row, bookNames, instruments, onClose }) {
  const detail = usePolling(
    ({ signal }) => apiGet(endpoints.blotter.trade(row.trade.id), { signal }),
    { intervalMs: BLOTTER_POLL_INTERVAL_MS },
  )
  const { tradeVersion } = useTradeFeedContext()
  const seenTradeVersion = useRef(tradeVersion)
  // Pricing publishes the final valuation only after committing it; row.valuation.closed
  // already flips when the Blotter reports CLOSED, which can precede that commit.
  const { valuations } = useValuationFeedContext()
  const finalValued = valuations[row.trade.id]?.closed === true
  const seenFinalValued = useRef(finalValued)
  const refetchDetail = detail.refetch
  const detailData = tradeDetailOf(detail.data, bookNames)
  const detailStatus = detailData?.trade?.status ?? null

  const closeOrder = useTradeOrder(newCloseTradeRequestId)
  const [closeOutcome, setCloseOutcome] = useState(null)
  const modelPriced = row.trade.modelPriced
  const closingSide = row.trade.side === 'SELL' ? 'BUY' : 'SELL'
  const marketQuote = instruments?.[`${row.trade.provider}:${row.trade.symbol}`] ?? null
  const closeReference = modelPriced
    ? row.valuation?.price
    : closingSide === 'BUY' ? marketQuote?.buyPrice : marketQuote?.sellPrice

  useEffect(() => {
    if (seenTradeVersion.current === tradeVersion) return
    seenTradeVersion.current = tradeVersion
    refetchDetail()
  }, [tradeVersion, refetchDetail])

  useEffect(() => {
    if (seenFinalValued.current === finalValued) return
    seenFinalValued.current = finalValued
    if (finalValued) refetchDetail()
  }, [finalValued, refetchDetail])

  const canClose = row.lifecycle === 'OPEN' &&
    detailStatus === 'ACTIVE' &&
    Number.isFinite(closeReference)
  // An executed close keeps the control busy until the refreshed detail is no longer ACTIVE;
  // from then on the closed trade is the outcome and no note is shown.
  const executed = closeOutcome?.status === 'EXECUTED'
  const closing = closeOrder.phase != null || executed
  const closeNote = executed && !canClose ? null : orderNoteOf(
    closeOrder.phase === 'ACCEPTED' ? { status: closeOrder.phase } : closeOutcome,
  )

  async function closeTrade() {
    setCloseOutcome(null)
    const outcome = await closeOrder.send(buildCloseTradeIntent({
      clientRequestId: closeOrder.requestId,
      tradeId: row.trade.id,
      clientSeenPrice: closeReference,
    }))
    if (outcome == null) return
    setCloseOutcome(outcome)
    if (outcome.status === 'EXECUTED' || outcome.status === 'REJECTED') refetchDetail()
  }

  return (
    <TradeDetailPanel
      row={row}
      detail={detailData}
      auditEvents={normalizeAuditEvents(detail.data?.audit_logs)}
      loading={detail.loading}
      error={detail.error}
      lastUpdated={detail.lastUpdated}
      onClose={onClose}
      onCloseTrade={closeTrade}
      closeReference={closeReference}
      closeReferenceLabel={modelPriced ? 'Current model value' : `${closingSide} quote`}
      canClose={canClose}
      closing={closing}
      closeNote={closeNote}
    />
  )
}
