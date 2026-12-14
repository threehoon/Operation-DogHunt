"""Keep withdrawn scores for audit without allowing earlier scores to resurface."""
import sqlalchemy as sa
from alembic import op

from app.db.types import UTCDateTime

revision = '0013'
down_revision = '0012'
branch_labels = depends_on = None


def upgrade() -> None:
    op.create_table('result_withdrawals',
                    sa.Column('game_id', sa.Uuid(), primary_key=True),
                    sa.Column('game_revision', sa.Integer(), primary_key=True, autoincrement=False),
                    sa.Column('revision', sa.Integer(), primary_key=True, autoincrement=False),
                    sa.Column('observed_at', UTCDateTime(), nullable=False),
                    sa.Column('reason', sa.String(32), nullable=False),
                    sa.ForeignKeyConstraint(['game_id', 'game_revision', 'revision'],
                                            ['results.game_id', 'results.game_revision', 'results.revision']))


def downgrade() -> None:
    # Restore an audited backup before reverting a database with withdrawal events.
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM result_withdrawals")):
        raise RuntimeError('存在已撤回赛果，请使用升级前备份恢复，避免旧比分重新生效。')
    op.drop_table('result_withdrawals')
