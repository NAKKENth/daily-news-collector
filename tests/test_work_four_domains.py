import hashlib
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from test_v04 import DAY, STATE, payload, row
from work_domains import classify, investigation_lane
from work_four_domains import DOMAINS, READY, publish_pack
from work_v04 import GROUP_TOPICS, publish_pack as publish_legacy

OLDER = '2026-11-29'


def candidate(headline, topic, **fields):
    return row(headline, topic=topic, **fields)


def placement(headline, old_group, old_topic):
    return classify(candidate(headline, old_topic), old_group)[:2]


class OwnershipTests(unittest.TestCase):
    def test_hardware_is_distinct_from_the_software_it_runs(self):
        for headline, legacy_topic, expected in (
            ('OpenAI unveils an AI accelerator for ChatGPT inference', 'ai', ('pc_hardware', 'ai_hardware')),
            ('NVIDIA launches an AI GPU for local LLMs', 'ai', ('pc_hardware', 'ai_hardware')),
            ('Claude now runs locally on a new NVIDIA GPU', 'pc', ('ai', 'local_ai')),
            ('OpenCode Mobile lets smartphones control an AI coding agent', 'smartphones', ('ai', 'agents')),
            ('Claude adds a new monthly usage limit on iPhone', 'smartphones', ('ai', 'plans_limits')),
            ('Amazon unveils new open-weight AI model, faster chip at annual conference', 'ai', ('ai', 'models')),
            ('Amazon unveils a Trainium AI chip and new open-weight model', 'ai', ('pc_hardware', 'ai_hardware')),
            ('NVIDIA launches a dedicated ChatGPT device', 'ai', ('pc_hardware', 'ai_hardware')),
            ('Google releases Nano Banana with new image generation features', 'ai', ('ai', 'image_video')),
        ):
            with self.subTest(headline=headline):
                self.assertEqual(placement(headline, 'pc_ai', legacy_topic), expected)

    def test_device_and_accessory_boundaries(self):
        for headline, group, topic, expected in (
            ('New OnePlus 16 phone launches with Snapdragon and 12 GB LPDDR5X', 'pc_ai', 'pc', ('games_mobile_audio', 'smartphones')),
            ('TSMC raises wafer capacity for future iPhone chips', 'pc_ai', 'smartphones', ('pc_hardware', 'semiconductors')),
            ('LPDDR5X prices climb as smartphone demand rebounds', 'pc_ai', 'smartphones', ('pc_hardware', 'memory_storage')),
            ('BOE starts making OLED iPad Air displays', 'pc_ai', 'smartphones', ('pc_hardware', 'displays')),
            ('ASUS launches a gaming OLED monitor', 'games_handhelds', 'peripherals', ('pc_hardware', 'displays')),
            ('A gaming wheelbase for Windows gets a new firmware release', 'pc_ai', 'pc', ('games_mobile_audio', 'game_peripherals')),
            ('Corsair launches a gaming mouse for esports', 'pc_ai', 'pc', ('games_mobile_audio', 'game_peripherals')),
            ('Logitech launches a productivity keyboard', 'pc_ai', 'pc', ('pc_hardware', 'pc_peripherals')),
            ('ROG Ally handheld launches with the new Ryzen chip', 'pc_ai', 'pc', ('games_mobile_audio', 'handhelds')),
            ('FiiO BTR25 brings LDAC to its Bluetooth DAC', 'audio', 'portable_dac', ('games_mobile_audio', 'bluetooth_dac')),
            ('USB Audio compatibility update comes to portable DACs', 'audio', 'portable_dac', ('games_mobile_audio', 'portable_dac')),
            ('iLoud Micro Monitor 2 Review', 'audio', 'portable_dac', ('games_mobile_audio', 'portable_dac')),
        ):
            with self.subTest(headline=headline):
                self.assertEqual(placement(headline, group, topic), expected)
        for headline in ('GeForce 8800 GTX - 20 Years of a Legend', 'IT THINKS! - Build Your Own GPU'):
            with self.subTest(headline=headline):
                listing = candidate(headline, 'handhelds', publisher='Steam', link_role='discovery_link')
                self.assertEqual(classify(listing, 'games_handhelds')[:2], ('games_mobile_audio', 'handhelds'))

    def test_audit_requires_clear_evidence(self):
        for headline, description, expected in (
            ('Hulu + Live TV and premium add-ons are coming to Disney+', '', 'unrelated_entertainment'),
            ('Google Pixel 11 news and reviews, page 2 of 12', '', 'index_or_navigation'),
            ('Gift a gaming controller for less than half price', '', 'retail_or_referral_promotion'),
            ('Gift a controller for less than half price', 'The new firmware adds USB Audio support', None),
            ('Apple TV adds movies and a low-latency USB Audio mode', '', None),
            ('Hulu + Live TV is coming to Disney+', 'Claude now lets viewers search TV episodes', None),
            ('Game controller roadmap still uncertain', '', None),
            ('Television service changes discussed at an event', '', None),
            ('ChatGPT Desktop Referral Promotions', '', None),
            ('ChatGPT Free referral campaign', '', None),
            ('Samsung 27-inch Essential monitor drops to a record low', '', 'retail_or_referral_promotion'),
            ('DDR5 market prices drop to a record low', '', None),
        ):
            with self.subTest(headline=headline):
                item = candidate(headline, 'ai', description=description)
                group, topic, _ = classify(item, 'pc_ai')
                lane, reason = investigation_lane(item, 'pc_ai', group, topic)
                self.assertEqual(reason, expected)
                self.assertEqual(lane == 'audit', bool(expected))
        for description, expected in (('', 'out_of_scope_studio_speaker'), ('Adds USB Audio mode', None)):
            item = candidate('iLoud Micro Monitor 2 Review', 'portable_dac', description=description)
            group, topic, _ = classify(item, 'audio')
            self.assertEqual(investigation_lane(item, 'audio', group, topic)[1], expected)


class PublicationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.report = self.root / 'latest'
        self.report.mkdir()
        self.out = self.root / 'archive' / DAY / 'work_four_domains'
        self.sources = [{'id': 'pc_ai-help', 'group': 'pc_ai', 'topic': 'ai', 'label': 'Help', 'kind': 'manual'}]
        self.state = dict(STATE, source_health=[{'source_id': 'pc_ai-help', 'status': 'manual'}],
                          monitor_health=[{'source_id': 'pc_ai-help', 'status': 'failed', 'url': 'https://example.org/help'}])

        self.original = candidate('OpenAI unveils an AI accelerator for ChatGPT inference', 'ai')
        monitor = candidate('Model Release Notes observed', 'ai', published_utc=None, url='https://example.org/help',
                            date_jst=None, timestamp_basis='page_change_observed')
        self.monitor = [dict(monitor, id=str(n)) for n in (1, 2)]
        self.recovered = candidate('New OnePlus 16 phone launches', 'smartphones', date_jst=OLDER,
                                   recovered_at_utc=STATE['generated_at_utc'], published_utc=OLDER + 'T01:00:00Z')
        self.write(self.report / 'coverage.json', {'generated_at_utc': STATE['generated_at_utc'], 'sources': []})
        for g in GROUP_TOPICS:
            active, unknown, recovered = ([self.original], self.monitor, [self.recovered]) if g == 'pc_ai' else ([], [], [])
            self.write(self.report / f'{g}.json', payload(g, active, unknown))
            self.write(self.report / f'{g}_recovery.json', {'group': g, 'target_date_jst': DAY, 'items': recovered})

    def write(self, path, data):
        path.write_text(json.dumps(data), encoding='utf-8')

    def publish(self):
        return publish_pack(self.report, self.state, self.sources, self.out)

    def verify_file(self, file, path=None):
        data = (path or self.out / file['path']).read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), file['sha256'])
        self.assertEqual(len(data), file['bytes'])
        self.assertEqual(len(data.decode('utf-8')), file['chars'])
        return data.decode('utf-8')

    def test_index_hashes_rows_and_legacy_compatibility(self):
        publish_legacy(self.report, self.state)
        before = {p: p.read_bytes() for p in self.report.rglob('*') if p.is_file()}
        descriptor = self.publish()
        self.assertEqual(descriptor['status'], READY)
        self.assertEqual(descriptor['index']['path'], f'data/archive/{DAY}/work_four_domains/index.json')
        index = json.loads(self.verify_file(descriptor['index'], self.out / 'index.json'))
        self.assertEqual(set(index['groups']), set(DOMAINS))
        self.assertEqual(before, {p: p.read_bytes() for p in self.report.rglob('*') if p.is_file()})
        coverage = json.loads(self.verify_file(index['coverage']))
        self.assertEqual(coverage['source_ids_by_group']['motorsport'], [])
        self.assertEqual(coverage['source_ids_by_group']['ai'], ['pc_ai-help'])
        expected = {
            ('pc_hardware', 'current'): [self.original], ('ai', 'current'): self.monitor,
            ('games_mobile_audio', 'recovery'): [self.recovered],
        }
        for group, sections in index['groups'].items():
            for name in ('current', 'recovery'):
                section = sections[name]
                with self.subTest(group=group, section=name):
                    md = self.verify_file(section['markdown'])
                    parts = [self.verify_file(part) for part in section['parts']]
                    rows = json.loads(self.verify_file(section['audit']))['candidates']
                    self.assertEqual([r['candidate'] for r in rows], expected.get((group, name), []))
                    ids = re.findall(r'^[CR]\d+(?= )', ''.join(parts), re.M)
                    self.assertCountEqual(ids, [r['candidate_id'] for r in rows])
                    self.assertIn('収集補完対象' if name == 'current' else '元のJST日付', md)
                    if (group, name) == ('games_mobile_audio', 'recovery'):
                        self.assertIn('元の日付 ' + OLDER, md)
        self.assertIn('ページ監視の補完候補', (self.out / 'ai.md').read_text(encoding='utf-8'))
        self.assertEqual(self.publish(), descriptor)

    def test_daily_only_keeps_originals_and_groups_exact_article_copies(self):
        one = candidate('xbased emulator version 1.2 release', 'emulators', id='a',
                        url='https://example.org/release?utm_source=one', description='New features')
        duplicate = dict(one, id='b', url='https://example.org/release?utm_source=two')
        changed = dict(one, id='c', title='xbased emulator version 1.3 release')
        different_time = dict(one, id='d', published_utc='2026-11-29T17:00:00+00:00')
        different_facts = dict(one, id='e', description='Different features')
        generic = dict(one, id='f', link_role='discovery_link', url='https://news.google.com/one')
        generic_other = dict(generic, id='g', url='https://news.google.com/two')
        rows = [one, duplicate, changed, different_time, different_facts, generic, generic_other]
        self.write(self.report / 'games_handhelds.json', payload('games_handhelds', rows))
        descriptor = self.publish()
        index = json.loads(self.verify_file(descriptor['index'], self.out / 'index.json'))
        section = index['groups']['games_mobile_audio']
        daily = section['daily']
        self.assertEqual(daily['policy'], 'current_only')
        self.assertEqual(daily['candidate_count'], len(rows))
        self.assertEqual(daily['confirmation_units'], len(rows) - 1)
        self.assertEqual(sum(map(len, daily['aliases'].values())), 1)
        markdown = self.verify_file(daily['markdown'])
        self.assertNotIn('New OnePlus 16 phone launches', markdown)  # recovered only
        self.assertIn('xbased emulator version 1.3 release', markdown)
        lines = re.findall(r'^C\d+ .*$', markdown, re.M)
        self.assertEqual(lines, re.findall(r'^C\d+ .*$', ''.join(self.verify_file(f) for f in daily['parts']), re.M))
        self.assertEqual(len(lines), len(rows) - 1)
        audit = json.loads(self.verify_file(section['current']['audit']))['candidates']
        self.assertEqual([x['candidate'] for x in audit], rows)

    def test_mismatched_inputs_keep_last_completed_snapshot(self):
        self.publish()
        old_index = (self.out / 'index.json').read_bytes()
        self.write(self.report / 'coverage.json', {'generated_at_utc': 'stale'})
        with self.assertRaisesRegex(ValueError, 'Coverage snapshot mismatch'):
            self.publish()
        self.assertEqual((self.out / 'index.json').read_bytes(), old_index)

    def test_parts_keep_every_candidate_once_across_chunks(self):
        rows = [
            candidate(f'New Ryzen CPU revisión {n} ' + '新' * 420, 'pc', id=str(n),
                      url=f'https://example.org/{n}')
            for n in range(150)
        ]
        self.write(self.report / 'pc_ai.json', payload('pc_ai', rows))
        self.publish()
        index = json.loads((self.out / 'index.json').read_text(encoding='utf-8'))
        section = index['groups']['pc_hardware']['current']
        self.assertGreater(len(section['parts']), 1)
        lines = []
        for part in section['parts']:
            self.assertLessEqual(part['chars'], 40000)
            lines.extend(re.findall(r'^C\d+ .*$', self.verify_file(part), re.M))
        self.assertEqual(lines, re.findall(r'^C\d+ .*$', self.verify_file(section['markdown']), re.M))
        self.assertEqual(len(lines), len(rows))
        daily = index['groups']['pc_hardware']['daily']
        self.assertGreater(len(daily['parts']), 1)
        for part in daily['parts']:
            self.assertLessEqual(part['chars'], 40000)
        self.assertEqual(
            re.findall(r'^C\d+ .*$', self.verify_file(daily['markdown']), re.M),
            re.findall(r'^C\d+ .*$', ''.join(self.verify_file(p) for p in daily['parts']), re.M),
        )


if __name__ == '__main__':
    unittest.main()
