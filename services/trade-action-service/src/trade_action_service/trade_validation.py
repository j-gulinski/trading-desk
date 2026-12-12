import uuid
from datetime import datetime, time as day_time, timezone

from trade_action_service import market_state, repository
from trade_action_service.config import settings
from desk_domain.contract_data import trade_terms
from desk_domain.active_set import load_active_set
from desk_domain.curve_registry import load_curve
from desk_domain.freshness import FreshnessState
from desk_domain.instruments import instrument_for, instrument_type_for
from desk_domain.trade_rules import price_move_error, validate_position, validate_price
from desk_pricing.provenance import pricing_provenance
from desk_domain.providers import QUOTE_PROVIDERS, supports_quotes
from desk_domain.symbols import is_valid_symbol, model_contract_symbol
from desk_domain.term_schemas import checked_terms


CLOSING_SIDE = {"BUY": "SELL", "SELL": "BUY"}
# Actions executed at a price: they pass PRE_TRADE_CHECKS and expire with age.
PRICED_ACTIONS = frozenset({"OPEN_TRADE", "CLOSE_TRADE"})
ORDER_EXPIRED = "order expired"
# Raised by the age check, validation, PRE_TRADE_CHECKS or an open's insert, these reject the
# order; anything else is a processing error.
PLAN_ERRORS = (ValueError, TypeError, ArithmeticError)


def _resolve_terms(session, intent, instrument_type, active):
    asset_class = instrument_type.asset_class
    custom = intent.get("terms")
    if custom is not None:
        return checked_terms(session, asset_class, custom)
    if instrument_type.fields:
        raise ValueError(f"{asset_class} requires instrument terms")
    entry = active.get(intent.get("symbol"))
    if entry is None or entry.asset_class != asset_class or not entry.tradeable:
        raise ValueError("symbol is not tradeable for this asset class")
    return {"asset_class": entry.asset_class, "currency": entry.currency}


def _resolve_provider(symbol, provider, active):
    entry = active.get(symbol)
    if entry is None or not entry.tradeable:
        raise ValueError(f"{symbol} is not tradeable")
    if not provider:
        raise ValueError(f"market data provider is required for {entry.asset_class}")
    if provider not in QUOTE_PROVIDERS:
        raise ValueError(f"unknown market data provider {provider}")
    if not supports_quotes(provider, entry.asset_class):
        raise ValueError(f"{provider} cannot quote {entry.asset_class}")
    if not entry.serves_open(provider):
        raise ValueError(f"{symbol} is not watched on {provider}")
    return provider


def _quoted_plan(session, instrument, symbol, provider, side, seen, allow_stale=False):
    quote, state = market_state.current_quote(session, provider, symbol)
    return {
        "instrument": instrument, "provider": provider, "symbol": symbol, "seen": seen,
        "quote": quote, "price": quote.price_for(side) if quote is not None else None,
        "model": False, "quotes": ((provider, symbol, state),), "allow_stale": allow_stale,
        "stale_curve": None,
    }


def _as_of_timestamp(as_of_text):
    return datetime.combine(
        datetime.strptime(as_of_text, "%Y-%m-%d").date(),
        day_time(0, 0),
        tzinfo=timezone.utc,
    )


def _model_plan(session, instrument, provider, seen, *, allow_stale=False, stale_ack=False):
    plan = {
        "instrument": instrument, "provider": provider, "seen": seen, "quote": None,
        "price": None, "model": True, "quotes": (), "allow_stale": allow_stale,
        "stale_curve": None, "provenance": {},
    }
    curve = None
    if instrument.uses_curve():
        name = instrument.discount_curve
        curve = load_curve(name, session=session)
        if curve is None:
            raise ValueError(f"no stored {name} curve set is available yet")
        if curve.get("stale") and not allow_stale and not stale_ack:
            plan["stale_curve"] = name
    underlying = instrument.quote_symbol
    underlying_quote = None
    if underlying:
        underlying_quote, state = market_state.current_quote(session, provider, underlying)
        plan["quotes"] = ((provider, underlying, state),)
    # A plan PRE_TRADE_CHECKS will reject is returned unfinished: its inputs may not price,
    # and the checks then reject it with the reason it failed first.
    if quote_freshness_error(plan):
        return plan
    result = instrument.price({
        "curve": curve, "spot": {"mid": underlying_quote.mid} if underlying_quote else {},
    })
    plan["price"] = result["price"] if result else None
    if price_band_error(plan):
        return plan
    if underlying_quote is not None:
        quote_time = underlying_quote.provider_timestamp
        quote_state = underlying_quote.state
        snapshot_id = underlying_quote.snapshot_id
    else:
        quote_time = _as_of_timestamp(curve["as_of_date"])
        quote_state = FreshnessState.LIVE
        snapshot_id = None
    plan["quote"] = market_state.ModelQuote(
        instrument.currency, quote_state,
        provider_timestamp=quote_time,
        snapshot_id=snapshot_id,
    )
    provenance = {"pricing_provenance": pricing_provenance(
        instrument.model, curve, getattr(instrument, "maturity_years", None),
    )}
    if curve is not None:
        provenance["discount_curve_provider"] = curve["provider"]
        provenance["discount_curve_as_of"] = curve["as_of_date"]
        if curve.get("stale") and not allow_stale:
            provenance["stale_curve_acknowledged"] = [instrument.discount_curve]
    plan["provenance"] = provenance
    return plan


def quote_freshness_error(plan):
    """The reason a plan's quotes or curve are not fresh enough to execute on, or None. A
    close accepts stale quotes (allow_stale), never a missing one."""
    if plan["stale_curve"]:
        return f"stale curve acknowledgement is required for {plan['stale_curve']}"
    for provider, symbol, state in plan["quotes"]:
        if state is FreshnessState.MISSING:
            return f"{provider} has no current quote for {symbol}"
        if plan["allow_stale"]:
            continue
        if state is FreshnessState.STALE:
            return f"the {provider} quote for {symbol} is stale"
        if state is FreshnessState.EOD:
            return f"the {provider} quote for {symbol} is an end-of-day close"
    return None


def price_band_error(plan):
    """The reason a plan has no usable price or its price moved past the tolerance from the
    price the client saw, or None."""
    price = plan["price"]
    if plan["model"]:
        if price is None or not price.is_finite():
            return "the supplied model inputs did not produce a finite value"
        subject = "model value"
    else:
        if price is None or price <= 0:
            return f"{plan['provider']} has no usable price for {plan['symbol']}"
        subject = "price"
    return price_move_error(
        plan["instrument"], price, plan["seen"], subject, settings.trade_price_tolerance_pct,
    )


def check_quote_freshness(plan):
    error = quote_freshness_error(plan)
    if error:
        raise ValueError(error)


def check_price_band(plan):
    error = price_band_error(plan)
    if error:
        raise ValueError(error)


# Run in this order on every open and close plan, after validation and before execution.
PRE_TRADE_CHECKS = (check_quote_freshness, check_price_band)


def check_order_age(order, now):
    """Rejects an open or close that waited too long to execute at today's price; now is
    time.monotonic() at this attempt."""
    if now - order.received_monotonic > settings.order_max_age_seconds:
        raise ValueError(ORDER_EXPIRED)


def validate_open(session, intent):
    """Return the execution plan for an open, or raise ValueError with the reason.
    Quote freshness and the price band are checked on the plan by PRE_TRADE_CHECKS."""
    book = repository.lock_active_book(session, uuid.UUID(intent["book_id"]))
    if book is None:
        raise ValueError("unknown or inactive book")
    asset_class = intent.get("asset_class")
    if book.expected_asset_class != asset_class:
        raise ValueError(f"{book.name} takes {book.expected_asset_class}, not {asset_class}")
    instrument_type = instrument_type_for(asset_class)
    active = load_active_set(session)
    terms = _resolve_terms(session, intent, instrument_type, active)
    instrument = instrument_for(asset_class, intent.get("symbol"), terms)
    _, seen = validate_position(instrument, intent.get("side"), intent.get("quantity"),
                                intent.get("client_seen_price"), "client_seen_price")
    if instrument.symbol_prefix is not None:
        intent["symbol"] = model_contract_symbol(instrument, intent.get("trade_id"))
        if not is_valid_symbol(intent["symbol"]):
            raise ValueError("could not assign a contract reference")
        instrument.symbol = intent["symbol"]
        provider = None
        if instrument.needs_quote:
            provider = _resolve_provider(
                instrument.quote_symbol, intent.get("market_data_provider"), active,
            )
        plan = _model_plan(
            session, instrument, provider, seen,
            stale_ack=intent.get("stale_curve_acknowledged") is True,
        )
        instrument.extras.update(plan["provenance"])
        return plan
    provider = _resolve_provider(intent.get("symbol"), intent.get("market_data_provider"), active)
    return _quoted_plan(session, instrument, intent.get("symbol"), provider, intent.get("side"), seen)


def validate_close(session, intent):
    """Return the execution plan for a close, or raise ValueError with the reason."""
    trade = repository.active_trade(session, uuid.UUID(intent["trade_id"]))
    if trade is None:
        raise ValueError("trade is not open")
    instrument = instrument_for(trade.instrument.asset_class, trade.instrument.symbol,
                                trade_terms(trade))
    seen = validate_price(instrument, intent.get("client_seen_price"), "client_seen_price")
    provider = trade.market_data_provider
    if instrument.symbol_prefix is not None:
        plan = _model_plan(session, instrument, provider, seen, allow_stale=True)
        plan["close_provenance"] = {
            f"close_{key}": value for key, value in plan["provenance"].items()
        }
    else:
        plan = _quoted_plan(
            session, instrument, trade.instrument.symbol, provider,
            CLOSING_SIDE[trade.side], seen, allow_stale=True,
        )
    return {**plan, "trade": trade}


def validate_reassign(session, intent):
    """Return the source and target books for a reassign, or raise ValueError with the reason."""
    source_id = uuid.UUID(intent["book_id"])
    target_id = uuid.UUID(intent["target_book_id"])
    source = repository.get_book(session, source_id)
    target = repository.lock_active_book(session, target_id)
    if source is None or target is None or source_id == target_id:
        raise ValueError("unknown or same book")
    if source.expected_asset_class != target.expected_asset_class:
        raise ValueError("asset class mismatch")
    return {"source": source, "target": target}


VALIDATORS = {
    "OPEN_TRADE": validate_open,
    "CLOSE_TRADE": validate_close,
    "REASSIGN_TRADES": validate_reassign,
}
