"""Trade Action over HTTP: a LIVE strategy's orders and their status."""

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request

TRADE_ACTION_TIMEOUT_SECONDS = 5


class TradeActionUnavailable(Exception):
    """No answer, a timeout, a full queue or a server error: the same request can be sent again."""


class OrderRefused(Exception):
    """Trade Action refused the order body."""


def send_order(base_url: str, body: dict):
    """Returns when Trade Action accepted the order."""
    request = urllib.request.Request(
        f"{base_url}/trade-actions", data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TRADE_ACTION_TIMEOUT_SECONDS):
            return
    except urllib.error.HTTPError as error:
        if error.code == 400:
            raise OrderRefused(_error_text(error)) from None
        raise TradeActionUnavailable(f"Trade Action returned HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as error:
        raise TradeActionUnavailable(f"Trade Action unavailable: {error}") from None


def order_status(base_url: str, client_request_id: str) -> dict | None:
    """The order's status, or None when Trade Action does not know the order."""
    url = f"{base_url}/trade-actions/{urllib.parse.quote(client_request_id, safe='')}"
    try:
        with urllib.request.urlopen(url, timeout=TRADE_ACTION_TIMEOUT_SECONDS) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise TradeActionUnavailable(f"Trade Action returned HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as error:
        raise TradeActionUnavailable(f"Trade Action unavailable: {error}") from None


def _error_text(error: urllib.error.HTTPError) -> str:
    try:
        return json.load(error)["error"]
    except (ValueError, KeyError, TypeError, OSError):
        return f"Trade Action returned HTTP {error.code}"
