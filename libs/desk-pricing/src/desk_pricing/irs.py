"""IRS fixed/floating leg values and directional net present value."""

from desk_pricing.curves import fixed_leg_factors, par_rate


def irs_valuation(meta, curve):
    maturity = float(meta["maturity_years"])
    notional = float(meta["notional"])
    fixed_rate = float(meta["fixed_rate"]) / 100.0
    payments_per_year = int(meta["payments_per_year"])
    if maturity <= 0:
        return 0.0, {"fixed_leg_pv": 0.0, "floating_leg_pv": 0.0, "par_rate": None}
    if notional <= 0 or payments_per_year <= 0:
        raise ValueError("notional and payments_per_year must be positive")

    annuity, discount = fixed_leg_factors(curve, maturity, payments_per_year)
    fixed_leg_pv = notional * fixed_rate * annuity
    # With one projection and discount curve, consecutive floating coupons telescope.
    floating_leg_pv = notional * (1.0 - discount)
    price = floating_leg_pv - fixed_leg_pv
    if meta["direction"] == "RECEIVE_FIXED_PAY_FLOAT":
        price = -price
    elif meta["direction"] != "PAY_FIXED_RECEIVE_FLOAT":
        raise ValueError("unsupported IRS direction")
    fair = par_rate(annuity, discount)
    return price, {"fixed_leg_pv": fixed_leg_pv, "floating_leg_pv": floating_leg_pv,
                   "par_rate": fair * 100 if fair is not None else None}
