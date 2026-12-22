import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
import collector as c
import prefetch as p
from test_v021 import source,h

DAY='2026-12-22'
NOW=datetime.fromisoformat('2026-12-23T01:17:00+09:00')
FEED=b'<rss><channel><item><title>Sample</title><link>https://example.org/test</link><pubDate>Tue, 22 Dec 2026 05:00:00 GMT</pubDate></item></channel></rss>'

class TestEarly(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.db=c.connect_db(self.root/'data/news.sqlite')
        self.addCleanup(self.db.close)
        self.sources=[dict(source(g,i),search_supplement=True) for g in c.GROUP_ORDER for i in range(12)]
        (self.root/'sources.json').write_text(json.dumps(dict(sources=self.sources)))
        c.NEWS_BLOCKED=False
        self.addCleanup(setattr,c,'NEWS_BLOCKED',False)
    def start(self,feed=FEED):
        with patch('collector.now_utc',return_value=NOW),patch('collector.request_data',return_value=feed) as req:
            info=p.run(DAY,self.root)
            self.assertEqual(req.call_count,32)
            self.assertEqual(p.run(DAY,self.root),'already_done')
            self.assertEqual(req.call_count,32)
            return info
    def reuse(self,now=NOW+timedelta(hours=2)):
        self.health=[h(s) for s in self.sources]
        self.rows=[]
        return p.reuse(self.db,DAY,now,self.sources,self.health,self.rows)
    def test_split_no_duplicate(self):
        self.start()
        self.assertEqual(self.reuse(),(32,32))
        self.assertEqual(len(self.rows),32)
        self.assertEqual({g:sum(x['group']==g for x in self.rows) for g in c.GROUP_ORDER},dict.fromkeys(c.GROUP_ORDER,8))
        with patch('collector.request_data',return_value=FEED) as req:
            self.assertEqual(c.search_pass(self.db,self.sources,self.health,self.rows,NOW.isoformat(),32,0),16)
        self.assertEqual(len(set(x['source_id'] for x in self.rows)),48)
    def test_stale_config(self):
        self.start()
        self.assertEqual(self.reuse(NOW+timedelta(hours=6)),(0,0))
        for s in self.sources:s['query']='changed'
        self.assertEqual(self.reuse(),(32,0))
    def test_no_publish_or_empty_confusion(self):
        self.start(b'<rss><channel/></rss>')
        self.assertEqual(self.reuse(),(32,32))
        self.assertEqual(sum(x.get('search_status')=='empty' for x in self.health),32)
        self.assertFalse((self.root/'data/latest/manifest.json').exists())
    def test_invalid(self):
        self.db.execute('INSERT INTO collector_state VALUES (?,?)',(p.KEY,'bad'))
        self.assertEqual(self.reuse(),(0,0))
    def test_cooldown(self):
        self.db.execute('INSERT INTO collector_state VALUES (?,?)',('news_retry_epoch',str(NOW.timestamp()+3600)))
        self.db.commit()
        with patch('collector.now_utc',return_value=NOW),patch('collector.request_data') as req:
            self.assertEqual(p.run(DAY,self.root),'cooldown')
            req.assert_not_called()
    def test_late(self):
        self.assertFalse(p.eligible(DAY,NOW+timedelta(hours=2)))
        self.assertFalse(p.eligible('2026-12-21',NOW))
    def test_failed_not_cached(self):
        self.assertEqual(self.start(b'bad')['completed'],0)
        self.assertEqual(self.reuse(),(32,0))
        self.assertTrue(all(x['search_needed'] for x in self.health))
