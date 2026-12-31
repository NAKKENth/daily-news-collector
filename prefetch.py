"""Early discovery batch. Never publishes a Work reference or changes the target day."""
import json
from datetime import datetime, timedelta
import gzip
import base64
import binascii
import zlib
import collector as c

KEY = 'morning_prefetch_v1'
LIMIT = 32


def encode(payload):
    return base64.b64encode(gzip.compress(json.dumps(payload,ensure_ascii=False).encode(),mtime=0)).decode()


def decode(row):
    try:
        data = json.loads(gzip.decompress(base64.b64decode(row[0],validate=True)))
        return data if isinstance(data,dict) else {}
    except (ValueError, OSError, EOFError, zlib.error, binascii.Error, TypeError):
        return {}


def eligible(day, now):
    local = now.astimezone(c.JST)
    return (local.date() - timedelta(days=1)).isoformat() == day and 0 <= local.hour < 3


def plan(db, catalog, rotation):
    # Earlier releases marked incremental exports 'all'. Ignore their skipped rows.
    wanted=set()
    previous={}
    for (raw,) in db.execute("SELECT status_json FROM runs WHERE scope='all' ORDER BY run_time_utc DESC"):
        statuses=json.loads(raw)
        if not statuses or any(h.get('status')=='skipped' for h in statuses):
            continue
        previous={h['source_id']:h for h in statuses}
        wanted={h['source_id'] for h in statuses if h.get('search_needed') or h.get('prefetched_at_utc')}
        break
    states = {r[0]:r[1:] for r in db.execute('SELECT source_id,last_attempt,last_success,pending FROM search_state')}
    sources = [s for s in catalog if s['kind'] in ('rss','news') and
               (s['id'] in wanted or s.get('search_supplement') or states.get(s['id'],(0,0,0))[2])]
    day=c.now_utc().astimezone(c.JST).date()
    metrics=c.obs.aggregate(c.obs.history(db,day,7),day,7)
    return c.search_order(sources,states,rotation,previous,metrics)[:LIMIT]


def run(day, root=c.PATH_ROOT):
    now = c.now_utc()
    if not eligible(day, now):
        return 'outside_window'
    from morning_schedule import full_ready
    if full_ready(root, datetime.fromisoformat(day).date(), now):
        return 'full_already_ready'
    path = root/'data'/'news.sqlite'
    if path.exists() and path.stat().st_size >= 90 * 1024 * 1024:
        # This job stages only SQLite, never the history folder.
        return 'awaiting_maintenance'
    db = c.connect_db(path)
    try:
        row = db.execute('SELECT value FROM collector_state WHERE key=?',(KEY,)).fetchone()
        if row and decode(row).get('day') == day:
            return 'already_done'
        saved = db.execute("SELECT value FROM collector_state WHERE key='news_retry_epoch'").fetchone()
        c.NEWS_RETRY_EPOCH = float(saved[0]) if saved else 0
        if now.timestamp() < c.NEWS_RETRY_EPOCH:
            return 'cooldown'
        catalog = json.loads((root/'sources.json').read_text(encoding='utf-8'))['sources']
        rotation = now.date().toordinal() % 4
        batch = plan(db, catalog, rotation)
        health = [dict(source_id=s['id'],group=s['group'],search_needed=True,direct_methods=[],
                       status='failed',items=0,errors=[],error='',hit_cap=False) for s in batch]
        items = []
        stamp = now.isoformat(timespec='seconds')
        attempted = c.search_pass(db,batch,health,items,stamp,LIMIT,rotation,ordered=True)
        routes = {}
        for s,h in zip(batch,health):
            if h.get('search_status') in ('ok','empty'):
                routes[s['id']] = dict(source=s, cap=h['hit_cap'], count=h['items'],ms=h.get('search_ms',0))
        # Store the successful rows and receipt together. A missing batch is harmless.
        payload = dict(day=day,stamp=stamp,attempted=attempted,routes=routes,items=items)
        db.execute('INSERT OR REPLACE INTO collector_state VALUES (?,?)',(KEY,encode(payload)))
        db.commit()
        return dict(day=day,attempted=attempted,completed=len(routes))
    finally:
        db.close()


def reuse(db,day,now,selected,health,results):
    row = db.execute('SELECT value FROM collector_state WHERE key=?',(KEY,)).fetchone()
    if not row:
        return 0,0
    try:
        batch = decode(row)
        stamp = datetime.fromisoformat(batch['stamp'])
        age = now - stamp
        if batch['day'] != day or not eligible(day,stamp) or not timedelta(0) <= age <= timedelta(hours=5):
            return 0,0
        attempts = int(batch['attempted'])
        if not 0 <= attempts <= LIMIT:
            return 0,0
        hm = {h['source_id']:h for h in health}
        ready = []
        for s in selected:
            sid = s['id']
            record = batch['routes'].get(sid)
            if not record or record['source'] != s:
                continue
            rows = [x for x in batch['items'] if x['source_id']==sid]
            if len(rows) != record['count'] or not all(x.get('id') and x.get('url') for x in rows):
                continue
            ready.append((hm[sid],rows,record['cap'],record.get('ms',0)))
    except (ValueError,TypeError,KeyError,AttributeError):
        return 0,0
    for h,rows,cap,ms in ready:
        h['prefetch_ms']=ms
        results.extend(rows)
        h.update(search_needed=False,search_status='ok' if rows else 'empty',
                 prefetched_at_utc=batch['stamp'],items=h['items']+len(rows),
                 hit_cap=h['hit_cap'] or cap,method='+'.join(h['direct_methods']+['news']))
        h['status']='partial' if h['errors'] else ('ok' if h['items'] else 'empty')
    return attempts,len(ready)


if __name__=='__main__':
    import sys
    print(run(sys.argv[1]))
