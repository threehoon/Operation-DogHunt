import _isolation  # noqa: F401
import unittest
from importlib.util import find_spec


class Diagnostics(unittest.TestCase):
    def test_match_exact_line_not_first_market_or_ambiguous_price(self):
        from app.services.strategy_lab import diagnostics
        from unittest.mock import patch
        import json
        def total(point, when):
            return dict(key='totals', last_update=when, outcomes=[dict(name=n, point=point, price=1.91) for n in ('Over','Under')])
        markets = [total(220, '2026-12-01T10:00:00Z'), total(230, '2026-12-01T08:00:00Z')]
        odds = dict(bookmakers=[dict(key='one', markets=markets)])
        game = dict(event_id='a', sources={'odds':dict(blob='o', fetched_at='2026-12-01T10:00:00Z')}, history=[])
        pack = dict(inputs=dict(games=[game], blobs={'o':dict(raw_events=[odds])}))
        choice = dict(book='one', point=230, estimate=225, status='pass', confidence_reason='需更新伤病')
        card = dict(home='H',away='A',book='one',commence_time='2026-12-01T11:00:00Z',total=choice,spread=None,
                    consensus_total=230,consensus_home_point=None,evidence=[],factors=[],checks=[])
        row = dict(event_id='a', after=card, before=dict(total=None,spread=None), as_of='2026-12-01T10:00:00Z',label=dict(score=None))
        def inspect():
            from pathlib import Path
            with patch.object(diagnostics,'verified_control',return_value=dict(batch_id=diagnostics.batch.digest(pack),rows=[row])), \
                    patch.object(Path,'read_bytes',return_value=json.dumps(dict(batch=pack)).encode()):
                return diagnostics.inspect(Path('synthetic'))['rows'][0]
        from app.services.strategy_lab.ablation import shadow
        self.assertEqual(shadow(inspect()), (None, 'quote_time'))
        markets.append(total(230, '2026-12-01T10:00:00Z'))
        self.assertIsNone(inspect()['quote'])

    def test_collapse_same_gate_but_keep_both_observations(self):
        self.assertIsNotNone(find_spec('app.services.strategy_lab.diagnostics'))
        from app.services.strategy_lab.diagnostics import blockers, counts
        choice = dict(status='pass',confidence_reason='盘口时间失效，请更新；该玩法报价过期或时间无法核实')
        gates = blockers(choice)
        self.assertEqual(list(gates), ['QUOTE_TIME'])
        self.assertEqual(len(gates['QUOTE_TIME']['triggers']), 2)
        r = counts([dict(gates=gates)])
        self.assertEqual(r['occurrences'],{'QUOTE_TIME':1}); self.assertEqual(r['unique'],r['occurrences'])

    def test_unknown_remains_blocker_and_no_quote_is_separate(self):
        from app.services.strategy_lab.diagnostics import blockers
        self.assertIn('UNMAPPED',blockers(dict(status='pass',confidence_reason='新规则')))
        self.assertIn('UNMAPPED',blockers(dict(status='pass',confidence_reason='共识变动率样本不足')))
        self.assertIn('NO_QUOTE',blockers(None))
        self.assertEqual(blockers(dict(status='lean',confidence_reason='已通过')), {})
