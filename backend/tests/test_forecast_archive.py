"""Local-only tests with temporary FK-enforcing SQLite. PostgreSQL concurrency runs separately."""

import _isolation  # noqa: F401
import unittest
from datetime import UTC, datetime, timedelta

from unittest.mock import patch

from sqlalchemy import select
from test_memory_store import temp_database

from app.db.session import session_scope
from app.models.forecast import Game, GameAlias, GameRevision
from app.services.forecast import archive
from app.services.wager_games import eastern_day
from app.services.wagers import WagerError

START = datetime(2026, 6, 6, 4, 30, tzinfo=UTC)  # 00:30 EDT; fixed UTC-5 would be yesterday.


def resolve(session, source='odds', key='a', start=START, **changes):
    fields = dict(home_team='BOS', away_team='LAL', game_date=eastern_day(start or START), commence_time=start)
    return archive.resolve_game(session, source=source, source_id=key, **{**fields, **changes})


def chat_data(request_id='chat'):
    captured = START - timedelta(minutes=30)
    prices = [dict(selection='Boston Celtics', point=-2.5, price=1.91),
              dict(selection='Los Angeles Lakers', point=2.5, price=1.92)]
    books = [dict(key='offline', markets=[dict(key='spreads', updated_at=captured.isoformat(), outcomes=prices)])]
    event = dict(id='a', home_team='Boston Celtics', away_team='Los Angeles Lakers',
                 commence_time=START.isoformat(), bookmakers=books)
    card = dict(event_id='a', version='match_analysis_v2', spread=dict(status='lean', side='Boston Celtics',
                point=-2.5, book='offline', confidence='低', estimate=4.2, basis=['rest']), missing=['total'])
    payload = dict(events=[event], selection=dict(event_id='a', bookmaker_key='offline'),
                   analysis={'a': card}, fetched_at=captured.isoformat(), stale=False)
    return dict(request_id=request_id, payload=payload, started_at=captured, ended_at=captured + timedelta(seconds=20),
                summary={'sources': {'odds': {'fetched_at': captured.isoformat()}, 'history_files': 3}},
                model='offline', reply='让分：观望', outcome='done')


def tracks(run):
    return {row['engine']: row for row in run['predictions'] if row['market'] == 'spread'}


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        self.enterContext(patch.object(archive, 'transaction', session_scope))

    def test_persistent_replay_and_only_public_evidence(self):
        data = dict(request_id='same', started_at=START - timedelta(hours=1), ended_at=START,
                    outcome='done', model='offline', reply='仅解释', kind='explanation',
                    summary={'prompt_versions': ['v1'], 'session': {'id': 'chat-0001'}, 'memory_ids': ['private']},
                    payload={'instructions': 'private', 'analysis': {}, 'events': [], 'fetched_at': START.isoformat(),
                             'market_signals': {'value': 87, 'headers': {'authorization': 'private'}}})
        self.assertIsNone(archive.get_run('same'))
        first = archive.archive_chat(**data)
        self.assertNotIn('private', str(first))
        self.assertEqual(first['versions']['prompt_versions'], ['v1'])
        self.assertEqual(first['session_id'], 'chat-0001')
        self.assertEqual(first['snapshot']['market_signals'], {'value': 87})
        self.assertEqual(archive.archive_chat(**data), first)
        data['payload']['market_signals']['value'] = 88
        with self.assertRaises(WagerError) as error:
            archive.archive_chat(**data)
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(archive.get_run('same'), first)
        with self.assertRaises(WagerError):
            archive.archive_chat(**dict(data, started_at=START.replace(tzinfo=None)))

    def test_public_veto_survives_replay_and_reschedule(self):
        data = chat_data()
        first = archive.archive_chat(**data)
        self.assertEqual(archive.archive_chat(**data), first)
        rows = tracks(first)
        self.assertEqual(first['versions']['cards']['a'], 'match_analysis_v2')
        self.assertEqual(rows['program']['side'], 'home')
        self.assertEqual(rows['program']['decision'], 'lean')
        self.assertEqual(rows['program']['line'], '-2.5')
        self.assertEqual(rows['program']['estimate'], '4.2')
        self.assertEqual(rows['model']['decision'], 'pass')
        self.assertIsNone(rows['model']['side'])
        self.assertIsNone(rows['model']['line'])
        self.assertTrue(all(row['eligible'] for row in rows.values()))
        self.assertEqual(first['snapshot']['events'][0]['bookmakers'][0]['markets'][0]['outcomes'][1]['price'], 1.92)
        new = chat_data('new')
        new['payload']['events'][0]['commence_time'] = (START + timedelta(days=1)).isoformat()
        new['payload']['fetched_at'] = new['ended_at'].isoformat()
        self.assertEqual(tracks(archive.archive_chat(**new))['program']['game_revision'], 2)
        self.assertEqual(archive.archive_chat(**data), first)
        self.assertEqual(archive.get_run('chat'), first)

    def test_structured_decisions_not_card_copy(self):
        judgment = dict(event_id='a', market='spread', decision='recommend', side='away', line=2.5,
                        confidence='中', probability=None, basis=['客队'])
        data = dict(chat_data(), reply='让分：推荐客队+2.5')
        rows = tracks(archive.archive_chat(**data, judgments=[judgment]))
        self.assertEqual((rows['model']['side'], rows['model']['decision']), ('away', 'recommend'))
        self.assertEqual(rows['program']['side'], 'home')
        self.assertTrue(rows['model']['eligible'])
        for index, decisions in enumerate([[], [judgment, judgment], [dict(judgment, side='over')],
                                            [dict(judgment, line=None)], [dict(judgment, decision='unrecognized')]]):
            run = archive.archive_chat(**chat_data(f'unknown-{index}'), judgments=decisions)
            item = tracks(run)['model']
            self.assertEqual(item['decision'], 'unrecognized')
            self.assertFalse(item['eligible'])
            self.assertIsNone(item['side'])
        mismatch = archive.archive_chat(**dict(data, request_id='mismatch'), judgments=[dict(judgment, line=3)])
        self.assertEqual(tracks(mismatch)['model']['exclusion'], 'line_mismatch')

    def test_late_or_incomplete_evidence_cannot_become_pregame(self):
        for reason in ('explanation', 'hypothetical', 'other', 'incomplete', 'postgame', 'late_source', 'stale_snapshot'):
            data = chat_data(reason)
            if reason == 'incomplete':
                data.update(outcome='disconnected')
            elif reason == 'postgame':
                data.update(ended_at=START)
            elif reason == 'late_source':
                data['payload']['analysis']['a']['factors'] = [{'fetched_at': START.isoformat()}]
            elif reason == 'stale_snapshot':
                data['payload']['stale'] = True
            else:
                data.update(kind=reason)
            run = archive.archive_chat(**data)
            self.assertEqual({row['exclusion'] for row in run['predictions']}, {reason})
            if reason == 'incomplete':
                self.assertEqual(run['reply'], '')
                self.assertEqual(tracks(run)['model']['decision'], 'unrecognized')

    def test_unusable_quotes_do_not_score(self):
        for kind in ('old', 'missing_stamp', 'missing_price', 'too_slow'):
            data = chat_data(kind)
            quote = data['payload']['events'][0]['bookmakers'][0]['markets'][0]
            if kind == 'old':
                quote['updated_at'] = (data['started_at'] - timedelta(hours=1)).isoformat()
            elif kind == 'missing_stamp':
                quote['updated_at'] = None
            elif kind == 'missing_price':
                quote['outcomes'][1]['price'] = None
            else:
                data['ended_at'] += timedelta(minutes=16)
            data.update(reply='让分：推荐客队 +2.5', judgments=[dict(
                event_id='a', market='spread', decision='recommend', side='away', line=2.5)])
            self.assertFalse(tracks(archive.archive_chat(**data))['model']['eligible'], kind)

    def test_bad_second_game_rolls_back_entire_run(self):
        data = chat_data()
        data['payload']['events'] *= 2
        with self.assertRaises(WagerError):
            archive.archive_chat(**data)
        self.assertIsNone(archive.get_run('chat'))
        with session_scope() as session:
            self.assertIsNone(session.scalar(select(Game)))

    def test_three_sources_and_schedule_revisions(self):
        with session_scope() as session:
            first = resolve(session, 'manual', 'trade-1', None)
            current = resolve(session, 'odds', 'a')
            bdl = resolve(session, 'bdl', '42')
            self.assertEqual((first.game_id, 2), (bdl.game_id, bdl.revision))
            self.assertEqual(current.game_id, first.game_id)
            self.assertEqual(current.game_date.isoformat(), '2026-06-06')
            self.assertIsNone(first.commence_time)
            changed = resolve(session, start=START + timedelta(days=1), allow_reschedule=True, observed_at=START)
            self.assertEqual(changed.revision, 3)
            with self.assertRaises(WagerError):
                resolve(session, allow_reschedule=True, observed_at=START - timedelta(hours=1))
        with session_scope() as session:
            self.assertEqual(session.get(Game, first.game_id).current_revision, 3)
            self.assertEqual(session.get(GameRevision, (first.game_id, 2)).commence_time, START)
            aliases = session.scalars(select(GameAlias).filter_by(game_id=first.game_id)).all()
            self.assertEqual({a.source for a in aliases}, {'odds', 'bdl', 'manual'})

    def test_schedule_bounds_first_chat_before_odds_tip(self):
        data = chat_data()
        tip = START - timedelta(minutes=10)
        schedule = dict(provider='BALLDONTLIE', dates=['2026-06-06'], fetched_at=data['started_at'].isoformat(),
                        games=[dict(date='2026-06-06', home='Boston Celtics', away='Los Angeles Lakers',
                                    status=tip.isoformat(), id=42)])
        with patch.object(archive, 'load_schedule', return_value=schedule):
            run = archive.archive_chat(**dict(data, ended_at=tip))
            self.assertEqual(tracks(run)['model']['exclusion'], 'postgame')
            schedule['games'] *= 2
            with self.assertRaises(WagerError):
                archive.archive_chat(**dict(data, request_id='other'))

    def test_offset_keeps_earlier_canonical_time_in_either_order(self):
        later = START + timedelta(minutes=10)
        with session_scope() as session:
            early = resolve(session, 'bdl', '42')
            odds = resolve(session, start=later)
            self.assertEqual(early, odds)
            self.assertEqual(resolve(session, start=later, allow_reschedule=True).commence_time, START)
            with self.assertRaises(WagerError):
                resolve(session, start=later + timedelta(seconds=1), allow_reschedule=True)
            old = resolve(session, 'odds', 'b', later+timedelta(days=1))
            current = resolve(session, 'bdl', '43', START+timedelta(days=1))
            self.assertEqual(current.game_id, old.game_id)
            self.assertLess(current.commence_time, old.commence_time)

    def test_ambiguous_game_and_conflicting_identity_do_not_attach(self):
        with session_scope() as session:
            one = resolve(session)
            two = resolve(session, key='b', start=START + timedelta(hours=2))
            self.assertNotEqual(one.game_id, two.game_id)
            for fields in [dict(source='manual', key='m', start=None), dict(key='c'),
                           dict(home_team='MIA', allow_reschedule=True), dict(start=START + timedelta(hours=1)),
                           dict(game_date=START.date() - timedelta(days=1))]:
                with self.subTest(fields=fields), self.assertRaises(WagerError):
                    resolve(session, **fields)
            self.assertEqual(len(session.scalars(select(GameAlias)).all()), 2)
            self.assertEqual(resolve(session, 'bdl', '43', two.commence_time).game_id, two.game_id)
