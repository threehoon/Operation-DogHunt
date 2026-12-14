"""Compute a review digest from the configured audited days. No approvals or publishing."""
import argparse
import json
from decimal import Decimal
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import get_settings
from . import batch, research, diagnostics, ablation
from .sampling import BOOK, instant


def _verified_rows(days):
    from app.services.forecast.evolution import _inputs
    available, _ = _inputs(get_settings().research_inputs)
    for day in sorted(days):
        if day not in available:
            raise ValueError('missing audited day')
        directory, evidence = available[day]
        for row in research.live_rows(directory, {}):
            if row['day'] != day or row['batch_id'] != evidence['batch_id']:
                raise ValueError('day changed during verification')
            yield row


def _rotation(row, market):
    m = row['markets'][market]
    choice = dict(status=m['status'], estimate=m['V2'], confidence_reason='；'.join(m['reasons']))
    inputs = dict(row, market=market, choice=choice, gates=diagnostics.blockers(choice),
                  sources={'odds': {'fetched_at': m['board_at']}}, label={'score': row['score']},
                  book=BOOK, quote=dict(m['quote'], key=market+'s', last_update=m['quote_at']))
    return ablation.simulate(inputs, 'ROTATION')


def proof(evidence, at, *, rotation=False, kind=None):
    from .review import _fixtures, _reference
    cases = evidence['cases']
    _fixtures(cases)
    market = evidence['market']
    verified = {}
    for row in _verified_rows({case['day'] for case in cases}):
        key = (row['day'], str(row['game_id']))
        if key in verified:
            raise ValueError('duplicate audited identity')
        verified[key] = row
    rows, settled, profit, counters = [], 0, Decimal(0), []
    for case in cases:
        row = verified.get((case['day'], str(case['game_id'])))
        if not row or _reference(row) != case or row['mode'] != 'prospective' or row['cohort'] == 'out_of_scope':
            raise ValueError('reference differs from audited primary lock')
        m = row['markets'].get(market)
        if (not m or not row['score'] or not m.get('quote') or m['quote']['book'] != BOOK
                or m.get('V2') is None or m.get('status') not in ('pass', 'lean')
                or not instant(row['as_of']) <= instant(row['locked_at']) < instant(row['tip'])
                < instant(row['score_ref']) <= at):
            raise ValueError('missing, unfinished or ineligible validation game')
        if rotation:
            trial = _rotation(row, market)
            result = trial['result']
            if result in ('win', 'loss'):
                settled += 1
                profit += Decimal(str(trial['shadow_quote']['price'])) - 1 if result == 'win' else -1
            if result in ('loss', 'push'):
                counters.append(case)
        rows.append(row)
    if rotation and (profit <= 0 or any(case not in evidence['counterexamples'] for case in counters)):
        raise ValueError('rotation trial loses at quoted prices or omits counterexamples')
    if kind == 'estimate_bias':
        errors = [(r['day'], r['markets'][market]['V2'] - (sum(r['score']) if market == 'total'
                  else r['score'][0] - r['score'][1])) for r in rows]
        interval = research._interval(errors)
        if not interval or interval[0] <= 0 or any(
                case not in evidence['counterexamples'] for case, (_, error) in zip(cases, errors) if error <= 0):
            raise ValueError('unsupported estimate bias or missing counterexamples')
    if kind == 'rotation_inputs':
        covered = [_reference(r) for r in rows if not r['missing'].get('rotation')]
        if 5 * len(covered) > 4 * len(rows) or any(case not in evidence['counterexamples'] for case in covered):
            raise ValueError('unsupported rotation gap or missing counterexamples')
    if rotation and settled != evidence.get('settled_directions'):
        raise ValueError('counterfactual directions differ from audited data')
    material = {k: v for k, v in evidence.items() if k != 'result_ref'}
    return 'sha256:' + batch.digest(dict(validation=material, rows=rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('evidence', type=Path)
    parser.add_argument('--rotation-veto', action='store_true')
    args = parser.parse_args()
    evidence = json.loads(args.evidence.read_text(encoding='utf-8'))
    print(proof(evidence, datetime.now(timezone.utc),
                rotation=args.rotation_veto or bool(evidence.get('rotation_veto'))))


if __name__ == '__main__':
    main()
