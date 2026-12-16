"""What the runner and the stream client hand to the BackgroundWriter, and how it is written.

Producers build a record and put it without waiting; write(batch) runs on the writer's thread.
A batch may be written twice after a database error, so bars and signals ignore a row that is
already there and audits go last.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from desk_domain.audit import AuditEvent, write_audits
from desk_domain.models import Strategy, StrategyBar, StrategySignal
from desk_runtime.db import session_scope
from desk_runtime.functions import utcnow

from strategy_service.market.bars import Bar, ProviderBar
from strategy_service.persistence.strategies import DELETED


@dataclass(frozen=True)
class BarRecord:
    provider: str
    symbol: str
    interval_seconds: int
    bar: Bar


@dataclass(frozen=True)
class SignalRecord:
    """A signal_update event as published; `ordered` when an order went to the order worker."""

    event: dict
    ordered: bool


@dataclass(frozen=True)
class AnchorRecord:
    strategy_id: str
    anchor_bar_time: datetime


class RecordQueue:
    """Puts records on the writer; a full writer drops the record and counts it."""

    def __init__(self, writer, service_name: str):
        self._writer = writer
        self._service_name = service_name

    def bar(self, provider: str, symbol: str, interval_seconds: int, bar: Bar):
        self._writer.put(BarRecord(provider, symbol, interval_seconds, bar))

    def signal(self, event: dict, ordered: bool):
        self._writer.put(SignalRecord(event, ordered))

    def anchor(self, strategy_id: str, anchor_bar_time: datetime):
        self._writer.put(AnchorRecord(strategy_id, anchor_bar_time))

    def audit(self, event_type: str, message: str, *, entity_id: str | None = None,
              correlation_id: str | None = None, severity: str = "INFO",
              payload: dict | None = None):
        self._writer.put(AuditEvent(
            self._service_name, event_type, message, utcnow(),
            entity_type=None if entity_id is None else "STRATEGY", entity_id=entity_id,
            correlation_id=correlation_id, severity=severity, payload=payload,
        ))

    def pending(self) -> int:
        return self._writer.stats()["depth"]


def write(batch):
    bars = [item for item in batch if isinstance(item, BarRecord)]
    signals = [item for item in batch if isinstance(item, SignalRecord)]
    anchors = [item for item in batch if isinstance(item, AnchorRecord)]
    audits = [item for item in batch if isinstance(item, AuditEvent)]
    now = utcnow()
    with session_scope() as session:
        if bars:
            session.execute(insert(StrategyBar).values([_bar_row(record, now) for record in bars])
                            .on_conflict_do_nothing(constraint="uq_strategy_bars_series_bar_time"))
        if signals:
            session.execute(insert(StrategySignal).values([_signal_row(record, now) for record in signals])
                            .on_conflict_do_nothing(index_elements=["signal_id"]))
        for anchor in anchors:
            session.execute(
                update(Strategy)
                .where(Strategy.strategy_id == uuid.UUID(anchor.strategy_id),
                       Strategy.anchor_bar_time.is_(None))
                .values(anchor_bar_time=anchor.anchor_bar_time)
            )
    if audits:
        write_audits(audits)


def stored_bars(provider: str, symbol: str, interval_seconds: int) -> list[ProviderBar]:
    """The series' stored bars from the oldest anchor of its strategies, oldest first, as closed
    bars for the bar builder; none while no strategy of the series has an anchor."""
    oldest_anchor = (
        select(func.min(Strategy.anchor_bar_time))
        .where(Strategy.market_data_provider == provider, Strategy.symbol == symbol,
               Strategy.bar_interval_seconds == interval_seconds, Strategy.status != DELETED)
        .scalar_subquery()
    )
    with session_scope() as session:
        rows = session.scalars(
            select(StrategyBar)
            .where(StrategyBar.market_data_provider == provider, StrategyBar.symbol == symbol,
                   StrategyBar.interval_seconds == interval_seconds,
                   StrategyBar.bar_time >= oldest_anchor)
            .order_by(StrategyBar.bar_time)
        ).all()
        return [
            ProviderBar(row.bar_time, row.end_time, float(row.open), float(row.high),
                        float(row.low), float(row.close), None, row.quotes_count)
            for row in rows
        ]


def _bar_row(record: BarRecord, now):
    bar = record.bar
    return {
        "bar_id": uuid.uuid4(),
        "market_data_provider": record.provider,
        "symbol": record.symbol,
        "interval_seconds": record.interval_seconds,
        "bar_time": bar.bar_time,
        "end_time": bar.end_time,
        "open": _decimal(bar.open),
        "high": _decimal(bar.high),
        "low": _decimal(bar.low),
        "close": _decimal(bar.close),
        "quotes_count": bar.quotes,
        "created_at": now,
    }


def _signal_row(record: SignalRecord, now):
    event = record.event
    return {
        "signal_id": uuid.UUID(event["signal_id"]),
        "strategy_id": uuid.UUID(event["strategy_id"]),
        "symbol": event["symbol"],
        "market_data_provider": event["market_data_provider"],
        "bar_time": event["bar_time"],
        "price": _decimal(event["price"]),
        "previous_state": event["previous_state"],
        "state": event["state"],
        "reason": event["reason"],
        "indicators": event["indicators"],
        "latency_us": event["latency_us"],
        "quote_received_at": event["quote_received_at"],
        "emitted_at": event["emitted_at"],
        "trade_client_request_id": event["signal_id"] if record.ordered else None,
        "created_at": now,
    }


def _decimal(value: float) -> Decimal:
    # The float's shortest repr, so a stored price reads back as the same float.
    return Decimal(repr(value))
