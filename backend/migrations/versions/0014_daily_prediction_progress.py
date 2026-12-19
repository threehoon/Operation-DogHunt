"""Persist the one currently open daily prediction day and verified close watermark."""
import sqlalchemy as sa
from alembic import op

from app.db.types import UTCDateTime

revision = '0014'
down_revision = '0013'
branch_labels = depends_on = None


def upgrade() -> None:
    op.create_table(
        'forecast_daily_progress',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column('active_day', sa.Date(), nullable=True),
        sa.Column('closed_through', sa.Date(), nullable=True),
        sa.Column('updated_at', UTCDateTime(), nullable=False),
        sa.Column('detail', sa.JSON(), nullable=False),
        sa.CheckConstraint('id = 1', name='singleton'),
        sa.CheckConstraint('active_day IS NULL OR closed_through IS NULL OR active_day > closed_through',
                           name='order'),
    )


def downgrade() -> None:
    op.drop_table('forecast_daily_progress')
