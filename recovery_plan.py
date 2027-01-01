"""Bounded same-day source refreshes and aggregate, content-free measurements."""
from datetime import date, timedelta
import json
from work_pickup import JST, utc, utc_clock, verify_snapshot, DOMAINS, article_keys, facts

IMPORTANT = set("""
motorsport-formula-1-official motorsport-super-gt-official motorsport-racer
motorsport-ewrc-results motorsport-autosport-web pc_ai-openai-help pc_ai-reuters-ai
pc_ai-artificial-analysis audio-headfonics audio-moondrop audio-sony-audio
audio-technics games_handhelds-trimui
""".split())

def usable(h):
    return (h['status'] in ('ok','empty') or bool(h.get('direct_methods'))
            or h.get('search_status') in ('ok','empty'))

def github_failures(health):
    return sum(h['status'] in ('partial','failed') or bool(h.get('last_retry_status'))
               for h in health if h.get('method','').startswith(('github_','release_atom')))

def outstanding(m, sources):
    gh={s['id'] for s in sources if s['kind'].startswith('github_')}
    failed={h['source_id'] for h in m['source_health']
            if h['status'] not in ('manual','skipped') and not usable(h)}
    failed.update(h['source_id'] for h in m.get('monitor_health',[]) if h['status']=='failed')
    failed.update(h['source_id'] for h in m['source_health'] if h.get('fallback_atom') or h.get('last_retry_status')
                  or (h['source_id'] in gh and h['status']=='partial'))
    deferred={h['source_id'] for h in m['source_health']
              if h.get('search_status','').startswith(('failed','deferred'))}
    return failed & (IMPORTANT|gh), failed|deferred

def late_morning_slot(schedule, day, now):
    # Keep the separate daytime rediscovery cron and the final core pass intact.
    return schedule in ('47 15 * * *','17 18 * * *','27 20 * * *','18 21 * * *') and now>=utc_clock(day,6,0)


def plan(m, sources, now, *, gaps_only=False):
    """Return a subset of source IDs. The last scan of the day includes core feeds."""
    day=date.fromisoformat(m['target_date_jst'])
    if now.astimezone(JST).date()!=day+timedelta(days=1):
        return set()
    age=now-utc(m['generated_at_utc'])
    if age<timedelta(minutes=30):
        return set()
    urgent,gaps=outstanding(m,sources)
    active={s['id'] for s in sources if s['kind']!='manual'}
    if now<utc_clock(day,4,17):
        gaps=urgent
    if utc_clock(day,5,35)<=now<utc_clock(day,6,0):
        return set()
    periodic=set() if gaps_only else periodic_ids(m,sources,now)
    gaps.update(periodic)
    retry=m.get('google_retry_after_utc')
    if retry and utc(retry)>now:
        blocked={h['source_id'] for h in m['source_health']
                 if h.get('search_status') in ('deferred_rate_limit','failed','deferred_budget')}
        independent={s['id'] for s in sources if s.get('monitor_pages') or s.get('listing_urls')
                     or s.get('direct_discovery') or s['kind']!='news' or s['id'] in IMPORTANT}
        monitor_failures={h['source_id'] for h in m.get('monitor_health',[]) if h['status']=='failed'}
        done={h['source_id'] for h in m['source_health'] if h.get('direct_methods')}
        gaps-=(blocked-independent) | ((blocked & done)-periodic-monitor_failures)
    return gaps & active

def periodic_ids(m,sources,now):
    """Scheduled rediscovery still checks previously healthy feeds."""
    day=date.fromisoformat(m['target_date_jst'])
    if now>=utc_clock(day,15,0) and not m.get('final_scan'):
        return IMPORTANT | {s['id'] for s in sources if s.get('tier')=='core'}
    stamp=m.get('last_incremental_utc') or m['generated_at_utc']
    if now>=utc_clock(day,6,0) and now-utc(stamp)>=timedelta(hours=3):
        return {s['id'] for s in sources if s['kind'] in ('github_releases','rss')
                or s.get('monitor_pages')}
    return set()


def retry_routes(m,sources,now,*,gaps_only=False):
    """Narrow retries to unresolved methods. Do not mutate the source catalog."""
    old={h['source_id']:h for h in m['source_health']}
    done={h['url'] for h in m.get('monitor_health',[]) if h['status']!='failed'}
    periodic=set() if gaps_only else periodic_ids(m,sources,now)
    routes=[]
    for src in sources:
        sid=src['id']
        h=old.get(sid)
        if not h or sid in periodic:
            routes.append(src)
            continue
        s=dict(src)
        if s.get('monitor_pages'):
            s['monitor_pages']=[p for p in s['monitor_pages'] if p['url'] not in done]
        if h.get('fallback_atom') and s['kind']=='github_releases':
            s['_reuse_atom']=True
        elif h.get('direct_methods') and h.get('search_status','').startswith(('failed','deferred')):
            s['_search_only']=True
        elif s.get('monitor_pages') and usable(h) and not h.get('last_retry_status') and not (
                s['kind'].startswith('github_') and h['status']=='partial'):
            s['_monitor_only']=True
        routes.append(s)
    return routes


def baseline(root, day, now):
    path=root/'data/latest/manifest.json'
    if not path.is_file():
        return None
    try:
        m=json.loads(path.read_text())
        if m['target_date_jst']!=str(day) or m['scope']!='all':
            return None
        snap=verify_snapshot(lambda p:(root/p).read_bytes(),day,now)
        return m,snap
    except (OSError,ValueError,KeyError,IndexError,TypeError,AttributeError):
        return None

def merge_health(old, fresh, key):
    # Retain successful routes for this news day, but record failed refreshes.
    merged={h[key]:dict(h) for h in old}
    for h in fresh:
        prev=merged.get(h[key])
        if h['status']=='skipped' and prev:
            continue
        if prev and key=='source_id' and h.get('search_only'):
            combined=dict(prev,search_status=h['search_status'],search_needed=True)
            if h['search_status'] in ('ok','empty'):
                errors=[e for e in prev.get('errors',[]) if not e.startswith('search:')]
                combined.update(status='partial' if errors else 'ok',errors=errors,error='; '.join(errors)[:500],
                                items=prev.get('items',0)+h['items'],
                                method='+'.join(prev['direct_methods']+['news']),
                                hit_cap=bool(prev.get('hit_cap') or h.get('hit_cap')))
                combined.pop('last_retry_status',None)
                combined.pop('last_retry_error',None)
            else:
                combined.update(status='partial',last_retry_error=h.get('error','')[:150])
            merged[h[key]]=combined
        elif prev and key=='source_id' and usable(prev) and not usable(h):
            merged[h[key]]=dict(prev,last_retry_status=h['status'],last_retry_error=h.get('error','')[:150])
        elif prev and key=='url' and h['status']=='unchanged' and prev['status']=='changed':
            continue
        else:
            merged[h[key]]=h
    return list(merged.values())

def measure(current, old, index, cached, observed):
    measures={}
    for group,rows in current.items():
        d=index['groups'][group]['daily']
        known={key:facts(x['candidate']) for x in old.get(group,[])
               for key in article_keys(x['candidate'])}
        hidden=set(d.get('parked',{}))|set(d.get('supplement_ids',{}))
        aliases={i for ids in d.get('aliases',{}).values() for i in ids}
        new=[]
        updated=0
        for x in rows:
            row=x['candidate']
            overlap=article_keys(row) & known.keys()
            if overlap:
                updated+=int(all(known[k]!=facts(row) for k in overlap))
            elif old or row['id'] not in cached:
                new.append(x)
        fresh=[x for x in new if x['candidate_id'] not in hidden|aliases]
        ids={x['candidate']['id'] for x in rows}
        measures[group]=dict(raw=len(rows),cached=len(ids & cached),
            cache_only=len((ids & cached)-observed),new_candidates=len(new),updated=updated,
            new_primary=len(fresh),new_priority=sum(x['lane']=='priority' for x in fresh),
            aliases=len(aliases),parked=len(d.get('parked',{})),supplement=d.get('supplement_count',0),
            primary=d['confirmation_units'],chars=d['markdown']['chars'])
    return measures

def findings(groups, gh_failures, runs):
    result=[]
    def flag(key,level,value):
        if level:
            result.append(dict(metric=key,level=level,value=value))
    def rate(key,working,attempted,low,critical):
        if attempted:
            v=100*working/attempted
            flag(key,'critical' if v<critical else 'warning' if v<low else None,round(v,2))
    rate('all_percent',sum(g['working'] for g in groups.values()),
         sum(g['attempted'] for g in groups.values()),90,80)
    for name,g in groups.items():
        rate(name+'_percent',g['working'],g['attempted'],80,65)
    flag('github_failures','critical' if gh_failures>=10 else 'warning' if gh_failures>=3 else None,gh_failures)
    delay=max((r.get('schedule_delay_seconds') or 0 for r in runs),default=0)
    flag('schedule_delay_seconds','critical' if delay>=7200 else 'warning' if delay>=1800 else None,delay)
    streak=worst=0
    for r in sorted((x for x in runs if x.get('rescue')),key=lambda x:x['created_jst']):
        if r['state'] in ('failure','cancelled','timed_out','action_required'):
            streak+=1
            worst=max(worst,streak)
        elif r['state']=='success':
            streak=0
    flag('consecutive_rescue_failures','critical' if worst>=2 else 'warning' if worst else None,worst)
    return result


def unobserved_slots(runs,day,now):
    # Unseen runs have no actual start time. Report a lower bound separately.
    seen={utc(r['scheduled_jst']) for r in runs if r.get('scheduled_jst')}
    missing=[]
    for h,m in [(0,11),(0,47),(3,17),(5,27)]:
        slot=utc_clock(day,h,m)
        age=int((now-slot).total_seconds())
        if slot not in seen and age>=1800:
            missing.append(dict(metric='schedule_unobserved_'+slot.astimezone(JST).strftime('%H%M'),
                                level='critical' if age>=7200 else 'warning',value=age))
    return missing
