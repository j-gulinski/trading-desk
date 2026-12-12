from decimal import Decimal

from desk_domain.instruments import FinancialInstrument, PricePolicy

TRADE_QUANTITY_MIN = 1
TRADE_QUANTITY_MAX = 1_000_000


def decimal_value(value, label):
    try:
        number = Decimal(str(value))
    except (ArithmeticError, TypeError, ValueError):
        raise ValueError(f"{label} must be a finite number") from None
    if not number.is_finite():
        raise ValueError(f"{label} must be a finite number")
    return number


def validate_price(instrument: FinancialInstrument, price, field="trade_price"):
    price = decimal_value(price, field)
    if instrument.price_policy is PricePolicy.POSITIVE and price <= 0:
        raise ValueError(f"{field} must be greater than zero")
    if instrument.price_policy is PricePolicy.NON_NEGATIVE and price < 0:
        raise ValueError(f"{field} must be zero or greater")
    return price


def validate_side(instrument: FinancialInstrument, side):
    if side not in ("BUY", "SELL"):
        raise ValueError("side must be BUY or SELL")
    if side not in instrument.allowed_sides:
        raise ValueError(f"{instrument.asset_class} side must be {' or '.join(instrument.allowed_sides)}; direction is defined by its terms")
    return side


def validate_quantity(instrument: FinancialInstrument, quantity):
    asset_class = instrument.asset_class
    quantity = decimal_value(quantity, "quantity")
    if not TRADE_QUANTITY_MIN <= quantity <= TRADE_QUANTITY_MAX:
        raise ValueError(f"quantity must be between {TRADE_QUANTITY_MIN} and {TRADE_QUANTITY_MAX}")
    if instrument.whole_quantity and quantity != quantity.to_integral_value():
        raise ValueError(f"{asset_class} quantity must be a whole number")
    if instrument.fixed_quantity is not None and quantity != instrument.fixed_quantity:
        raise ValueError(f"{asset_class} quantity must be {instrument.fixed_quantity}; {instrument.size_term or 'the contract terms'} defines size")
    return quantity


def validate_position(instrument: FinancialInstrument, side, quantity, price, price_field="trade_price"):
    validate_side(instrument, side)
    quantity = validate_quantity(instrument, quantity)
    return quantity, validate_price(instrument, price, price_field)


def price_move_error(instrument: FinancialInstrument, executed, seen, subject, tolerance_pct):
    """Why executed moved past tolerance_pct from the seen price, or None.

    The move is measured against the instrument's deviation notional, else against the seen
    price. A zero seen price without a notional gives no base for a percentage: only an
    executed price equal to it is within tolerance.
    """
    notional = instrument.deviation_notional
    scale = notional if notional is not None else abs(seen)
    if not scale:
        if executed == seen:
            return None
        return f"{subject} moved from the {seen} shown to you to {executed}"
    deviation = abs(executed - seen) / scale * 100
    if deviation <= Decimal(str(tolerance_pct)):
        return None
    basis = f" of {'notional' if notional is not None else 'its value'}" if subject == "model value" else ""
    return (
        f"{subject} moved {deviation:.2f}%{basis} from the {seen} shown to you "
        f"(limit {tolerance_pct}%)"
    )
