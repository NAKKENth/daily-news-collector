from datetime import date, timedelta
import json
from pathlib import Path
import unittest

import test_work_four_domains as fixtures
from test_work_prepare import entry
from work_four_domains import COMPACT, DOMAINS, json_text, prepared_rows
import work_pickup as pickup


class CompactTests(unittest.TestCase):
    def test_verified_pickup_and_corrupted_part(self):
        f = fixtures.PublicationTests('test_index_hashes_rows_and_legacy_compatibility')
        f.setUp()
        self.addCleanup(f.doCleanups)
        day = date.fromisoformat(f.state['target_date_jst'])
        now = pickup.utc_clock(day, 4, 5)
        f.state.update(generated_at_utc=pickup.utc_clock(day, 4, 0).isoformat(),
                       scope='all', catalog_sources=len(f.sources), overall_status='partial',
                       collector_version=COMPACT)
        f.write(f.report/'coverage.json', {'generated_at_utc': f.state['generated_at_utc'], 'sources': []})
        manifest = dict(f.state, work_four_domains=f.publish())
        folder = pickup.archive_path(str(day))
        files = {'data/latest/manifest.json': json_text(manifest).encode()}
        files.update({f'{folder}/{p.name}': p.read_bytes() for p in f.out.iterdir()})
        snapshot = dict(pickup.verify_snapshot(files.__getitem__, day, now), sha='a'*40, published=now)
        pickup.publish(f.root, day, {}, 'early', now, {'id':1,'attempt':1}, snapshots=[snapshot])
        record = pickup.read_json(f.root / f'data/work/pickup/{day}.json')
        delivery = record['delivery']
        self.assertEqual(delivery['recovery_date_jst'], str(day-timedelta(days=1)))
        self.assertEqual(set(delivery['carry']), set(DOMAINS))
        self.assertEqual(set(delivery['groups']), set(DOMAINS))
        for parts in delivery['groups'].values():
            for part in parts:
                content = files[folder+'/'+part['path']].decode()
                self.assertEqual(pickup.digest(content), part['sha256'])
                self.assertIn('収集補完対象', content)
        part = delivery['carry']['ai'][0]
        path = f.root / Path(record['carryover_index']['path']).parent / part['path']
        path.write_text('bad')
        with self.assertRaises(ValueError):
            pickup.carry_routes(f.root, record, day)
        files[folder+'/'+delivery['groups']['ai'][0]['path']] += b'x'
        with self.assertRaises(ValueError):
            pickup.verify_snapshot(files.__getitem__, day, now)

    def test_compact_preserves_original_and_missing_time(self):
        url = 'https://example.com/release?id=2'
        rows = [entry('C0001', 'New firmware announced', publisher='Example'),
                entry('C0002', 'New version', publisher='Example', url=url,
                      link_role='original', date_quality='observed_change',
                      published_utc=None, date_jst=None)]
        args = ('games_mobile_audio', rows, 't', '2026-12-17', {})
        previous, stats = prepared_rows(*args)
        compact, other = prepared_rows(*args, compact=True)
        self.assertEqual(other, stats)
        for value in ['C0001 New firmware announced', 'C0002 New version', url, '索10:00', '観測日時不明']:
            self.assertIn(value, compact)
        self.assertIn('discovery_index', previous)
