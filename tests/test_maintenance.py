import gzip
import hashlib
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import collector
import state_maintenance as m

TODAY = date(2026,12,30)
DAY = date(2026,12,29)


class Maintenance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root/'data'
        self.db = collector.connect_db(self.data/'news.sqlite')
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO listing_seen VALUES ('x','url','2026-01-01')")
        for name,day,stamp in [
            ('old','2026-12-19','2026-12-01'), ('keep','2026-12-20','2026-12-01'),
            ('undatedOld',None,'2026-12-19T14:59:59Z'), ('undatedKeep',None,'2026-12-19T15:00:00Z')]:
            self.db.execute("""INSERT INTO articles(id,date_jst,last_seen_utc,first_seen_utc)
                                VALUES (?,?,'2026-12-29',?)""",(name,day,stamp))
        self.db.execute('CREATE TABLE archive_seen(day TEXT,identity TEXT)')
        self.db.executemany('INSERT INTO archive_seen VALUES (?,?)',[('2026-12-19','x'),('2026-12-20','y')])
        for ts in ('2026-11-30T14:59:59Z','2026-11-30T15:00:00Z','2026-12-29T21:00:00Z'):
            self.db.execute("INSERT INTO runs(run_time_utc,scope) VALUES (?, 'all')",(ts,))
        self.db.commit()

    def maintain(self):
        return m.maintain(self.data,str(DAY),today=TODAY)

    def write(self,path,content=b'abc'):
        target = self.data/path
        target.parent.mkdir(exist_ok=True,parents=True)
        target.write_bytes(content)
        return target

    def legacy(self,table,lines):
        raw = b''.join(json.dumps(line).encode()+b'\n' for line in lines)
        return self.write('history/2026-12-29/'+table+'-'+hashlib.sha256(raw).hexdigest()+'.jsonl.gz',
                          gzip.compress(raw))

    def test_dates_utc_and_jst_idempotent(self):
        stats = self.maintain()
        self.assertEqual(stats['deleted_rows'],dict(articles=2,runs=1,archive_seen=1))
        self.assertEqual([r[0] for r in self.db.execute('SELECT id FROM articles ORDER BY id')],['keep','undatedKeep'])
        self.assertEqual(stats['retained_count_and_oldest']['runs'],(2,'2026-12-01'))
        self.assertEqual(self.db.execute('SELECT count(*) FROM listing_seen').fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT value FROM collector_state WHERE key='rotation_offset'").fetchone()[0],'1')
        self.assertEqual(sum(self.maintain()['deleted_rows'].values()),0)
        self.assertFalse((self.data/'history').exists())

    def test_migration_keeps_only_live_logs_and_rotation(self):
        runs = self.legacy('runs',[m.RUN_COLUMNS]+[[stamp,'core',0,0,0,0,0,'[]'] for stamp in
                                                 ('2026-11-30T13:00:00Z','2026-12-12T01:00:00Z')])
        articles = self.legacy('articles',[['id'],['old']])
        self.assertEqual(self.maintain()['restored_runs'],1)
        self.assertFalse(runs.exists() or articles.exists())
        self.assertEqual(self.db.execute('SELECT count(*) FROM runs').fetchone()[0],3)
        self.assertIsNone(self.db.execute("SELECT value FROM collector_state WHERE key='rotation_offset'").fetchone())
        self.assertEqual(self.maintain()['restored_runs'],0)

    def test_bad_archive_preserves_db_and_files(self):
        bad = self.write('history/2026-12-29/runs-'+'0'*64+'.jsonl.gz',gzip.compress(b'wrong'))
        old = self.write('archive/2026-12-19/index.json')
        with self.assertRaises(ValueError):
            self.maintain()
        self.assertEqual(self.db.execute('SELECT count(*) FROM articles').fetchone()[0],4)
        self.assertTrue(bad.exists() and old.exists())

    def test_files_safeguards(self):
        drop = [self.write(path) for path in ('archive/2026-12-19/work_four_domains/ai.md',
                'work/inputs/2026-12-19/one_day/index.json','work/late/2026-12-19.json',
                'work/pickup/2026-12-19.json')]
        keep = [self.write(path) for path in ('archive/2026-12-20/index.json','work/late/2026-12-20.json',
                'work/inputs/2026-12-20/one_day/index.json','work/pickup/2026-12-20.json',
                'latest/index.json','archive/2026-02-30/index.json','archive/2026-12-19/notes.txt',
                'history/2026-12-29/unknown.gz','archive/2026-12-19/user/test.md')]
        (self.data/'archive/2026-12-01').symlink_to(self.data/'latest',target_is_directory=True)
        self.maintain()
        with patch.object(m,'today_jst',return_value=TODAY):
            m.clean_reference(self.root,DAY)
        self.assertTrue(all(p.exists() for p in keep))
        self.assertFalse(any(p.exists() for p in drop))

    def test_year_boundary_and_future_guard(self):
        self.assertEqual(m.article_start(date(2027,1,1)),date(2026,12,23))
        with self.assertRaises(ValueError):
            m.maintain(self.data,str(TODAY),today=TODAY)
