"""Stored signals, newest first."""

import uuid

from sqlalchemy import select

from desk_domain.models import StrategySignal
from desk_runtime.db import session_scope


def recent_signals(strategy_id: str | None, symbol: str | None, limit: int) -> list[dict]:
    query = select(StrategySignal).order_by(StrategySignal.bar_time.desc(), StrategySignal.signal_id).limit(limit)
    if strategy_id is not None:
        query = query.where(StrategySignal.strategy_id == uuid.UUID(strategy_id))
    if symbol is not None:
        query = query.where(StrategySignal.symbol == symbol)
    with session_scope() as session:
        return [
            {
                "signal_id": str(row.signal_id),
                "strategy_id": str(row.strategy_id),
                "symbol": row.symbol,
                "market_data_provider": row.market_data_provider,
                "bar_time": row.bar_time,
                "price": float(row.price),
                "previous_state": row.previous_state,
                "state": row.state,
                "reason": row.reason,
                "indicators": row.indicators,
                "latency_us": row.latency_us,
                "quote_received_at": row.quote_received_at,
                "emitted_at": row.emitted_at,
                "trade_client_request_id": row.trade_client_request_id,
            }
            for row in session.scalars(query)
        ]
