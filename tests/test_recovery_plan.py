import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch, MagicMock
import acquisition as acq
import collector as c
import recovery_plan as rp
import work_pickup as w
from test_collector import SOURCE, MOCK_RSS
from test_work_pickup import DAY, generation

class Recovery(unittest.TestCase):
    def setUp(self):
        c.HOST_WAIT.clear()
        c.HOST_FAILURES.clear()
        self.addCleanup(c.HOST_WAIT.clear)
        self.addCleanup(c.HOST_FAILURES.clear)
        self.now=w.utc_clock(DAY,2,17)
        self.sources=[dict(SOURCE,id='a',tier='core'),dict(SOURCE,id='b',kind='github_releases',tier='all')]
        self.state=dict(target_date_jst=str(DAY),generated_at_utc=w.utc_clock(DAY,1,17).isoformat(),
                        source_health=[dict(source_id='a',status='deferred',search_status='deferred_budget'),
                                       dict(source_id='b',status='failed')])

    def test_staged_refresh(self):
        plan=lambda h,m:rp.plan(self.state,self.sources,w.utc_clock(DAY,h,m))
        self.assertFalse(plan(1,39))
        self.assertEqual(plan(2,17),{'b'})
        self.assertEqual(plan(4,17),{'a','b'})
        self.assertEqual(plan(5,10),{'a','b'})
        self.assertFalse(plan(5,35))
        self.state['source_health']=[dict(source_id=x,status='ok') for x in ['a','b']]
        self.assertFalse(plan(5,10))
        self.assertTrue(plan(15,17))
        self.assertFalse(rp.plan(self.state,self.sources,self.now+timedelta(days=1)))

    def test_empty_does_not_trigger_retry(self):
        self.state['source_health']=[dict(source_id='b',status='empty')]
        self.assertFalse(rp.plan(self.state,self.sources,self.now))
        self.state['source_health'][0].update(fallback_atom=True)
        self.assertEqual(rp.plan(self.state,self.sources,self.now),{'b'})

    def test_no_access_to_nonpublic_addresses(self):
        with patch('collector.socket.getaddrinfo',return_value=[(0,0,0,'',('127.0.0.1',443))]) as dns, \
             patch('collector.requests.get') as get,patch('collector.time.sleep'):
            with self.assertRaises(RuntimeError):c.fetch('https://api.github.com/')
            self.assertEqual(dns.call_count,3)
            get.assert_not_called()
            with self.assertRaisesRegex(RuntimeError,'cooldown'):c.fetch('https://api.github.com/')
            self.assertEqual(dns.call_count,3)

    def test_dns_recovers(self):
        resp=MagicMock(is_redirect=False,status_code=200)
        resp.iter_content.return_value=[b'ok']
        with patch('collector.safe_public_url',side_effect=[ValueError('non-public address'),None]), \
             patch('collector.requests.get',return_value=resp) as get,patch('collector.time.sleep'):
            self.assertEqual(c.fetch('https://api.github.com/')[0],b'ok')
            get.assert_called_once()

    def test_release_atom_separate_from_pr(self):
        src=dict(self.sources[1],repository='org/example')
        feed=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Version 2</title><updated>2026-12-02T00:00:00Z</updated><link href="https://github.com/org/example/releases/tag/v2"/></entry></feed>'
        with patch('collector.request_data',side_effect=[RuntimeError('api'),feed]) as req:
            items,h=c.collect_one(src,self.now.isoformat(),'unit',True)
            self.assertTrue(h['fallback_atom'])
            self.assertEqual(items[0]['timestamp_basis'],'source_feed_updated')
            self.assertEqual(req.call_args.kwargs,{})
        with patch('collector.request_data',side_effect=RuntimeError('api')) as req:
            _,h=c.collect_one(dict(src,kind='github_merged_pr'),self.now.isoformat(),'unit',True)
            self.assertEqual(h['status'],'failed')
            req.assert_called_once()

    def test_index_without_date_is_only_hint(self):
        src=acq.routes(dict(SOURCE,kind='news',id='pc_ai-openai-help'),set())
        with patch('collector.fetch',return_value=(b'<a href="/en/articles/1-new">New model</a>',src['alternate_index'])):
            items,h=c.collect_one(src,self.now.isoformat(),'',True)
            self.assertIsNone(items[0]['date_jst'])
            self.assertTrue(h['search_needed'])

    def test_cumulative_source_health(self):
        old=[dict(source_id='foo',status='ok'),dict(source_id='bar',status='failed')]
        new=[dict(source_id='foo',status='skipped'),dict(source_id='bar',status='empty')]
        result=rp.merge_health(old,new,'source_id')
        self.assertEqual([x['status'] for x in result],['ok','empty'])

    def test_thresholds(self):
        groups={'a':dict(working=64,attempted=100)}
        rows=[dict(schedule_delay_seconds=7200,rescue=True,state='failure',created_jst=str(i)) for i in range(2)]
        flags=rp.findings(groups,10,rows)
        self.assertEqual(len(flags),5)
        self.assertTrue(all(x['level']=='critical' for x in flags))
        self.assertEqual(rp.findings({'a':dict(working=90,attempted=100)},2,[]),[])
        self.assertEqual(rp.findings({},3,[])[0]['level'],'warning')

    def test_incremental_run_with_real_package_and_database(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,GITHUB_ACTIONS='false'):
            root=Path(tmp)
            src=[dict(SOURCE,id=x,tier='core') for x in ['a','b']]
            (root/'sources.json').write_text(json.dumps(dict(sources=src)))
            today='2026-11-25'
            t=w.utc_clock(date.fromisoformat(today),1,20)
            def collect(s,stamp,*args):
                payload=MOCK_RSS.replace(b'/news/1',b'/news/'+s['id'].encode()).replace(b'New product',b'Product '+s['id'].encode())
                return c.parse_rss(payload,s,stamp),dict(source_id=s['id'],status='ok',group='audio',items=1,method='rss')
            with patch('collector.collect_one',side_effect=collect) as call,patch('collector.now_utc',return_value=t):
                c.build('all',today,root,enrich_limit=0)
                base=rp.baseline(root,date.fromisoformat(today),t)
                self.assertIsNotNone(base)
                call.reset_mock()
                state=c.build('all',today,root,enrich_limit=0,refresh=(*base,{'a'}))
                call.assert_called_once()
                self.assertEqual(call.call_args.args[0]['id'],'a')
                self.assertEqual(state['attempted_sources'],1)
                self.assertEqual(state['status_counts'],{'ok':2})
                self.assertEqual(state['measurements']['games_mobile_audio']['cache_only'],1)
                self.assertEqual(state['measurements']['games_mobile_audio']['new_candidates'],0)
                self.assertTrue(rp.baseline(root,date.fromisoformat(today),t))

    def test_missing_schedule_is_not_a_measured_delay(self):
        seen=[dict(scheduled_jst=w.utc_clock(DAY,0,47).astimezone(w.JST).isoformat())]
        flags=rp.unobserved_slots(seen,DAY,w.utc_clock(DAY,6,5))
        self.assertEqual([x['level'] for x in flags],['critical','critical','warning'])
        self.assertEqual(flags[-1]['value'],38*60)

    def test_preserve_dated_candidates_and_routes(self):
        base={g:[] for g in w.DOMAINS}
        item=dict(candidate=dict(id='a',url='https://example.org/post',date_jst=str(DAY)))
        old=dict(current=dict(base,ai=[item]),source_health=[dict(source_id='a',status='ok')])
        new=dict(old,source_health=old['source_health']+[dict(source_id='b',status='empty')])
        self.assertTrue(w.improves(old,new))
        self.assertFalse(w.improves(old,dict(new,current=base)))
        self.assertFalse(w.improves(old,dict(new,source_health=new['source_health'][1:])))
        self.assertFalse(w.improves(old,old))
        resolved=dict(candidate=dict(id='resolved',url='https://example.org/original',
                      discovery_url=item['candidate']['url'],date_jst=str(DAY)))
        self.assertTrue(w.improves(old,dict(new,current=dict(base,ai=[resolved]))))

    def test_promote_only_verified_before_cutoff(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            path=root/'data/work/pickup'/f'{DAY}.json'
            old=dict(generation('all',-250,'a'*40),current={g:[] for g in w.DOMAINS},
                     source_health=[dict(source_id='a',status='failed')],collector_version=w.COMPACT,
                     delivery_parts={g:[] for g in w.DOMAINS},recheck={'urgent':1,'pending':1})
            w.publish(root,DAY,{},'early',self.now,{'id':42,'attempt':1},snapshots=[old])
            before=path.read_bytes()
            new=dict(old,sha='b'*40,published=self.now-timedelta(minutes=1),pass_kind='incremental',
                     source_health=[dict(source_id='a',status='ok')],recheck={'urgent':0,'pending':0})
            def run(now):
                return w.promote(root,DAY,new,now,{'id':43,'attempt':1},lambda:now)
            self.assertFalse(run(w.utc_clock(DAY,5,45)))
            with patch('work_pickup.git'),patch('work_pickup.completed_step',return_value=None) as step, \
                 patch('work_pickup.verify_snapshot',return_value=old):
                self.assertFalse(run(self.now))
                self.assertEqual(before,path.read_bytes())
                step.return_value=self.now-timedelta(minutes=30)
                self.assertTrue(run(self.now))
            pin=json.loads(path.read_bytes())
            self.assertEqual((pin['initial_sha'],pin['sha'],pin['publication_run']['id']),('a'*40,'b'*40,43))
            self.assertEqual(pin['delivery']['carry'],w.carry_routes(root,pin,DAY))

    def test_host_retry_after_survives_restart(self):
        with tempfile.TemporaryDirectory() as td:
            db=c.connect_db(Path(td)/'state.sqlite')
            self.addCleanup(db.close)
            c.host_pause('example.com',3600)
            c.host_limits(db,save=True)
            c.HOST_WAIT.clear()
            c.host_limits(db)
            with patch('collector.requests.get') as get:
                with self.assertRaisesRegex(RuntimeError,'cooldown'):
                    c.fetch('https://example.com/feed')
                get.assert_not_called()

    def test_github_partial_and_fallback_are_degraded(self):
        health=[dict(status=status,method=method) for status,method in
                [('partial','release_atom'),('ok','github_releases'),('failed','github_merged_pr'),
                 ('partial','github_releases'),('failed','rss')]]
        self.assertEqual(rp.github_failures(health),3)
