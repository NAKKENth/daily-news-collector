from collections import defaultdict
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import external_start as wake
import work_pickup as w
from test_work_pickup import generation, DAY


def receipt(status='completed', result='success'):
    return {'jobs':[{'status':status,'steps':[{
        'name':'Publish Work reference','conclusion':result,
        'completed_at':w.utc_clock(DAY,1,3).isoformat()}]}]}


class ExternalStart(TestCase):
    def setUp(self):
        self.now = w.utc_clock(DAY,1,17)
        self.pin = dict(target_date_jst=str(DAY),scope='all',validation_status='verified',
                        published_at_utc=w.utc_clock(DAY,1,0).isoformat(),
                        sha='a'*40,publication_run={'id':42,'attempt':1})

    def test_slot_boundaries(self):
        for hour,minute,yes in [(0,47,False),(1,17,True),(2,17,True),(4,17,True),(5,10,True),
                                (5,34,True),(5,35,False),(12,0,False)]:
            self.assertEqual(wake.inside_window(DAY,w.utc_clock(DAY,hour,minute)),yes)
        self.assertFalse(wake.inside_window(DAY,self.now+timedelta(days=1)))
        self.assertTrue(wake.inside_window(date(2026,12,31),w.utc('2026-12-31T20:10:00Z')))
        self.assertEqual(wake.decision(DAY,w.utc_clock(DAY,6,1)),{'action':'skip'})

    @patch('external_start.api')
    def test_keep_success_or_pending(self,api):
        raw = json.dumps(self.pin)
        for status,result,expected in [('completed','success',True),('in_progress',None,True),
                                       ('completed','failure',False)]:
            api.return_value=receipt(status,result)
            self.assertEqual(wake.protected(raw,DAY),expected)
        api.side_effect=TimeoutError
        with self.assertRaises(TimeoutError):
            wake.protected(raw,DAY)
        self.assertFalse(wake.protected('bad',DAY))
        self.assertFalse(wake.protected(raw,DAY+timedelta(days=1)))

    @patch('external_start.git',return_value=b'')
    @patch('external_start.generations')
    def test_collect_only_when_needed(self,history,git):
        history.return_value=defaultdict(list)
        self.assertEqual(wake.decision(DAY,self.now),{'action':'collect'})
        history.return_value[DAY].append(('b'*40,('7','1')))
        before=self.now-timedelta(minutes=3)
        with patch('external_start.commit_file',return_value=b'{"scope":"all"}'), \
             patch('external_start.completed_step',return_value=before), \
             patch('external_start.verify_snapshot') as verify:
            self.assertEqual(wake.decision(DAY,self.now),
                             {'action':'publish','sha':'b'*40,'published_at':before.isoformat()})
            verify.side_effect=ValueError('bad digest')
            self.assertEqual(wake.decision(DAY,self.now),{'action':'collect'})

    def test_second_dispatch_sees_first_publication(self):
        with patch('external_start.git',return_value=b'found'), \
             patch('external_start.commit_file',return_value=json.dumps(self.pin)), \
             patch('external_start.api',return_value=receipt()), \
             patch('external_start.generations') as history:
            self.assertEqual(wake.decision(DAY,self.now),{'action':'skip'})
            history.assert_not_called()

    def test_repair_only_when_needed(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            pin=root/f'data/work/pickup/{DAY}.json'
            pin.parent.mkdir(parents=True)
            pin.write_text(json.dumps(self.pin))
            previous=pin.read_bytes()
            kwargs={'snapshots':[generation('all',-280,'b'*40)]}
            with patch('external_start.api',return_value=receipt()):
                w.publish(root,DAY,{},'repair',self.now,{'id':43,'attempt':1},**kwargs)
                self.assertEqual(pin.read_bytes(),previous)
            with patch('external_start.api',return_value=receipt(result='failure')):
                w.publish(root,DAY,{},'repair',self.now,{'id':43,'attempt':1},**kwargs)
                self.assertEqual(w.read_json(pin)['publication_run']['id'],43)
