"""Bounded, content-free collector measurements. All window boundaries are JST."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import json
import os
import sqlite3
from pathlib import Path
import time
from zoneinfo import ZoneInfo

JST=ZoneInfo('Asia/Tokyo')


class Timing:
    def __init__(self):
        self.start=self.last=time.perf_counter()
        self.phases={}

    def mark(self,key):
        now=time.perf_counter()
        self.phases[key]=round((now-self.last)*1000,2)
        self.last=now

    def report(self,attempts):
        workers=Counter()
        for h in attempts:
            workers[h.get('direct_group','other')]+=h.get('direct_ms',0)
        return dict(wall_ms=round((self.last-self.start)*1000,2),phases_ms=self.phases,
                    parallel_worker_ms={k:round(v,2) for k,v in workers.items()})


def timed_collect(fn,src,*args):
    start=time.perf_counter()
    items,h=fn(src,*args)
    if not (src.get('_monitor_only') or src.get('_search_only')):
        h['direct_ms']=round((time.perf_counter()-start)*1000,2)
        h['direct_group']='github' if src['kind'].startswith('github_') else 'feed_and_pages'
    return items,h


def local_day(stamp):
    return datetime.fromisoformat(stamp).astimezone(JST).date()


def history(db,day,days=30):
    records=[]
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_metrics'").fetchone():
            return records
        for d,raw in db.execute('SELECT day,counts FROM source_metrics WHERE day BETWEEN ? AND ? ORDER BY stamp',
                                (str(day-timedelta(days=days-1)),str(day))):
            try:
                data=json.loads(raw)
                if not isinstance(data,dict) or not all(
                        isinstance(row,dict) and {'attempts','working'}<=row.keys()
                        and all(isinstance(n,(int,float)) and n>=0 for n in row.values())
                        for row in data.values()):
                    raise ValueError('Invalid measurements')
                records.append((d,data))
            except (ValueError,TypeError):
                print('::warning::Ignoring invalid source measurement')
    except sqlite3.Error:
        print('::warning::Search priority history unavailable')
    return records


def aggregate(records,day,days):
    totals=defaultdict(Counter)
    streak=Counter()
    seen=defaultdict(set)
    cutoff=str(day-timedelta(days=days-1))
    for d,counts in records:
        if not cutoff<=d<=str(day):
            continue
        for sid,row in counts.items():
            totals[sid].update(row)
            seen[sid].add(d)
            if row['attempts']:
                streak[sid]=0 if row['working'] else streak[sid]+1
    result={}
    for sid,c in sorted(totals.items()):
        n=c['attempts']
        hits=c['hits']
        result[sid]=dict(observed_days=len(seen[sid]),attempts=n,working=c['working'],
            availability_pct=round(100*c['working']/n,1) if n else None,
            deferred=c['deferred'],unique=c['unique'],priority=c['priority'],
            duplicate_pct=round(100*c['duplicates']/hits,1) if hits else None,
            avg_ms=round(c['ms']/n,1) if n else None,consecutive_errors=streak[sid])
    return result


def record(db,stamp,attempts,results,current,index,cached,monitors):
    from recovery_plan import usable
    # Only primary items in the four-domain routing table count as useful yield.
    primary=set()
    priority=set()
    for group,rows in current.items():
        daily=index['groups'][group]['daily']
        hidden=set(daily.get('parked',{}))|set(daily.get('supplement_ids',{}))
        hidden.update(i for ids in daily.get('aliases',{}).values() for i in ids)
        for row in rows:
            if row['candidate_id'] not in hidden:
                key=row['candidate']['id']
                primary.add(key)
                if row['lane']=='priority':
                    priority.add(key)
    page_ms=Counter()
    for m in monitors:
        page_ms[m['source_id']]+=m.get('ms',0)
    counts={}
    for h in attempts:
        sid=h['source_id']
        deferred=h.get('search_status','').startswith('deferred')
        tried=not deferred or bool(h.get('direct_methods') or h.get('errors'))
        counts[sid]=dict(attempts=int(tried),working=int(tried and usable(h)),deferred=int(deferred),
            ms=round(h.get('direct_ms',0)+h.get('search_ms',0)+h.get('prefetch_ms',0)+page_ms[sid],2)
            if tried else 0)
        if alt:=h.get('alternate_id'):
            counts[alt]=dict(attempts=1,working=int('alternate_source' in h),deferred=0,
                             ms=h.get('alternate_ms',0))
            if tried:
                counts[sid]['ms']=max(0,counts[sid]['ms']-counts[alt]['ms'])
    hits=defaultdict(list)
    owners=defaultdict(set)
    for x in results:
        if x['id'] in primary:
            hits[x['source_id']].append(x['id'])
            owners[x['id']].add(x['source_id'])
    for sid,row in counts.items():
        fresh={key for key in hits[sid] if key not in cached and len(owners[key])==1}
        row.update(hits=len(hits[sid]),duplicates=len(hits[sid])-len(fresh),
                   unique=len(fresh),priority=len(fresh & priority))
    day=local_day(stamp)
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS source_metrics(stamp TEXT PRIMARY KEY, day TEXT, counts TEXT)')
        db.execute('DELETE FROM source_metrics WHERE day < ?',(str(day-timedelta(days=29)),))
        db.execute('INSERT OR REPLACE INTO source_metrics VALUES(?,?,?)',
                   (stamp,str(day),json.dumps(counts,separators=(',',':'))))
    records=history(db,day)
    return {str(n)+'d':aggregate(records,day,n) for n in (7,30)}


def rank(s,h,state,metrics):
    from recovery_plan import IMPORTANT
    if h.get('direct_methods') or h.get('search_only'):
        return 4
    important=s['id'] in IMPORTANT or (s.get('tier')=='core' and s.get('role') in ('official','developer'))
    # A third-party fallback may cover the topic, but never replaces this publisher.
    if h.get('alternate_target_items',h.get('alternate_items')):
        return 2 if important else 3
    if important:
        return 1 if state[2] and state[0]>state[1] else 0
    if s.get('role')=='specialist' and metrics.get('unique',0)>=2 and (
            metrics.get('priority',0) or metrics['unique']>=metrics.get('attempts',1)):
        return 2
    return 3


def coverage(rows):
    from recovery_plan import usable
    active=[h for h in rows if h['status'] not in ('manual','skipped')]
    if not active:
        return None
    n=sum(map(usable,active))
    return dict(working=n,total=len(active),percent=round(100*n/len(active),1))


def decision(reason):
    if name:=os.getenv('GITHUB_OUTPUT'):
        with open(name,'a') as f:
            print('decision='+reason,file=f)


def update_file(**fields):
    path=Path('collection-quality.json')
    if path.exists():
        data=json.loads(path.read_text())
        data.update(fields)
        path.write_text(json.dumps(data,ensure_ascii=False,indent=2))
