"""Resolve the order's instrument and check one execution price against the ticket."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from desk_domain.curve_registry import load_curve
from desk_domain.freshness import FreshnessState, classify
from desk_domain.instruments import instrument_type_for
from desk_domain.providers import QUOTE_PROVIDERS, supports_quotes
from desk_domain.quotes import PriceBasis, execution_price
from desk_domain.symbols import model_contract_symbol
from desk_domain.term_schemas import checked_contract
from desk_domain.trade_rules import price_move_error, validate_price
from desk_pricing.provenance import pricing_provenance
from desk_runtime.functions import utcnow
from trade_action_service import repository
from trade_action_service.config import settings


@dataclass(frozen=True)
class ExecutionQuote:
    price: Decimal
    provider: str | None
    provider_timestamp: datetime | None
    snapshot_id: UUID | None
    state: FreshnessState
    basis: str
    provenance: dict


def opening_instrument(session, intent):
    kind = instrument_type_for(intent["asset_class"])
    terms = intent.get("terms")
    if kind.symbol_prefix:
        symbol = model_contract_symbol(kind, intent["trade_id"])
        instrument = checked_contract(session, kind.asset_class, terms, symbol)
        if not kind.needs_quote:
            return instrument, None
        symbol = instrument.quote_symbol
    else:
        if terms is not None:
            raise ValueError(f"{kind.asset_class} does not accept custom terms")
        symbol = intent.get("symbol")
        if not symbol:
            raise ValueError("symbol is required")

    provider = intent.get("market_data_provider")
    if not provider:
        raise ValueError(f"market data provider is required for {kind.asset_class}")
    if provider not in QUOTE_PROVIDERS:
        raise ValueError(f"unknown market data provider {provider}")
    # Keep the watchlist membership stable through execution, including an option's underlying.
    listed = repository.lock_watched(session, symbol, provider)
    if not supports_quotes(provider, listed.asset_class):
        raise ValueError(f"{provider} cannot quote {listed.asset_class}")
    if kind.symbol_prefix:
        if listed.asset_class not in kind.underlying_asset_classes or listed.currency != instrument.currency:
            raise ValueError("underlying does not match the contract")
    else:
        if listed.asset_class != kind.asset_class:
            raise ValueError("symbol is not tradeable for this asset class")
        instrument = kind(symbol, listed.currency)
    return instrument, listed


def _spot(session, instrument, provider, closing):
    symbol = instrument.quote_symbol
    row, snapshot_id = repository.current_quote(session, provider, symbol)
    if row is None:
        raise ValueError(f"{provider} has no current quote for {symbol}")
    if row.currency != instrument.currency:
        raise ValueError("execution does not match instrument currency")
    state = classify(
        row.provider_timestamp, row.received_at, utcnow(), row.stale_after_seconds,
        row.market_open, row.closed_stale_after_seconds, row.quote_grade,
    )
    if state is FreshnessState.MISSING:
        raise ValueError(f"{provider} has no current quote for {symbol}")
    if not closing and state is FreshnessState.STALE:
        raise ValueError(f"the {provider} quote for {symbol} is stale")
    if not closing and state is FreshnessState.EOD:
        raise ValueError(f"the {provider} quote for {symbol} is an end-of-day close")
    return row, state, snapshot_id


def execution_quote(session, instrument, intent, provider, side, *, closing=False):
    seen = validate_price(instrument, intent.get("client_seen_price"), "client_seen_price")
    curve = spot = snapshot_id = None
    provenance = {}
    if instrument.uses_curve():
        name = instrument.discount_curve
        curve = load_curve(name, session=session)
        if curve is None:
            raise ValueError(f"no stored {name} curve set is available yet")
        if curve["stale"] and not closing:
            if intent.get("stale_curve_acknowledged") is not True:
                raise ValueError(f"stale curve acknowledgement is required for {name}")
            provenance["stale_curve_acknowledged"] = [name]
        provenance.update(discount_curve_provider=curve["provider"],
                          discount_curve_as_of=curve["as_of_date"])
    if instrument.needs_quote:
        spot, state, snapshot_id = _spot(session, instrument, provider, closing)
        observed_at = spot.provider_timestamp
    else:
        observed_at = datetime.fromisoformat(curve["as_of_date"]).replace(tzinfo=timezone.utc)
        state = FreshnessState.LIVE
        provider = None

    if instrument.ticket_kind == "spot":
        price = execution_price(spot.bid, spot.ask, spot.mid, side)
        if price is None or price <= 0:
            raise ValueError(f"{provider} has no usable price for {instrument.symbol}")
        quoted = spot.ask if side == "BUY" else spot.bid
        basis = PriceBasis.BID_ASK.value if quoted is not None else spot.price_basis
        subject = "price"
    else:
        result = instrument.price({"curve": curve, "spot": {"mid": spot.mid} if spot else None})
        if result is None:
            raise ValueError("the supplied model inputs did not produce a finite value")
        price = result["price"]
        provenance["pricing_provenance"] = pricing_provenance(
            instrument.model, curve, instrument.maturity_years,
        )
        basis, subject = "MODEL_PV", "model value"

    error = price_move_error(instrument, price, seen, subject, settings.trade_price_tolerance_pct)
    if error:
        raise ValueError(error)
    return ExecutionQuote(price, provider, observed_at, snapshot_id, state, basis, provenance)
