"""Strategies, their signals and the bars of their series."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('strategies',
    sa.Column('strategy_id', sa.UUID(), nullable=False),
    sa.Column('type', sa.Text(), nullable=False),
    sa.Column('symbol', sa.Text(), nullable=False),
    sa.Column('asset_class', sa.Text(), nullable=False),
    sa.Column('market_data_provider', sa.Text(), nullable=False),
    sa.Column('params', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('bar_interval_seconds', sa.Integer(), nullable=False),
    sa.Column('data_kind', sa.Text(), nullable=False),
    sa.Column('book_id', sa.UUID(), nullable=True),
    sa.Column('quantity', sa.Numeric(), nullable=True),
    sa.Column('execution_mode', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('anchor_bar_time', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['book_id'], ['books.book_id'], ),
    sa.PrimaryKeyConstraint('strategy_id')
    )
    op.create_index('ix_strategies_series', 'strategies', ['market_data_provider', 'symbol', 'bar_interval_seconds'], unique=False, postgresql_where=sa.text("status <> 'DELETED'"))
    op.create_table('strategy_signals',
    sa.Column('signal_id', sa.UUID(), nullable=False),
    sa.Column('strategy_id', sa.UUID(), nullable=False),
    sa.Column('symbol', sa.Text(), nullable=False),
    sa.Column('market_data_provider', sa.Text(), nullable=False),
    sa.Column('bar_time', sa.DateTime(timezone=True), nullable=False),
    sa.Column('price', sa.Numeric(), nullable=False),
    sa.Column('previous_state', sa.Text(), nullable=False),
    sa.Column('state', sa.Text(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('indicators', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('latency_us', sa.Integer(), nullable=False),
    sa.Column('quote_received_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('emitted_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('trade_client_request_id', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['strategy_id'], ['strategies.strategy_id'], ),
    sa.PrimaryKeyConstraint('signal_id')
    )
    op.create_index('ix_strategy_signals_strategy_id_bar_time', 'strategy_signals', ['strategy_id', 'bar_time'], unique=False)
    op.create_index('ix_strategy_signals_symbol_bar_time', 'strategy_signals', ['symbol', 'bar_time'], unique=False)
    op.create_table('strategy_bars',
    sa.Column('bar_id', sa.UUID(), nullable=False),
    sa.Column('market_data_provider', sa.Text(), nullable=False),
    sa.Column('symbol', sa.Text(), nullable=False),
    sa.Column('interval_seconds', sa.Integer(), nullable=False),
    sa.Column('bar_time', sa.DateTime(timezone=True), nullable=False),
    sa.Column('end_time', sa.DateTime(timezone=True), nullable=False),
    sa.Column('open', sa.Numeric(), nullable=False),
    sa.Column('high', sa.Numeric(), nullable=False),
    sa.Column('low', sa.Numeric(), nullable=False),
    sa.Column('close', sa.Numeric(), nullable=False),
    sa.Column('quotes_count', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('bar_id'),
    sa.UniqueConstraint('market_data_provider', 'symbol', 'interval_seconds', 'bar_time', name='uq_strategy_bars_series_bar_time')
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('strategy_bars')
    op.drop_index('ix_strategy_signals_symbol_bar_time', table_name='strategy_signals')
    op.drop_index('ix_strategy_signals_strategy_id_bar_time', table_name='strategy_signals')
    op.drop_table('strategy_signals')
    op.drop_index('ix_strategies_series', table_name='strategies', postgresql_where=sa.text("status <> 'DELETED'"))
    op.drop_table('strategies')
