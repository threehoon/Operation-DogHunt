"""Append-only single-game review history; no automatic import of earlier notes."""
from alembic import op
import sqlalchemy as sa

from app.db.types import UTCDateTime

revision = '0011'
down_revision = '0010'
branch_labels = depends_on = None


def upgrade() -> None:
    op.create_table(
        'reviews',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('game_id', sa.Uuid(), nullable=False),
        sa.Column('game_revision', sa.Integer(), nullable=False),
        sa.Column('market', sa.String(6), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('client_request_id', sa.Uuid(), unique=True, nullable=False),
        sa.Column('request_hash', sa.String(64), nullable=False),
        sa.Column('evidence_hash', sa.String(64), nullable=False),
        sa.Column('facts', sa.JSON(), nullable=False),
        sa.Column('evidence_ids', sa.JSON(), nullable=False),
        sa.Column('category', sa.String(16), nullable=False),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('fact_note', sa.String(500)),
        sa.Column('hypothesis', sa.String(500)),
        sa.Column('support', sa.String(500)),
        sa.Column('counterexample', sa.String(500)),
        sa.Column('unknowns', sa.String(500)),
        sa.Column('conclusion', sa.String(500)),
        sa.Column('recorded_at', UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(['game_id', 'game_revision'], ['game_revisions.game_id', 'game_revisions.revision']),
        sa.UniqueConstraint('game_id', 'game_revision', 'market', 'version'),
        sa.CheckConstraint("market IN ('spread','total') AND version > 0", name='version'),
        sa.CheckConstraint("status IN ('draft','confirmed')", name='status'),
        sa.CheckConstraint("category IN ('data','algorithm','model','interaction','incident','unknown')", name='category'),
        sa.CheckConstraint('hypothesis IS NULL OR (support IS NOT NULL AND counterexample IS NOT NULL '
                           'AND unknowns IS NOT NULL)', name='hypothesis'),
    )
    if op.get_bind().dialect.name == 'postgresql':
        op.execute("""
            CREATE FUNCTION protect_reviews() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'review history is append-only';
            END $$
        """)
        op.execute('CREATE TRIGGER protect_reviews BEFORE UPDATE OR DELETE ON reviews '
                   'FOR EACH ROW EXECUTE FUNCTION protect_reviews()')


def downgrade() -> None:
    op.drop_table('reviews')
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('DROP FUNCTION protect_reviews()')
