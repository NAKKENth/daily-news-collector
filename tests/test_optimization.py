import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import date,timedelta
from unittest.mock import patch

import archive_v03 as archive
import collector as c
import prefetch
import recovery_plan as rp
import reference_plan as ref
import work_pickup as w
from test_v02 import S,T,row
from test_collector import MOCK_RSS

DAY=date(2026,11,25)
PREV=DAY-timedelta(days=1)


class Collection(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=c.connect_db(self.root/'data/news.sqlite')
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.t=w.utc_clock(DAY,4,17)
        self.m=dict(target_date_jst=str(DAY),generated_at_utc=w.utc_clock(DAY,1,17).isoformat(),
                    source_health=[dict(source_id='sample',status='partial',items=3,method='rss',
                      direct_methods=['rss','listing'],search_status='deferred_rate_limit')])
        self.addCleanup(setattr,c,'NEWS_BLOCKED',c.NEWS_BLOCKED)
        c.NEWS_BLOCKED=False

    def test_archive_only_two_dates_and_one_query(self):
        data=self.root/'data'
        old=data/'archive/2026-11-23'
        old.mkdir(parents=True)
        sentinel=old/'index.json'
        sentinel.write_text('unchanged')
        def emit():
            return archive.publish(self.db,data,str(DAY),self.t.isoformat(),set(),c.row_dict,
                                   c.organize,c.write_report,[])
        emit()
        self.db.execute("insert into late_candidates values('2026-11-23','old',?,'{}')",(T,))
        x=row('New earbuds announced')
        c.insert_items(self.db,[x,dict(x,id='same-url')],T)
        sql=[]
        self.db.set_trace_callback(sql.append)
        self.assertEqual(emit()['audio'],1)
        self.assertEqual(sentinel.read_text(),'unchanged')
        self.assertEqual(self.db.execute('select count(*) from late_candidates').fetchone()[0],2)
        self.assertEqual(sum('FROM late_candidates AS l' in q for q in sql),1)
        self.assertFalse(any('SELECT 1 FROM articles WHERE url=' in q for q in sql))
        plan=self.db.execute('explain query plan '+archive.RECOVERY_QUERY,(str(PREV),)).fetchall()
        self.assertTrue(any('articles_day_url' in r[-1] for r in plan))
        self.db.execute("update articles set date_jst='2026-11-25'")
        self.assertEqual(emit()['audio'],0)

    def test_prefetch_ignores_partial_exports_including_legacy(self):
        for i,(scope,skipped,sid) in enumerate([('all',0,'sample'),('all',1,'wrong'),('incremental',0,'wrong')]):
            self.db.execute('insert into runs(run_time_utc,scope,skipped,status_json) values(?,?,?,?)',
                            (str(i),scope,skipped,json.dumps([dict(source_id=sid,search_needed=True)]+[dict(source_id='other',status='skipped')]*skipped)))
        self.assertEqual(prefetch.plan(self.db,[S,dict(S,id='wrong')],0),[S])

    def test_incremental_history_is_not_full_history(self):
        (self.root/'sources.json').write_text(json.dumps(dict(sources=[S])))
        first=w.utc_clock(DAY,1,17)
        with patch.dict(os.environ,GITHUB_ACTIONS='false'),patch('collector.request_data',return_value=MOCK_RSS):
            with patch('collector.now_utc',return_value=first):
                c.build('all',str(DAY),self.root,enrich_limit=0)
            base=rp.baseline(self.root,DAY,self.t)
            with patch('collector.now_utc',return_value=self.t):
                state=c.build('all',str(DAY),self.root,enrich_limit=0,refresh=(*base,{'sample'}))
        self.assertEqual([r[0] for r in self.db.execute('select scope from runs order by run_time_utc')],
                         ['all','incremental'])
        self.assertEqual((state['scope'],state['pass_kind']),('all','incremental'))
        self.assertTrue(rp.baseline(self.root,DAY,self.t))

    def test_only_search_is_retried_and_status_combines(self):
        s=rp.retry_routes(self.m,[dict(S,listing_urls=['https://example.org/'])],self.t)[0]
        with patch('collector.request_data',return_value=MOCK_RSS) as get,patch('collector.direct_listing') as listing:
            rows,h=c.collect_one(s,self.t.isoformat(),'',True)
            c.search_pass(self.db,[s],[h],rows,self.t.isoformat(),1,0)
            listing.assert_not_called()
            get.assert_called_once()
            self.assertIn('news.google.com',get.call_args.args[0])
        merged=rp.merge_health(self.m['source_health'],[h],'source_id')
        self.assertEqual(merged[0]['method'],'rss+listing+news')
        self.assertFalse(rp.outstanding(dict(self.m,source_health=merged),[S])[1])
        self.assertFalse(h['direct_methods'])

    def test_cooldown_and_periodic_refresh(self):
        self.m['google_retry_after_utc']=(self.t+timedelta(minutes=10)).isoformat()
        self.assertFalse(rp.plan(self.m,[S],self.t))
        self.assertEqual(rp.plan(self.m,[S],self.t+timedelta(minutes=11)),{'sample'})
        self.assertEqual(rp.retry_routes(self.m,[S],w.utc_clock(DAY,6,18)),[S])

    def test_only_failed_monitor(self):
        s=dict(S,monitor_pages=[dict(url='a'),dict(url='b')])
        self.m['source_health'][0].update(status='ok',search_status='empty')
        self.m['monitor_health']=[dict(url='a',source_id='sample',status='unchanged'),
                                  dict(url='b',source_id='sample',status='failed')]
        selected=rp.retry_routes(self.m,[s],self.t)[0]
        self.assertEqual(selected['monitor_pages'],[dict(url='b')])
        with patch('collector.request_data') as get:
            _,h=c.collect_one(selected,self.t.isoformat(),'',True)
            self.assertEqual(h['status'],'skipped')
            get.assert_not_called()

    def test_atom_cached_does_not_repeat_on_api_failure(self):
        s=dict(S,kind='github_releases',repository='owner/repo')
        self.m['source_health'][0].update(fallback_atom=True,direct_methods=['release_atom'])
        selected=rp.retry_routes(self.m,[s],self.t)[0]
        with patch('collector.request_data',side_effect=RuntimeError('503')) as get:
            _,h=c.collect_one(selected,self.t.isoformat(),'',True)
            get.assert_called_once()
            self.assertIn('api.github.com',get.call_args.args[0])
        merged=rp.merge_health(self.m['source_health'],[h],'source_id')
        self.assertTrue(merged[0]['fallback_atom'])
        self.assertTrue(rp.outstanding(dict(self.m,source_health=merged),[s])[0])


class Publication(unittest.TestCase):
    def test_cutoff_and_publication_deadline(self):
        cutoff=w.utc_clock(DAY,5,45)
        self.assertTrue(w.collection_window(DAY,cutoff,cutoff+timedelta(minutes=1)))
        self.assertFalse(w.collection_window(DAY,cutoff,cutoff+timedelta(minutes=15)))
        self.assertFalse(w.collection_window(DAY,cutoff+timedelta(seconds=1),cutoff+timedelta(minutes=1)))

    def test_gate_requires_repair_delta_or_cleanup(self):
        path=f'data/work/pickup/{DAY}.json'
        late=f'data/work/late/{DAY}.json'
        data={path:dict(sha='published')}
        groups={DAY:[('published',[]),('old',[])]}
        def gate(ok=True):
            return ref.needed(DAY,groups,set(data),data.__getitem__,lambda d,p:ok)
        self.assertFalse(gate())
        self.assertTrue(gate(False))
        groups[DAY].insert(0,('new',[]))
        self.assertTrue(gate())
        data[late]=dict(date_jst=str(DAY),processed=['new'])
        self.assertFalse(gate())
        data['data/work/inputs/2026-11-15/one_day/index.json']={}
        self.assertTrue(gate())
        self.assertFalse(ref.retention_due(['data/work/late/2026-11-16.json'],DAY))
        self.assertTrue(ref.needed(DAY,groups,set(),data.__getitem__,lambda d,p:True))

    def test_deltas_use_only_two_days(self):
        with tempfile.TemporaryDirectory() as td,patch('work_pickup.publish') as publish:
            groups={DAY-timedelta(days=i):[('sha',[])] for i in range(8)}
            w.publish_completed_collection(Path(td),DAY,groups,w.utc_clock(DAY,7,0),{})
            self.assertEqual([x.args[1] for x in publish.call_args_list],[DAY,PREV])

    def test_sparse_history_and_disposable_reference_tree(self):
        here=Path(c.__file__).resolve().parent
        def command(cwd,*args):
            result=subprocess.run(args,cwd=cwd,text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr)
            return result.stdout.strip()
        def git(cwd,*args):return command(cwd,'git',*args)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            origin=root/'origin'
            git(root,'init','--initial-branch=main','origin')
            git(origin,'config','user.name','Test')
            git(origin,'config','user.email','test@example.org')
            git(origin,'config','uploadpack.allowFilter','true')
            git(origin,'config','uploadpack.allowAnySHA1InWant','true')
            def put(name,content):
                f=origin/name
                f.parent.mkdir(parents=True,exist_ok=True)
                f.write_text(content)
            def commit(msg):
                git(origin,'add','-A')
                git(origin,'commit','-m',msg)
            put('data/news.sqlite','never needed')
            put('info.md','test')
            for i in (2,1,0):
                d=DAY-timedelta(days=i)
                put(ref.MANIFEST,json.dumps(dict(target_date_jst=str(d))))
                put(f'data/archive/{d}/work_four_domains/index.json',str(d))
                commit(f'test\n\nCollection-Run: {i+10}/1')
            git(origin,'switch','--orphan','work-reference')
            put('data/work/pickup/old.json','keep')
            commit('initial')
            git(origin,'switch','main')
            git(root,'clone','--filter=blob:none','--depth=2','--sparse',origin.as_uri(),'runner')
            runner=root/'runner'
            git(runner,'sparse-checkout','set','scripts','tests','.github')
            self.assertFalse((runner/'data').exists())
            with patch.dict(os.environ,REFERENCE_SPARSE='1',GITHUB_RUN_ID='1',GITHUB_RUN_ATTEMPT='1'):
                prev=os.getcwd()
                try:
                    os.chdir(runner)
                    groups=ref.recent(ref.MAIN,DAY)
                    sha=groups[DAY][0][0]
                    ref.load_pack(sha,DAY)
                    path=f'data/archive/{DAY}/work_four_domains/index.json'
                    self.assertEqual(git(runner,'--no-lazy-fetch','show',sha+':'+path),str(DAY))
                    self.assertIn(PREV,groups)
                finally:
                    os.chdir(prev)
                (runner/'work_pickup.py').write_text("""import sys
from pathlib import Path
tree=Path(sys.argv[sys.argv.index('--state')+1])
assert (tree/'data/work/pickup/old.json').read_text()=='keep'
(tree/'data/work/pickup/new.json').write_text('added')
""")
                command(runner,'bash',str(here/'scripts/publish_work_reference.sh'),'delta')
                self.assertEqual(git(origin,'show','work-reference:data/work/pickup/old.json'),'keep')
                self.assertEqual(git(origin,'show','work-reference:data/work/pickup/new.json'),'added')
