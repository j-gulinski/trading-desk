from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, relationship


class Base(DeclarativeBase):
    pass


class Book(Base):
    __tablename__ = "books"

    book_id = Column(UUID(as_uuid=True), primary_key=True)
    name = Column(Text, nullable=False, unique=True)
    description = Column(Text, nullable=True)
    expected_asset_class = Column(Text, nullable=False)
    is_active = Column(Boolean, nullable=False, server_default="TRUE")
    created_at = Column(DateTime(timezone=True), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


class Instrument(Base):
    __tablename__ = "instruments"
    __table_args__ = (
        Index("ix_instruments_underlying_instrument_id", "underlying_instrument_id"),
        Index("ix_instruments_asset_class", "asset_class"),
    )

    instrument_id = Column(UUID(as_uuid=True), primary_key=True)
    symbol = Column(Text, nullable=False, unique=True)
    name = Column(Text, nullable=True)
    asset_class = Column(Text, nullable=False)
    currency = Column(Text, nullable=False)
    market = Column(Text, nullable=True)
    terms = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    underlying_instrument_id = Column(
        UUID(as_uuid=True), ForeignKey("instruments.instrument_id", ondelete="RESTRICT"),
        nullable=True,
    )
    retired_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)
    underlying = relationship(
        "Instrument", remote_side=[instrument_id], lazy="joined", join_depth=1,
    )


class Trade(Base):
    __tablename__ = "trades"
    __table_args__ = (
        Index("ix_trades_status", "status"),
        Index("ix_trades_book_id", "book_id"),
        Index("ix_trades_instrument_id", "instrument_id"),
        UniqueConstraint("client_request_id", name="uq_trades_client_request_id"),
    )

    trade_id = Column(UUID(as_uuid=True), primary_key=True)
    book_id = Column(UUID(as_uuid=True), ForeignKey("books.book_id"), nullable=False)
    instrument_id = Column(
        UUID(as_uuid=True), ForeignKey("instruments.instrument_id", ondelete="RESTRICT"),
        nullable=False,
    )
    instrument = relationship(Instrument, lazy="joined", innerjoin=True)
    side = Column(Text, nullable=False)
    quantity = Column(Numeric, nullable=False)
    trade_price = Column(Numeric, nullable=False)
    trade_currency = Column(Text, nullable=False)
    status = Column(Text, nullable=False)
    opened_at = Column(DateTime(timezone=True), nullable=False)
    closed_at = Column(DateTime(timezone=True), nullable=True)
    close_price = Column(Numeric, nullable=True)
    close_price_timestamp = Column(DateTime(timezone=True), nullable=True)
    close_snapshot_id = Column(
        UUID(as_uuid=True), ForeignKey("market_data_snapshots.snapshot_id"), nullable=True
    )
    close_reason = Column(Text, nullable=True)
    source = Column(Text, nullable=False)
    client_request_id = Column(Text, nullable=True)
    valuation_finalized = Column(Boolean, nullable=False, server_default="FALSE")
    market_data_provider = Column(Text, nullable=True)
    entry_price_timestamp = Column(DateTime(timezone=True), nullable=True)
    entry_snapshot_id = Column(
        UUID(as_uuid=True), ForeignKey("market_data_snapshots.snapshot_id"), nullable=True
    )
    client_seen_price = Column(Numeric, nullable=True)
    created_by_service = Column(Text, nullable=True)
    trade_metadata = Column("metadata", JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


class Valuation(Base):
    __tablename__ = "valuations"
    __table_args__ = (
        Index("ix_valuations_trade_id_time", "trade_id", "valuation_time"),
    )

    valuation_id = Column(UUID(as_uuid=True), primary_key=True)
    trade_id = Column(UUID(as_uuid=True), ForeignKey("trades.trade_id"), nullable=False)
    valuation_time = Column(DateTime(timezone=True), nullable=False)
    fair_value = Column(Numeric, nullable=False)
    unrealized_pnl = Column(Numeric, nullable=False, server_default="0")
    realized_pnl = Column(Numeric, nullable=False, server_default="0")
    total_pnl = Column(Numeric, nullable=False, server_default="0")
    currency = Column(Text, nullable=False)
    market_data_provider = Column(Text, nullable=True)
    market_data_timestamp = Column(DateTime(timezone=True), nullable=True)
    valuation_payload = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)


class MarketDataSpotPrice(Base):
    __tablename__ = "market_data_spot_prices"
    __table_args__ = (
        UniqueConstraint(
            "provider", "symbol", name="uq_market_data_spot_prices_provider_symbol"
        ),
    )

    market_data_id = Column(UUID(as_uuid=True), primary_key=True)
    provider = Column(Text, nullable=False)
    symbol = Column(Text, nullable=False)
    asset_class = Column(Text, nullable=False)
    currency = Column(Text, nullable=True)
    bid = Column(Numeric, nullable=True)
    ask = Column(Numeric, nullable=True)
    last = Column(Numeric, nullable=True)
    mid = Column(Numeric, nullable=False)
    price_basis = Column(Text, nullable=False)
    quote_grade = Column(Text, nullable=False)
    previous_close = Column(Numeric, nullable=True)
    provider_timestamp = Column(DateTime(timezone=True), nullable=True)
    received_at = Column(DateTime(timezone=True), nullable=False)
    stale_after_seconds = Column(Integer, nullable=True)
    closed_stale_after_seconds = Column(Integer, nullable=True)
    market_open = Column(Boolean, nullable=True)
    latest_snapshot_id = Column(
        UUID(as_uuid=True), ForeignKey("market_data_snapshots.snapshot_id"), nullable=True
    )
    created_at = Column(DateTime(timezone=True), nullable=False)


class MarketDataSnapshot(Base):
    __tablename__ = "market_data_snapshots"
    __table_args__ = (
        Index(
            "ix_market_data_snapshots_provider_symbol_received_at",
            "provider",
            "symbol",
            "received_at",
        ),
    )

    snapshot_id = Column(UUID(as_uuid=True), primary_key=True)
    provider = Column(Text, nullable=False)
    symbol = Column(Text, nullable=False)
    asset_class = Column(Text, nullable=False)
    currency = Column(Text, nullable=True)
    bid = Column(Numeric, nullable=True)
    ask = Column(Numeric, nullable=True)
    last = Column(Numeric, nullable=True)
    mid = Column(Numeric, nullable=False)
    price_basis = Column(Text, nullable=False)
    quote_grade = Column(Text, nullable=False)
    provider_timestamp = Column(DateTime(timezone=True), nullable=True)
    received_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)
    raw_payload = Column(JSONB, nullable=False)


class MarketDataBar(Base):
    """A provider's closed OHLC bar; start and end follow the provider's own bar grid."""

    __tablename__ = "market_data_bars"
    __table_args__ = (
        PrimaryKeyConstraint(
            "provider", "symbol", "interval_seconds", "start_time", name="pk_market_data_bars",
        ),
    )

    provider = Column(Text, nullable=False)
    symbol = Column(Text, nullable=False)
    interval_seconds = Column(Integer, nullable=False)
    start_time = Column(DateTime(timezone=True), nullable=False)
    end_time = Column(DateTime(timezone=True), nullable=False)
    open = Column(Numeric, nullable=False)
    high = Column(Numeric, nullable=False)
    low = Column(Numeric, nullable=False)
    close = Column(Numeric, nullable=False)
    received_at = Column(DateTime(timezone=True), nullable=False)


class MarketDataCurve(Base):
    __tablename__ = "market_data_curves"
    __table_args__ = (
        UniqueConstraint(
            "provider", "curve_name", "as_of_date",
            name="uq_market_data_curves_provider_curve_as_of",
        ),
    )

    curve_id = Column(UUID(as_uuid=True), primary_key=True)
    provider = Column(Text, nullable=False)
    curve_name = Column(Text, nullable=False)
    curve_basis = Column(Text, nullable=False)
    currency = Column(Text, nullable=False)
    index_tenor = Column(Text, nullable=True)
    as_of_date = Column(Date, nullable=False)
    received_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)
    raw_payload = Column(JSONB, nullable=False)


class MarketDataCurvePoint(Base):
    __tablename__ = "market_data_curve_points"
    __table_args__ = (
        UniqueConstraint(
            "curve_id", "tenor_label", name="uq_market_data_curve_points_curve_tenor"
        ),
    )

    curve_point_id = Column(UUID(as_uuid=True), primary_key=True)
    curve_id = Column(
        UUID(as_uuid=True),
        ForeignKey("market_data_curves.curve_id", ondelete="CASCADE"),
        nullable=False,
    )
    tenor_label = Column(Text, nullable=False)
    tenor_years = Column(Numeric, nullable=False)
    rate = Column(Numeric, nullable=False)
    source_series = Column(Text, nullable=True)
    source_as_of = Column(Date, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)


class WatchlistItem(Base):
    __tablename__ = "watchlist_items"

    instrument_id = Column(
        UUID(as_uuid=True), ForeignKey("instruments.instrument_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    providers = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)


class ProviderRequestLedger(Base):
    __tablename__ = "provider_request_ledgers"

    provider = Column(Text, primary_key=True)
    usage_date = Column(Date, primary_key=True)
    requests = Column(Integer, nullable=False, server_default="0")
    credits = Column(Integer, nullable=False, server_default="0")
    updated_at = Column(DateTime(timezone=True), nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        # /trades/<id>/audit-logs lookups by entity id
        Index("ix_audit_logs_entity_id", "entity_id"),
        Index(
            "ix_audit_logs_severity_recent",
            "created_at",
            postgresql_where=text("severity IN ('WARNING', 'ERROR', 'CRITICAL')"),
        ),
    )

    audit_id = Column(UUID(as_uuid=True), primary_key=True)
    service_name = Column(Text, nullable=False)
    event_type = Column(Text, nullable=False)
    entity_type = Column(Text, nullable=True)
    entity_id = Column(Text, nullable=True)
    correlation_id = Column(Text, nullable=True)
    severity = Column(Text, nullable=False)
    message = Column(Text, nullable=False)
    payload = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)


class TradeEvent(Base):
    """Committed trade facts in commit order; desk_runtime.event_log reads and writes them."""

    __tablename__ = "trade_events"
    __table_args__ = (
        PrimaryKeyConstraint("event_id", name="pk_trade_events"),
        Index(
            "ix_trade_events_client_request_id",
            "client_request_id",
            postgresql_where=text("client_request_id IS NOT NULL"),
        ),
    )

    event_id = Column(BigInteger, Identity(always=True), nullable=False)
    event_type = Column(Text, nullable=False)
    client_request_id = Column(Text, nullable=True)
    payload = Column(JSONB, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)


class Strategy(Base):
    """A strategy's configuration. A deleted strategy keeps its row for its signals."""

    __tablename__ = "strategies"
    __table_args__ = (
        Index(
            "ix_strategies_series", "market_data_provider", "symbol", "bar_interval_seconds",
            postgresql_where=text("status <> 'DELETED'"),
        ),
    )

    strategy_id = Column(UUID(as_uuid=True), primary_key=True)
    type = Column(Text, nullable=False)
    symbol = Column(Text, nullable=False)
    asset_class = Column(Text, nullable=False)
    market_data_provider = Column(Text, nullable=False)
    params = Column(JSONB, nullable=False)
    bar_interval_seconds = Column(Integer, nullable=False)
    data_kind = Column(Text, nullable=False)
    book_id = Column(UUID(as_uuid=True), ForeignKey("books.book_id"), nullable=True)
    quantity = Column(Numeric, nullable=True)
    execution_mode = Column(Text, nullable=False)
    status = Column(Text, nullable=False)
    # the first bar of the strategy's warm-up; a restart replays the stored bars from it
    anchor_bar_time = Column(DateTime(timezone=True), nullable=True)
    # the client_request_id of the order that opened the strategy's trade, until it is closed
    open_order_id = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


class StrategySignal(Base):
    __tablename__ = "strategy_signals"
    __table_args__ = (
        Index("ix_strategy_signals_strategy_id_bar_time", "strategy_id", "bar_time"),
        Index("ix_strategy_signals_symbol_bar_time", "symbol", "bar_time"),
    )

    signal_id = Column(UUID(as_uuid=True), primary_key=True)
    strategy_id = Column(UUID(as_uuid=True), ForeignKey("strategies.strategy_id"), nullable=False)
    symbol = Column(Text, nullable=False)
    market_data_provider = Column(Text, nullable=False)
    bar_time = Column(DateTime(timezone=True), nullable=False)
    price = Column(Numeric, nullable=False)
    previous_state = Column(Text, nullable=False)
    state = Column(Text, nullable=False)
    reason = Column(Text, nullable=True)
    indicators = Column(JSONB, nullable=False)
    latency_us = Column(Integer, nullable=False)
    quote_received_at = Column(DateTime(timezone=True), nullable=False)
    emitted_at = Column(DateTime(timezone=True), nullable=False)
    trade_client_request_id = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)


class StrategyBar(Base):
    """A closed bar of one strategy series, kept while the series has a strategy."""

    __tablename__ = "strategy_bars"
    __table_args__ = (
        UniqueConstraint(
            "market_data_provider", "symbol", "interval_seconds", "bar_time",
            name="uq_strategy_bars_series_bar_time",
        ),
    )

    bar_id = Column(UUID(as_uuid=True), primary_key=True)
    market_data_provider = Column(Text, nullable=False)
    symbol = Column(Text, nullable=False)
    interval_seconds = Column(Integer, nullable=False)
    bar_time = Column(DateTime(timezone=True), nullable=False)
    end_time = Column(DateTime(timezone=True), nullable=False)
    open = Column(Numeric, nullable=False)
    high = Column(Numeric, nullable=False)
    low = Column(Numeric, nullable=False)
    close = Column(Numeric, nullable=False)
    quotes_count = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)
