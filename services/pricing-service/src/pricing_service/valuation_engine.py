"""Pricing and revaluation routing for the active set."""

from datetime import datetime

from desk_domain.audit import AuditEvent, write_audits
from desk_domain.curves import curve_stale_at
from desk_domain.trade_records import TradeRecord
from desk_domain.valuation_records import ValuationRecord
from desk_pricing.provenance import pricing_provenance
from desk_runtime.background_writer import BackgroundWriter
from desk_runtime.functions import utcnow
from desk_runtime.logging_config import get_logger

from pricing_service import repository
from pricing_service.config import settings
from pricing_service.state import state
from pricing_service.valuation_publisher import publish_valuation

log = get_logger(settings.runtime.service_name)

# A lost sample can be replaced at the next interval. Final valuations bypass this queue.
valuation_writer = BackgroundWriter(
    "valuation-writer", repository.write_live_valuations, max_items=settings.valuation_writer_max_items,
)
audit_writer = BackgroundWriter("audit-writer", write_audits)


def audit(event_type, message, severity="INFO", **fields):
    audit_writer.put(AuditEvent(
        settings.runtime.service_name, event_type, message, utcnow(), severity=severity, **fields,
    ))


def writer_health():
    return {
        "valuation_writer": {
            **valuation_writer.stats(),
            **repository.live_row_counts(),
            "max_items": settings.valuation_writer_max_items,
            "write_interval_seconds": settings.valuation_write_interval_seconds,
        },
        "audit_writer": audit_writer.stats(),
    }


def _audit_blocked(trade):
    if not state.mark_blocked(trade):
        return
    audit(
        "VALUATION_BLOCKED",
        "Valuation blocked: required market data is unavailable",
        entity_type="TRADE",
        entity_id=trade.trade_id,
        severity="WARNING",
        payload={
            "asset_class": trade.instrument.asset_class,
            "symbol": trade.instrument.symbol,
            "market_data_provider": trade.market_data_provider,
        },
    )


def _valuation_state(spot, curve):
    status, deadlines = "LIVE", []
    if spot:
        if spot.get("freshness") in (None, "MISSING"):
            status = "STALE"
        elif spot.get("freshness") == "CLOSED":
            status = "MARKET_CLOSED"
        if spot.get("stale_at"):
            deadlines.append(datetime.fromisoformat(str(spot["stale_at"])))
    if curve:
        deadlines.append(curve_stale_at(curve["curve_name"], curve["as_of_date"]))
    known = [deadline for deadline in deadlines if deadline is not None]
    return status, min(known) if known else None


def _curve_move_bps(meta, provenance):
    def maturity_rate(record):
        return ((record or {}).get("curves") or {}).get("discount", {}).get("maturity_rate_percent")

    entry, current = maturity_rate(meta.get("pricing_provenance")), maturity_rate(provenance)
    return (current - entry) * 100 if entry is not None and current is not None else None


def value_trade(trade: TradeRecord):
    instrument = trade.instrument
    valued_at = utcnow()
    inputs = state.market_inputs(instrument, trade.market_data_provider)
    priced = instrument.price(inputs)
    if priced is None:
        return None
    spot = inputs.get("spot") or {}
    curve = inputs.get("curve") or {}
    status, stale_at = _valuation_state(spot, curve)
    payload = {
        "status": status,
        "stale_at": stale_at,
        "pricing_provenance": pricing_provenance(
            instrument.model, curve, getattr(instrument, "maturity_years", None),
        ),
        "spot_source": {
            key: spot.get(key) for key in ("provider", "provider_timestamp", "received_at")
        } if spot else None,
    }
    if curve:
        payload.update(discount_curve=curve["curve_name"], curve_as_of=curve["as_of_date"],
                       curve_received_at=curve.get("received_at"))
        move = _curve_move_bps(trade.terms, payload["pricing_provenance"])
        if move is not None:
            payload["curve_move_bps"] = move
    for field in ("underlying_symbol", "face_value"):
        if field in trade.terms:
            payload[field] = trade.terms[field]
    return ValuationRecord.create(
        trade, priced["price"], provider=spot.get("provider") or curve.get("provider"),
        market_time=spot.get("provider_timestamp") or (
            f"{curve['as_of_date']}T00:00:00+00:00" if curve else None
        ),
        valued_at=valued_at, payload=payload,
    )


def value_trades(trades):
    recorded = 0
    for trade in trades:
        try:
            valuation = value_trade(trade)
        except Exception:
            log.exception(
                "valuation_failed",
                trade_id=trade.trade_id,
                symbol=trade.instrument.symbol,
            )
            valuation = None
        if valuation is None:
            _audit_blocked(trade)
            continue
        if not state.record_live_valuation(trade, valuation):
            log.debug("valuation_not_recorded", trade_id=valuation.trade_id)
            continue
        if state.claim_valuation_write(valuation, settings.valuation_write_interval_seconds):
            valuation_writer.put(repository.ValuationRow(valuation))
        log.debug("valuation_computed", trade_id=valuation.trade_id, symbol=valuation.symbol)
        publish_valuation(valuation)
        recorded += 1
    return recorded
