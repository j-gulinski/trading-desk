"""Read the stored contract and keep execution evidence out of the pricing model."""

from desk_domain.instruments import instrument_type_for


def trade_instrument(trade):
    row = trade.instrument
    kind = instrument_type_for(row.asset_class)
    pricing = (trade.trade_metadata or {}).get("pricing") or {}
    data = {**(row.terms or {}), **pricing, "currency": row.currency}
    if data.get("model", kind.model) not in (kind.models or (kind.model,)):
        raise ValueError(f"unsupported pricing model for {kind.asset_class}")
    if kind.underlying_field:
        data[kind.underlying_field] = row.underlying.symbol
    return kind.from_dict(row.symbol, data)


def trade_terms(trade, instrument):
    """The event and blotter expose both the contract and its execution history."""
    metadata = trade.trade_metadata or {}
    return {
        **instrument.as_terms(),
        **(metadata.get("open") or {}),
        **{f"close_{key}": value for key, value in (metadata.get("close") or {}).items()},
    }
