"""Regression cases from the first morning after the year boundary."""
from datetime import date
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import collector as c
import focus
import news_health as health
import news_observe as obs
import recovery_audit as audit
import recovery_plan as rp
import work_pickup as w
from test_work_prepare import entry


DAY = date(2026, 12, 31)
TITLE = 'Lando Norris appointed MBE in New Year Honours list for services to motorsport and charity'


class Promotion(unittest.TestCase):
    def setUp(self):
        self.index = entry('idx', TITLE+' - Formula 1', source='Formula 1 Official',
                           publisher='Formula 1', topic='F1', date_jst=str(DAY),
                           description=TITLE+' Formula 1')['candidate']
        self.original = dict(self.index, title=TITLE, id='direct', link_role='source_article',
                             publisher='Formula 1 Official',
                             timestamp_basis='article_published', url='https://www.formula1.com/story')
        self.old = self.pack([self.original, self.index], 'failed')

    def pack(self, rows, status='ok'):
        domains = {g: [] for g in w.DOMAINS}
        domains['motorsport'] = [dict(candidate=x) for x in rows]
        return dict(current=domains,source_health=[dict(source_id='test',status=status)])

    def test_only_index_duplicate_reconciled(self):
        check={}
        self.assertTrue(w.improves(self.old,self.pack([self.original]),check))
        self.assertEqual((check['reconciled'],check['missing_count']),(1,0))
        self.assertFalse(w.improves(self.old,self.pack([self.original],'failed'),check))
        self.assertEqual(check['reason'],'no_gain')

    def test_do_not_infer_same_story_across_source_day_or_fact(self):
        for change in [dict(source='Someone else'),dict(date_jst='2026-12-30'),
                       dict(title=TITLE+' II'),dict(link_role='source_article'),
                       dict(description='Additional dated details'),
                       dict(publisher='Other',title=TITLE,description=''),
                       dict(url='https://example.com/story')]:
            old=self.pack([self.original,dict(self.index,**change)],'failed')
            check={}
            self.assertFalse(w.improves(old,self.pack([self.original]),check),change)
            self.assertEqual(check['missing'],[dict(group='motorsport',id='idx',
                                                   day=change.get('date_jst',str(DAY)))])
            self.assertNotIn(TITLE,json.dumps(check))

    def test_actual_loss_and_ambiguous_match_block_all_groups(self):
        extra=dict(self.original,id='second',url='https://www.formula1.com/second')
        self.assertFalse(w.improves(self.old,self.pack([self.index])))
        self.assertFalse(w.improves(self.old,self.pack([self.original,extra])))
        old=self.pack([self.original,self.index],'failed')
        old['current']['ai']=[dict(candidate=dict(self.original,id='other'))]
        check={}
        self.assertFalse(w.improves(old,self.pack([self.original]),check))
        self.assertEqual(check['reason'],'dated_article_loss')
        self.assertEqual(check['missing'][0]['group'],'ai')

    def test_receipt_has_bounded_diagnostic_and_gap_counts(self):
        rows=[dict(self.original,id=str(i),url='https://example.com/'+str(i)) for i in range(20)]
        check={}
        self.assertFalse(w.improves(self.pack(rows),self.pack([]),check))
        self.assertEqual((check['missing_count'],len(check['missing'])),(20,12))
        stats=dict(target_date_jst=str(DAY),pass_kind='incremental',promotion_check=check,
                   recheck={'urgent':0,'pending':1})
        r=audit.finalize(stats,dict(GITHUB_RUN_ID='1',GITHUB_RUN_ATTEMPT='2',
                                    FETCH_RESULT='success',PUBLISH_RESULT='success'))['receipt']
        self.assertEqual(r['promotion_check'],check)
        self.assertEqual(r['remaining']['pending'],1)


class Delays(unittest.TestCase):
    def setUp(self):
        self.sources=[dict(id='feed',kind='rss',tier='core'),dict(id='other',kind='rss')]
        self.m=dict(target_date_jst=str(DAY),generated_at_utc=w.utc_clock(DAY,1,17).isoformat(),
                    source_health=[dict(source_id=s['id'],status='ok') for s in self.sources])

    def test_morning_does_not_repeat_periodic_scan(self):
        for cron,h,m in [('47 15 * * *',6,35),('17 18 * * *',8,41),
                         ('27 20 * * *',10,28),('18 21 * * *',10,54)]:
            now=w.utc_clock(DAY,h,m)
            self.assertTrue(rp.late_morning_slot(cron,DAY,now))
            self.assertFalse(rp.plan(self.m,self.sources,now,gaps_only=True))
        self.assertFalse(rp.late_morning_slot('17 0,6,12 * * *',DAY,now))
        self.assertEqual(rp.plan(self.m,self.sources,now),{'feed','other'})
        self.assertFalse(rp.late_morning_slot('47 15 * * *',DAY,w.utc_clock(DAY,5,10)))

    def test_failed_search_still_retried(self):
        now=w.utc_clock(DAY,6,35)
        self.m['source_health'][0].update(direct_methods=['rss'],search_status='deferred_budget')
        self.assertEqual(rp.plan(self.m,self.sources,now,gaps_only=True),{'feed'})
        self.assertTrue(rp.retry_routes(self.m,self.sources,now,gaps_only=True)[0]['_search_only'])

    def test_alternate_source_keeps_own_search_ahead_of_working_direct_feeds(self):
        s=dict(id='audio-headfonics')
        self.assertLess(obs.rank(s,dict(alternate_target_items=1),(0,0,1),{}),
                        obs.rank(s,dict(direct_methods=['rss']),(0,0,1),{}))

    def test_audit_separates_collection_from_publication(self):
        old=dict(self.m,scope='all',recheck={'urgent':1,'pending':6})
        new=dict(old,generated_at_utc=w.utc_clock(DAY,4,17).isoformat(),
                 recheck={'urgent':0,'pending':0})
        with patch('news_health.git',return_value=b'f'*40),patch(
              'news_health.commit_file',return_value=json.dumps(new).encode()),patch(
              'news_health.verify_snapshot') as verify:
            r=health.compare_latest(DAY,old,w.utc_clock(DAY,6,5))
            verify.assert_called_once()
            self.assertEqual(r['status'],'verified')
            self.assertEqual(r['remaining']['pending'],0)
            self.assertEqual(health.collection_state(old)['remaining']['pending'],6)
            self.assertEqual(health.compare_latest(date(2027,1,1),old,w.utc_clock(DAY,6,5))['status'],
                             'different_day_or_scope')
            verify.assert_called_once()


class Content(unittest.TestCase):
    def test_device_search_hints_and_version_compatibility(self):
        for name,route in [('Wireless Headphone - Shenzhen Audio - shenzhenaudio','park'),
                           ('In-ear Headphone - Shenzhen Audio - shenzhenaudio','park'),
                           ('Galaxy A35 wired headphones not working after August update','extra'),
                           ('Galaxy Buds 3 get a new software update','extra'),
                           ('Galaxy Buds 3 get a new software update with LE Audio','main'),
                           ('Galaxy Buds 3 get a new software update to fix critical regression','main'),
                           ('Wireless headphones launch at $99','main')]:
            e=entry('C1',name,publisher='shenzhenaudio',topic='wired')
            for policy in ('focus1','focus2',focus.POLICY):
                self.assertEqual(focus.classify('games_mobile_audio',e,policy=policy)[0],
                                 route if policy==focus.POLICY else 'main',(policy,name))

    def test_age_label_without_limit_change(self):
        with tempfile.TemporaryDirectory() as folder:
            db=c.connect_db(Path(folder)/'test.db')
            try:
                url='https://example.org/help'
                s=dict(id='s',label='Help',group='pc_ai',role='official',topic='ai',
                       monitor_pages=[dict(url=url,label='Plan',selector='article')])
                def page(age,limit):
                    return ('<article><span>Updated '+age+' hours ago</span><p>'+
                            'Official plan limits for multiple products. '*5+limit+'</p></article>').encode(),url
                with patch('collector.fetch',side_effect=[page('2','20'),page('4','20'),page('4','25')]):
                    for i,expected in enumerate(['baseline','unchanged','changed']):
                        items,checks=c.snapshot_pages(db,[s],w.utc_clock(DAY,i,17).isoformat())
                        self.assertEqual(checks[0]['status'],expected)
                        self.assertEqual(len(items),int(i==2))
                    self.assertIsNone(items[0]['date_jst'])
            finally:
                db.close()
