import gzip
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import collector
import state_maintenance as m


class Maintenance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = collector.connect_db(self.root/'news.sqlite')
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO listing_seen VALUES ('x','url','2026-01-01')")
        for i, (day,seen) in enumerate([('01','01'), ('19','19'), ('20','20'), ('21','21'), ('01','29'), (None,'01')]):
            self.db.execute('INSERT INTO articles(id,date_jst,last_seen_utc,first_seen_utc,title) VALUES (?,?,?,?,?)',
                         (str(i),day and '2026-12-'+day,'2026-12-'+seen,'2026-12-'+seen,'テスト\n"'))
        for d in ('01','02','03','29'):
            self.db.execute("INSERT INTO runs(run_time_utc,scope) VALUES (?, 'all')",('2026-12-'+d,))
        self.db.commit()

    def test_roundtrip_and_idempotence(self):
        with patch.object(m,'PART',130):
            stats=m.maintain(self.root,'2026-12-29')
        self.assertEqual(stats['archived_rows'],dict(articles=3,runs=3))
        rows=[]
        for part in (self.root/'history').rglob('articles-*.gz'):
            raw=gzip.decompress(part.read_bytes())
            self.assertIn(hashlib.sha256(raw).hexdigest(),part.name)
            keys,*items=map(json.loads,raw.splitlines())
            rows.extend(dict(zip(keys,r)) for r in items)
        self.assertEqual(sorted(r['id'] for r in rows),['0','1','5'])
        self.assertTrue(all(r['title']=='テスト\n"' for r in rows))
        self.assertEqual(self.db.execute('SELECT count(*) FROM listing_seen').fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT value FROM collector_state WHERE key='rotation_offset'").fetchone()[0],'3')
        self.assertEqual(sum(m.maintain(self.root,'2026-12-29')['archived_rows'].values()),0)

    def test_failed_readback_rolls_back(self):
        with patch('state_maintenance.gzip.decompress',return_value=b'bad'):
            with self.assertRaises(ValueError):
                m.maintain(self.root,'2026-12-29')
        self.assertEqual(self.db.execute('SELECT count(*) FROM articles').fetchone()[0],6)
