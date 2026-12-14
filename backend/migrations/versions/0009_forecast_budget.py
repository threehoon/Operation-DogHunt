"""Start with zero grants. Reservations are not reconstructed from earlier runs."""
from alembic import op
import sqlalchemy as sa

from app.db.types import UTCDateTime

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def _limits():
    return (
        sa.Column('ends_at', UTCDateTime(), nullable=False),
        sa.Column('stopped_at', UTCDateTime()),
        sa.Column('currency', sa.String(3), nullable=False),
        sa.Column('max_calls', sa.Integer(), nullable=False),
        sa.Column('daily_calls', sa.Integer(), nullable=False),
        sa.Column('max_cost', sa.Numeric(14, 6), nullable=False),
        sa.Column('daily_cost', sa.Numeric(14, 6), nullable=False),
        sa.Column('approval_ref', sa.String(160), nullable=False),
        sa.CheckConstraint('starts_at < ends_at', name='window'),
        sa.CheckConstraint('max_calls > 0 AND daily_calls > 0 AND max_cost >= 0 AND daily_cost >= 0', name='limits'),
    )


def upgrade() -> None:
    op.create_table(
        'forecast_provider_budgets',
        sa.Column('provider', sa.String(80), primary_key=True),
        sa.Column('starts_at', UTCDateTime(), primary_key=True),
        *_limits(),
    )
    op.create_table(
        'forecast_task_budgets',
        sa.Column('task_id', sa.Uuid(), primary_key=True),
        sa.Column('provider', sa.String(80), nullable=False),
        sa.Column('provider_start', UTCDateTime(), nullable=False),
        sa.Column('starts_at', UTCDateTime(), nullable=False),
        sa.Column('model', sa.String(160), nullable=False),
        sa.Column('protocol', sa.String(32), nullable=False),
        sa.Column('book', sa.String(64), nullable=False),
        sa.Column('version_hash', sa.String(64), nullable=False),
        sa.Column('game_date', sa.Date(), nullable=False),
        sa.Column('stages', sa.JSON(), nullable=False),
        sa.Column('slot_ids', sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(['provider', 'provider_start'],
                                ['forecast_provider_budgets.provider', 'forecast_provider_budgets.starts_at']),
        *_limits(),
    )
    op.create_table(
        'forecast_budget_claims',
        sa.Column('request_id', sa.Uuid(), primary_key=True),
        sa.Column('task_id', sa.Uuid(), sa.ForeignKey('forecast_task_budgets.task_id'), nullable=False),
        sa.Column('slot_id', sa.Uuid(), sa.ForeignKey('analysis_slots.id'), unique=True, nullable=False),
        sa.Column('provider', sa.String(80), nullable=False),
        sa.Column('model', sa.String(160), nullable=False),
        sa.Column('stage', sa.Integer(), nullable=False),
        sa.Column('snapshot_hash', sa.String(64), nullable=False),
        sa.Column('state', sa.String(12), nullable=False),
        sa.Column('max_cost', sa.Numeric(14, 6), nullable=False),
        sa.Column('actual_cost', sa.Numeric(14, 6)),
        sa.Column('reserved_at', UTCDateTime(), nullable=False),
        sa.Column('deadline', UTCDateTime(), nullable=False),
        sa.Column('settled_at', UTCDateTime()),
        sa.CheckConstraint('max_cost >= 0 AND (actual_cost IS NULL OR actual_cost >= 0)', name='cost'),
        sa.CheckConstraint('stage IN (240,60,15) AND reserved_at <= deadline', name='window'),
        sa.CheckConstraint("(state = 'reserved' AND actual_cost IS NULL AND settled_at IS NULL) OR "
                           "(state IN ('success','timeout','failed') AND settled_at IS NOT NULL AND settled_at >= reserved_at)",
                           name='state'),
    )
    op.create_index('ix_budget_provider_time', 'forecast_budget_claims', ['provider', 'reserved_at'])
    op.create_index('ix_budget_task_time', 'forecast_budget_claims', ['task_id', 'reserved_at'])
    if op.get_bind().dialect.name == 'postgresql':
        op.execute("""
            CREATE FUNCTION protect_forecast_budget() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_OP = 'DELETE' THEN
                    RAISE EXCEPTION 'budget history cannot be deleted';
                ELSIF TG_TABLE_NAME = 'forecast_budget_claims' THEN
                    IF OLD.state <> 'reserved' OR NEW.state = 'reserved' OR
                       (to_jsonb(NEW) - ARRAY['state','actual_cost','settled_at']) IS DISTINCT FROM
                       (to_jsonb(OLD) - ARRAY['state','actual_cost','settled_at']) THEN
                        RAISE EXCEPTION 'only initial settlement is allowed';
                    END IF;
                ELSIF OLD.stopped_at IS NOT NULL OR NEW.stopped_at IS NULL OR
                      (to_jsonb(NEW) - 'stopped_at') IS DISTINCT FROM (to_jsonb(OLD) - 'stopped_at') THEN
                    RAISE EXCEPTION 'budget grants cannot be changed or resumed';
                END IF;
                RETURN NEW;
            END $$
        """)
        for table in ('forecast_provider_budgets', 'forecast_task_budgets', 'forecast_budget_claims'):
            op.execute(f'CREATE TRIGGER protect_forecast_budget BEFORE UPDATE OR DELETE ON {table} '
                       'FOR EACH ROW EXECUTE FUNCTION protect_forecast_budget()')


def downgrade() -> None:
    op.drop_table('forecast_budget_claims')
    op.drop_table('forecast_task_budgets')
    op.drop_table('forecast_provider_budgets')
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('DROP FUNCTION protect_forecast_budget()')
