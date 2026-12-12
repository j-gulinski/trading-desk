import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.exc import DataError, IntegrityError

from desk_runtime.db import session_scope
from desk_runtime.functions import utcnow
from desk_runtime.logging_config import get_logger
from desk_domain.models import MarketDataSnapshot, MarketDataSpotPrice, Trade
from desk_domain.quotes import quote_market, quote_name
from market_data_service.config import settings

log = get_logger(settings.runtime.service_name)

PRICE_FIELDS = ("bid", "ask", "last", "mid")
QUOTE_FIELDS = PRICE_FIELDS + (
    "provider",
    "symbol",
    "asset_class",
    "currency",
    "price_basis",
    "quote_grade",
    "provider_timestamp",
    "received_at",
)
BOARD_EXTRA_FIELDS = ("previous_close",)
CLASSIFIER_FIELDS = ("stale_after_seconds", "closed_stale_after_seconds", "market_open")


@dataclass(frozen=True)
class BoardWrite:
    """The quotes of one provider:symbol accepted since its last write, oldest first, with their
    freshness classifier; no quotes removes the board row."""

    provider: str
    symbol: str
    quotes: tuple = ()
    classifier: dict | None = None


def board_clocks():
    """(provider_timestamp, received_at) of every stored board row, by (provider, symbol)."""
    with session_scope() as session:
        rows = session.query(
            MarketDataSpotPrice.provider,
            MarketDataSpotPrice.symbol,
            MarketDataSpotPrice.provider_timestamp,
            MarketDataSpotPrice.received_at,
        )
        return {(provider, symbol): (provider_timestamp, received_at)
                for provider, symbol, provider_timestamp, received_at in rows}


def write_board(items):
    """Writes BoardWrite items in one transaction: each board row with a snapshot per new
    observation. An item the database rejects is logged and skipped; connection and other
    operational errors fail the whole batch."""
    now = utcnow()
    with session_scope() as session:
        for item in items:
            try:
                with session.begin_nested():
                    if item.quotes:
                        _store_board_row(session, item, now)
                    else:
                        session.query(MarketDataSpotPrice).filter_by(
                            provider=item.provider, symbol=item.symbol,
                        ).delete(synchronize_session=False)
            except (DataError, IntegrityError):
                log.exception("board_write_skipped", provider=item.provider, symbol=item.symbol)


def _store_board_row(session, item, now):
    row = (
        session.query(MarketDataSpotPrice)
        .filter_by(provider=item.provider, symbol=item.symbol)
        .one_or_none()
    )
    stored = row is not None
    if not stored:
        row = MarketDataSpotPrice(
            market_data_id=uuid.uuid4(),
            provider=item.provider,
            symbol=item.symbol,
            created_at=now,
        )
        session.add(row)
    for quote in item.quotes:
        new_observation = not stored or _new_observation(row, quote)
        for field in QUOTE_FIELDS + BOARD_EXTRA_FIELDS:
            setattr(row, field, getattr(quote, field))
        for field in CLASSIFIER_FIELDS:
            setattr(row, field, item.classifier.get(field))
        if new_observation:
            row.latest_snapshot_id = _snapshot_id(session, quote, now)
        stored = True


def _new_observation(row, quote):
    """A changed price or a newer provider time than the stored row."""
    return any(getattr(row, field) != getattr(quote, field) for field in PRICE_FIELDS) or (
        quote.provider_timestamp is not None
        and (row.provider_timestamp is None or quote.provider_timestamp > row.provider_timestamp)
    )


def _snapshot_id(session, quote, now):
    """The snapshot of this observation: one stored already or a new one, flushed before the
    board row points at it."""
    _lock_pair_snapshots(session, quote.provider, quote.symbol)
    stored = _stored_observation(session, quote)
    if stored is not None:
        return stored.snapshot_id
    snapshot_id = uuid.uuid4()
    session.add(
        MarketDataSnapshot(
            snapshot_id=snapshot_id,
            created_at=now,
            raw_payload=quote.raw_payload,
            **{field: getattr(quote, field) for field in QUOTE_FIELDS},
        )
    )
    session.flush()
    return snapshot_id


def _lock_pair_snapshots(session, provider, symbol):
    """Serializes snapshot inserts of one pair until the transaction ends: without a unique key,
    a board write and a history backfill could otherwise both add the same minute."""
    lock_key = func.hashtext(f"snapshots:{provider}:{symbol}")
    session.execute(select(func.pg_advisory_xact_lock(lock_key)))


def _stored_observation(session, quote):
    """The snapshot holding this provider time and price already, e.g. from a history backfill."""
    if quote.provider_timestamp is None:
        return None
    return (
        session.query(MarketDataSnapshot.snapshot_id)
        .filter_by(
            provider=quote.provider,
            symbol=quote.symbol,
            provider_timestamp=quote.provider_timestamp,
            **{field: getattr(quote, field) for field in PRICE_FIELDS},
        )
        .first()
    )


def last_price_before(provider, symbol, before):
    """The last stored price of a pair observed before `before`, or None."""
    with session_scope() as session:
        row = (
            session.query(MarketDataSnapshot.last, MarketDataSnapshot.mid)
            .filter(
                MarketDataSnapshot.provider == provider,
                MarketDataSnapshot.symbol == symbol,
                MarketDataSnapshot.provider_timestamp < before,
            )
            .order_by(MarketDataSnapshot.provider_timestamp.desc())
            .first()
        )
        return None if row is None else (row.last or row.mid)


def store_history(quotes):
    """Adds history snapshots for provider times the pair does not hold yet.

    The quote board row is left as it is and nothing is published. Returns how many were added.
    """
    if not quotes:
        return 0
    provider, symbol = quotes[0].provider, quotes[0].symbol
    oldest = min(quote.provider_timestamp for quote in quotes)
    newest = max(quote.provider_timestamp for quote in quotes)
    with session_scope() as session:
        _lock_pair_snapshots(session, provider, symbol)
        bar_minutes = session.query(MarketDataSnapshot.provider_timestamp).filter(
            MarketDataSnapshot.provider == provider,
            MarketDataSnapshot.symbol == symbol,
            MarketDataSnapshot.provider_timestamp.between(oldest, newest),
        )
        stored = {minute for (minute,) in bar_minutes}
        fresh = {}
        for quote in quotes:
            if quote.provider_timestamp not in stored:
                fresh.setdefault(quote.provider_timestamp, quote)
        now = utcnow()
        session.add_all(
            MarketDataSnapshot(
                snapshot_id=uuid.uuid4(),
                created_at=now,
                raw_payload=quote.raw_payload,
                **{field: getattr(quote, field) for field in QUOTE_FIELDS},
            )
            for quote in fresh.values()
        )
        return len(fresh)


def board_rows():
    with session_scope() as session:
        rows = (
            session.query(MarketDataSpotPrice, MarketDataSnapshot.raw_payload)
            .outerjoin(
                MarketDataSnapshot,
                MarketDataSnapshot.snapshot_id == MarketDataSpotPrice.latest_snapshot_id,
            )
            .order_by(MarketDataSpotPrice.provider, MarketDataSpotPrice.symbol)
            .all()
        )
        return [
            {
                **{field: getattr(row, field) for field in QUOTE_FIELDS + BOARD_EXTRA_FIELDS},
                **{field: getattr(row, field) for field in CLASSIFIER_FIELDS},
                "latest_snapshot_id": row.latest_snapshot_id,
                "name": quote_name(row.symbol, raw_payload),
                "market": quote_market(row.symbol, row.asset_class, raw_payload),
            }
            for row, raw_payload in rows
        ]


def oldest_provider_time(provider, symbol, since):
    """The earliest provider time the pair holds at or after `since`, or None."""
    with session_scope() as session:
        return session.query(func.min(MarketDataSnapshot.provider_timestamp)).filter(
            MarketDataSnapshot.provider == provider,
            MarketDataSnapshot.symbol == symbol,
            MarketDataSnapshot.provider_timestamp >= since,
        ).scalar()


def quote_history(provider, symbol, limit, include_raw=False, since=None):
    """The pair's newest `limit` snapshots, newest first; with `since`, only those observed by
    the provider at or after it."""
    with session_scope() as session:
        query = session.query(MarketDataSnapshot).filter_by(provider=provider, symbol=symbol)
        if since is not None:
            query = query.filter(MarketDataSnapshot.provider_timestamp >= since)
        rows = (
            query.order_by(
                MarketDataSnapshot.provider_timestamp.desc(),
                MarketDataSnapshot.received_at.desc(),
            )
            .limit(limit)
            .all()
        )
        return {
            "provider": provider,
            "symbol": symbol,
            "mode": "observed_quotes",
            "rows": [
                {
                    "snapshot_id": row.snapshot_id,
                    "asset_class": row.asset_class,
                    "currency": row.currency,
                    "bid": row.bid,
                    "ask": row.ask,
                    "last": row.last,
                    "mid": row.mid,
                    "price_basis": row.price_basis,
                    "quote_grade": row.quote_grade,
                    "provider_timestamp": row.provider_timestamp,
                    "received_at": row.received_at,
                    **({"raw_payload": row.raw_payload} if include_raw else {}),
                }
                for row in rows
            ],
        }


def delete_snapshots_before(cutoff):
    """Deletes older snapshots that no trade or board row references; returns how many."""
    with session_scope() as session:
        by_trades = session.query(Trade.entry_snapshot_id).filter(
            Trade.entry_snapshot_id.isnot(None)
        )
        by_closes = session.query(Trade.close_snapshot_id).filter(
            Trade.close_snapshot_id.isnot(None)
        )
        by_board = session.query(MarketDataSpotPrice.latest_snapshot_id).filter(
            MarketDataSpotPrice.latest_snapshot_id.isnot(None)
        )
        return (
            session.query(MarketDataSnapshot)
            .filter(
                MarketDataSnapshot.received_at < cutoff,
                ~MarketDataSnapshot.snapshot_id.in_(by_trades),
                ~MarketDataSnapshot.snapshot_id.in_(by_closes),
                ~MarketDataSnapshot.snapshot_id.in_(by_board),
            )
            .delete(synchronize_session=False)
        )
