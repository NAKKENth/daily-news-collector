from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import morning_schedule as ms
from work_pickup import scheduled_target, utc, utc_clock
import prefetch


class Morning(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.day = date(2026,12,29)

    def test_delayed_evening_0502_becomes_current_all(self):
        stamp = utc_clock(self.day,5,2)
        previous = scheduled_target(stamp,'17 0,6,12 * * *')
        self.assertEqual(str(previous),'2026-12-28')
        self.assertEqual(ms.choose(self.root,stamp,str(previous),'core',48,40),
                         ('2026-12-29','all',64,140))

    def test_early_midnight_slot_and_rollover(self):
        now = utc('2026-12-31T15:47:00Z')
        self.assertEqual(scheduled_target(now,'47 15 * * *'),date(2026,12,31))
        self.assertTrue(prefetch.eligible('2026-12-31',now))
        self.assertEqual(ms.choose(self.root,now,'2026-12-31','all',64,140)[0],'2026-12-31')

    def test_no_duplicate_full_or_stale_overwrite(self):
        now = utc_clock(self.day,3,17)
        with patch('morning_schedule.verify_snapshot',return_value={'scope':'all'}):
            self.assertIsNone(ms.choose(self.root,now,str(self.day),'all',64,140))
            self.assertIsNone(ms.choose(self.root,now,'2026-12-28','core',48,40))
        with patch('morning_schedule.verify_snapshot',return_value={'scope':'core'}):
            self.assertEqual(ms.choose(self.root,now,str(self.day),'core',48,40)[1],'all')

    def test_late_prefetch_promotes_to_rescue(self):
        for h,m,expected in [(0,11,'prefetch'),(0,47,'all'),(5,2,'all'),(5,35,'skip'),(11,0,'skip')]:
            self.assertEqual(ms.discovery_slot(utc_clock(self.day,h,m)),expected)

    def test_corrupt_missing_and_deadline(self):
        path=self.root/'data/latest/manifest.json'
        path.parent.mkdir(parents=True)
        path.write_text('broken')
        for hour,minute,scope in [(5,27,'all'),(5,35,'core'),(6,18,'core'),(21,17,'core')]:
            self.assertEqual(ms.choose(self.root,utc_clock(self.day,hour,minute),str(self.day),
                                      'core',48,40)[1],scope)
