"""Closed provider bars: one row per provider, symbol, interval and bar start."""

from sqlalchemy.dialects.postgresql import insert

from desk_domain.models import MarketDataBar
from desk_runtime.db import session_scope

BAR_FIELDS = ("start_time", "end_time", "open", "high", "low", "close", "received_at")


def store(bars):
    """Inserts the bars, replacing a stored bar of the same start with the provider's latest values."""
    if not bars:
        return
    rows = [
        {
            "provider": bar.provider,
            "symbol": bar.symbol,
            "interval_seconds": bar.interval_seconds,
            **{field: getattr(bar, field) for field in BAR_FIELDS},
        }
        for bar in bars
    ]
    statement = insert(MarketDataBar).values(rows)
    statement = statement.on_conflict_do_update(
        constraint="pk_market_data_bars",
        set_={field: statement.excluded[field] for field in BAR_FIELDS if field != "start_time"},
    )
    with session_scope() as session:
        session.execute(statement)


def latest(provider, symbol, interval_seconds, limit):
    """The newest `limit` stored bars, oldest first."""
    with session_scope() as session:
        rows = (
            session.query(MarketDataBar)
            .filter_by(provider=provider, symbol=symbol, interval_seconds=interval_seconds)
            .order_by(MarketDataBar.start_time.desc())
            .limit(limit)
            .all()
        )
        return [{field: getattr(row, field) for field in BAR_FIELDS} for row in reversed(rows)]
