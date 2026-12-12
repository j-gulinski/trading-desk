import math

import bottle
from bottle import request, response

from pricing_service.preview import preview, resolve_instrument, revisions_match
from pricing_service.state import state
from pricing_service.config import settings
from desk_domain.instruments import IRS_PAYMENTS_PER_YEAR
from desk_runtime.config import market_defaults
from pricing_service.valuation_publisher import hub
from desk_pricing.curves import curve_position, discount_factor, par_rate, rate_at
from desk_runtime.http import json_error, json_response
from desk_runtime.logging_config import get_logger

log = get_logger(settings.runtime.service_name)
app = bottle.Bottle()


def _positive_number(name):
    try:
        value = float(request.query.get(name, ""))
    except ValueError:
        raise ValueError(f"{name} must be a number") from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value


@app.route("/curves/<curve_name>/at")
def curve_at(curve_name):
    try:
        maturity = _positive_number("maturity_years")
        index_tenor = request.query.get("index_tenor")
        if index_tenor:
            if index_tenor not in IRS_PAYMENTS_PER_YEAR:
                raise ValueError("index_tenor must be 3M or 6M")
            payments_per_year = IRS_PAYMENTS_PER_YEAR[index_tenor]
        elif request.query.get("payments_per_year"):
            payments_per_year = _positive_number("payments_per_year")
            if not payments_per_year.is_integer():
                raise ValueError("payments_per_year must be a whole number")
            payments_per_year = int(payments_per_year)
        else:
            payments_per_year = None
    except ValueError as error:
        return json_error(str(error), 400)
    curve = state.curve(curve_name)
    if curve is None:
        return json_error("curve is not loaded yet", 404, curve_name=curve_name)
    rate = rate_at(curve["tenors"], curve["rates"], maturity)
    par = par_rate(curve, maturity, payments_per_year) if payments_per_year else None
    return json_response({
        "curve_name": curve_name,
        "as_of_date": curve.get("as_of_date"),
        "maturity_years": maturity,
        "zero_rate_percent": rate * 100,
        "discount_factor": discount_factor(curve, maturity),
        **curve_position(curve["tenors"], maturity),
        "par_rate_percent": par * 100 if par is not None else None,
    })


@app.route("/valuations")
def get_valuations():
    return json_response(state.all_valuations())


@app.route("/book-risk")
def get_book_risk():
    return json_response(state.all_book_risk())


@app.route("/price", method="POST")
def price_preview():
    body = request.json
    if not isinstance(body, dict):
        return json_error("request body must be an object", 400)
    symbol = body.get("symbol")
    if symbol is not None and not isinstance(symbol, str):
        return json_error("symbol must be text", 400)
    provider = body.get("market_data_provider")
    if provider is not None and not isinstance(provider, str):
        return json_error("market_data_provider must be text", 400)
    provider = (provider or "").strip().upper() or market_defaults().default_quote_provider
    try:
        instrument = resolve_instrument(body, symbol)
        if instrument is None:
            return json_error("instrument not found", 404, symbol=symbol)
        result = preview(instrument, state.market_inputs(instrument, provider), provider,
                         body.get("side"), body.get("quantity"))
    except ValueError as error:
        log.warning("price_preview_rejected", symbol=symbol, reason=str(error))
        return json_error(str(error), 400, symbol=symbol)
    if result is None:
        message = ("the selected curve or underlying quote is unavailable" if instrument.uses_curve()
                   else f"{provider} has no current quote for {instrument.quote_symbol}")
        return json_error(message, 503, symbol=symbol)
    if not revisions_match(body.get("expected_market_revisions"), result["market_revisions"]):
        return json_error("pricing market data is catching up; retry the preview", 409,
                          market_revisions=result["market_revisions"])
    log.info("price_preview", symbol=symbol, asset_class=instrument.asset_class,
             provider=result["market_data_provider"], side=result["side"], price=str(result["price"]))
    return json_response(result)


@app.route("/valuations/<trade_id>")
def get_valuation(trade_id):
    valuation = state.get_valuation(trade_id)
    if valuation is None:
        return json_error("valuation not found", 404, trade_id=trade_id)
    return json_response(valuation)


@app.route("/valuation-stream")
def valuation_stream():
    response.content_type = "text/event-stream"
    response.set_header("Cache-Control", "no-cache")
    return hub.subscribe()
