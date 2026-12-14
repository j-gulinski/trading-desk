from desk_domain.active_set import load_active_set
from desk_domain.instruments import instrument_for
from desk_domain.quotes import execution_price
from desk_domain.term_schemas import checked_contract
from desk_domain.trade_rules import validate_quantity, validate_side
from desk_pricing.provenance import pricing_provenance
from desk_pricing.valuation import position_value
from desk_runtime.db import session_scope


def resolve_instrument(body, symbol):
    if body.get("terms") is not None:
        with session_scope() as session:
            return checked_contract(session, body.get("asset_class"), body["terms"], symbol)
    symbol = (symbol or "").strip().upper()
    if not symbol:
        raise ValueError("symbol is required")
    entry = load_active_set(symbol).get(symbol)
    if entry is None:
        return None
    if body.get("asset_class") not in (None, entry.asset_class):
        raise ValueError("symbol is not tradeable for this asset class")
    return instrument_for(entry.asset_class, symbol, {"currency": entry.currency})


def revisions_match(expected, actual):
    if expected is None:
        return True
    if not isinstance(expected, dict):
        return False
    for role, wanted in expected.items():
        if wanted is None:
            continue
        used = actual.get(role)
        if not isinstance(wanted, dict) or not isinstance(used, dict):
            return False
        for field, value in wanted.items():
            if value is not None and str(used.get(field)) != str(value):
                return False
    return True


def preview(instrument, inputs, provider, side, quantity):
    if side is not None:
        validate_side(instrument, side)
    if quantity is None:
        quantity = instrument.fixed_quantity
    if quantity is not None:
        quantity = validate_quantity(instrument, quantity)

    priced = instrument.price(inputs)
    if priced is None:
        return None
    price = priced["price"]
    spot, curve = inputs.get("spot"), inputs.get("curve")
    if side is not None and instrument.ticket_kind == "spot":
        price = execution_price(spot.get("bid"), spot.get("ask"), spot.get("mid"), side)

    revisions = {
        "spot": {key: spot.get(key) for key in (
            "provider", "symbol", "provider_timestamp", "received_at"
        )} if spot else None,
        "discount_curve": {
            "curve_name": instrument.discount_curve,
            "as_of_date": curve.get("as_of_date"),
            "received_at": curve.get("received_at"),
        } if curve else None,
    }
    provenance = pricing_provenance(instrument.model, curve, getattr(instrument, "maturity_years", None))
    return {
        "symbol": instrument.symbol,
        "asset_class": instrument.asset_class,
        "currency": instrument.currency,
        "market_data_provider": provider if instrument.needs_quote else None,
        **priced,
        "price": price,
        "side": side,
        "quantity": quantity,
        "quoted_price": instrument.quoted_price(price),
        "position_value": (
            position_value(price, quantity, priced["multiplier"])
            if quantity is not None else None
        ),
        "market_revisions": revisions,
        **({"pricing_provenance": provenance} if provenance else {}),
    }
