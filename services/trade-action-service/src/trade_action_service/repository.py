import uuid

from sqlalchemy import update
from sqlalchemy.dialects import postgresql

from desk_domain.models import Trade, Book
from desk_domain.contract_data import split_terms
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


def get_trade(session, trade_id):
    return session.get(Trade, trade_id)


def insert_trade(session, intent, instrument, market_data_provider, executed_price, quote):
    """Inserts the trade and returns its id; None when a trade with this client_request_id
    already exists."""
    now = utcnow()
    symbol = intent.get("symbol")
    trade_id = uuid.UUID(intent["trade_id"])
    asset_class = instrument.asset_class
    currency = quote.currency or instrument.currency
    data = split_terms(instrument)
    if instrument.symbol_prefix is not None:
        underlying = None
        if instrument.underlying_field:
            underlying = lock_instrument(session, instrument.quote_symbol)
            require_watched_source(session, underlying, market_data_provider)
            if underlying.asset_class not in instrument.underlying_asset_classes \
                    or underlying.currency != currency:
                raise ValueError(
                    f"{asset_class} underlying must be "
                    f"{' or '.join(instrument.underlying_asset_classes)} in the contract currency"
                )
        row = ensure_instrument(
            session, symbol, asset_class, currency, terms=data.terms,
            underlying_id=underlying.instrument_id if underlying else None,
        )
    else:
        row = lock_instrument(session, symbol)
        require_watched_source(session, row, market_data_provider)
        if row.asset_class != asset_class or row.currency != currency:
            raise ValueError("execution does not match instrument identity")
    statement = postgresql.insert(Trade).values(
        trade_id=trade_id,
        book_id=uuid.UUID(intent["book_id"]),
        instrument_id=row.instrument_id,
        side=intent.get("side"),
        quantity=intent.get("quantity"),
        trade_price=executed_price,
        trade_currency=currency,
        market_data_provider=market_data_provider,
        entry_price_timestamp=quote.provider_timestamp,
        entry_snapshot_id=quote.snapshot_id,
        client_seen_price=intent.get("client_seen_price"),
        created_by_service=settings.runtime.service_name,
        status="ACTIVE",
        opened_at=now,
        source=intent.get("source") or "MANUAL",
        client_request_id=intent.get("client_request_id"),
        trade_metadata=data.metadata(),
        created_at=now,
        updated_at=now,
    ).on_conflict_do_nothing(constraint="uq_trades_client_request_id")
    return session.execute(statement.returning(Trade.trade_id)).scalar_one_or_none()


def active_trade(session, trade_id):
    return (
        session.query(Trade)
        .filter(Trade.trade_id == trade_id, Trade.status == "ACTIVE")
        .one_or_none()
    )


def close_trade(session, trade_id, close_price, close_reason, quote, trade_metadata):
    """Closes an active trade; returns its (book_id, closed_at), or None when it is not open."""
    now = utcnow()
    return session.execute(
        update(Trade)
        .where(Trade.trade_id == trade_id, Trade.status == "ACTIVE")
        .values(
            status="CLOSED",
            close_price=close_price,
            close_price_timestamp=quote.provider_timestamp,
            close_snapshot_id=quote.snapshot_id,
            close_reason=close_reason,
            closed_at=now,
            updated_at=now,
            valuation_finalized=False,
            trade_metadata=trade_metadata,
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
