import _isolation  # noqa: F401
from importlib.util import find_spec
import unittest


def example():
    at = '2026-11-04T15:00:00Z'
    quote = dict(last_update=at,key='spreads',outcomes=[dict(name='H',point=-3,price=1.91),dict(name='A',point=3,price=1.95)])
    return dict(market='spread',home='H',away='A',book='b',choice=dict(status='pass',side='Pass',estimate=1),
                label=dict(score=[100,97]),quote=quote,gates={'ROTATION':{}},as_of=at,tip='2026-11-04T16:00:00Z',sources={'odds':{'fetched_at':at}})


class Ablation(unittest.TestCase):
    def test_only_newly_unblocked_on_real_line(self):
        self.assertIsNotNone(find_spec('app.services.strategy_lab.ablation'))
        from app.services.strategy_lab.ablation import simulate
        r = example(); got = simulate(r,'ROTATION')
        self.assertEqual((got['group'],got['shadow_side'],got['result']),('only_removed','A','push'))
        r['label']['score']=[102,97]
        self.assertEqual(simulate(r,'ROTATION')['result'],'loss')
        r['gates']['REST']={}
        self.assertEqual(simulate(r,'ROTATION')['group'],'still_blocked')
        self.assertIsNone(simulate(r,'ROTATION')['result'])
        self.assertEqual(r['choice']['side'],'Pass')

    def test_invalid_quote_cannot_be_unblocked(self):
        from app.services.strategy_lab.ablation import simulate
        r=example(); r['gates']={'QUOTE_TIME':{}};r['quote']['last_update']='2026-11-04T11:00:00Z'
        got=simulate(r,'QUOTE_TIME');self.assertIsNone(got['result']); self.assertIsNone(got['shadow_side'])
        self.assertEqual(got['missing'],'quote_time')

    def test_already_through_and_no_score(self):
        from app.services.strategy_lab.ablation import simulate
        r=example();r['choice'].update(side='A',status='lean');r['gates']={}
        self.assertEqual(simulate(r,'REST')['group'],'original_lean')
        self.assertIsNone(simulate(r,'REST')['result'])
        r=example();r['label']['score']=None
        self.assertEqual(simulate(r,'ROTATION')['missing'],'no_final')
        blocked = simulate(r,'SCENARIO')
        self.assertEqual(blocked['group'],'still_blocked')
        self.assertFalse(blocked['has_final']); self.assertIsNone(blocked['result'])
