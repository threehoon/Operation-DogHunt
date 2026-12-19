"""Postgame projections and calibration registry. Trials live in the frozen analysis snapshot."""
from alembic import op
import sqlalchemy as sa
from app.db.types import UTCDateTime

revision = '0015'
down_revision = '0014'
branch_labels = depends_on = None


def upgrade():
    op.create_table('learning_cases',
        sa.Column('game_id', sa.Uuid(), sa.ForeignKey('games.id'), primary_key=True),
        sa.Column('day', sa.Date(), nullable=False, index=True),
        sa.Column('slot_id', sa.Uuid(), sa.ForeignKey('analysis_slots.id'), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('facts', sa.JSON(), nullable=False),
        sa.Column('extra', sa.JSON(), nullable=False))
    op.create_table('learning_days',
        sa.Column('day', sa.Date(), primary_key=True),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('report', sa.JSON(), nullable=False),
        sa.Column('ai', sa.JSON(), nullable=False),
        sa.Column('updated_at', UTCDateTime(), nullable=False))
    op.create_table('learning_calibrations',
        sa.Column('id', sa.String(64), primary_key=True),
        sa.Column('market', sa.String(8), nullable=False),
        sa.Column('state', sa.String(16), nullable=False),
        sa.Column('created_at', UTCDateTime(), nullable=False),
        sa.Column('proposal', sa.JSON(), nullable=False),
        sa.Column('stages', sa.JSON(), nullable=False),
        sa.Column('history', sa.JSON(), nullable=False))


def downgrade():
    op.drop_table('learning_calibrations')
    op.drop_table('learning_days')
    op.drop_table('learning_cases')
