import _isolation  # noqa: F401
from importlib.util import find_spec
import unittest

from test_lab_ablation import example


def game():
    return dict(example(), event_id='1', before=dict(expected=[2, 6], book='old'), consensus=-3)


class ReportTests(unittest.TestCase):
    def test_paired_errors_and_simulation_never_score_an_original_pass(self):
        self.assertIsNotNone(find_spec('app.services.strategy_lab.report'))
        from app.services.strategy_lab.report import views
        r = game()
        out = views([r])['spread']
        self.assertEqual([out[v]['summary']['mae'] for v in ('market', 'v1', 'v2')], [0, 1, 2])
        self.assertEqual(out['v2']['summary']['bias'], -2)
        self.assertEqual(out['v2']['rows'][0]['simulation'][0]['result'], 'push')
        self.assertEqual(out['v2']['summary']['pushes'], 0)
        self.assertIsNone(out['v2']['summary']['hit_rate'])
        self.assertEqual(out['v1']['summary']['inside'], 1)
        self.assertIsNone(out['v1']['summary']['decisions'])

    def test_all_rows_visible_but_missing_estimate_not_in_paired_errors(self):
        from app.services.strategy_lab.report import views
        a, b, c = game(), game(), game()
        b.update(event_id='2', before=None, quote=None, choice=None)
        c.update(event_id='3', label=dict(score=None))
        c['choice'].update(status='lean', side='A', point=3)
        c['gates'] = {}
        out = views([a, b, c])['spread']
        for v in out.values():
            s = v['summary']
            self.assertEqual((s['n'], s['no_final'], s['error_n'], s['missing_quote']), (3, 1, 1, 1))
        s = out['v2']['summary']
        self.assertEqual((s['decisions'], s['decision_n'], s['no_interval']), (1, 2, 3))
        self.assertIsNone(s['hit_rate'])

    def test_missing_estimate_and_missing_interval_are_independent(self):
        from app.services.strategy_lab.report import views
        one, two = game(), game()
        one['choice']['estimate'] = None
        two['before'] = None
        for row, missing in [(one, [0, 1]), (two, [1, 0])]:
            out = views([row])['spread']
            self.assertEqual([out[v]['summary'].get('no_estimate') for v in ('v1', 'v2')], missing)
            self.assertEqual(out['v2']['summary']['no_interval'], 1)

    def test_multi_batch_html_no_private_input_no_overwrite(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from app.services.strategy_lab import report
        self.assertTrue(hasattr(report, 'export'))
        with TemporaryDirectory() as tmp, patch.object(report, 'inspect') as load:
            dest = Path(tmp) / 'demo.html'
            load.side_effect = lambda p: dict(batch_id=p, rows=[dict(game(), history='PRIVATE')])
            report.export(['one', 'two</script>'], dest)
            html = dest.read_text()
            self.assertNotIn('two</script>', html)
            self.assertNotIn('PRIVATE', html)
            self.assertIn('"id":"one"', html)
            self.assertIn('"id":"two', html)
            with self.assertRaises(FileExistsError):
                report.export(['next'], dest)
            self.assertEqual(dest.read_text(), html)
            with self.assertRaises(ValueError):
                report.export(['one', 'one'], dest.with_name('other.html'))
