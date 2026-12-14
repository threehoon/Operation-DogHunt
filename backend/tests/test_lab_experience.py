import _isolation  # noqa: F401
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.core.config import Settings
from app.schemas.chat import ChatRequest
from app.services.chat import service
from app.services.memory.recall import RecallResult
from app.services.strategy_lab import experience, batch, research, review
from test_lab_research import row


class PublicationTests(unittest.TestCase):
    def setUp(self):
        # Synthetic dates exercise journal/release behavior. The proof tests
        # below substitute only the I/O boundary, keeping real digest checks.
        self.enterContext(patch.object(review, 'require_evidence'))
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / 'publication.json'
        self.db = Path(temp.name) / 'review.sqlite3'
        self.log = review.Journal(self.db)
        self.now = datetime.now(timezone.utc)
        start = self.now - timedelta(days=35)
        sample = review._reference(row(1, start.date().isoformat()))
        origin = review._hypothesis('total', 'test', '可能有偏差 <标签>', [sample], [], 0, '复测不改善则放弃')
        self.key = origin['id']
        self.log.append('propose', self.key, 'a', origin, now=start + timedelta(days=1))
        cases = [review._reference(row(i+2, (start + timedelta(days=2+i//10)).date().isoformat())) for i in range(120)]
        evidence = dict(hypothesis_id=self.key, market='total', protocol=research.PROTOCOL, result='supported',
                        mode='prospective', method='independent replay', result_ref='test', cases=cases, counterexamples=[])
        self.log.append('verify', self.key, 'b', evidence, human=True, now=self.now-timedelta(days=2))
        self.log.append('approve', self.key, 'c', dict(reason='isolated', verification_hash=batch.digest(evidence)),
                        human=True, now=self.now-timedelta(days=1))
        self.item = dict(hypothesis_id=self.key, book='fanduel', market='total', protocol=research.PROTOCOL,
                         expires_at=(self.now+timedelta(days=1)).isoformat(), approval_hash=batch.digest(self.log.active()[0]))

    def test_blank_paths_disable_all_research_inputs(self):
        for value in ('', '   '):
            fields = ('research_journal', 'research_publications', 'research_inputs', 'research_releases')
            settings = Settings(_env_file=None, **dict.fromkeys(fields, value))
            self.assertTrue(all(getattr(settings, field) is None for field in fields))

    def test_scope_and_unavailable(self):
        def get(**changes):
            return experience.published(self.db, self.file, **(dict(market='total', book='fanduel') | changes))
        self.assertFalse(get())
        self.assertFalse(self.file.exists())
        for item in [[], [self.item]*2, [{}], [dict(self.item, approval_hash='0'*64)], [dict(self.item, protocol='old')]]:
            self.file.write_text(json.dumps(item))
            self.assertFalse(get())
        self.file.write_text(json.dumps([self.item]))
        self.assertEqual(len(get()), 1)
        self.assertFalse(get(book='other'))
        self.assertFalse(get(market='spread'))
        self.assertFalse(get(now=self.now+timedelta(days=1)))
        self.assertFalse(get(now=self.now-timedelta(days=2)))
        self.db = self.file
        self.assertFalse(get())

    def test_chat_rechecks_without_copying_body(self):
        def turn(question='分析大小分', **overrides):
            request = ChatRequest(messages=[dict(role='user', content=question)],
                                  odds_selection=dict(bookmaker_key='fanduel', event_id='game'))
            settings = Settings(_env_file=None, research_journal=self.db, research_publications=self.file,
                                **(dict(memory_mode='on') | overrides))
            with patch.object(service, 'recall_memory', return_value=RecallResult()):
                return asyncio.run(service._chat_memory(request, settings))
        self.file.write_text(json.dumps([self.item]))
        for result in (turn(memory_mode='off'), turn('让分和总分'), turn('让分'), turn(memory_budget_chars=10)):
            self.assertFalse(result[0])
        block, marker, archive = turn()
        self.assertIn('&lt;标签&gt;', block)
        self.assertNotIn('偏差', marker + str(archive))
        self.assertEqual(archive['research_refs'][0]['hypothesis_id'], self.key)
        self.log.append('withdraw', self.key, 'c', {'reason': '测试撤回'}, human=True)
        self.assertFalse(turn()[0])


class EvidenceTests(unittest.TestCase):
    def test_cross_source_fixture_identity(self):
        game = review._reference(dict(row(15), home='Atlanta Hawks', away='Boston Celtics'))
        with self.assertRaisesRegex(ValueError, 'duplicate fixture'):
            review._fixtures([game, dict(game, home='ATL', away='BOS', game_id='x')])

    def test_loss_or_omitted_counterexample_blocks_rotation_trial(self):
        from app.services.strategy_lab import review_evidence
        sample = row(7)
        sample.update(locked_at=sample['as_of'], tip='2026-12-15T00:00:00Z', score_ref='2026-12-15T03:00:00Z')
        sample['markets']['total'].update(status='pass', reasons=['出场或轮换影响待核：缺少轮换'],
            board_at=sample['as_of'], quote_at=sample['as_of'], quote={'book':'fanduel',
            'outcomes':[dict(name=n, point=205, price=1.91) for n in ('Over', 'Under')]})
        data = dict(cases=[review._reference(sample)], market='total', settled_directions=1, counterexamples=[])
        with patch.object(review_evidence, '_verified_rows', return_value=[sample]):
            self.assertEqual(review_evidence._rotation(sample, 'total')['result'], 'loss')
            with self.assertRaisesRegex(ValueError, 'rotation trial'):
                review_evidence.proof(data, datetime(2027, 1, 1, tzinfo=timezone.utc), rotation=True)

    def test_real_digest_checked_at_verify_approve_and_use(self):
        from app.services.strategy_lab import review_evidence
        start = datetime(2026, 12, 14, tzinfo=timezone.utc)
        now = start + timedelta(days=30)
        rows = []
        for i in range(120):
            day = (start + timedelta(days=1+i//10)).date().isoformat()
            item = row(i+2, day)
            item.update(locked_at=item['as_of'], tip=day+'T23:30:00Z', score_ref=day+'T23:59:00Z')
            item['markets']['total'].update(quote={'book': 'fanduel'}, status='pass')
            rows.append(item)
        proposal = review._hypothesis('total', 'test', '待验证', [review._reference(row(1, '2026-12-10'))], [], 0, '复验')
        key = proposal['id']
        data = dict(hypothesis_id=key, market='total', protocol=research.PROTOCOL, result='supported',
                    mode='prospective', method='independent replay', cases=list(map(review._reference, rows)),
                    counterexamples=[], result_ref='placeholder')
        with TemporaryDirectory() as directory:
            journal = Path(directory) / 'review.db'
            release = Path(directory) / 'release.json'
            log = review.Journal(journal)
            log.append('propose', key, 'A', proposal, now=start)
            with patch.object(review_evidence, '_verified_rows', return_value=rows):
                with self.assertRaisesRegex(ValueError, 'changed'):
                    log.append('verify', key, 'B', data, human=True, now=now)
                data['result_ref'] = review_evidence.proof(data, now)
                log.append('verify', key, 'B', data, human=True, now=now)
                approval = dict(reason='verified', verification_hash=batch.digest(data))
                rows[0]['score'][0] += 1
                with self.assertRaisesRegex(ValueError, 'changed'):
                    log.append('approve', key, 'C', approval, human=True, now=now)
                rows[0]['score'][0] -= 1
                log.append('approve', key, 'C', approval, human=True, now=now)
                release.write_text(json.dumps([dict(hypothesis_id=key, book='fanduel', market='total',
                    protocol=research.PROTOCOL, expires_at=(now+timedelta(days=1)).isoformat(),
                    approval_hash=batch.digest(log.active()[0]))]))
                def read():
                    return experience.published(journal, release, market='total', book='fanduel', now=now)
                self.assertEqual(len(read()), 1)
                rows[1]['batch_id'] = 'b'*64
                self.assertEqual(read(), [])
                rows.clear()
                self.assertEqual(read(), [])
            log.append('withdraw', key, 'C', {'reason': 'source unavailable'}, now=now, human=True)
            self.assertFalse(log.active())
