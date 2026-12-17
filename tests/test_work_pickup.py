from collections import defaultdict
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import work_pickup as pickup
import test_work_four_domains as fixtures
from work_four_domains import json_text, read_json

candidate = fixtures.candidate

DAY = date(2026, 12, 2)
CUTOFF = pickup.utc_clock(DAY, 5, 45)


def generation(scope='all', minute=0, sha='a', current=None, recovery=None):
    return {
        'scope': scope, 'sha': sha, 'published': CUTOFF + timedelta(minutes=minute),
        'collection_status': 'partial', 'generated_at_utc': '2026-12-02T20:00:00+00:00',
        'manifest_sha256': 'a' * 64,
        'index': {'path': 'data/archive/2026-12-02/work_four_domains/index.json', 'sha256': 'b' * 64},
        'current': current or {}, 'recovery': recovery or {},
    }


class SelectionTests(unittest.TestCase):
    def test_collection_publishes_verified_all_before_cron_and_keeps_it(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            groups = defaultdict(list)
            now = pickup.utc_clock(DAY, 5, 22)
            receipt = {'id': 47194612244, 'attempt': 1}
            all_data = generation('all', -24)
            pickup.publish(root, DAY, groups, 'early', now, receipt, snapshots=[all_data])
            path = root / 'data/work/pickup' / f'{DAY}.json'
            before = path.read_bytes()
            record = read_json(path)
            self.assertEqual((record['sha'], record['scope'], record['publication_run']),
                             (all_data['sha'], 'all', receipt))
            self.assertTrue(pickup.usable_record(record, DAY, now))
            core = generation('core', -1, 'core')
            with patch('work_pickup.history', return_value=[core]):
                pickup.publish(root, DAY, groups, 'pin', CUTOFF)
            self.assertEqual(path.read_bytes(), before)

    def test_daily_snapshot_does_not_freeze_rolling_recovery(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            snapshot = dict(generation('all', -24), daily_available=True)
            with patch('work_pickup.freeze_delta_input') as freeze:
                pickup.publish(root, DAY, {}, 'early', pickup.utc_clock(DAY, 5, 22),
                               {'id': 1, 'attempt': 1}, snapshots=[snapshot])
                freeze.assert_not_called()
            record = read_json(root / 'data/work/pickup' / f'{DAY}.json')
            self.assertEqual(record['recovery_policy'], 'manual_only')
            self.assertNotIn('late_index', record)

    def test_callback_repairs_missing_pin_once_and_defers_the_first_diff(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            groups = defaultdict(list, {DAY: [('a', ['1', '1'])]})
            now = pickup.utc_clock(DAY, 5, 22)
            receipt = {'id': 47195163211, 'attempt': 1}
            with patch('work_pickup.history', return_value=[generation('all', -24)]), \
                    patch('work_pickup.refresh_deltas') as delta, \
                    patch('work_pickup.completed_step', return_value=now):
                pickup.publish_completed_collection(root, DAY, groups, now, receipt)
                delta.assert_not_called()
                path = root / 'data/work/pickup' / f'{DAY}.json'
                before = path.read_bytes()
                self.assertEqual(read_json(path)['publication_run'], receipt)
                pickup.publish_completed_collection(root, DAY, groups, now, receipt)
                delta.assert_called_once()
                self.assertEqual(path.read_bytes(), before)

    def test_early_rejects_core_post_cutoff_future_and_unpublished_data(self):
        self.assertIsNone(pickup.pickup_record(DAY, [generation('core', -12)], CUTOFF, early=True))
        self.assertIsNone(pickup.pickup_record(DAY, [generation('all', 1)], CUTOFF + timedelta(minutes=2), early=True))
        self.assertIsNone(pickup.pickup_record(DAY, [generation('all', -1)], CUTOFF - timedelta(minutes=2), early=True))
        self.assertIsNone(pickup.pickup_record(DAY, [generation('all', -1)], pickup.utc_clock(DAY, 6, 0), early=True))
        with TemporaryDirectory() as td:
            root = Path(td)
            pickup.publish(root, DAY, {}, 'early', CUTOFF, snapshots=[generation('core', -1)])
            self.assertFalse((root / 'data/work/pickup' / f'{DAY}.json').exists())

    def test_early_verification_crossing_0600_leaves_web_fallback_uniform(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            work_start = pickup.utc_clock(DAY, 6, 0)
            pickup.publish(root, DAY, {}, 'early', work_start - timedelta(seconds=1),
                           clock=lambda: work_start, snapshots=[generation('all', -1)])
            self.assertFalse((root / 'data/work/pickup' / f'{DAY}.json').exists())

    def test_all_wins_even_when_core_is_newer_and_partial_is_usable(self):
        chosen = pickup.pickup_record(DAY, [generation('all', -7), generation('core', -1, 'b')], CUTOFF)
        self.assertEqual((chosen['scope'], chosen['sha'], chosen['collection_status']), ('all', 'a', 'partial'))
        self.assertTrue(pickup.usable_record(chosen, DAY, CUTOFF + timedelta(minutes=1)))

    def test_delayed_all_falls_back_to_core_or_web(self):
        core = generation('core', -1, 'b')
        all_late = generation('all', 1)
        for snapshots, scope, fallback in (([all_late, core], 'core', 'core'), ([all_late], 'none', 'web')):
            with self.subTest(scope=scope):
                record = pickup.pickup_record(DAY, snapshots, CUTOFF + timedelta(minutes=10))
                self.assertEqual((record['scope'], record['fallback']), (scope, fallback))
        self.assertEqual(pickup.select([generation('retry', -1)], CUTOFF), None)

    def test_delayed_or_missing_pin_has_same_fallback(self):
        record = pickup.pickup_record(DAY, [generation('all', -1)], CUTOFF)
        self.assertFalse(pickup.usable_record(record, DAY, None))
        self.assertFalse(pickup.usable_record(record, DAY, pickup.utc_clock(DAY, 6, 0)))
        self.assertFalse(pickup.usable_record(record, DAY + timedelta(days=1), CUTOFF))
        self.assertEqual(pickup.pickup_record(DAY, [generation()], pickup.utc_clock(DAY, 6, 0))['scope'], 'none')
        with self.assertRaises(ValueError):
            pickup.pickup_record(DAY, [generation()], CUTOFF - timedelta(seconds=1))

    def test_late_or_retried_writers_cannot_replace_a_pin(self):
        with TemporaryDirectory() as td, patch('work_pickup.history', return_value=[generation('core', -1)]) as history:
            root = Path(td)
            groups = defaultdict(list)
            pickup.publish(root, DAY, groups, 'pin', CUTOFF)
            file = root / 'data/work/pickup' / f'{DAY}.json'
            before = file.read_bytes()
            history.return_value = [generation('all', -1, 'b')]
            pickup.publish(root, DAY, groups, 'pin', CUTOFF + timedelta(minutes=1))
            self.assertEqual(file.read_bytes(), before)
            self.assertEqual(history.call_count, 1)

    def test_utc_slots_keep_jst_target_after_midnight_queue_delay(self):
        for cron, actual in (
            ('17 18 * * *', '2026-12-02T18:17:00Z'),
            ('27 20 * * *', '2026-12-02T20:27:00Z'),
            ('45 20 * * *', '2026-12-03T15:01:00Z'),
            ('18 21 * * *', '2026-12-02T21:18:00Z'),
        ):
            self.assertEqual(pickup.scheduled_target(pickup.utc(actual), cron), DAY)
        self.assertEqual(pickup.scheduled_target(pickup.utc('2026-12-03T20:45:00Z'), '45 20 * * *'),
                         DAY + timedelta(days=1))

    def test_git_publication_rejects_a_competing_writer(self):
        def git(root, *args, check=True):
            return subprocess.run(['git', '-C', str(root), *args], check=check, capture_output=True)

        with TemporaryDirectory() as td, patch('work_pickup.history', return_value=[generation('core', -1)]):
            root = Path(td)
            git(root, 'init', '--bare', '--initial-branch=work-reference', 'remote')
            git(root, 'clone', 'remote', 'first')
            first, second = root / 'first', root / 'second'

            def commit(repo, message):
                git(repo, 'add', '-A')
                git(repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-m', message)

            (first / 'README').write_text('reference\n', encoding='utf-8')
            commit(first, 'Seed')
            git(first, 'push', 'origin', 'HEAD')
            git(root, 'clone', 'remote', 'second')
            for order, repo in enumerate((first, second)):
                pickup.publish(repo, DAY, defaultdict(list), 'pin', CUTOFF + timedelta(seconds=order))
                commit(repo, 'Pin')
            git(first, 'push', 'origin', 'HEAD')
            self.assertNotEqual(git(second, 'push', 'origin', 'HEAD', check=False).returncode, 0)


class IntegrityTests(unittest.TestCase):
    def test_verify_real_renderer_and_reject_wrong_day_and_bytes(self):
        fixture = fixtures.PublicationTests(methodName='test_index_hashes_rows_and_legacy_compatibility')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        origin = date.fromisoformat(fixture.state['target_date_jst'])
        fixture.state['generated_at_utc'] = pickup.utc_clock(origin, 4, 0).isoformat()
        fixture.state.update(scope='all', catalog_sources=len(fixture.sources), overall_status='partial')
        fixture.write(fixture.report / 'coverage.json', {'generated_at_utc': fixture.state['generated_at_utc'], 'sources': []})
        entry = fixture.publish()
        manifest = dict(fixture.state, work_four_domains=entry, collector_version='0.5')
        files = {'data/latest/manifest.json': json_text(manifest).encode()}
        folder = pickup.archive_path(str(origin))
        files.update({f'{folder}/{path.name}': path.read_bytes() for path in fixture.out.iterdir()})
        published = pickup.utc_clock(origin, 4, 5)
        result = pickup.verify_snapshot(files.__getitem__, origin, published)
        self.assertEqual(result['scope'], 'all')
        self.assertTrue(result['daily_available'])
        with self.assertRaisesRegex(ValueError, 'Target day'):
            pickup.verify_snapshot(files.__getitem__, origin + timedelta(days=1), published)
        original_daily = files[f'{folder}/ai_daily.md']
        files[f'{folder}/ai_daily.md'] += b'broken'
        with self.assertRaisesRegex(ValueError, 'integrity'):
            pickup.verify_snapshot(files.__getitem__, origin, published)
        files[f'{folder}/ai_daily.md'] = original_daily
        # Pre-v0.5 snapshots remain valid and use current, not daily.
        index = json.loads(files[f'{folder}/index.json'])
        for sections in index['groups'].values():
            sections.pop('daily')
        index_text = json_text(index)
        files[f'{folder}/index.json'] = index_text.encode()
        manifest['work_four_domains']['index'] = pickup.file_info(f'{folder}/index.json', index_text)
        files['data/latest/manifest.json'] = json_text(manifest).encode()
        with self.assertRaisesRegex(ValueError, 'Missing daily'):
            pickup.verify_snapshot(files.__getitem__, origin, published)
        manifest['collector_version'] = '0.4'
        files['data/latest/manifest.json'] = json_text(manifest).encode()
        result = pickup.verify_snapshot(files.__getitem__, origin, published)
        self.assertEqual(result['scope'], 'all')
        self.assertFalse(result['daily_available'])
        files[f'{folder}/ai.md'] += b'broken'
        with self.assertRaisesRegex(ValueError, 'integrity'):
            pickup.verify_snapshot(files.__getitem__, origin, published)


def entry(row):
    return {'candidate': row, 'lane': 'direct', 'topic': 'models',
            'audit_reason': None, 'legacy_group': 'pc_ai'}


class DeltaTests(unittest.TestCase):
    def test_new_vs_updated_vs_metadata_changes_and_no_repeat(self):
        before = candidate('Model announcement', 'ai', id='old', url='https://example.com/a', description='Model A')
        unchanged = dict(before, date_quality='article_metadata')
        update = dict(before, description='Model A gains a new feature')
        fresh = candidate('A new model', 'ai', id='new', url='https://example.com/b')
        known = set()
        start = {'ai': [entry(before)]}
        self.assertEqual(list(pickup.make_deltas(start, generation(current={'ai': [entry(unchanged)]}), known)), [])
        rows = {'ai': [entry(update), entry(fresh)]}
        later = generation(current=rows)
        events = list(pickup.make_deltas(start, later, known))
        self.assertEqual([event['change_kind'] for event in events], ['possible_new_fact', 'new_candidate'])
        self.assertEqual(events[0]['previous_candidate'], before)
        self.assertTrue(all(event['delivery_status'] == 'unverified' for event in events))
        self.assertEqual(list(pickup.make_deltas(start, later, known, events)), [])
        next_generation = generation(current={'ai': [entry(dict(fresh, description='Adds image input'))]})
        change = list(pickup.make_deltas(start, next_generation, known, events))
        self.assertEqual(change[0]['change_kind'], 'possible_new_fact')
        self.assertEqual(change[0]['previous_candidate']['id'], 'new')

    def test_alias_change_without_new_content_does_not_repeat(self):
        before = candidate('Model A - Example', 'ai', id='old', url='https://news.google.com/x',
                           publisher='Example', link_role='discovery_link', description='Model A Example')
        current = dict(before, id='resolved', title='Model A', url='https://example.com/a',
                       link_role='source_article', description='', discovery_url=before['url'])
        after = generation(current={'ai': [entry(current)]})
        self.assertEqual(list(pickup.make_deltas({'ai': [entry(before)]}, after, set())), [])

    def test_delta_ledger_and_next_day_pack_skip_ordinary_recovery_duplicate(self):
        candidate_row = candidate('New model', 'ai', id='one', url='https://example.com/1', date_jst=str(DAY))
        later = generation('core', 30, 'later', current={'ai': [entry(candidate_row)]})
        with TemporaryDirectory() as td, patch('work_pickup.history', return_value=[later]) as history:
            root = Path(td)
            grouped = defaultdict(list)
            pickup.publish(root, DAY, grouped, 'pin', pickup.utc_clock(DAY, 6, 3))
            pickup.publish(root, DAY, grouped, 'delta', CUTOFF)
            ledger = root / 'data/work/late' / f'{DAY}.json'
            self.assertEqual(len(read_json(ledger)['events']), 1)
            # Simulate the receipt filter on the repeated workflow event.
            history.side_effect = lambda lines, earliest, excluded: [] if 'later' in excluded else [later]
            pickup.publish(root, DAY, grouped, 'delta', CUTOFF)
            self.assertEqual(len(read_json(ledger)['events']), 1)
            tomorrow = DAY + timedelta(days=1)
            selection = generation(recovery={'ai': [entry(candidate_row)]})
            meta = pickup.freeze_delta_input(root, tomorrow, selection, CUTOFF + timedelta(days=1))
            output = root / meta['path']
            self.assertEqual(read_json(output)['groups']['ai']['candidate_count'], 0)
            self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), meta['sha256'])
            pickup.freeze_delta_input(root, tomorrow, None, CUTOFF + timedelta(days=1))
            self.assertEqual(read_json(output)['groups']['ai']['candidate_count'], 1)


if __name__ == '__main__':
    unittest.main()
