"""Official archive, distinct from research and from rotating diagnostic logs."""

import sqlalchemy as sa
from alembic import op

from app.db.types import UTCDateTime

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None

IMMUTABLE = ('game_aliases', 'game_revisions', 'analysis_runs', 'predictions', 'prediction_refs',
             'results', 'prediction_scores')


def _required(name, datatype, *constraints):
    return sa.Column(name, datatype, *constraints, nullable=False)


def _revision_fk():
    return sa.ForeignKeyConstraint(['game_id', 'game_revision'], ['game_revisions.game_id', 'game_revisions.revision'])


def upgrade() -> None:
    postgres = op.get_bind().dialect.name == 'postgresql'
    current = sa.ForeignKeyConstraint(['id', 'current_revision'], ['game_revisions.game_id', 'game_revisions.revision'],
                                      name='fk_games_current', deferrable=True, initially='DEFERRED')
    op.create_table('games', sa.Column('id', sa.Uuid(), primary_key=True), _required('current_revision', sa.Integer()),
                    *([] if postgres else [current]))
    op.create_table(
        'game_aliases', sa.Column('source', sa.String(8), primary_key=True),
        sa.Column('source_id', sa.String(200), primary_key=True), _required('game_id', sa.Uuid(), sa.ForeignKey('games.id')),
        sa.CheckConstraint("source IN ('odds','bdl','manual')", name='source'),
    )
    op.create_index('ix_game_aliases_game_id', 'game_aliases', ['game_id'])
    op.create_table(
        'game_revisions', sa.Column('game_id', sa.Uuid(), sa.ForeignKey('games.id'), primary_key=True),
        sa.Column('revision', sa.Integer(), primary_key=True, autoincrement=False),
        _required('game_date', sa.Date()), _required('home_team', sa.String(3)), _required('away_team', sa.String(3)),
        sa.Column('commence_time', UTCDateTime()), _required('source', sa.String(8)),
        _required('source_id', sa.String(200)), _required('recorded_at', UTCDateTime()),
        sa.Column('observed_at', UTCDateTime()),
        sa.CheckConstraint('revision > 0 AND home_team <> away_team', name='matchup'),
    )
    op.create_index('ix_game_revisions_matchup', 'game_revisions', ['game_date', 'home_team', 'away_team'])
    if postgres:
        op.create_foreign_key('fk_games_current', 'games', 'game_revisions', ['id', 'current_revision'],
                              ['game_id', 'revision'], deferrable=True, initially='DEFERRED')
    op.create_table(
        'analysis_runs', sa.Column('id', sa.Uuid(), primary_key=True), _required('request_id', sa.String(200)),
        _required('request_hash', sa.String(64)), _required('source', sa.String(16)), sa.Column('session_id', sa.String(64)),
        _required('kind', sa.String(24)), _required('outcome', sa.String(24)), _required('started_at', UTCDateTime()),
        _required('ended_at', UTCDateTime()), _required('model', sa.Text()), _required('reply', sa.Text()),
        _required('versions', sa.JSON()), _required('snapshot', sa.JSON()), _required('snapshot_hash', sa.String(64)),
        sa.UniqueConstraint('request_id'), sa.CheckConstraint('ended_at >= started_at', name='order'),
    )
    op.create_index('ix_analysis_runs_history', 'analysis_runs', ['source', 'ended_at', 'id'])
    op.create_table(
        'predictions', sa.Column('id', sa.Uuid(), primary_key=True),
        _required('run_id', sa.Uuid(), sa.ForeignKey('analysis_runs.id')), _required('game_id', sa.Uuid()),
        _required('game_revision', sa.Integer()), _required('event_id', sa.String(200)),
        _required('market', sa.String(6)), _required('engine', sa.String(8)), _required('decision', sa.String(16)),
        sa.Column('side', sa.String(5)), sa.Column('line', sa.Numeric(18, 6)), sa.Column('estimate', sa.Numeric(18, 6)),
        sa.Column('confidence', sa.String(32)), sa.Column('probability', sa.Numeric(12, 10)),
        sa.Column('book', sa.String(200)), sa.Column('basis', sa.JSON()), _required('detail', sa.JSON()),
        _required('locked_at', UTCDateTime()), _required('eligible', sa.Boolean()), sa.Column('exclusion', sa.String(32)),
        _revision_fk(), sa.UniqueConstraint('run_id', 'game_id', 'market', 'engine'),
        sa.UniqueConstraint('id', 'game_id', 'game_revision'),
        sa.CheckConstraint("market IN ('spread','total') AND engine IN ('program','model')", name='track'),
        sa.CheckConstraint("decision IN ('recommend','lean','pass','unrecognized','insufficient')", name='decision'),
        sa.CheckConstraint("(market = 'spread' AND side IN ('home','away')) OR "
                           "(market = 'total' AND side IN ('over','under'))", name='side'),
        sa.CheckConstraint('probability BETWEEN 0 AND 1', name='probability'),
        sa.CheckConstraint('eligible = (exclusion IS NULL)', name='eligibility'),
    )
    op.create_index('ix_predictions_history', 'predictions', ['game_id', 'game_revision', 'market', 'engine', 'locked_at'])
    op.create_table('prediction_refs', sa.Column('prediction_id', sa.Uuid(), sa.ForeignKey('predictions.id'),
                                                primary_key=True), _required('marked_at', UTCDateTime()))
    op.create_table(
        'results', sa.Column('game_id', sa.Uuid(), primary_key=True),
        sa.Column('game_revision', sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column('revision', sa.Integer(), primary_key=True, autoincrement=False), _required('source', sa.String(8)),
        _required('source_id', sa.String(200)), _required('home_score', sa.Integer()), _required('away_score', sa.Integer()),
        _required('captured_at', UTCDateTime()), _required('recorded_at', UTCDateTime()),
        _required('source_hash', sa.String(64)), _required('snapshot', sa.JSON()), _revision_fk(),
        sa.CheckConstraint('revision > 0 AND home_score >= 0 AND away_score >= 0 AND home_score <> away_score',
                           name='final'),
    )
    op.create_table(
        'prediction_scores', sa.Column('prediction_id', sa.Uuid(), primary_key=True),
        sa.Column('result_revision', sa.Integer(), primary_key=True, autoincrement=False),
        _required('game_id', sa.Uuid()), _required('game_revision', sa.Integer()), _required('verdict', sa.String(16)),
        sa.Column('margin', sa.Numeric(18, 6)), _required('scored_at', UTCDateTime()), _required('detail', sa.JSON()),
        sa.ForeignKeyConstraint(['prediction_id', 'game_id', 'game_revision'],
                                ['predictions.id', 'predictions.game_id', 'predictions.game_revision']),
        sa.ForeignKeyConstraint(['game_id', 'game_revision', 'result_revision'],
                                ['results.game_id', 'results.game_revision', 'results.revision']),
    )
    if postgres:
        op.execute("""CREATE FUNCTION forecast_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
                      BEGIN RAISE EXCEPTION 'Archive is append-only' USING ERRCODE = '23514'; END; $$""")
        for table in IMMUTABLE:
            op.execute(f'CREATE TRIGGER archive_guard BEFORE UPDATE OR DELETE ON {table} '
                       'FOR EACH ROW EXECUTE FUNCTION forecast_append_only()')


def downgrade() -> None:
    postgres = op.get_bind().dialect.name == 'postgresql'
    if postgres:
        op.drop_constraint('fk_games_current', 'games', type_='foreignkey')
    else:
        # SQLite cannot drop a FK in-place. Defer the circular pair until both tables have gone.
        op.execute('PRAGMA defer_foreign_keys=ON')
    for table in reversed(IMMUTABLE):
        op.drop_table(table)
    op.drop_table('games')
    if postgres:
        op.execute('DROP FUNCTION forecast_append_only()')
