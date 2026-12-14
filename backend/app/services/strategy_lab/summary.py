"""Read-only research projections. Callers own the input allowlist, never the browser."""
from pathlib import Path

from . import batch, research
from .diagnostics import CONTROL_ID

CONTROL = batch.PROJECT_ROOT / 'data/strategy_lab/v2-control-20261213-r2.json'


def _comparison(report):
    if report is None:
        return None
    keys = ('all', 'shared', 'shared_days', 'missing', 'metrics', 'gains', 'against_A', 'interval', 'shadow')
    return {k: report[k] for k in keys}


def _market(rows, market, selection, now):
    result = research.run(rows, market, selection, now=now)
    diagnostic = result['diagnostic']
    visible = {r['game_id']: r for r in result['rows'] if r['mode'] == 'diagnostic'}
    games = []
    for r in diagnostic['rows']:
        source = visible[r['game_id']]
        games.append(dict(game_id=r['game_id'], day=r['day'], home=source['home'], away=source['away'],
                          as_of=source['as_of'], candidate=r['candidate'], V2=r['V2'], market=r['market'],
                          actual=r['actual'], shared=all(r[k] is not None for k in ('actual', 'candidate', 'V2', 'market'))))
    return dict(task='P1-06' if market == 'total' else 'P2-01', market=market, engine=result['engine'],
                retain=result['retain'], status=result['status'], candidate=result['candidate'],
                minimum_gain=research.MIN_MAIN_GAIN[market], diagnostic=_comparison(diagnostic), games=games,
                features=result['diagnostic_feature_coverage'], training=result['training'],
                validation={k: _comparison(v) for k, v in result['validation'].items()},
                frozen_at=selection['locked_at'] if selection else None, holdout=_comparison(result['holdout']))


def report(control: Path = CONTROL, *, days=(), selections=None, extras=None, now=None):
    """Keep the registered control separate from completed, audited prospective days."""
    rows = list(research.archive_rows(control, extras or {}))
    if not rows or any(row['batch_id'] != CONTROL_ID for row in rows):
        raise ValueError('unexpected historical control')
    batches = {}
    for directory in days:
        cohort = list(research.live_rows(directory, extras or {}))
        if not cohort or cohort[0]['day'] in batches or cohort[0]['cohort'] == 'out_of_scope':
            raise ValueError('empty, repeated or unregistered research date')
        batches[cohort[0]['day']] = cohort[0]['batch_id']
        rows.extend(cohort)
    phases = {k: dict(start=start, end=end, min_games=research.MIN_GAMES[k], min_days=research.MIN_DAYS[k],
                      games=sum(r['cohort'] == k for r in rows),
                      min_coverage=research.MIN_COVERAGE if k != 'train' else None)
              for k, (start, end) in research.PHASES.items()}
    markets = [_market(rows, market, (selections or {}).get(market), now) for market in ('total', 'spread')]
    data = dict(kind='research_only', protocol=research.PROTOCOL, control_batch=CONTROL_ID,
                book=research.BOOK, offset_minutes=60, batches=batches, phases=phases, markets=markets)
    return dict(data, digest=batch.digest(data))
