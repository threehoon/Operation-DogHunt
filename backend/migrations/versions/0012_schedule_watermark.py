"""Keep schedule freshness independent of immutable game revisions."""
import sqlalchemy as sa
from alembic import op

from app.db.types import UTCDateTime

revision = '0012'
down_revision = '0011'
branch_labels = depends_on = None


def upgrade() -> None:
    op.add_column('games', sa.Column('schedule_observed_at', UTCDateTime()))
    # Only recover observations actually recorded before this migration.
    op.execute('''UPDATE games SET schedule_observed_at = (
        SELECT MAX(seen) FROM (
            SELECT game_id, observed_at AS seen FROM game_revisions
            UNION ALL
            SELECT game_id, schedule_completed_at AS seen FROM analysis_slots
        ) AS observations WHERE observations.game_id = games.id
    )''')
    op.add_column('games', sa.Column('result_observed_at', UTCDateTime()))
    op.execute('''UPDATE games SET result_observed_at = (
        SELECT MAX(captured_at) FROM results WHERE results.game_id = games.id
    )''')


def downgrade() -> None:
    op.drop_column('games', 'result_observed_at')
    op.drop_column('games', 'schedule_observed_at')
