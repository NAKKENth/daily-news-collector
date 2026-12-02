import json
import re
import tempfile
import unittest
from pathlib import Path
from work_v04 import GROUP_TOPICS, build_pack, publish_pack, write_parts, digest

DAY='2026-11-30'
STATE={'target_date_jst':DAY,'generated_at_utc':'2026-11-30T21:10:00+00:00'}


def row(title, topic='ai', url='https://example.org/article', **kw):
    return dict({'id':title,'title':title,'topic':topic,'url':url,'source':'Example',
                 'date_jst':DAY,'published_utc':'2026-11-29T16:00:00+00:00',
                 'date_quality':'article_metadata','link_role':'article','triage':'review'}, **kw)


def payload(group, rows, unknown=()):
    return {'group':group,'date_jst':DAY,'items':rows,'date_unknown':list(unknown)}


class PreflightTests(unittest.TestCase):
    def test_all_groups_and_unknown_topic(self):
        for g, topics in GROUP_TOPICS.items():
            with self.subTest(group=g):
                rows=[row('A sufficiently long news title for each topic '+t,t) for t in topics]
                rows.append(row('Additional category candidate','unrecognized_topic'))
                info,md,audit=build_pack(payload(g,rows),STATE)
                self.assertEqual(info['candidate_count'],len(rows))
                self.assertEqual(info['group'],g)
                ids=[r['row'] for c in audit['clusters'].values() for r in c['rows']]
                self.assertEqual(sorted(ids),list(range(len(rows))))
                self.assertEqual(len(re.findall(r'^C\d+ ',md,re.M)),info['group_count'])

    def test_same_title_preserves_links_and_date_variants(self):
        t='A long headline about an announced new product'
        rows=[row(t,url='https://example.org/a?utm_source=one'),row(t,url='https://example.org/a?utm_source=two'),row(t,url='https://other.org/b',published_utc='2026-11-30T02:00:00+00:00')]
        info,md,a=build_pack(payload('audio',rows),STATE)
        self.assertEqual(info['group_count'],1)
        self.assertEqual(len(next(iter(a['clusters'].values()))['rows']),3)
        self.assertIn('直接URL 2本',md)
        self.assertIn('日時根拠差あり',md)

    def test_product_variants_not_grouped(self):
        rows=[row('Manufacturer announces new Model X Pro headphones'),row('Manufacturer announces new Model X Pro+ headphones')]
        self.assertEqual(build_pack(payload('audio',rows),STATE)[0]['group_count'],2)

    def test_market_stage_not_grouped(self):
        rows=[row('Manufacturer launches model overseas preorders today'),row('Manufacturer launches model overseas general sales today')]
        self.assertEqual(build_pack(payload('audio',rows),STATE)[0]['group_count'],2)

    def test_monitor_observations_not_grouped(self):
        t='ChatGPT official help page changed observation'
        rows=[row(t,published_utc=None,timestamp_basis='page_change_observed',date_quality='observed_change',date_jst=None)]*2
        i,md,_=build_pack(payload('pc_ai',[],rows),STATE)
        self.assertEqual(i['group_count'],2)
        self.assertIn('日時不明 observed_change',md)

    def test_discovery_link_removed_from_compact_only(self):
        url='https://news.google.com/rss/articles/'+'X'*400
        r=row('A long title for a search result - Example',url=url,link_role='discovery_link',date_quality='discovery_index')
        _,md,a=build_pack(payload('games_handhelds',[r]),STATE)
        self.assertNotIn(url,md)
        self.assertIn('見出し検索',md)
        self.assertIn('discovery_index',md)
        self.assertEqual(next(iter(a['clusters'].values()))['rows'][0]['url'],url)

    def test_jst_rollover(self):
        _,md,_=build_pack(payload('pc_ai',[row('A news title about a new model')]),STATE)
        self.assertIn('11/30 01:00 article_metadata',md)

    def test_different_date_rejected(self):
        p=payload('pc_ai',[]);p['date_jst']='2026-11-29'
        with self.assertRaises(ValueError):build_pack(p,STATE)

    def test_monitor_hints_only_pc_ai(self):
        state=dict(STATE,monitor_health=[{'source_id':'pc_ai-openai-help','url':'https://example.org/help','status':'changed'}])
        self.assertIn('ページ監視の補完候補',build_pack(payload('pc_ai',[]),state)[1])
        self.assertNotIn('example.org/help',build_pack(payload('audio',[]),state)[1])

    def test_group_specific_priority(self):
        for g,t in [('motorsport','角田裕毅の動向'),('pc_ai','ChatGPT 利用制限'),('games_handhelds','RPCS3 update'),('audio','Portable DAC launch')]:
            i,_,_=build_pack(payload(g,[row(t)]),STATE)
            self.assertEqual(i['lane_counts'].get('priority'),1)

    def test_parts_preserve_candidate_lines(self):
        rows=[row('Long candidate title about product model '+str(i)) for i in range(100)]
        info,md,_=build_pack(payload('pc_ai',rows),STATE)
        with tempfile.TemporaryDirectory() as td:
            entries=write_parts(Path(td),info,md,limit=1200)
            texts=[(Path(td)/e['path']).read_text() for e in entries]
            self.assertGreater(len(entries),1)
            self.assertEqual([x for t in texts for x in re.findall(r'^C\d+ .*$',t,re.M)],re.findall(r'^C\d+ .*$',md,re.M))
            for e,t in zip(entries,texts):self.assertEqual(e['sha256'],digest(t))

    def test_publish_failure_isolated_and_old_marker_invalidated(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            for g in GROUP_TOPICS:(p/f'{g}.json').write_text(json.dumps(payload(g,[row('Test news candidate')])))
            before={f.name:f.read_bytes() for f in p.glob('*.json')}
            good=publish_pack(p,STATE)
            self.assertEqual(good['status'],'candidate_routing_only')
            self.assertEqual(before,{f.name:f.read_bytes() for f in p.glob('*.json')})
            (p/'audio.json').write_text('{}')
            bad=publish_pack(p,STATE)
            self.assertEqual(bad['status'],'partial')
            self.assertEqual(bad['groups']['audio']['status'],'failed')
            self.assertEqual(bad['groups']['pc_ai']['status'],'candidate_routing_only')
            self.assertEqual(json.loads((p/'work_v04/index.json').read_text()),bad)


if __name__=='__main__':unittest.main()
