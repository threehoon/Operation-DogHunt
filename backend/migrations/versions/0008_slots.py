"""Daily scheduling only. No jobs, network calls, inferred slots or historical backfill."""
import sqlalchemy as sa
from alembic import op

from app.db.types import UTCDateTime

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'analysis_slots',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('game_id', sa.Uuid(), nullable=False),
        sa.Column('game_revision', sa.Integer(), nullable=False),
        sa.Column('protocol', sa.String(32), nullable=False),
        sa.Column('book', sa.String(64), nullable=False),
        sa.Column('offset_minutes', sa.Integer(), nullable=False),
        sa.Column('engine', sa.String(8), nullable=False),
        sa.Column('versions', sa.JSON(), nullable=False),
        sa.Column('version_hash', sa.String(64), nullable=False),
        sa.Column('registered_at', UTCDateTime(), nullable=False),
        sa.Column('schedule_completed_at', UTCDateTime(), nullable=False),
        sa.Column('deadline', UTCDateTime()),
        sa.Column('captured_at', UTCDateTime()),
        sa.Column('staged_at', UTCDateTime()),
        sa.Column('locked_at', UTCDateTime()),
        sa.Column('snapshot_hash', sa.String(64)),
        sa.Column('snapshot', sa.JSON(none_as_null=True)),
        sa.Column('evidence', sa.JSON(), nullable=False),
        sa.Column('run_id', sa.Uuid(), sa.ForeignKey('analysis_runs.id'), unique=True),
        sa.Column('state', sa.String(16), nullable=False),
        sa.Column('reason', sa.String(160)),
        sa.ForeignKeyConstraint(['game_id', 'game_revision'], ['game_revisions.game_id', 'game_revisions.revision']),
        sa.UniqueConstraint('game_id', 'game_revision', 'protocol', 'offset_minutes', 'engine', 'version_hash',
                            name='uq_daily_engine_version'),
        sa.CheckConstraint("engine IN ('program','model') AND offset_minutes IN (240,60,15)", name='track'),
        sa.CheckConstraint("state IN ('pending','disabled','missing','late','failed','locked','superseded')", name='state'),
        sa.CheckConstraint("state NOT IN ('pending','locked','late') OR deadline IS NOT NULL", name='timed'),
        sa.CheckConstraint('schedule_completed_at <= registered_at', name='registration'),
        sa.CheckConstraint('(snapshot_hash IS NULL AND snapshot IS NULL AND captured_at IS NULL AND staged_at IS NULL) OR '
                           '(snapshot_hash IS NOT NULL AND snapshot IS NOT NULL AND captured_at IS NOT NULL AND '
                           'staged_at IS NOT NULL AND deadline IS NOT NULL AND captured_at <= staged_at AND '
                           'registered_at <= staged_at AND staged_at <= deadline)', name='freeze'),
        sa.CheckConstraint("state <> 'locked' OR (staged_at IS NOT NULL AND locked_at IS NOT NULL AND "
                           'staged_at <= locked_at AND locked_at <= deadline)', name='on_time'),
        sa.CheckConstraint("state <> 'late' OR (locked_at IS NOT NULL AND locked_at > deadline)", name='late'),
        sa.CheckConstraint("run_id IS NULL OR (snapshot_hash IS NOT NULL AND state IN ('locked','late','failed'))",
                           name='run'),
    )
    op.create_index('ix_daily_due', 'analysis_slots', ['state', 'deadline'])
    if op.get_bind().dialect.name == 'postgresql':
        op.execute("""
            CREATE FUNCTION protect_daily_slot() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_OP = 'DELETE' OR OLD.state <> 'pending' THEN
                    RAISE EXCEPTION 'daily slot history is immutable';
                END IF;
                IF (NEW.id, NEW.game_id, NEW.game_revision, NEW.protocol, NEW.book, NEW.offset_minutes,
                    NEW.engine, NEW.versions::jsonb, NEW.version_hash, NEW.registered_at,
                    NEW.schedule_completed_at, NEW.deadline) IS DISTINCT FROM
                   (OLD.id, OLD.game_id, OLD.game_revision, OLD.protocol, OLD.book, OLD.offset_minutes,
                    OLD.engine, OLD.versions::jsonb, OLD.version_hash, OLD.registered_at,
                    OLD.schedule_completed_at, OLD.deadline) OR
                   (OLD.staged_at IS NOT NULL AND
                    (NEW.captured_at, NEW.staged_at, NEW.snapshot_hash, NEW.snapshot::jsonb, NEW.evidence::jsonb)
                    IS DISTINCT FROM
                    (OLD.captured_at, OLD.staged_at, OLD.snapshot_hash, OLD.snapshot::jsonb, OLD.evidence::jsonb)) THEN
                    RAISE EXCEPTION 'daily registration and staged inputs are immutable';
                END IF;
                RETURN NEW;
            END $$
        """)
        op.execute('CREATE TRIGGER protect_daily_slot BEFORE UPDATE OR DELETE ON analysis_slots '
                   'FOR EACH ROW EXECUTE FUNCTION protect_daily_slot()')


def downgrade() -> None:
    op.drop_table('analysis_slots')
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('DROP FUNCTION protect_daily_slot()')
