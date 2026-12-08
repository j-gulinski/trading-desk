import uuid

from sqlalchemy import func, select

from desk_runtime.db import session_scope
from desk_runtime.functions import utcnow
from desk_domain.models import MarketDataSnapshot, MarketDataSpotPrice, Trade
from desk_domain.quotes import quote_market, quote_name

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


def store_quote(quote, classifier):
    """Upserts the board row, snapshotting each new price or provider time; False if older."""
    with session_scope() as session:
        row = (
            session.query(MarketDataSpotPrice)
            .filter_by(provider=quote.provider, symbol=quote.symbol)
            .with_for_update()
            .one_or_none()
        )
        if row is not None:
            older_provider_clock = (
                row.provider_timestamp is not None
                and (
                    quote.provider_timestamp is None
                    or quote.provider_timestamp < row.provider_timestamp
                )
            )
            older_receive_clock = (
                quote.provider_timestamp == row.provider_timestamp
                and row.received_at is not None
                and quote.received_at <= row.received_at
            )
            if older_provider_clock or older_receive_clock:
                return False
        new_observation = row is None or any(
            getattr(row, field) != getattr(quote, field) for field in PRICE_FIELDS
        ) or (
            quote.provider_timestamp is not None
            and (row.provider_timestamp is None or quote.provider_timestamp > row.provider_timestamp)
        )
        now = utcnow()
        if row is None:
            row = MarketDataSpotPrice(
                market_data_id=uuid.uuid4(),
                provider=quote.provider,
                symbol=quote.symbol,
                created_at=now,
            )
            session.add(row)
        for field in QUOTE_FIELDS + BOARD_EXTRA_FIELDS:
            setattr(row, field, getattr(quote, field))
        for field in CLASSIFIER_FIELDS:
            setattr(row, field, classifier.get(field))
        if new_observation and _stored_observation(session, quote) is not None:
            new_observation = False
        if new_observation:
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
            row.latest_snapshot_id = snapshot_id
        return True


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


def latest_observations(provider, symbols):
    """The newest stored provider time per symbol, from quote history."""
    with session_scope() as session:
        rows = (
            session.query(MarketDataSnapshot.symbol, func.max(MarketDataSnapshot.provider_timestamp))
            .filter(MarketDataSnapshot.provider == provider, MarketDataSnapshot.symbol.in_(symbols))
            .group_by(MarketDataSnapshot.symbol)
        )
        return {symbol: newest for symbol, newest in rows}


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

    The quote board row is left as it is and nothing is published. Returns how many bars were
    added, how many the pair holds between the oldest and newest given minute, and those two
    minutes.
    """
    if not quotes:
        return {"bars": 0, "added": 0, "oldest": None, "newest": None}
    provider, symbol = quotes[0].provider, quotes[0].symbol
    oldest = min(quote.provider_timestamp for quote in quotes)
    newest = max(quote.provider_timestamp for quote in quotes)
    with session_scope() as session:
        # two backfills of one pair must not both add the same minute
        lock_key = func.hashtext(f"bars:{provider}:{symbol}")
        session.execute(select(func.pg_advisory_xact_lock(lock_key)))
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
        return {
            "bars": len(stored) + len(fresh),
            "added": len(fresh),
            "oldest": oldest,
            "newest": newest,
        }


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


def quote_history(provider, symbol, limit, include_raw=False):
    with session_scope() as session:
        rows = (
            session.query(MarketDataSnapshot)
            .filter_by(provider=provider, symbol=symbol)
            .order_by(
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


def quote_clocks(provider, symbol):
    with session_scope() as session:
        row = (
            session.query(
                MarketDataSpotPrice.provider_timestamp,
                MarketDataSpotPrice.received_at,
            )
            .filter_by(provider=provider, symbol=symbol)
            .one_or_none()
        )
        return tuple(row) if row is not None else (None, None)


def delete_board_row(provider, symbol):
    with session_scope() as session:
        return (
            session.query(MarketDataSpotPrice)
            .filter_by(provider=provider, symbol=symbol)
            .delete(synchronize_session=False)
        )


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
