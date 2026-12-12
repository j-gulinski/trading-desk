"""Pricing and revaluation routing for the active set."""

import threading
from datetime import datetime

from pricing_service import repository
from pricing_service.state import state
from decimal import Decimal
from desk_pricing.valuation import pnl, position_value
from desk_domain.instruments import instrument_for
from pricing_service.config import settings
from pricing_service.valuation_publisher import publish_valuation
from desk_pricing.provenance import pricing_provenance
from desk_runtime.background_writer import BackgroundWriter
from desk_runtime.functions import get_iso_timestamp, utcnow
from desk_runtime.logging_config import get_logger
from desk_domain.audit import AuditEvent, write_audits
from desk_domain.contract_data import split_terms
from desk_domain.curves import curve_stale_at
from desk_domain.valuation_records import ValuationRecord

log = get_logger(settings.runtime.service_name)
_blocked_lock = threading.Lock()
_blocked_trades = set()

# Live valuation rows are derived data: a row still queued when the process is killed, or
# beyond max_items while the database is unreachable, is lost; the next write interval of
# that trade stores a newer one.
valuation_writer = BackgroundWriter(
    "valuation-writer", repository.write_live_valuations, max_items=settings.valuation_writer_max_items,
)
audit_writer = BackgroundWriter("audit-writer", write_audits)


def audit(event_type, message, severity="INFO", **fields):
    """Queues an audit entry timed now; the audit writer stores it later."""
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
    trade_id = trade["trade_id"]
    with _blocked_lock:
        if trade_id in _blocked_trades:
            return
        _blocked_trades.add(trade_id)
    audit(
        "VALUATION_BLOCKED",
        "Valuation blocked: required market data is unavailable",
        entity_type="TRADE",
        entity_id=trade_id,
        severity="WARNING",
        payload={
            "asset_class": trade["asset_class"],
            "symbol": trade["symbol"],
            "market_data_provider": trade.get("market_data_provider"),
        },
    )


def clear_blocked(trade_id):
    with _blocked_lock:
        _blocked_trades.discard(trade_id)


def _valuation_state(spot, curve):
    """LIVE / MARKET_CLOSED / STALE while the inputs stay fresh, and when they turn stale."""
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


def value_trade(trade):
    meta = trade.get("metadata") or {}
    instrument = instrument_for(trade["asset_class"], trade["symbol"], meta)
    provider = trade["market_data_provider"] if instrument.needs_quote else None
    inputs = state.market_inputs(instrument, provider)
    priced = instrument.price(inputs)
    if priced is None:
        return None
    price, multiplier = priced["price"], priced["multiplier"]
    spot = inputs.get("spot") or {}
    curve = inputs.get("curve") or {}
    maturity = getattr(instrument, "maturity_years", None)
    provenance = pricing_provenance(instrument.model, curve, maturity)
    status, stale_at = _valuation_state(spot, curve)
    quantity = trade["quantity"]
    fair_value = position_value(price, quantity, multiplier)
    unrealized = pnl(
        trade["side"], price, trade["trade_price"], quantity, multiplier
    )
    return ValuationRecord.create(
        trade_id=trade["trade_id"],
        book_id=trade["book_id"],
        book_name=trade["book_name"],
        asset_class=trade["asset_class"],
        symbol=trade["symbol"],
        currency=trade["currency"],
        side=trade["side"],
        quantity=quantity,
        trade_price=trade["trade_price"],
        quoted_price=instrument.quoted_price(price),
        multiplier=multiplier,
        fair_value=fair_value,
        unrealized_pnl=unrealized,
        realized_pnl=Decimal(0),
        total_pnl=unrealized,
        market_data_provider=spot.get("provider") or curve.get("provider"),
        market_data_timestamp=spot.get("provider_timestamp") or (
            f"{curve['as_of_date']}T00:00:00+00:00" if curve.get("as_of_date") else None
        ),
        valuation_time=get_iso_timestamp(),
        valuation_payload={
            "status": status,
            "stale_at": stale_at,
            "current_price": str(price),
            "multiplier": multiplier,
            "pricing": split_terms(instrument).pricing,
            "spot_source": {
                key: spot.get(key) for key in ("provider", "provider_timestamp", "received_at")
            } if spot else None,
            **({"discount_curve": curve.get("curve_name"),
                "curve_as_of": curve.get("as_of_date"),
                "curve_received_at": curve.get("received_at")} if curve else {}),
            **({"curve_move_bps": curve_move}
               if (curve_move := _curve_move_bps(meta, provenance)) is not None else {}),
            **({"underlying_symbol": meta["underlying_symbol"]}
               if meta.get("underlying_symbol") else {}),
            **({"face_value": meta["face_value"]}
               if meta.get("face_value") else {}),
            **({"pricing_provenance": provenance} if provenance else {}),
        },
    )


def value_trades(trades):
    """Values each trade, records it, queues its row when due and publishes it; returns the
    recorded valuations."""
    valuations = []
    for trade in trades:
        try:
            valuation = value_trade(trade)
        except Exception:
            log.exception(
                "valuation_failed",
                trade_id=trade.get("trade_id"),
                symbol=trade.get("symbol"),
            )
            _audit_blocked(trade)
            continue
        if valuation is None:
            _audit_blocked(trade)
            continue
        if not state.record_live_valuation(valuation):
            log.debug("valuation_not_recorded", trade_id=valuation.trade_id)
            continue
        clear_blocked(valuation.trade_id)
        # Claimed at the computed time, so stored rows of a trade are at least the interval apart.
        valued_at = valuation.valued_at()
        if state.claim_valuation_write(valuation.trade_id, valued_at, settings.valuation_write_interval_seconds):
            valuation_writer.put(repository.ValuationRow(valuation, valued_at))
        log.debug("valuation_computed", trade_id=valuation.trade_id, symbol=valuation.symbol)
        publish_valuation(valuation)
        valuations.append(valuation)
    return valuations
