import json
from datetime import date
from io import BytesIO
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch,MagicMock
from zipfile import ZipFile

import collector as c
import direct_routes as dr
import news_observe as obs
import news_health as health
import recovery_audit as audit
from test_collector import SOURCE, MOCK_RSS, T

DAY=date(2026,12,30)
SOURCES={s['id']:s for s in json.loads(Path('sources.json').read_text())['sources']}


class Discovery(unittest.TestCase):
    def test_navigation_and_baseline(self):
        html=b'<nav><a href="/pages/trimui-brick">Brick</a><a href="/support">Support</a></nav>'
        def page(body):
            return dr.page(SOURCES[dr.TRIM],T,dr.HOME,lambda *a,**kw:(body,dr.HOME))
        rows=page(html)
        self.assertEqual(len(rows),1)
        with tempfile.TemporaryDirectory() as tmp:
            db=c.connect_db(Path(tmp)/'x.sqlite')
            self.addCleanup(db.close)
            self.assertFalse(c.process_listings(db,rows,[],T))
            rows=page(html+b'<a href="/pages/trimui-smart-pro">Smart Pro</a>')
            found=c.process_listings(db,rows,[],T)
            self.assertEqual([x['title'] for x in found],['Smart Pro'])
            self.assertIsNone(found[0]['date_jst'])

    def test_sitemap_separate_baseline(self):
        xml=b'<urlset><url><loc>https://trimui.com/pages/trimui-brick</loc></url></urlset>'
        rows=dr.sitemap(SOURCES[dr.TRIM],T,lambda *a,**kw:(xml,dr.SITEMAP))
        self.assertEqual(rows[0]['listing_endpoint'],dr.SITEMAP)

    def test_only_sony_announcements(self):
        html=b'<a href="/CorporateCruise/Press/261201/01/">New Headphones</a><a href="/news/">more</a>'
        rows=dr.page(SOURCES[dr.SONY],T,dr.SONY_JP,lambda *a,**kw:(html,dr.SONY_JP))
        self.assertEqual(len(rows),1)
        self.assertIsNone(rows[0]['published_utc'])

    def test_steam_community_announcements_only(self):
        item=dict(gid='1234',date=1800000000,title='New patch',feedname='steam_community_announcements')
        body=json.dumps(dict(appnews=dict(appid=2399420,newsitems=[item,dict(item,feedname='review')])))
        rows=dr.steam(SOURCES[dr.STEAM],T,lambda *a,**kw:(body,dr.STEAM_API))
        self.assertEqual(len(rows),1)
        self.assertTrue(rows[0]['url'].endswith('/2399420/view/1234'))

    def test_no_credit_for_alternative_publisher(self):
        src=SOURCES['audio-headfonics']
        raw=MOCK_RSS.replace(b'example.org',b'www.headphonesty.com').replace(b'New product',b'New IEM')
        with patch('collector.request_data',side_effect=RuntimeError('403')),patch(
                'collector.fetch',return_value=(raw,dr.BACKUPS[src['id']][2])):
            rows,h=c.collect_one(src,T,'',True)
        self.assertFalse(h['direct_methods'])
        self.assertTrue(h['search_needed'])
        self.assertEqual(rows[0]['source'],'Headphonesty')
        self.assertEqual(h['status'],'failed')
        self.assertEqual(obs.coverage([h])['working'],0)

    def test_old_backup_does_not_demote_search(self):
        src=SOURCES['audio-headfonics']
        raw=MOCK_RSS.replace(b'example.org',b'www.headphonesty.com').replace(b'New product',b'New IEM')
        with patch('collector.request_data',side_effect=RuntimeError('403')),patch(
                'collector.fetch',return_value=(raw,dr.BACKUPS[src['id']][2])):
            rows,h=c.collect_one(src,'2026-12-31T00:00:00Z','',True)
        self.assertEqual(rows,[])
        self.assertEqual(h['alternate_items'],0)
        self.assertEqual(obs.rank(src,h,(0,0,1),{}),0)
        self.assertEqual(obs.rank(src,dict(h,alternate_items=2,alternate_target_items=0),(0,0,1),{}),0)

    def test_actual_direct_feed_reduces_search(self):
        sid='motorsport-planetf1'
        raw=MOCK_RSS.replace(b'example.org',b'www.planetf1.com')
        with patch('collector.fetch',return_value=(raw,dr.FEEDS[sid])):
            rows,h=c.collect_one(SOURCES[sid],T,'',True)
        self.assertFalse(h['search_needed'])
        self.assertIn('official_feed',h['direct_methods'])


class Measurement(unittest.TestCase):
    def test_priorities(self):
        src=[dict(SOURCE,id=k,tier='extra') for k in ('slow','audio-headfonics','good','audio-sony-audio','extra')]
        seq=c.search_order(src,{'audio-headfonics':(2,1,1)},0,{'slow':dict(direct_methods=['rss'])},
                           {'good':dict(unique=5,attempts=4,priority=1)})
        self.assertEqual([x['id'] for x in seq],['audio-sony-audio','audio-headfonics','good','extra','slow'])

    def test_window_and_deferral(self):
        row=dict(attempts=1,working=0,ms=200,hits=2,duplicates=1,unique=1,priority=1)
        data=[('2026-12-01',{'s':row}),('2026-12-24',{'s':row}),('2026-12-30',{'s':row}),
              ('2026-12-30',{'s':dict(attempts=0,working=0,deferred=1)})]
        week=obs.aggregate(data,DAY,7)['s']
        self.assertEqual((week['attempts'],week['avg_ms'],week['duplicate_pct'],week['consecutive_errors']),(2,200,50,2))
        self.assertEqual(obs.aggregate(data,DAY,30)['s']['unique'],3)
        self.assertEqual(obs.local_day('2026-12-29T15:00:00Z'),DAY)

    def test_cached_shared_parked_and_retention(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        health=[dict(source_id=s,status='ok',direct_ms=40) for s in 'ab']
        rows=[dict(id=k,source_id='a') for k in '1234']+[dict(id='2',source_id='b')]
        pack={'g':[dict(candidate_id=k,lane='priority',candidate={'id':k}) for k in '1234']}
        idx={'groups':{'g':{'daily':{'parked':{'4':'other'}}}}}
        def run(stamp):
            return obs.record(db,stamp,health,rows,pack,idx,{'3'},[])
        run('2026-11-30T01:00:00Z')
        w=run('2026-12-30T01:00:00Z')['30d']
        self.assertEqual((w['a']['unique'],w['b']['unique'],w['a']['priority']),(1,0,1))
        self.assertEqual(db.execute('SELECT count(*) FROM source_metrics').fetchone()[0],1)

    def test_malformed_metrics_do_not_block_discovery(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE source_metrics(stamp TEXT PRIMARY KEY, day TEXT, counts TEXT)')
        db.execute("INSERT INTO source_metrics VALUES ('x','2026-12-30','{')")
        with patch('builtins.print') as warning:
            self.assertEqual(obs.history(db,DAY),[])
            warning.assert_called_once()

    def test_timing(self):
        t=obs.Timing()
        _,h=obs.timed_collect(lambda s:([],{}),dict(kind='github_releases'))
        t.mark('parallel')
        self.assertIn('github',t.report([h])['parallel_worker_ms'])
        self.assertGreaterEqual(t.report([])['wall_ms'],0)


class Dispatch(unittest.TestCase):
    def setUp(self):
        self.env=dict(GITHUB_RUN_ID='11',GITHUB_RUN_ATTEMPT='2',REQUESTED_SCOPE='supplement',
                      TARGET_JST=str(DAY),FETCH_RESULT='success',PUBLISH_RESULT='success',
                      PUBLICATION_DECISION='promoted',PUBLICATION_VALIDATION_MS='220.50')
        self.stats=dict(pass_kind='incremental',target_date_jst=str(DAY),measurements={'ai':{'new_priority':2}})
        self.run=dict(id=11,attempt=2,trigger='workflow_dispatch',supplement=True,rescue=False,
                      created_jst='2026-12-31T05:10:00+09:00',state='success')

    def test_attempt_bound_receipt(self):
        data=audit.finalize(self.stats,self.env)
        self.assertEqual(data['receipt']['publication_validation_ms'],220.5)
        buf=BytesIO()
        with ZipFile(buf,'w') as z:
            z.writestr(audit.QUALITY,json.dumps(data))
        with patch('recovery_audit.api',return_value={'artifacts':[dict(name='recovery-11-2',expired=False,id=4)]}), \
             patch('recovery_audit.download',return_value=buf.getvalue()):
            d=audit.audit([self.run],DAY)[0]
            self.assertEqual((d['publication'],d['new_priority_total'],d['minutes_to_0600_at_request']),('promoted',2,50))
            with self.assertRaises(ValueError):
                audit.read_receipt(11,2,DAY,'rescue')
            with self.assertRaises(LookupError):
                audit.read_receipt(11,1,DAY,'supplement')

    def test_unavailable_never_implies_skipped(self):
        with patch('recovery_audit.api',side_effect=RuntimeError('do not log')):
            d=audit.audit([self.run],DAY)[0]
        self.assertEqual(d['evidence'],'unknown')
        self.assertNotIn('action',d)
        self.assertNotIn('do not log',str(d))

    def test_skip_republish_and_hidden_failure(self):
        for wake,action in [('skip','skip'),('publish','republish')]:
            d=audit.finalize({},dict(self.env,REQUESTED_SCOPE='rescue',WAKE_ACTION=wake,FETCH_RESULT='skipped'))['receipt']
            self.assertEqual(d['action'],action)
            self.assertIsNone(d['new_priority_total'])
        d=audit.finalize(self.stats,dict(self.env,PUBLISH_RESULT='failure'))['receipt']
        self.assertEqual(d['publication'],'failure')
        q=[]
        audit.summarize([dict(d,status='success')]*2,q)
        self.assertEqual(q[0]['level'],'critical')

    def test_schedule_not_dispatch(self):
        row=dict(id=1,created_at='2026-12-30T16:17:00Z',display_title='news / rescue / '+str(DAY),
                 status='queued',event='schedule')
        self.assertFalse(health.timing([row],DAY,audit.utc_clock(DAY,2,0))[0]['rescue'])

    def test_signed_url_receives_no_token(self):
        first,second=MagicMock(),MagicMock()
        first.__enter__.return_value.status_code=302
        first.__enter__.return_value.headers={'Location':'https://test.blob.core.windows.net/data'}
        second.__enter__.return_value.status_code=200
        second.__enter__.return_value.iter_content.return_value=[b'archive']
        with patch.dict(os.environ,GITHUB_TOKEN='test'),patch('recovery_audit.requests.get',side_effect=[first,second]) as get:
            self.assertEqual(audit.download(4),b'archive')
            self.assertNotIn('headers',get.call_args.kwargs)
