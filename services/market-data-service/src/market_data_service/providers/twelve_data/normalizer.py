from datetime import datetime, timedelta, timezone

from market_data_service.providers.base import ProviderDataError
from desk_domain.providers import TWELVE_DATA, quote_grade
from desk_domain.quotes import build_quote
from desk_domain.symbols import is_valid_symbol

METAL_BASES = ("XAU", "XAG", "XPT", "XPD")
US_EQUITY_EXCHANGES = {
    "AMEX", "BATS", "CBOE", "IEX", "NASDAQ", "NYSE", "OTC", "US",
}
# time_series labels a bar with the start of its minute
BAR_LENGTH = timedelta(minutes=1)


def normalize_bar(symbol, asset_class, currency, bar, received_at):
    """One time_series bar as a quote: the close, stamped with the end of its minute."""
    try:
        started_at = datetime.strptime(bar["datetime"], "%Y-%m-%d %H:%M:%S")
        started_at = started_at.replace(tzinfo=timezone.utc)
        return build_quote(
            provider=TWELVE_DATA,
            symbol=symbol,
            asset_class=asset_class,
            quote_grade=quote_grade(TWELVE_DATA, asset_class),
            received_at=received_at,
            raw_payload=bar,
            currency=currency,
            last=bar["close"],
            provider_timestamp=started_at + BAR_LENGTH,
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ProviderDataError(TWELVE_DATA, f"invalid bar for {symbol}: {error}") from error


def _check_identity(symbol, currency, meta):
    """Refuses bars of another listing: a different currency or, for SYMBOL:EXCHANGE, exchange."""
    payload_currency = str(meta.get("currency") or "").strip().upper()
    expected_currency = str(currency or "").strip().upper()
    if payload_currency and expected_currency and payload_currency != expected_currency:
        raise ProviderDataError(
            TWELVE_DATA,
            f"quote identity mismatch for {symbol}: expected {expected_currency}, "
            f"provider returned {payload_currency}",
        )
    _, separator, expected_exchange = symbol.rpartition(":")
    payload_exchange = str(meta.get("exchange") or "").strip().upper()
    if separator and payload_exchange and payload_exchange != expected_exchange:
        raise ProviderDataError(
            TWELVE_DATA,
            f"quote identity mismatch for {symbol}: expected {expected_exchange}, "
            f"provider returned {payload_exchange}",
        )


def normalize_closed_bars(symbol, asset_class, currency, payload, received_at):
    """Bars whose minute has ended by received_at, oldest first."""
    if isinstance(payload, dict) and payload.get("status") == "error":
        raise ProviderDataError(TWELVE_DATA, str(payload.get("message") or f"no bar data for {symbol}"))
    values = payload.get("values") if isinstance(payload, dict) else None
    if not isinstance(values, list):
        raise ProviderDataError(TWELVE_DATA, f"no bar data for {symbol}")
    if isinstance(payload.get("meta"), dict):
        _check_identity(symbol, currency, payload["meta"])
    bars = (normalize_bar(symbol, asset_class, currency, bar, received_at) for bar in values)
    return sorted(
        (bar for bar in bars if bar.provider_timestamp <= received_at),
        key=lambda bar: bar.provider_timestamp,
    )


def normalize_search_results(payload):
    results = []
    for item in (payload.get("data") or []) if isinstance(payload, dict) else []:
        raw = (item.get("symbol") or "").upper()
        if "/" in raw:
            base, _, quote = raw.partition("/")
            symbol = f"{base}{quote}"
            provider_symbol = raw
            asset_class = "COMMODITY" if base in METAL_BASES else "FX"
            currency = quote
        else:
            exchange = (item.get("exchange") or "").strip().upper()
            country = (item.get("country") or "").strip().upper()
            us_equity = country in ("US", "UNITED STATES") or exchange in US_EQUITY_EXCHANGES
            symbol = raw if us_equity or not exchange else f"{raw}:{exchange}"
            provider_symbol = symbol
            asset_class = "EQUITY"
            currency = (item.get("currency") or "USD").upper()
        if not is_valid_symbol(symbol):
            continue
        results.append({
            "provider": TWELVE_DATA,
            "symbol": symbol,
            "provider_symbol": provider_symbol,
            "name": item.get("instrument_name") or symbol,
            "asset_class": asset_class,
            "currency": currency,
            "exchange": item.get("exchange") or None,
        })
    return results
