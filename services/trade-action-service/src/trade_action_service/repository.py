import uuid

from sqlalchemy import and_, update
from sqlalchemy.dialects import postgresql

from desk_domain.models import Book, MarketDataSnapshot, MarketDataSpotPrice, Trade
from desk_domain.instrument_store import ensure_instrument, lock_instrument, require_watched_source
from desk_runtime.functions import utcnow
from trade_action_service.config import settings


def get_book(session, book_id):
    return session.get(Book, book_id)


def lock_active_book(session, book_id):
    return (
        session.query(Book)
        .filter(Book.book_id == book_id, Book.is_active.is_(True))
        .with_for_update(read=True)
        .one_or_none()
    )


def lock_watched(session, symbol, provider):
    row = lock_instrument(session, symbol)
    require_watched_source(session, row, provider)
    return row


def current_quote(session, provider, symbol):
    # A board refresh may retain a reference to an earlier observation.
    board, history = MarketDataSpotPrice, MarketDataSnapshot
    return (
        session.query(board, history.snapshot_id)
        .outerjoin(history, and_(history.snapshot_id == board.latest_snapshot_id,
                                 history.received_at == board.received_at))
        .filter(board.provider == provider, board.symbol == symbol)
        .one_or_none()
    ) or (None, None)


def insert_trade(session, intent, instrument, listed, quote):
    now = utcnow()
    row = listed
    if instrument.symbol_prefix:
        row = ensure_instrument(
            session, instrument.symbol, instrument.asset_class, instrument.currency,
            terms=instrument.contract(), underlying_id=listed.instrument_id if listed else None,
        )
    statement = postgresql.insert(Trade).values(
        trade_id=uuid.UUID(intent["trade_id"]),
        book_id=uuid.UUID(intent["book_id"]),
        instrument_id=row.instrument_id,
        side=intent.get("side"),
        quantity=intent.get("quantity"),
        trade_price=quote.price,
        trade_currency=instrument.currency,
        market_data_provider=quote.provider,
        entry_price_timestamp=quote.provider_timestamp,
        entry_snapshot_id=quote.snapshot_id,
        client_seen_price=intent.get("client_seen_price"),
        created_by_service=settings.runtime.service_name,
        status="ACTIVE",
        opened_at=now,
        source=intent.get("source") or "MANUAL",
        client_request_id=intent.get("client_request_id"),
        trade_metadata={"pricing": instrument.pricing(), "open": quote.provenance, "close": {}},
        created_at=now,
        updated_at=now,
    ).on_conflict_do_nothing(constraint="uq_trades_client_request_id")
    return session.execute(statement.returning(Trade)).scalar_one_or_none()


def active_trade(session, trade_id):
    return (
        session.query(Trade)
        .filter(Trade.trade_id == trade_id, Trade.status == "ACTIVE")
        .one_or_none()
    )


def close_trade(session, trade, close_reason, quote):
    """Closes an active trade; returns its (book_id, closed_at), or None when it is not open."""
    now = utcnow()
    return session.execute(
        update(Trade)
        .where(Trade.trade_id == trade.trade_id, Trade.status == "ACTIVE")
        .values(
            status="CLOSED",
            close_price=quote.price,
            close_price_timestamp=quote.provider_timestamp,
            close_snapshot_id=quote.snapshot_id,
            close_reason=close_reason,
            closed_at=now,
            updated_at=now,
            valuation_finalized=False,
            trade_metadata={**(trade.trade_metadata or {}), "close": quote.provenance},
        )
        .returning(Trade.book_id, Trade.closed_at)
    ).one_or_none()


def reassign_active_trades(session, source_book_id, target_book_id) -> list:
    now = utcnow()
    result = session.execute(
        update(Trade)
        .where(Trade.book_id == source_book_id, Trade.status == "ACTIVE")
        .values(book_id=target_book_id, updated_at=now)
        .returning(Trade.trade_id)
    )
    return [row[0] for row in result]
