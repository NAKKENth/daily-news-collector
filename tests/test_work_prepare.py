from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from catalog_v06 import upgrade
from work_prepare import VERSION, prepare, coverage_notes, noise_reason
from work_four_domains import prepared_rows, build_prepared, json_text
import work_pickup as pickup
import test_work_four_domains as fixtures
from test_work_pickup import generation, DAY

def entry(cid, headline, *, publisher='Steam', source='Steam racing updates', topic='racing_games', **kw):
    row = dict(title=headline, publisher=publisher, source=source,
               url='https://news.google.com/rss/articles/'+cid, date_jst='2026-12-17',
               published_utc='2026-12-17T01:00:00+00:00', date_quality='discovery_index',
               timestamp_basis='google_news_index', link_role='discovery_link',
               description=headline+' '+publisher, id=cid)
    row.update(kw)
    return dict(candidate_id=cid, candidate=row, topic=topic, lane='priority',
                legacy_group='games_handhelds', kind='dated', audit_reason=None)


class PreparationTests(unittest.TestCase):
    def test_steam_title_only_and_actual_events(self):
        rows = [entry('C0001','Assetto Corsa Competizione'),
                entry('C0002','Forza Horizon 6 first major expansion arrives in January'),
                entry('C0003','Racing title to be delisted from Steam'),
                entry('C0004','Racing title',description='Developer announced a new release'),
                entry('C0005','Steam Deck compatibility improved')]
        kept, stats = prepare(rows)
        self.assertEqual([r['candidate_id'] for r in kept], ['C0002','C0003','C0004','C0005'])
        self.assertEqual(stats['parked'], {'C0001':'steam_title_only_needs_news_hub'})
        self.assertEqual(stats['candidate_count'],5)

    def test_noise_protection_and_product_route(self):
        rows = [
            entry('C0001','Product Registration',publisher='JBL'),
            entry('C0002','Product Registration',publisher='JBL',description='Firmware update for new product'),
            entry('C0003','Be the first to review',publisher='Linsoul',url='https://linsoul.com/products/new-model',
                  link_role='listing_candidate',timestamp_basis='listing_seen',date_quality='unknown'),
            entry('C0004','Product Registration',publisher='Example',url='https://github.com/example/repo/releases/tag/v1',
                  link_role='original',timestamp_basis='github_release_published',date_quality='github_event'),
            entry('C0005','Portable USB DAC new model',publisher='Linsoul'),
        ]
        kept, stats=prepare(rows)
        self.assertEqual(list(stats['parked']),['C0001'])
        self.assertEqual(len(kept),4)

    def test_discovery_search_bundle_preserves_distinct_evidence(self):
        name='Large update announced for a popular racing game'
        rows=[entry('C0001',name),entry('C0002',name,published_utc='2026-12-17T02:00:00+00:00'),
              entry('C0003',name,date_jst='2026-12-16'),
              entry('C0004',name,description='Different new information'),
              entry('C0005',name,publisher='Other outlet'),
              entry('C0006',name+' Pro+'),
              entry('C0007',name,published_utc=None,date_jst=None)]
        kept, stats=prepare(rows)
        self.assertEqual(stats['aliases'],{'C0001':['C0002']})
        self.assertEqual(stats['alias_types'],{'C0001':'same_headline_search'})
        self.assertEqual(len(kept),6)
        self.assertEqual(len(kept)+sum(map(len,stats['aliases'].values()))+len(stats['parked']),len(rows))

    def test_confirmed_empty_distinct_from_failure(self):
        s=lambda sid,**kw:dict(source_id=sid,status='empty',direct_methods=['github_releases'],errors=[],error='',hit_cap=False,search_needed=False,**kw)
        good=s('g1')
        failed=dict(good,source_id='g2',errors=['timeout'],status='partial')
        rss=dict(good,source_id='g3',direct_methods=['rss'])
        capped=dict(good,source_id='g4',hit_cap=True)
        ai=dict(good,source_id='pc_ai-openai',status='partial')
        ctx={'source_health':[good,failed,rss,capped,ai],'source_ids_by_group':{'games_mobile_audio':['g1','g2','g3','g4','pc_ai-openai']}}
        gaps, empty=coverage_notes('games_mobile_audio',ctx)
        self.assertEqual(empty,['g1'])
        self.assertEqual(gaps,['g2:partial','g3:empty','g4:empty:cap'])

    def test_v06_catalog_keeps_ids_and_uses_scoped_routes(self):
        data=json.loads(Path('sources.json').read_text(encoding='utf-8'))
        after=upgrade(json.loads(json.dumps(data)))
        self.assertEqual(data,after)
        self.assertEqual(len({s['id'] for s in after['sources']}),len(data['sources']))
        src={s['id']:s for s in after['sources']}
        self.assertEqual(src['pc_ai-itmedia-mobile']['feed_url'],'https://rss.itmedia.co.jp/rss/2.0/mobile.xml')
        self.assertIn('/news',src['games_handhelds-steam-racing-updates']['query'])
        self.assertEqual(src['games_handhelds-ayn']['listing_urls'],['https://www.ayntec.com/'])

    def test_verified_v06_daily_matches_parked_metadata_and_keeps_raw(self):
        fixture=fixtures.PublicationTests(methodName='test_index_hashes_rows_and_legacy_compatibility')
        fixture.setUp();self.addCleanup(fixture.doCleanups)
        origin=date.fromisoformat(fixture.state['target_date_jst'])
        fixture.state.update(generated_at_utc=pickup.utc_clock(origin,4,0).isoformat(),
                             scope='all',catalog_sources=len(fixture.sources),overall_status='partial',collector_version=VERSION)
        fixture.write(fixture.report/'coverage.json', {'generated_at_utc':fixture.state['generated_at_utc'],'sources':[]})
        from test_v04 import payload
        item=entry('C0001','Product Registration',publisher='JBL',topic='tws')['candidate']
        item.update(date_jst=str(origin))
        fixture.write(fixture.report/'audio.json',payload('audio',[item]))
        descriptor=fixture.publish()
        manifest=dict(fixture.state,work_four_domains=descriptor)
        folder=pickup.archive_path(str(origin))
        files={'data/latest/manifest.json':json_text(manifest).encode()}
        files.update({f'{folder}/{p.name}':p.read_bytes() for p in fixture.out.iterdir()})
        result=pickup.verify_snapshot(files.__getitem__,origin,pickup.utc_clock(origin,4,5))
        section=json.loads(files[f'{folder}/index.json'])['groups']['games_mobile_audio']
        self.assertEqual(section['daily']['confirmation_units'],0)
        self.assertEqual(section['daily']['candidate_count'],1)
        self.assertIn('Product Registration',files[f'{folder}/games_mobile_audio.md'].decode())
        self.assertNotIn('Product Registration',files[f'{folder}/games_mobile_audio_daily.md'].decode())
        self.assertEqual(len(result['current']['games_mobile_audio']),1)
        index=json.loads(files[f'{folder}/index.json'])
        index['groups']['games_mobile_audio']['daily']['parked']={}
        content=json_text(index);files[f'{folder}/index.json']=content.encode()
        manifest['work_four_domains']['index']=pickup.file_info(f'{folder}/index.json',content)
        files['data/latest/manifest.json']=json_text(manifest).encode()
        with self.assertRaisesRegex(ValueError,'Prepared candidate package mismatch'):
            pickup.verify_snapshot(files.__getitem__,origin,pickup.utc_clock(origin,4,5))

    def test_carryover_preselected_and_raw_audit_kept(self):
        r=entry('R0001','Product Registration',publisher='JBL',topic='tws')
        r['candidate']['date_jst']=str(DAY-timedelta(days=1))
        b=entry('R0002','xbased 1.3.8',publisher='crazyriddler/xbased',topic='emulators',
                url='https://github.com/crazyriddler/xbased/releases/tag/v1.3.8',
                date_jst=r['candidate']['date_jst'],timestamp_basis='github_release_published',link_role='original')
        with TemporaryDirectory() as td:
            root=Path(td)
            snap=generation(recovery={'games_mobile_audio':[r,b]})
            meta=pickup.freeze_one_day_input(root,DAY,snap,pickup.utc_clock(DAY,5,0))
            path=root/meta['path']
            section=json.loads(path.read_text())['groups']['games_mobile_audio']
            self.assertEqual(section['candidate_count'],2)
            self.assertEqual(section['confirmation_units'],1)
            self.assertIn('Product Registration',(path.parent/section['raw_markdown']['path']).read_text())
            self.assertNotIn('Product Registration',(path.parent/section['parts'][0]['path']).read_text())
            self.assertIn('xbased 1.3.8',(path.parent/section['parts'][0]['path']).read_text())
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),meta['sha256'])
