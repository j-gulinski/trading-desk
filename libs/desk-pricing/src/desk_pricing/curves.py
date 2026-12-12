"""Zero rates, discount factors and fixed payment schedules."""

import math
from bisect import bisect_left

CURVE_CONVENTION = {
    "interpolation": "LINEAR_ZERO_RATE",
    "extrapolation": "FLAT_CLAMP",
    "compounding": "ANNUAL_DISCRETE",
}


def curve_convention():
    return dict(CURVE_CONVENTION)


def rate_at(tenors, rates, t):
    """LINEAR_ZERO_RATE: r(t) = r0 + (r1 - r0) * (t - t0) / (t1 - t0)."""
    if t <= tenors[0]:
        return rates[0]
    if t >= tenors[-1]:
        return rates[-1]
    right = bisect_left(tenors, t)
    if tenors[right] == t:
        return rates[right]
    t0, t1 = tenors[right - 1], tenors[right]
    r0, r1 = rates[right - 1], rates[right]
    return r0 + (r1 - r0) * (t - t0) / (t1 - t0)


def discount_factor(curve, t):
    """ANNUAL_DISCRETE: discount(t) = (1 + rate_at(t)) ** -t."""
    if t <= 0:
        return 1.0
    rate = rate_at(curve["tenors"], curve["rates"], t)
    return 1.0 / (1.0 + rate) ** t


def fixed_leg_factors(curve, maturity, payments_per_year):
    """PV of one annual unit of coupons and one unit of principal, including a short last period."""
    annuity = previous = 0.0
    for period in range(1, math.ceil(maturity * payments_per_year)):
        end = period / payments_per_year
        if end >= maturity:
            break
        annuity += (end - previous) * discount_factor(curve, end)
        previous = end
    discount = discount_factor(curve, maturity)
    return annuity + (maturity - previous) * discount, discount


def par_rate(annuity, discount):
    """Fixed rate that makes the coupon leg and the principal worth par together."""
    return (1.0 - discount) / annuity if annuity else None


def curve_position(tenors, t):
    """How rate_at reads t: a curve point, between two points, or flat beyond the ends."""
    if t < tenors[0]:
        return {"method": "FLAT_BEFORE", "tenors": [tenors[0]]}
    if t > tenors[-1]:
        return {"method": "FLAT_AFTER", "tenors": [tenors[-1]]}
    right = bisect_left(tenors, t)
    if tenors[right] == t:
        return {"method": "POINT", "tenors": [t]}
    return {"method": "INTERPOLATED", "tenors": [tenors[right - 1], tenors[right]]}
