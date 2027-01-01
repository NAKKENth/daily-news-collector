import json, tempfile, unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
from test_work_prepare import entry
import test_work_four_domains as fixture
from test_v04 import payload
import acquisition as acq
import focus
import work_pickup as w
import news_health as health
from collector import connect_db
from quality import triage
from work_four_domains import json_text, prepared_rows

class FocusTests(unittest.TestCase):
    def test_rules(self):
        for g,t,title,route in [
            ('pc_hardware','processors','RTX 5080 Laptop GPU review','main'),
            ('pc_hardware','pc_technology','Cooler Master power supply review','park'),
            ('pc_hardware','displays','Gaming monitor review','park'),
            ('pc_hardware','windows','Windows 11 critical security fix','main'),
            ('pc_hardware','windows','Windows 11 taskbar colors','extra'),
            ('pc_hardware','processors','Linux kernel performance','park'),
            ('games_mobile_audio','handhelds','新型Linux搭載ハンドヘルド、価格を発表','main'),
            ('games_mobile_audio','smartphones','Android 18 update features','park'),
            ('games_mobile_audio','smartphones','OnePlus 17 price','main'),
            ('games_mobile_audio','emulators','New emulator for Android 18','main'),
            ('games_mobile_audio','emulators','xBased minor update','park'),
            ('games_mobile_audio','emulators','xBased major update','main'),
            ('games_mobile_audio','wired','FS/EU: New amp','park'),
            ('ai','services','New video generation model','park'),
            ('ai','services','Sakana AI launches new service','main'),
            ('motorsport','WRC','WRC entry list','main')]:
            self.assertEqual(focus.classify(g,entry('C01',title,topic=t))[0],route,title)
        self.assertEqual(triage(dict(title='Retroid Linux handheld price drop',group='games_handhelds',url=''))['topic'],'handhelds')

    def test_bundles_keep_price_separate(self):
        xs=[entry('C0'+str(i),title,publisher=str(i),topic='processors') for i,title in enumerate(
            ['NVIDIA announces RTX 5080','RTX 5080 unveiled by NVIDIA','RTX 5080 price $899'])]
        text,stats=prepared_rows('pc_hardware',xs,'now','2026-12-17',dict(selection_policy='focus1'),compact=True)
        self.assertEqual(stats['related'],{'C00':['C01']})
        self.assertTrue(all(e['candidate_id'] in text for e in xs))

    def test_conservative_source(self):
        x=dict(title='New RTX 5080 – Graphics processor',date_jst='2026-12-29')
        y=dict(x,title='New RTX 5080: Graphics processor',url='https://www.site.org/new',timestamp_basis='source_feed_published')
        self.assertIs(acq.match(x,[y],'site.org'),y)
        self.assertIsNone(acq.match(x,[y],'other.org'))
        self.assertIsNone(acq.match(x,[y,dict(y,url='https://site.org/old')],'site.org'))
        self.assertIsNone(acq.match(x,[dict(y,date_jst='2026-12-27')],'site.org'))
        self.assertIsNone(acq.match(x,[dict(y,title=x['title']+'+')],'site.org'))

    def test_host_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=connect_db(Path(tmp)/'database')
            acq.cooldowns(db,10,['test.example'])
            self.assertEqual(acq.cooldowns(db,11),{'test.example'})
            self.assertFalse(acq.cooldowns(db,21610))
            db.close()

    def test_fx(self):
        xml='<root>'+''.join(f'<Cube time="2026-12-{d}"><Cube currency="JPY" rate="{rate}"/><Cube currency="USD" rate="1.5"/></Cube>' for d,rate in [(24,150),(28,180),(30,210)])+'</root>'
        self.assertEqual(acq.rates(xml,'2026-12-29')['jpy']['USD'],'120.0000')
        self.assertIsNone(acq.rates(xml,'2027-01-12'))
        self.assertIsNone(acq.exchange(lambda *a,**k: (_ for _ in ()).throw(TimeoutError()),'2026-12-29'))

    def test_lag_and_rescue(self):
        day=date(2026,12,31)
        run=dict(id=1,created_at='2026-12-31T16:07:00Z',event='schedule',status='queued',
                 display_title='news / schedule / 47 15 * * *')
        result=health.timing([run,dict(run,event='workflow_dispatch',display_title='news / rescue / 2026-12-31')],day,w.utc_clock(day,2,0))
        self.assertEqual(result[0]['schedule_delay_seconds'],1200)
        self.assertTrue(result[0]['stalled'] and result[1]['rescue'])

    def test_verified_supplement_and_empty_routes(self):
        f=fixture.PublicationTests('test_index_hashes_rows_and_legacy_compatibility')
        f.setUp()
        self.addCleanup(f.doCleanups)
        day=date.fromisoformat(f.state['target_date_jst'])
        now=w.utc_clock(day,4,5)
        f.state.update(generated_at_utc=w.utc_clock(day,4,0).isoformat(),scope='all',
                       catalog_sources=len(f.sources),overall_status='partial',
                       collector_version='0.7.1',selection_policy='focus1')
        item=entry('C01','IEM forum question',publisher='Head-Fi.org',topic='wired')['candidate']
        item.update(date_jst=str(day))
        f.write(f.report/'audio.json',payload('audio',[item]))
        f.write(f.report/'coverage.json',{'generated_at_utc':f.state['generated_at_utc'],'sources':[]})
        manifest=dict(f.state,work_four_domains=f.publish())
        folder=w.archive_path(str(day))
        files={'data/latest/manifest.json':json_text(manifest).encode()}
        files.update({f'{folder}/{p.name}':p.read_bytes() for p in f.out.iterdir()})
        snap=w.verify_snapshot(files.__getitem__,day,now)
        self.assertIn('games_mobile_audio',snap['supplements'])
        index=json.loads(files[folder+'/index.json'])
        routes=[dict(source_id=s['id'],status='empty') for s in json.loads(Path('sources.json').read_text())['sources']]
        self.assertTrue(all(v['working'] for v in health.summary(index,dict(source_health=routes)).values()))
        files[folder+'/games_mobile_audio_extra.md']+=b'x'
        with self.assertRaises(ValueError):w.verify_snapshot(files.__getitem__,day,now)

    def test_full_final_audit(self):
        self._verify_final_audit('focus1')

    def test_previous_final_audit(self):
        self._verify_final_audit('focus2')

    def test_current_final_audit(self):
        self._verify_final_audit(focus.POLICY)

    def _verify_final_audit(self,policy):
        f=fixture.PublicationTests('test_index_hashes_rows_and_legacy_compatibility')
        f.setUp()
        self.addCleanup(f.doCleanups)
        day=date.fromisoformat(f.state['target_date_jst'])
        now=w.utc_clock(day,4,5)
        f.state.update(generated_at_utc=w.utc_clock(day,4,0).isoformat(),scope='all',
                       catalog_sources=len(f.sources),overall_status='partial',
                       collector_version='0.7.1',selection_policy=policy)
        f.write(f.report/'coverage.json',{'generated_at_utc':f.state['generated_at_utc'],'sources':[]})
        files={'data/latest/manifest.json':json_text(dict(f.state,work_four_domains=f.publish())).encode()}
        folder=w.archive_path(str(day))
        files.update({f'{folder}/{p.name}':p.read_bytes() for p in f.out.iterdir()})
        snap=dict(w.verify_snapshot(files.__getitem__,day,now),sha='b'*40,published=now)
        w.publish(f.root,day,{},'early',now,{'id':42,'attempt':1},snapshots=[snap])
        def read(ref,name):
            return files[name] if ref==snap['sha'] else (f.root/name).read_bytes()
        def tree(*args):
            if args[0]=='fetch':return b''
            if args[0]=='rev-parse':return snap['sha'].encode()
            if '-r' not in args:return b'pin'
            return '\n'.join(str(p.relative_to(f.root)) for p in (f.root/args[-1]).iterdir()).encode()
        report={'alerts':[]}
        with patch('news_health.git',tree),patch('news_health.commit_file',read),patch('news_health.completed_step',return_value=now):
            health.check(day,report)
            self.assertEqual(len(report['groups']),4)
            self.assertEqual(report['latest_collection']['status'],'same')
            self.assertEqual(len(report['alerts']),4) # synthetic fixture has no live feeds
            with patch('news_health.completed_step',return_value=w.utc_clock(day,6,0)):
                with self.assertRaises(ValueError):health.check(day,report)

    def test_optional_rss_pause_does_not_remove_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=connect_db(Path(tmp)/'test.db')
            self.addCleanup(db.close)
            source='pc_ai-sk-hynix'
            held=acq.supplemental_sources(db,100,[dict(source_id=source,errors=['direct RSS: bad'])])
            self.assertIn(source,held)
            self.assertIn(source,acq.supplemental_sources(db,3600))
            self.assertNotIn(source,acq.supplemental_sources(db,86500))
            self.assertTrue(acq.with_feed(dict(id=source,kind='news'))['search_supplement'])

class FirstDeliveryTests(unittest.TestCase):
    def test_backup_states(self):
        day=date(2026,12,30)
        record=dict(display_title='delivery / workflow_dispatch / 2026-12-30',
                    head_branch='main',status='completed',conclusion='success')
        for runs,expected in [
                ([], 'missing'),
                ([dict(record,head_branch='other')], 'missing'),
                ([dict(record,display_title='delivery / workflow_dispatch / 2026-12-29')], 'missing'),
                ([dict(record,status='queued',conclusion=None)], 'pending'),
                ([dict(record,status='in_progress',conclusion=None)], 'pending'),
                ([dict(record,conclusion='failure')], 'failed'),
                ([dict(record,conclusion='cancelled')], 'failed'),
                ([record], 'success')]:
            self.assertEqual(health.audit_state(runs,day),expected)

    def test_first_morning_backup_checks_delivery_even_without_history(self):
        import contextlib, io, os
        empty={'workflow_runs':[]}
        for history,expected in [(empty,'missing'),(TimeoutError(),'unknown')]:
            with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder), \
                    patch.dict(os.environ,dict(TARGET_DAY='',AUTH_WARNING='',GITHUB_STEP_SUMMARY='step')), \
                    patch.object(health,'datetime') as clock, patch.object(health,'check') as verify, \
                    patch.object(health,'api',side_effect=[history,empty]),contextlib.redirect_stdout(io.StringIO()):
                day=date(2026,12,30)
                clock.now.return_value=w.utc_clock(day,6,23)
                with self.assertRaises(SystemExit) as err:
                    health.main()
                self.assertEqual(err.exception.code,1)
                verify.assert_called_once()
                out=json.loads(Path('news-health.json').read_text())
                self.assertEqual(out['external_audit'],expected)
                self.assertEqual(out['day'],str(day))
                self.assertIn('06:05',out['alerts'][0])

    def test_help_changes_and_scope(self):
        for title in ['End of Intel Mac support for ChatGPT and Codex',
                      'Support for Intel Macs will end in January','ChatGPT usage limits',
                      'Changes to ChatGPT pricing','Updated system requirements',
                      'Codex removes an experimental feature','ChatGPTの料金プラン改定']:
            e=entry('C1',title,publisher='OpenAI Help Center',topic='agents')
            self.assertEqual(focus.classify('ai',e)[0],'main',title)
        for title,route in [('Account settings','extra'),('New video generation features','park')]:
            e=entry('C2',title,publisher='OpenAI Help Center',topic='agents')
            self.assertEqual(focus.classify('ai',e)[0],route)
        e=entry('C3','End of Intel Mac support for ChatGPT and Codex',publisher='OpenAI Help Center')
        self.assertEqual(focus.classify('ai',e,policy='focus1')[0],'extra')

    def test_monitor_aliases_preserve_originals_and_failures(self):
        url='https://help.example/limits'
        def monitor(i,**changes):
            return entry('C%04d'%i,'Limits',publisher='Help',topic='plans_limits',
                         **dict(dict(timestamp_basis='page_change_observed',url=url,
                                     link_role='monitor_page',date_jst=None,published_utc=None,
                                     date_quality='observed_change',description=str(i)),**changes))
        rows=[monitor(i) for i in range(10)]
        ctx=dict(catalog={'help':dict(topic='ai')},selection_policy='focus2',
                 monitor_health=[dict(source_id='help',status=s,url=url) for s in ('changed','failed')])
        def render(p):
            return prepared_rows('ai',rows,'now','2026-12-30',dict(ctx,selection_policy=p),compact=True)
        original=json.dumps(rows)
        md,stats=render('focus2')
        self.assertEqual(json.dumps(rows),original)
        self.assertEqual(stats['confirmation_units'],1)
        self.assertEqual(stats['aliases']['C0000'],[r['candidate_id'] for r in rows[1:]])
        self.assertIn('観測計10件',md)
        self.assertNotIn('補完候補 changed',md)
        self.assertIn('補完候補 failed',md)
        self.assertEqual(render('focus1')[1]['confirmation_units'],10)
        rows.extend([monitor(11,url=url+'?region=jp'),monitor(12,date_jst='2026-12-30'),
                     dict(monitor(13),topic='agents'),dict(monitor(14),change={'id':14})])
        self.assertEqual(render('focus2')[1]['confirmation_units'],5)

    def test_quality_counts(self):
        d=dict(candidate_count=6,confirmation_units=1,supplement_count=1,
               supplement_ids={'C6':'help'},aliases={'C1':['C2','C3']},
               alias_types={'C1':'monitor_observations'},parked={'C4':'linux','C5':'linux'},
               markdown={'chars':42})
        index=dict(groups={g:dict(daily=d) for g in w.DOMAINS})
        sources=[dict(id=str(i),topic='ai',group='pc_ai') for i in range(4)]
        routes=[dict(source_id=str(i),status=status)
                for i,status in enumerate(['empty','failed','skipped','manual'])]
        with patch.object(Path,'read_text',return_value=json.dumps(dict(sources=sources))):
            result=health.summary(index,dict(source_health=routes))
        ai=result['ai']
        self.assertEqual(ai['monitor_merged'],2)
        self.assertEqual(ai['parked_reasons'],{'linux':2})
        self.assertEqual(ai['extra_reasons'],{'help':1})
        self.assertEqual(ai['working_percent'],50)
        self.assertEqual(ai['unavailable_ids'],['1'])
        self.assertIsNone(result['motorsport']['working_percent'])
