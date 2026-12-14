"""Offline post-prediction scoring; only synthetic season archives are opened."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.services.strategy_lab.labels import freeze_labels


CARD = dict(event_id='event', commence_time='2026-12-02T01:00:00Z', home='Home', away='Away')
GAME = dict(id=123, date='2026-12-01', home='Home', away='Away', status='Final',
            home_score=110, away_score=105)
STAMP = '2026-12-02T08:00:00Z'


class LabelTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def snapshot(self, name='a', games=None, fetched_at=STAMP, **extras):
        path = self.root / 'season' / name / 'season.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        record = dict(provider='BALLDONTLIE', season=2026, season_type='regular',
                      fetched_at=fetched_at, games=[GAME] if games is None else games, **extras)
        path.write_text(json.dumps(record), encoding='utf-8')
        return path

    def label(self, card=CARD):
        return freeze_labels(self.root, [card])[card['event_id']]

    def test_freezes_exact_et_match_with_content_addressed_source(self):
        path = self.snapshot(games=[dict(GAME, id=111, date='2026-12-02', home_score=60),
                                    dict(GAME, id=222, home='Away', away='Home', home_score=70), GAME])
        label = self.label()
        self.assertEqual(label['score'], [110, 105])
        self.assertEqual(label['source']['path'], 'season/a/season.json')
        self.assertEqual(label['source']['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(label['source']['fetched_at'], STAMP)
        self.assertEqual(label['source']['game_id'], 123)
        self.assertEqual(self.label(), label)

    def test_revision_uses_completion_instant_not_folder_or_fetch_order(self):
        self.snapshot('z', fetched_at='2026-12-02T11:00:00+03:00',
                      capture_completed_at='2026-12-02T08:05:00Z')
        frozen = self.label()
        self.snapshot('a', [dict(GAME, home_score=113)], fetched_at='2026-12-02T07:58:00Z',
                      capture_completed_at='2026-12-02T08:06:00Z')
        updated = self.label()
        self.assertEqual(frozen['score'], [110, 105])
        self.assertEqual(updated['score'], [113, 105])
        self.assertEqual(updated['source']['path'], 'season/a/season.json')
        self.assertEqual([v['score'] for v in updated['history']], [[110, 105], [113, 105]])
        self.assertEqual(self.label(), updated)

    def test_later_unconfirmed_observation_revokes_old_score(self):
        self.snapshot('z')
        self.snapshot('a', [dict(GAME, status='Postponed')], fetched_at='2026-12-03T08:00:00Z')
        label = self.label()
        self.assertIsNone(label['score'])
        self.assertEqual(label['reason'], 'not_final')

    def test_strict_final_status_and_positive_untied_integers(self):
        for patch in ({'status': None}, {'status': 'Final (unconfirmed)'}, {'status': '3rd Qtr'},
                      {'home_score': True}, {'away_score': '105'}, {'home_score': 110.5},
                      {'away_score': 0}, {'home_score': -1}, {'away_score': None}, {'home_score': 105}):
            with self.subTest(patch=patch):
                self.snapshot(games=[dict(GAME, **patch)])
                label = self.label()
                self.assertIsNone(label['score'])
                self.assertIn(label['reason'], ('not_final', 'invalid_final_score'))
        self.snapshot(games=[dict(GAME, status='Final/OT')])
        self.assertEqual(self.label()['score'], [110, 105])

    def test_two_provider_game_ids_are_not_score_revisions(self):
        self.snapshot()
        self.snapshot('b', [dict(GAME, id=987)], fetched_at='2026-12-03T08:00:00Z')
        self.assertEqual(self.label()['reason'], 'ambiguous_game')
        self.assertIsNone(self.label()['score'])

    def test_same_instant_conflict_is_not_resolved_by_path_or_game_order(self):
        self.snapshot('a')
        self.snapshot('b', [dict(GAME, away_score=107)], fetched_at='2026-12-02T03:00:00-05:00')
        self.assertIsNone(self.label()['score'])
        self.assertEqual(self.label()['reason'], 'ambiguous_observation')
        self.snapshot('b', [dict(GAME, away_score=107), GAME])
        self.assertEqual(self.label()['reason'], 'ambiguous_observation')

    def test_invalid_inputs_and_missing_sources_have_explicit_reasons(self):
        self.assertEqual(self.label()['reason'], 'no_matching_game')
        self.assertEqual(self.label(dict(CARD, commence_time='2026-12-02'))['reason'], 'invalid_card')
        path = self.snapshot()
        path.write_text('{', encoding='utf-8')
        self.assertEqual(self.label()['reason'], 'invalid_snapshot')
        self.snapshot(capture_completed_at='invalid')
        self.assertIsNone(self.label()['score'])
        self.assertEqual(self.label()['reason'], 'invalid_snapshot_time')
        self.snapshot(fetched_at=CARD['commence_time'])
        self.assertEqual(self.label()['reason'], 'not_after_tipoff')

    def test_distinct_events_cannot_claim_the_same_result(self):
        self.snapshot()
        cards = [dict(CARD, event_id='b'), dict(CARD, event_id='a')]
        results = freeze_labels(self.root, cards)
        self.assertEqual(list(results), ['a', 'b'])
        self.assertTrue(all(label['score'] is None and label['reason'] == 'ambiguous_card'
                            for label in results.values()))
        self.assertEqual(results, freeze_labels(self.root, list(reversed(cards))))

    def test_moved_provider_game_is_not_frozen_at_its_old_date(self):
        self.snapshot()
        self.snapshot('later', [dict(GAME, date='2026-12-02')], fetched_at='2026-12-03T08:00:00Z')
        self.assertIsNone(self.label()['score'])
        self.assertEqual(self.label()['reason'], 'ambiguous_game')

    def test_missing_score_in_old_batch_survives_arrival_then_archive_rotation(self):
        old = self.label()
        path = self.snapshot()
        new = self.label()
        path.unlink()
        self.assertEqual(self.label(), old)
        self.assertIsNone(json.loads(json.dumps(old))['score'])
        self.assertEqual(json.loads(json.dumps(new))['score'], [110, 105])

    def test_never_reads_other_sources_including_symlinked_snapshot(self):
        other = self.root / 'traces' / 'synthetic.json'
        other.parent.mkdir()
        other.write_text(json.dumps({'fetched_at': STAMP, 'games': [GAME]}), encoding='utf-8')
        self.assertIsNone(self.label()['score'])
        link = self.root / 'season' / 'linked' / 'season.json'
        link.parent.mkdir(parents=True)
        link.symlink_to(other)
        self.assertEqual(self.label()['reason'], 'invalid_snapshot')
        self.assertNotIn('sha256', self.label()['source'])

    def test_repeated_card_is_idempotent_but_conflicting_identity_is_not(self):
        self.snapshot()
        self.assertEqual(freeze_labels(self.root, [CARD, CARD]), {'event': self.label()})
        changed = dict(CARD, home='Third Team')
        self.assertEqual(freeze_labels(self.root, [changed, CARD])['event']['reason'], 'ambiguous_card')
        with self.assertRaises(ValueError):
            freeze_labels(self.root, [dict(CARD, event_id=None)])
