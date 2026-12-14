"""No rule inferred for existing tickets. Retain confirmations and withdrawals."""
import sqlalchemy as sa
from alembic import op

from app.db.types import UTCDateTime

revision = '0010'
down_revision = '0009'
branch_labels = depends_on = None


def upgrade() -> None:
    op.create_table(
        'comparison_rules',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('client_request_id', sa.Uuid(), nullable=False, unique=True),
        sa.Column('wager_id', sa.Uuid(), sa.ForeignKey('wagers.id'), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('confirmed', sa.Boolean(), nullable=False),
        sa.Column('recorded_at', UTCDateTime(), nullable=False),
        sa.CheckConstraint('revision > 0', name='revision'),
    )
    op.create_index('ix_comparison_rules_wager_id', 'comparison_rules', ['wager_id'])


def downgrade() -> None:
    op.drop_table('comparison_rules')
