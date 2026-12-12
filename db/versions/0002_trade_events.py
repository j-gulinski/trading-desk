"""Trade event log and a named unique constraint on trades.client_request_id."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0002'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('trade_events',
    sa.Column('event_id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('event_type', sa.Text(), nullable=False),
    sa.Column('client_request_id', sa.Text(), nullable=True),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('event_id', name='pk_trade_events')
    )
    op.create_index('ix_trade_events_client_request_id', 'trade_events', ['client_request_id'], unique=False, postgresql_where=sa.text('client_request_id IS NOT NULL'))
    op.execute('ALTER TABLE trades RENAME CONSTRAINT trades_client_request_id_key TO uq_trades_client_request_id')


def downgrade() -> None:
    """Downgrade schema."""
    op.execute('ALTER TABLE trades RENAME CONSTRAINT uq_trades_client_request_id TO trades_client_request_id_key')
    op.drop_index('ix_trade_events_client_request_id', table_name='trade_events', postgresql_where=sa.text('client_request_id IS NOT NULL'))
    op.drop_table('trade_events')
