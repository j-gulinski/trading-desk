"""Strategy rows, written by the HTTP thread before the runner hears of the change."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, select, update

from desk_domain.audit import write_audit
from desk_domain.models import Strategy, StrategyBar
from desk_runtime.db import session_scope

from strategy_service.config import settings

ACTIVE = "ACTIVE"
PAUSED = "PAUSED"
DELETED = "DELETED"


@dataclass(frozen=True)
class StoredStrategy:
    strategy_id: str
    strategy_type: str
    params: dict
    provider: str
    symbol: str
    interval_seconds: int
    asset_class: str
    data_kind: str
    execution_mode: str
    book_id: str | None
    quantity: Decimal | None
    created_at: datetime
    anchor_bar_time: datetime | None = None
    paused: bool = False


def insert_strategy(stored: StoredStrategy):
    with session_scope() as session:
        session.add(Strategy(
            strategy_id=uuid.UUID(stored.strategy_id),
            type=stored.strategy_type,
            symbol=stored.symbol,
            asset_class=stored.asset_class,
            market_data_provider=stored.provider,
            params=stored.params,
            bar_interval_seconds=stored.interval_seconds,
            data_kind=stored.data_kind,
            book_id=None if stored.book_id is None else uuid.UUID(stored.book_id),
            quantity=stored.quantity,
            execution_mode=stored.execution_mode,
            status=ACTIVE,
            created_at=stored.created_at,
            updated_at=stored.created_at,
        ))
        _audit(session, "STRATEGY_CREATED", stored.strategy_id, "Strategy created", {
            "type": stored.strategy_type, "params": stored.params, "provider": stored.provider,
            "symbol": stored.symbol, "interval_seconds": stored.interval_seconds,
            "execution_mode": stored.execution_mode, "book_id": stored.book_id,
            "quantity": None if stored.quantity is None else str(stored.quantity),
        })


def delete_strategy(strategy_id: str, now: datetime) -> bool:
    """Marks the strategy DELETED; the last strategy of a series takes the series' bars with it.
    False when no undeleted strategy has the id."""
    with session_scope() as session:
        row = session.get(Strategy, uuid.UUID(strategy_id))
        if row is None or row.status == DELETED:
            return False
        series = (Strategy.market_data_provider == row.market_data_provider,
                  Strategy.symbol == row.symbol,
                  Strategy.bar_interval_seconds == row.bar_interval_seconds)
        # Locking the series' rows in one order makes two deletes on one series take turns,
        # so the second sees the first one's DELETED and removes the bars.
        peers = session.scalars(
            select(Strategy).where(*series, Strategy.status != DELETED)
            .order_by(Strategy.strategy_id).with_for_update()
        ).all()
        if all(peer.strategy_id != row.strategy_id for peer in peers):
            return False
        row.status = DELETED
        row.updated_at = now
        if len(peers) == 1:
            session.execute(delete(StrategyBar).where(
                StrategyBar.market_data_provider == row.market_data_provider,
                StrategyBar.symbol == row.symbol,
                StrategyBar.interval_seconds == row.bar_interval_seconds,
            ))
        _audit(session, "STRATEGY_DELETED", strategy_id, "Strategy deleted", None)
        return True


def set_paused(strategy_id: str, paused: bool, now: datetime) -> bool:
    """Marks the strategy PAUSED or ACTIVE; a strategy already in that status is left as it is.
    False when no undeleted strategy has the id."""
    with session_scope() as session:
        row = _locked(session, strategy_id)
        if row is None:
            return False
        status = PAUSED if paused else ACTIVE
        if row.status != status:
            row.status = status
            row.updated_at = now
            if paused:
                _audit(session, "STRATEGY_PAUSED", strategy_id, "Strategy paused", None)
            else:
                _audit(session, "STRATEGY_RESUMED", strategy_id, "Strategy resumed", None)
        return True


def update_params(strategy_id: str, params: dict, now: datetime) -> StoredStrategy | None:
    """Replaces the strategy's params and returns the row as it is now; None when no undeleted
    strategy has the id."""
    with session_scope() as session:
        row = _locked(session, strategy_id)
        if row is None:
            return None
        old_params = row.params
        row.params = params
        row.updated_at = now
        _audit(session, "STRATEGY_UPDATED", strategy_id, "Strategy parameters changed",
               {"old_params": old_params, "new_params": params})
        return _stored(row)


def active_strategies() -> list[StoredStrategy]:
    with session_scope() as session:
        rows = session.scalars(
            select(Strategy).where(Strategy.status != DELETED).order_by(Strategy.created_at)
        ).all()
        return [_stored(row) for row in rows]


def read_open_order(strategy_id: str) -> str | None:
    """The client_request_id of the order that opened the strategy's trade, else None."""
    with session_scope() as session:
        return session.scalar(
            select(Strategy.open_order_id).where(Strategy.strategy_id == uuid.UUID(strategy_id))
        )


def write_open_order(strategy_id: str, client_request_id: str | None):
    with session_scope() as session:
        session.execute(
            update(Strategy).where(Strategy.strategy_id == uuid.UUID(strategy_id))
            .values(open_order_id=client_request_id)
        )


def _locked(session, strategy_id: str) -> Strategy | None:
    row = session.get(Strategy, uuid.UUID(strategy_id), with_for_update=True)
    return None if row is None or row.status == DELETED else row


def _stored(row: Strategy) -> StoredStrategy:
    return StoredStrategy(
        strategy_id=str(row.strategy_id),
        strategy_type=row.type,
        params=row.params,
        provider=row.market_data_provider,
        symbol=row.symbol,
        interval_seconds=row.bar_interval_seconds,
        asset_class=row.asset_class,
        data_kind=row.data_kind,
        execution_mode=row.execution_mode,
        book_id=None if row.book_id is None else str(row.book_id),
        quantity=row.quantity,
        created_at=row.created_at,
        anchor_bar_time=row.anchor_bar_time,
        paused=row.status == PAUSED,
    )


def _audit(session, event_type, strategy_id, message, payload):
    write_audit(settings.runtime.service_name, event_type, message, entity_type="STRATEGY",
                entity_id=strategy_id, payload=payload, session=session)
