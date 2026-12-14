"""Present value of a fixed-coupon bond's coupons and principal."""

from desk_pricing.curves import fixed_leg_factors


def bond_pv(meta, curve):
    face = float(meta["face_value"])
    maturity = float(meta["maturity_years"])
    payments_per_year = int(meta["payments_per_year"])
    if face <= 0 or maturity <= 0 or payments_per_year <= 0:
        raise ValueError("face_value, maturity_years and payments_per_year must be positive")
    annual_coupon_rate = float(meta["coupon_rate"]) / 100.0
    annuity, discount = fixed_leg_factors(curve, maturity, payments_per_year)
    return face * (annual_coupon_rate * annuity + discount)
