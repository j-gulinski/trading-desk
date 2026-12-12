"""Database reads and writes used by the pricing process."""

import datetime
import threading
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from pricing_service.config import settings
from desk_pricing.valuation import pnl, position_value
from desk_domain.contract_data import trade_terms
from desk_domain.instruments import instrument_for
from desk_runtime.db import session_scope
from desk_runtime.event_log import last_event_id
from desk_runtime.functions import utcnow
from desk_runtime.logging_config import get_logger
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from desk_domain.models import Book, Trade, Valuation
from desk_domain.trade_records import active_trade_record, closed_totals
from desk_domain.valuation_records import ValuationRecord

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


def _trades_with_book(session):
    return session.query(Trade, Book.name).join(Book, Book.book_id == Trade.book_id)


def load_snapshot():
    # The offset, active set and cumulative realized amounts must describe the same
    # commit boundary. A concurrent update can abort this transaction; the reader retries.
    with session_scope() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        offset = last_event_id(session)
        finals = _finalize(session)
        active = {
            str(trade.trade_id): active_trade_record(trade, name)
            for trade, name in _trades_with_book(session).filter(Trade.status == "ACTIVE")
        }
        realized = {(row["book_id"], row["currency"]): row["realized_pnl"]
                    for row in closed_totals(session)}
        names = {str(key): name for key, name in session.query(Book.book_id, Book.name)}
    return offset, active, realized, names, finals


def _parse_timestamp(value):
    if not value:
        return None
    try:
        return datetime.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class ValuationRow:
    """A valuation ready for storage, with its row id fixed when queued so a retried
    batch inserts it at most once; valuation_time is when it was computed."""

    valuation: ValuationRecord
    valuation_time: datetime.datetime
    valuation_id: uuid.UUID = field(default_factory=uuid.uuid4)


_live_rows_lock = threading.Lock()
_live_rows = {"inserted": 0, "refused": 0}


def live_row_counts():
    """Rows the committed batches inserted, and rows refused because their trade was no longer
    active in that book (or its row was locked by a close or move)."""
    with _live_rows_lock:
        return dict(_live_rows)


def write_live_valuations(rows):
    """Inserts queued live valuations in one transaction, only for trades still active in the
    book they were valued in."""
    trade_ids = sorted({uuid.UUID(row.valuation.trade_id) for row in rows})
    with session_scope() as session:
        # FOR SHARE conflicts with the row lock of Trade Action's close or move UPDATE; the FK
        # check of the insert takes only FOR KEY SHARE, which does not. Held until commit, it
        # orders a close after this commit, and so after these rows, before the trade_closed
        # event that makes Pricing write the terminal valuation. SKIP LOCKED drops the rows of
        # a trade being closed or moved right now instead of waiting on Trade Action.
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
        "valuation_time": row.valuation_time,
        "fair_value": valuation.fair_value,
        "unrealized_pnl": valuation.unrealized_pnl,
        "realized_pnl": valuation.realized_pnl,
        "total_pnl": valuation.total_pnl,
        "currency": valuation.currency,
        "market_data_provider": valuation.market_data_provider,
        "market_data_timestamp": _parse_timestamp(valuation.market_data_timestamp),
        "valuation_payload": valuation.valuation_payload,
        "created_at": created_at,
    }


def finalize_close(trade_id):
    with session_scope() as session:
        return _finalize(session, uuid.UUID(trade_id))


def _finalize(session, trade_id=None):
    query = _trades_with_book(session).filter(
        Trade.status == "CLOSED", Trade.valuation_finalized.is_(False)
    )
    if trade_id is not None:
        query = query.filter(Trade.trade_id == trade_id)
    finals = []
    # Skipping a locked close would advance the stream offset past an unfinished trade.
    for trade, book_name in query.with_for_update(of=Trade):
        metadata = trade_terms(trade)
        quantity = trade.quantity
        trade_price = trade.trade_price
        multiplier = int(metadata.get("multiplier", 1))
        valuation_provider = trade.market_data_provider or metadata.get(
            "close_discount_curve_provider"
        ) or metadata.get("discount_curve_provider")
        curve_provenance = {
            field: metadata[field]
            for field in CURVE_PROVENANCE_FIELDS
            if metadata.get(field) is not None
        }

        close_price = trade.close_price
        realized = pnl(trade.side, close_price, trade_price, quantity, multiplier)
        fair_value = position_value(close_price, quantity, multiplier)
        payload = {
            "close_price": str(close_price),
            "multiplier": multiplier,
            "final": True,
            **curve_provenance,
        }

        payload["pricing"] = trade.trade_metadata["pricing"]
        now = utcnow()
        valuation = ValuationRecord.create(
            trade_id=str(trade.trade_id),
            book_id=str(trade.book_id),
            book_name=book_name,
            asset_class=trade.instrument.asset_class,
            symbol=trade.instrument.symbol,
            currency=trade.trade_currency,
            side=trade.side,
            quantity=quantity,
            trade_price=trade_price,
            quoted_price=instrument_for(
                trade.instrument.asset_class, trade.instrument.symbol, metadata,
            ).quoted_price(close_price),
            multiplier=multiplier,
            fair_value=fair_value,
            unrealized_pnl=Decimal("0"),
            realized_pnl=realized,
            total_pnl=realized,
            market_data_provider=valuation_provider,
            market_data_timestamp=(
                trade.close_price_timestamp.isoformat()
                if trade.close_price_timestamp is not None
                else None
            ),
            valuation_time=now.isoformat(),
            valuation_payload=payload,
        )

        session.add(Valuation(**_row_values(ValuationRow(valuation, now), now)))
        trade.valuation_finalized = True
        finals.append(valuation)
    return finals
