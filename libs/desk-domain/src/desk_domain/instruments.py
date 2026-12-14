"""Class attributes describe a product. Frozen instances hold individual contracts."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import ClassVar

from desk_pricing.bond import bond_pv
from desk_pricing.irs import irs_valuation

from desk_domain.pricing import OPTION_MODELS
from desk_domain.quotes import as_decimal

MAX_CONTRACT_AMOUNT = 1_000_000_000_000
MAX_OPTION_STRIKE = 1_000_000_000
MAX_MATURITY_YEARS = 50
DEFAULT_VOLATILITY = 0.22
IRS_PAYMENTS_PER_YEAR = {"3M": 4, "6M": 2}

CURVE_FIELDS = ("discount_curve",)


class PricePolicy(str, Enum):
    """The trade and close prices an instrument class accepts."""
    POSITIVE = "POSITIVE"
    NON_NEGATIVE = "NON_NEGATIVE"
    SIGNED = "SIGNED"


def _field(name, label, kind, **rules):
    return {"name": name, "label": label, "type": kind, **rules}


def _usable_curve(curve):
    if not isinstance(curve, dict):
        return False
    tenors, rates = curve.get("tenors"), curve.get("rates")
    return bool(tenors) and bool(rates) and len(tenors) == len(rates)


MATURITY_FIELD = _field("maturity_years", "MATURITY (YEARS)", "number", gt=0, max=MAX_MATURITY_YEARS)
PAYMENTS_FIELD = _field("payments_per_year", "PAYMENTS / YEAR", "integer", ge=1, max=12)
SETTLEMENT_CURRENCY_FIELD = _field(
    "settlement_currency", "CURRENCY", "choice", choices_source="CURVE_CURRENCIES",
)
DISCOUNT_CURVE_FIELD = _field(
    "discount_curve", "DISCOUNT CURVE", "choice", choices_source="CURVES",
    role_text="Discounts the strike payment",
)


@dataclass(frozen=True)
class FinancialInstrument(ABC):
    symbol: str
    currency: str = "USD"

    asset_class = None
    label = None
    ticket_kind = "spot"
    model = None
    models: ClassVar[dict] = {}
    symbol_prefix = None

    needs_quote = False
    needs_curve = False
    underlying_field = None
    underlying_asset_classes = ()
    curve_roles: ClassVar[dict] = {"discount_curve": ("DISCOUNT",)}

    whole_quantity = False
    fixed_quantity = None
    allowed_sides = ("BUY", "SELL")
    price_policy = PricePolicy.POSITIVE
    multiplier = 1
    size_term = None

    fields = ()
    defaults: ClassVar[dict] = {}

    @classmethod
    def from_dict(cls, symbol, data):
        return cls(symbol, (data or {}).get("currency", "USD"))

    @classmethod
    def has_field(cls, name):
        return any(field["name"] == name for field in cls.fields)

    def uses_curve(self):
        return self.needs_curve

    @property
    def quote_symbol(self):
        if not self.needs_quote:
            return None
        if self.underlying_field:
            return getattr(self, self.underlying_field, None)
        return self.symbol

    @property
    def deviation_notional(self):
        return None

    def contract(self):
        return {}

    def pricing(self):
        return {"model": self.model}

    def quoted_price(self, price):
        """A unit price in the convention the desk quotes this instrument in."""
        return price

    def position_size(self, quantity):
        """Size of quantity units: the size term (face or notional) per unit, else the units."""
        if quantity is None or self.size_term is None:
            return quantity
        return Decimal(str(getattr(self, self.size_term))) * quantity

    def derived(self):
        return {}

    def as_terms(self):
        terms = {
            **self.contract(),
            **self.pricing(),
            **self.derived(),
            "asset_class": self.asset_class,
            "currency": self.currency,
        }
        if self.underlying_field:
            terms[self.underlying_field] = getattr(self, self.underlying_field, None)
        if self.has_field("settlement_currency"):
            terms["settlement_currency"] = self.currency
        return terms

    def price(self, inputs):
        spot = (inputs.get("spot") or {}).get("mid")
        curve = inputs.get("curve")
        if (self.needs_quote and spot is None) or (self.uses_curve() and not _usable_curve(curve)):
            return None
        result = {key: as_decimal(value) for key, value in self._value(spot, curve).items()}
        if result["price"] is None or not result["price"].is_finite():
            return None
        result["multiplier"] = self.multiplier
        return result

    @abstractmethod
    def _value(self, spot, curve):
        pass


class SpotInstrument(FinancialInstrument):
    model = "SPOT"
    needs_quote = True
    needs_curve = False
    curve_roles: ClassVar[dict] = {}

    def _value(self, spot, curve):
        return {"price": spot}


class Equity(SpotInstrument):
    asset_class = "EQUITY"
    label = "Equity"
    whole_quantity = True


class FX(SpotInstrument):
    asset_class = "FX"
    label = "Foreign exchange"


class Commodity(SpotInstrument):
    asset_class = "COMMODITY"
    label = "Commodity"


@dataclass(frozen=True, kw_only=True)
class Bond(FinancialInstrument):
    asset_class = "BOND"
    label = "Bond"
    ticket_kind = "bond"
    model = "BOND_DCF"
    needs_curve = True
    symbol_prefix = "BOND"
    fixed_quantity = 1
    size_term = "face_value"
    fields = (
        SETTLEMENT_CURRENCY_FIELD,
        _field("face_value", "FACE AMOUNT", "number", gt=0, max=MAX_CONTRACT_AMOUNT),
        _field("coupon_rate", "COUPON (%)", "number", ge=0, max=100, unit="percent"),
        MATURITY_FIELD,
        PAYMENTS_FIELD,
        _field("discount_curve", "DISCOUNT CURVE", "choice", choices_source="CURVES",
               role_text="Discounts coupons and principal"),
    )

    face_value: float
    coupon_rate: float
    maturity_years: float
    payments_per_year: int
    discount_curve: str

    @classmethod
    def from_dict(cls, symbol, data):
        return cls(
            symbol,
            face_value=data["face_value"],
            coupon_rate=data["coupon_rate"],
            maturity_years=data["maturity_years"],
            payments_per_year=data["payments_per_year"],
            discount_curve=data["discount_curve"],
            currency=data.get("settlement_currency") or data.get("currency", "USD"),
        )

    def contract(self):
        return {
            "face_value": self.face_value,
            "coupon_rate": self.coupon_rate,
            "maturity_years": self.maturity_years,
            "payments_per_year": self.payments_per_year,
        }

    def pricing(self):
        return {"model": self.model, "discount_curve": self.discount_curve}

    def quoted_price(self, price):
        """Bonds are quoted per 100 of face; price is the present value of the whole face."""
        if price is None:
            return None
        return price / Decimal(str(self.face_value)) * 100

    def _value(self, spot, curve):
        return {"price": bond_pv(self.contract(), curve)}


@dataclass(frozen=True, kw_only=True)
class InterestRateSwap(FinancialInstrument):
    asset_class = "IRS"
    label = "Interest rate swap"
    ticket_kind = "swap"
    model = "IRS_SINGLE_CURVE"
    needs_curve = True
    symbol_prefix = "IRS"
    fixed_quantity = 1
    allowed_sides = ("BUY",)
    price_policy = PricePolicy.SIGNED
    size_term = "notional"
    curve_roles: ClassVar[dict] = {"discount_curve": ("DISCOUNT", "PROJECTION")}
    fields = (
        _field("direction", "DIRECTION", "choice",
               choices=["PAY_FIXED_RECEIVE_FLOAT", "RECEIVE_FIXED_PAY_FLOAT"],
               labels={"PAY_FIXED_RECEIVE_FLOAT": "Pay fixed",
                       "RECEIVE_FIXED_PAY_FLOAT": "Receive fixed"}),
        SETTLEMENT_CURRENCY_FIELD,
        _field("notional", "NOTIONAL", "number", gt=0, max=MAX_CONTRACT_AMOUNT),
        _field("fixed_rate", "FIXED RATE (%)", "number", gt=0, max=100, unit="percent"),
        MATURITY_FIELD,
        _field("floating_rate_index_tenor", "FLOATING INDEX TENOR", "choice",
               choices=["3M", "6M"], labels={"3M": "3-month", "6M": "6-month"}),
        _field("discount_curve", "DISCOUNT / PROJECTION CURVE", "choice",
               choices_source="CURVES",
               role_text="Discounts both legs and implies the floating payments"),
    )

    direction: str
    notional: float
    fixed_rate: float
    maturity_years: float
    floating_rate_index_tenor: str
    discount_curve: str

    def __post_init__(self):
        if self.floating_rate_index_tenor not in IRS_PAYMENTS_PER_YEAR:
            raise ValueError("invalid floating_rate_index_tenor")

    @property
    def payments_per_year(self):
        return IRS_PAYMENTS_PER_YEAR[self.floating_rate_index_tenor]

    @classmethod
    def from_dict(cls, symbol, data):
        return cls(
            symbol,
            direction=data["direction"],
            notional=data["notional"],
            fixed_rate=data["fixed_rate"],
            maturity_years=data["maturity_years"],
            floating_rate_index_tenor=data["floating_rate_index_tenor"],
            discount_curve=data["discount_curve"],
            currency=data.get("settlement_currency") or data.get("currency", "USD"),
        )

    @property
    def deviation_notional(self):
        return Decimal(str(self.notional))

    def contract(self):
        return {
            "direction": self.direction,
            "notional": self.notional,
            "fixed_rate": self.fixed_rate,
            "maturity_years": self.maturity_years,
            "floating_rate_index_tenor": self.floating_rate_index_tenor,
        }

    def pricing(self):
        return {"model": self.model, "discount_curve": self.discount_curve}

    def derived(self):
        return {
            "payments_per_year": self.payments_per_year,
            "pricing_approach": "SINGLE_CURVE_APPROXIMATION",
        }

    def _value(self, spot, curve):
        price, details = irs_valuation(
            {**self.contract(), "payments_per_year": self.payments_per_year}, curve,
        )
        return {"price": price, **details}


@dataclass(frozen=True, kw_only=True)
class EuropeanOption(FinancialInstrument):
    asset_class = "EUROPEAN_OPTION"
    label = "European option"
    ticket_kind = "premium"
    models = OPTION_MODELS
    symbol_prefix = "OPT"
    needs_quote = True
    needs_curve = any(spec["needs_curve"] for spec in OPTION_MODELS.values())
    whole_quantity = True
    price_policy = PricePolicy.NON_NEGATIVE
    underlying_field = "underlying_symbol"
    underlying_asset_classes = ("EQUITY",)
    defaults: ClassVar[dict] = {"multiplier": 1, "volatility": DEFAULT_VOLATILITY}
    fields = (
        _field("underlying_symbol", "UNDERLYING", "choice", choices_source="WATCHLIST_SPOT"),
        _field("option_type", "TYPE", "choice", choices=["CALL", "PUT"],
               labels={"CALL": "Call", "PUT": "Put"}),
        _field("strike", "STRIKE", "number", gt=0, max=MAX_OPTION_STRIKE),
        MATURITY_FIELD,
        DISCOUNT_CURVE_FIELD,
        _field("multiplier", "SHARES / CONTRACT", "integer", ge=1, max=1_000_000),
        _field("volatility", "VOLATILITY", "number", ge=0, max=10, hidden=True),
    )

    option_type: str
    strike: float
    maturity_years: float
    underlying_symbol: str
    multiplier: int = 1
    model: str = "BLACK_SCHOLES"
    discount_curve: str | None = None
    volatility: float = DEFAULT_VOLATILITY

    @classmethod
    def from_dict(cls, symbol, data):
        model = data.get("model", cls.model)
        if model not in OPTION_MODELS:
            raise ValueError(f"unsupported pricing model {model} for {cls.asset_class}")
        return cls(
            symbol,
            option_type=data["option_type"],
            strike=data["strike"],
            maturity_years=data["maturity_years"],
            underlying_symbol=data["underlying_symbol"],
            multiplier=int(data.get("multiplier", 1)),
            model=model,
            discount_curve=data.get("discount_curve"),
            volatility=data.get("volatility", DEFAULT_VOLATILITY),
            currency=data.get("currency", "USD"),
        )

    def uses_curve(self):
        return OPTION_MODELS[self.model]["needs_curve"]

    def contract(self):
        return {
            "option_type": self.option_type,
            "strike": self.strike,
            "maturity_years": self.maturity_years,
            "multiplier": self.multiplier,
        }

    def pricing(self):
        payload = {"model": self.model}
        if self.uses_curve():
            if self.discount_curve is not None:
                payload["discount_curve"] = self.discount_curve
            payload["volatility"] = self.volatility
        return payload

    def _value(self, spot, curve):
        return OPTION_MODELS[self.model]["pricer"](
            {
                "option_type": self.option_type,
                "strike": self.strike,
                "maturity_years": self.maturity_years,
                "volatility": self.volatility,
            },
            spot,
            curve,
        )


INSTRUMENT_TYPES = {
    cls.asset_class: cls
    for cls in (Equity, FX, Commodity, Bond, InterestRateSwap, EuropeanOption)
}


def type_view(instrument):
    return {"label": instrument.label, "ticket_kind": instrument.ticket_kind}


def type_view_for(asset_class):
    return type_view(instrument_type_for(asset_class))


def instrument_type_for(asset_class):
    try:
        return INSTRUMENT_TYPES[asset_class]
    except (KeyError, TypeError):
        raise ValueError(f"unsupported asset class: {asset_class}") from None


def instrument_for(asset_class, symbol="", data=None):
    cls = instrument_type_for(asset_class)
    if data is not None:
        try:
            return cls.from_dict(symbol, data)
        except KeyError as exc:
            raise ValueError(f"missing term: {exc.args[0]}") from exc
    if cls.fields:
        raise ValueError(f"{asset_class} requires instrument terms")
    return cls(symbol)
