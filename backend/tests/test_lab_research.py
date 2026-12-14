"""Regression checks for pregame strategy candidates and the approval workflow."""
import _isolation  # noqa: F401
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.services.odds.team_stats import TEAMS
from app.services.strategy_lab import batch, research, review, v3

AS_OF = '2026-12-14T23:00:00Z'
TIP = '2026-12-15T00:00:00Z'
HOME = 'Boston Celtics'
AWAY = 'Los Angeles Lakers'


def source():
    teams = {name: dict(games=18, pace=100, off_rating=110, def_rating=110, efg_pct=54, opp_efg_pct=54)
             for name in TEAMS}
    teams[HOME].update(pace=90, off_rating=120)
    teams[AWAY].update(pace=110, def_rating=115)
    return dict(team_stats=dict(fetched_at='2026-12-14T20:00:00Z', season=2027, teams=teams))


def row(number, day='2026-12-14', cohort='train', mode='prospective'):
    return dict(game_id=str(number), day=day, home=f'{HOME} {number}', away=AWAY, cohort=cohort, mode=mode,
                score=[110, 100], base=dict(home_points=110.0, away_points=100.0), factors={}, groups={}, missing={},
                batch_id='a'*64, as_of=day + 'T23:00:00Z',
                markets={'total': dict(V2=200.0, market=205.0), 'spread': dict(V2=6.0, market=8.0)})


class FeaturesTests(unittest.TestCase):
    def test_odds_do_not_change_score_and_future_stats_do_not_count(self):
        inputs = source()
        params = HOME, AWAY, research.instant(AS_OF), research.instant(TIP), {}
        before = v3.features(inputs, *params)
        self.assertAlmostEqual(before['base']['possessions'], 99)
        self.assertAlmostEqual(before['base']['home_points'], 99 * 1.2 * 115 / before['base']['league_rating'])
        self.assertIn('shooting', before['factors'])
        self.assertIn('paint', before['missing'])
        inputs['odds'] = {'total': 400, 'spread': 100}
        self.assertEqual(v3.features(inputs, *params), before)
        inputs['team_stats']['fetched_at'] = '2026-12-15T01:00:00Z'
        self.assertIsNone(v3.features(inputs, *params)['base'])

    def test_pregame_rotation_is_supported_and_actual_minutes_are_rejected(self):
        inputs = source()
        inputs['injuries'] = dict(fetched_at='2026-12-14T20:00:00Z',
                                  teams={HOME: [{'player_id': '0', 'status': 'Out'}], AWAY: []})

        def players(values, starters):
            return [dict(player_id=str(i), starter=i in starters, expected_min=m,
                         reference_min=40, off_impact=float(i), def_impact=0)
                    for i, m in enumerate(values)]

        rotation = dict(source='source', version='r1', available_at=AS_OF, injury_version='inj1',
                        lineup_status='projected', teams={HOME: players([0, 48, 48, 48, 48, 48], range(1, 6)),
                                                         AWAY: players([40]*6, range(5))})
        params = HOME, AWAY, research.instant(AS_OF), research.instant(TIP), {'injuries': 'inj1'}
        state = v3.features(inputs, *params, dict(rotation=rotation))
        self.assertIn('rotation', state['factors'])
        self.assertEqual(state['groups']['lineup_status'], 'projected')
        rotation['teams'][HOME][0]['actual_minutes'] = 0
        setting = dict(source='published schedule', version='c1', available_at='2026-12-15T01:00:00Z',
                       neutral=True, competition='cup')
        state = v3.features(inputs, *params, dict(rotation=rotation, setting=setting))
        self.assertNotIn('rotation', state['factors'])
        self.assertNotIn('cup', state['factors'])


class ResearchTests(unittest.TestCase):
    def test_spread_uses_signed_threshold_and_correct_side_on_a_push(self):
        options = [dict(name=HOME, point=-9, price=1.9), dict(name=AWAY, point=9, price=1.9)]
        board = dict(book='fanduel', outcomes=options)
        game = dict(home=HOME, away=AWAY, score=[109, 100], markets={'spread': dict(quote=board)})
        for number, side, points in ((10, HOME, -9), (8, AWAY, 9)):
            outcome = research._shadow_quote(game, 'spread', number)
            self.assertEqual((outcome['side'], outcome['point'], outcome['result']), (side, points, 'push'))
        options[0]['point'], options[1]['point'] = 4, -4
        self.assertEqual(research._shadow_quote(game, 'spread', -8)['side'], AWAY)
        options[0]['point'] = options[1]['point'] = 0
        self.assertIsNone(research._shadow_quote(game, 'spread', 0)['side'])
        board['book'] = 'other'
        self.assertIsNone(research._shadow_quote(game, 'spread', 10))

    def test_diagnostic_fixtures_never_fit_or_adopt(self):
        rows = [row(1, cohort='diagnostic', mode='diagnostic')]
        with self.assertRaises(ValueError):
            research.fit(rows, (), 'total')
        report = research.run(rows, 'total')
        self.assertEqual(report['status'], 'insufficient_evidence')
        self.assertEqual(report['diagnostic']['shared'], 1)
        self.assertIsNone(report['holdout'])

    def test_holdout_needs_frozen_selection_and_started_after_freeze(self):
        validation = [row(i, f'2027-01-{18+i:02d}', 'validate') for i in range(5)]
        holdout = [row(i+10, f'2027-02-{10+i:02d}', 'holdout') for i in range(5)]
        train = [row(i+20, f'2026-12-{14+i:02d}') for i in range(3)]
        limits = dict(train=3, validate=3, holdout=3)
        with patch.dict(research.MIN_GAMES, limits), patch.dict(research.MIN_DAYS, limits):
            self.assertIsNone(research.run(validation, 'total')['candidate'])
            missing = [*train[:-1], dict(train[-1], markets={})]
            self.assertFalse(research.run(missing + validation, 'total')['training']['A']['ready'])
            validation = train + validation
            pre = research.run(validation + holdout, 'total')
            self.assertEqual(pre['rows'], validation)
            self.assertEqual(pre['candidate'], 'A')
            self.assertIsNone(pre['holdout'])
            frozen = json.loads(json.dumps(dict(pre['selection_to_freeze'], locked_at='2027-02-08T06:00:00Z')))
            post = research.run(validation + holdout, 'total', frozen,
                                now=datetime(2027, 3, 9, tzinfo=timezone.utc))
            self.assertEqual(post['status'], 'candidate_for_manual_review')
            self.assertEqual(post['holdout']['interval'], dict(n=5, inside=5))
            with self.assertRaisesRegex(ValueError, 'does not match'):
                research.run(validation + holdout, 'total', dict(frozen, development_hash='bad'))

    def test_unmodified_protocol_with_complete_synthetic_seasons(self):
        def fixtures(phase, count, per_day, offset):
            start = date.fromisoformat(research.PHASES[phase][0])
            return [row(i + offset, (start + timedelta(days=i // per_day)).isoformat(), phase)
                    for i in range(count)]

        training = fixtures('train', 120, 10, 0)
        validation = fixtures('validate', 80, 8, 200)
        held = fixtures('holdout', 120, 10, 400)
        completed = datetime(2027, 3, 8, 12, tzinfo=timezone.utc)
        frozen_at = '2027-02-08T06:00:00Z'
        for market in ('total', 'spread'):
            with self.subTest(market=market):
                chosen = research.run(training + validation, market)['selection_to_freeze']
                frozen = dict(chosen, locked_at=frozen_at)
                before = research.run(training + validation + held, market, frozen,
                                      now=datetime(2027, 3, 8, 4, tzinfo=timezone.utc))
                self.assertIsNone(before['holdout'])  # Still March 7 in New York.
                self.assertEqual(len(before['rows']), 200)
                extra = [dict(r, markets={}) for r in fixtures('holdout', 31, 10, 700)]
                both = training + validation + held + extra
                short = research.run(both, market, frozen, now=completed)
                self.assertEqual(short['status'], 'insufficient_evidence')  # 120 / 151
                at_limit = research.run(both[:-1], market, frozen, now=completed)
                self.assertEqual(at_limit['status'], 'candidate_for_manual_review')  # 120 / 150
                self.assertEqual(at_limit['retain'], 'V2')
                held_early = [dict(held[0], as_of=frozen_at), *held[1:]]
                with self.assertRaisesRegex(ValueError, 'precedes'):
                    research.run(training + validation + held_early, market, frozen, now=completed)
                late_dev = [dict(training[0], score_ref=frozen_at), *training[1:], *validation]
                late = research.run(late_dev, market)['selection_to_freeze']
                with self.assertRaisesRegex(ValueError, 'unavailable'):
                    research.run(late_dev + held, market, dict(late, locked_at=frozen_at), now=completed)

    def test_factor_fit_uses_only_training(self):
        sample = row(0)
        sample['factors']['rest'] = (1, 0)
        self.assertIsNone(research.fit([sample], ('rest',), 'total'))
        with patch.dict(research.MIN_GAMES, train=1), patch.dict(research.MIN_DAYS, train=1):
            result = research.fit([sample], ('rest',), 'total')
            self.assertEqual(result['training_games'], 1)
            self.assertAlmostEqual(research.predict(sample, 'total', result), 210)
            with self.assertRaises(ValueError):
                research.fit([dict(sample, cohort='validate')], ('rest',), 'total')


class ReviewTests(unittest.TestCase):
    def test_unlocked_game_never_counts_as_rotation_coverage(self):
        for timestamp in (None, AS_OF):
            missed = dict(row(2), as_of=timestamp, markets={}, missing={'A': 'no_valid_primary_lock'})
            draft = review.draft(research.run([row(1), missed], 'total'))
            for hypothesis in draft['hypotheses']:
                self.assertEqual((hypothesis['unavailable'], hypothesis['sample_n']), (1, 1))
                self.assertEqual([r['game_id'] for r in hypothesis['counterexamples']], ['1'])

    def test_read_only_status_never_bootstraps_or_trusts_orphaned_approval(self):
        import sqlite3
        from contextlib import closing
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'review.sqlite3'
            with self.assertRaisesRegex(ValueError, 'unavailable'):
                review.read_status(path)
            self.assertFalse(path.exists())
            journal = review.Journal(path)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('INSERT INTO review_events VALUES(NULL,?,?,?,?,?)',
                           ('no-review', 'approve', 'leader', AS_OF, '{}'))
            with self.assertRaisesRegex(ValueError, 'transition'):
                journal.active()

    def test_proposal_bridge_never_creates_a_database_and_deduplicates(self):
        from concurrent.futures import ThreadPoolExecutor
        sample = row(1, day='2026-12-10', cohort='diagnostic', mode='diagnostic')
        proposal = review.draft(research.run([sample], 'total'))['hypotheses'][0]
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'review #1.sqlite3'
            def submit(_):
                return review.Journal.propose_existing(path, proposal['id'], 'operator', proposal)
            with self.assertRaisesRegex(ValueError, 'unavailable'):
                submit(1)
            self.assertFalse(path.exists())
            journal = review.Journal(path)
            with ThreadPoolExecutor(2) as pool:
                self.assertEqual(sorted(pool.map(submit, range(2))), [False, True])
            self.assertEqual([r['action'] for r in journal.events()], ['propose'])
            with self.assertRaisesRegex(ValueError, 'does not match'):
                review.Journal.propose_existing(path, proposal['id'], 'operator', dict(proposal, statement='changed'))

    def test_even_rehashed_incomplete_proposals_fail_closed(self):
        sample = row(1, day='2026-12-10', cohort='diagnostic', mode='diagnostic')
        proposal = review.draft(research.run([sample], 'total'))['hypotheses'][0]
        with TemporaryDirectory() as directory:
            journal = review.Journal(Path(directory) / 'review.sqlite3')
            time = datetime(2026, 12, 13, tzinfo=timezone.utc)
            original = review._reference(sample)
            for patch_data in ({'sample_n': True}, {'sample_n': 2}, {'unavailable': -1}, {'key': ' '},
                               {'refutation': ''}, {'statement': False}, {'status': 'approved'},
                               {'counterexamples': [dict(original, home=AWAY.lower())]},
                               {'counterexamples': [dict(original, as_of=AS_OF)]}):
                material = {k: v for k, v in proposal.items() if k != 'id'} | patch_data
                key = batch.digest(material)
                with self.subTest(patch=patch_data), self.assertRaises(ValueError):
                    journal.append('propose', key, 'author', dict(material, id=key), now=time)
            self.assertEqual(journal.events(), [])

    def test_corrupt_verification_blocks_approval_even_with_matching_hash(self):
        import sqlite3
        from contextlib import closing
        origin = row(1, day='2026-12-10', cohort='diagnostic', mode='diagnostic')
        proposal = review.draft(research.run([origin], 'total'))['hypotheses'][0]
        at = datetime(2026, 12, 13, tzinfo=timezone.utc)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'audit.sqlite3'
            journal = review.Journal(path)
            journal.append('propose', proposal['id'], 'author', proposal, now=at)
            corrupt = dict(hypothesis_id=proposal['id'], market='total', protocol=research.PROTOCOL,
                           result='supported', mode='prospective', cases=[], counterexamples=[],
                           method='invalid', result_ref='missing')
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('INSERT INTO review_events VALUES(NULL,?,?,?,?,?)',
                           (proposal['id'], 'verify', 'reviewer', at.isoformat(), json.dumps(corrupt)))
            with self.assertRaisesRegex(ValueError, 'insufficient independent'):
                journal.append('approve', proposal['id'], 'operator',
                               dict(reason='checked', verification_hash=batch.digest(corrupt)), human=True, now=at)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM review_events').fetchone()[0], 2)

    def test_separate_reviewer_approval_and_withdrawal(self):
        self.enterContext(patch.object(review, 'require_evidence'))
        origin = row(1, day='2026-12-10', cohort='diagnostic', mode='diagnostic')
        draft = review.draft(research.run([origin], 'total'))
        proposal = draft['hypotheses'][0]
        hypothesis = proposal['id']
        verified_at = datetime(2027, 5, 1, tzinfo=timezone.utc)
        days = [date(2027, 1, 1) + timedelta(days=i//10) for i in range(120)]
        cases = [review._reference(row(i+2, day.isoformat())) for i, day in enumerate(days)]
        evidence = dict(hypothesis_id=hypothesis, market='total', protocol=research.PROTOCOL, result='supported',
                        mode='prospective', method='fixed independent resample', result_ref='evidence/report.json',
                        cases=cases, counterexamples=cases[:3])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'review.sqlite3'
            journal = review.Journal(path)
            journal.append('propose', hypothesis, 'author', proposal, now=datetime(2026, 12, 13, tzinfo=timezone.utc))
            repeated = dict(evidence, cases=cases + proposal['support'] + proposal['counterexamples'])
            with self.assertRaisesRegex(ValueError, 'repeats'):
                journal.append('verify', hypothesis, 'reviewer', repeated, human=True, now=verified_at)
            with self.assertRaisesRegex(ValueError, 'separate reviewer'):
                journal.append('verify', hypothesis, 'author', evidence, human=True, now=verified_at)
            for invalid in [dict(method=None), dict(result_ref=False)]:
                with self.assertRaisesRegex(ValueError, 'document support'):
                    journal.append('verify', hypothesis, 'reviewer', {**evidence, **invalid}, human=True, now=verified_at)
            manual = dict(proposal, key='forecast_unknown')
            registered = datetime(2026, 12, 13, tzinfo=timezone.utc)
            for flag in (None, 0, 'false'):
                with self.assertRaisesRegex(ValueError, 'classify rotation_veto'):
                    review._check_validation(manual, dict(evidence, rotation_veto=flag), registered)
            review._check_validation(manual, dict(evidence, rotation_veto=False), registered)
            review._check_validation(manual, dict(evidence, rotation_veto=True, settled_directions=40), registered)
            with self.assertRaisesRegex(ValueError, 'directional trials'):
                review._check_validation(manual, dict(evidence, rotation_veto=True, settled_directions=39), registered)
            for n in [39, 121, 40.5, True]:
                with self.assertRaisesRegex(ValueError, 'directional trials'):
                    review._check_validation(dict(proposal, key='rotation_veto'), dict(evidence, settled_directions=n),
                                             datetime(2026, 12, 13, tzinfo=timezone.utc))
            for day in ('2027-05-01', '2026-12-01'):
                # At verification it is still April 30 in New York.
                invalid_cases = [*cases[:-1], dict(cases[-1], day=day)]
                with self.assertRaisesRegex(ValueError, 'game day'):
                    journal.append('verify', hypothesis, 'reviewer', dict(evidence, cases=invalid_cases),
                                   human=True, now=verified_at)
            cases[-1] = dict(cases[-1], as_of='2027-01-11T23:00:00Z')  # Prior ET day is valid.
            journal.append('verify', hypothesis, 'reviewer', evidence, human=True, now=verified_at)
            with self.assertRaisesRegex(ValueError, 'reason'):
                journal.append('approve', hypothesis, 'leader', dict(reason=True, verification_hash=batch.digest(evidence)),
                               human=True, now=verified_at)
            approval = dict(reason='verified after new fixtures', verification_hash=batch.digest(evidence))
            with self.assertRaises(ValueError):
                journal.append('approve', hypothesis, 'leader', approval, now=verified_at)
            journal.append('approve', hypothesis, 'leader', approval, human=True, now=verified_at)
            self.assertEqual(len(review.Journal(path).active()), 1)
            self.assertEqual(len(review.read_status(path, hypothesis)['active']), 1)
            self.assertEqual(review.read_status(path, 'absent'), dict(events=[], active=[]))
            journal.append('withdraw', hypothesis, 'leader', dict(reason='source corrected'), human=True, now=verified_at)
            self.assertFalse(review.read_status(path, hypothesis)['active'])
            self.assertEqual(review.Journal(path).active(), [])
            self.assertEqual([r['action'] for r in journal.events()], ['propose', 'verify', 'approve', 'withdraw'])
