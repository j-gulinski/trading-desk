import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from desk_domain.models import Book, Trade, Valuation
from desk_domain.trade_records import TradeRecord, active_trades, closed_totals
from desk_domain.valuation_records import ValuationRecord, valuation_fields
from desk_runtime.db import session_scope, snapshot_session
from desk_runtime.event_log import last_event_id
from desk_runtime.functions import utcnow
from desk_runtime.logging_config import get_logger
from sqlalchemy.dialects import postgresql

from pricing_service.config import settings

log = get_logger(settings.runtime.service_name)

CURVE_PROVENANCE_FIELDS = (
    "discount_curve",
    "discount_curve_provider",
    "discount_curve_as_of",
    "close_discount_curve_provider",
    "close_discount_curve_as_of",
    "pricing_provenance",
    "close_pricing_provenance",
)


def load_snapshot():
    # The event offset must describe exactly the state used to resume the stream.
    with snapshot_session() as session:
        offset = last_event_id(session)
        finals = _finalize(session)
        active = active_trades(session)
        realized = {(row["book_id"], row["currency"]): row["realized_pnl"]
                    for row in closed_totals(session)}
        names = {str(key): name for key, name in session.query(Book.book_id, Book.name)}
    return offset, active, realized, names, finals


def _parse_timestamp(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True, slots=True)
class ValuationRow:
    """Keep the same id when the background writer retries a batch."""

    valuation: ValuationRecord
    valuation_id: uuid.UUID = field(default_factory=uuid.uuid4)


_live_rows_lock = threading.Lock()
_live_rows = {"inserted": 0, "refused": 0}


def live_row_counts():
    with _live_rows_lock:
        return dict(_live_rows)


def write_live_valuations(rows):
    trade_ids = sorted({uuid.UUID(row.valuation.trade_id) for row in rows})
    with session_scope() as session:
        # FOR SHARE orders accepted samples before a close. SKIP LOCKED drops samples
        # of trades already being closed or moved instead of blocking the writer.
        active = {
            (str(trade_id), str(book_id))
            for trade_id, book_id in session.query(Trade.trade_id, Trade.book_id)
            .filter(Trade.trade_id.in_(trade_ids), Trade.status == "ACTIVE")
            .order_by(Trade.trade_id)
            .with_for_update(read=True, skip_locked=True)
        }
        accepted = [row for row in rows if (row.valuation.trade_id, row.valuation.book_id) in active]
        now = utcnow()
        inserted = len(session.execute(
            postgresql.insert(Valuation)
            .values([_row_values(row, now) for row in accepted])
            .on_conflict_do_nothing(index_elements=[Valuation.valuation_id])
            .returning(Valuation.valuation_id)
        ).all()) if accepted else 0
    with _live_rows_lock:
        _live_rows["inserted"] += inserted
        _live_rows["refused"] += len(rows) - len(accepted)
    if len(accepted) < len(rows):
        log.debug("live_valuations_refused", rows=len(rows) - len(accepted))


def _row_values(row, created_at):
    valuation = row.valuation
    return {
        "valuation_id": row.valuation_id,
        "trade_id": uuid.UUID(valuation.trade_id),
        **valuation_fields(valuation),
        "market_data_timestamp": _parse_timestamp(valuation.market_data_timestamp),
        "created_at": created_at,
    }


def finalize_close(trade_id):
    with session_scope() as session:
        return _finalize(session, uuid.UUID(trade_id))


def _finalize(session, trade_id=None):
    query = session.query(Trade, Book.name).join(Book, Book.book_id == Trade.book_id).filter(
        Trade.status == "CLOSED", Trade.valuation_finalized.is_(False)
    )
    if trade_id is not None:
        query = query.filter(Trade.trade_id == trade_id)
    finals = []
    # Skipping a locked close would advance the stream offset past an unfinished trade.
    for trade, book_name in query.with_for_update(of=Trade):
        record = TradeRecord.from_trade(trade, book_name)
        terms = record.terms
        provider = (record.market_data_provider or terms.get("close_discount_curve_provider")
                    or terms.get("discount_curve_provider"))
        now = utcnow()
        valuation = ValuationRecord.create(
            record, trade.close_price, provider=provider, valued_at=now,
            market_time=trade.close_price_timestamp.isoformat() if trade.close_price_timestamp else None,
            payload={
                "final": True,
                **{key: terms[key] for key in CURVE_PROVENANCE_FIELDS if terms.get(key) is not None},
            },
        )
        session.add(Valuation(**_row_values(ValuationRow(valuation), now)))
        trade.valuation_finalized = True
        finals.append(valuation)
    return finals
