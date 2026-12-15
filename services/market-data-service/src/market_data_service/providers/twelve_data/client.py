import json

from market_data_service.providers.base import (
    ProviderAuthError,
    ProviderDataError,
    ProviderClient,
    ProviderRateLimited,
)
from desk_domain.providers import TWELVE_DATA


PAIR_ASSET_CLASSES = ("FX", "COMMODITY")


def _data_error_detail(message):
    normalized = message.lower()
    if "available starting with" in normalized or "not available with your plan" in normalized:
        return "symbol is not included in the configured provider plan"
    return message


class TwelveDataClient(ProviderClient):
    provider = TWELVE_DATA
    base_url = "https://api.twelvedata.com"

    @staticmethod
    def provider_symbol(symbol, asset_class):
        if asset_class in PAIR_ASSET_CLASSES and len(symbol) == 6:
            return f"{symbol[:3]}/{symbol[3:]}"
        return symbol

    api_key_param = "apikey"

    def classify_body(self, payload):
        if not isinstance(payload, dict) or payload.get("status") != "error":
            return
        code = payload.get("code")
        message = str(payload.get("message") or f"error code {code}")
        if code == 429:
            raise ProviderRateLimited(self.provider, message)
        if _data_error_detail(message) != message:
            raise ProviderDataError(self.provider, _data_error_detail(message))
        if code in (401, 403):
            raise ProviderAuthError(self.provider, message)
        raise ProviderDataError(self.provider, message)

    def _raise_for_status(self, error, body=None):
        if error.code == 404 and body:
            try:
                payload = json.loads(body)
            except (TypeError, ValueError):
                payload = None
            if isinstance(payload, dict):
                provider_message = str(payload.get("message") or "symbol not found")
                raise ProviderDataError(
                    self.provider,
                    _data_error_detail(provider_message),
                    http_status=error.code,
                )
        super()._raise_for_status(error, body)

    def time_series(self, provider_symbols, outputsize, interval="1min"):
        """Bars of each symbol, newest first; several symbols answer keyed by symbol."""
        payload = self.get("/time_series", {
            "symbol": ",".join(provider_symbols),
            "interval": interval,
            "outputsize": outputsize,
            "timezone": "UTC",
        })
        if len(provider_symbols) > 1 and isinstance(payload, dict):
            for series in payload.values():
                if isinstance(series, dict) and series.get("status") == "error":
                    message = str(series.get("message") or "bars unavailable")
                    series["message"] = _data_error_detail(message)
        return payload

    def market_state(self):
        return self.get("/market_state", {})

    def search(self, query):
        return self.get("/symbol_search", {"symbol": query, "outputsize": 30})
