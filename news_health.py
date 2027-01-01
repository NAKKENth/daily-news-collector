"""Read-only delivery check using the dated record and immutable collection."""
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
import json, os, re, tempfile
import recovery_audit
from work_pickup import (JST, UTC, DOMAINS, api, completed_step, commit_file, git,
                         utc, utc_clock, usable_record, verify_snapshot, carry_routes)

from news_observe import coverage
from recovery_plan import usable as usable_source, findings, unobserved_slots, github_failures

def summary(index, manifest):
    health={h['source_id']:h for h in manifest['source_health']}
    def owner(s):
        if s['topic']=='smartphones':return 'games_mobile_audio'
        if s['group']=='pc_ai':return 'ai' if s['topic']=='ai' else 'pc_hardware'
        return 'motorsport' if s['group']=='motorsport' else 'games_mobile_audio'
    catalog=json.loads(Path('sources.json').read_text())['sources']
    result={}
    for k in DOMAINS:
        d=index['groups'][k]['daily']
        n=d['confirmation_units']
        routes=[health[s['id']] for s in catalog if s['id'] in health and owner(s)==k
                and health[s['id']]['status'] not in ('manual','skipped')]
        good=sum(map(usable_source,routes))
        item=dict(raw=d['candidate_count'],primary=n,extra=d.get('supplement_count',0),
                  aliases=sum(map(len,d.get('aliases',{}).values())),parked=len(d.get('parked',{})),
                  monitor_merged=sum(len(ids) for cid,ids in d.get('aliases',{}).items()
                                     if d.get('alias_types',{}).get(cid)=='monitor_observations'),
                  parked_reasons=dict(Counter(d.get('parked',{}).values())),
                  extra_reasons=dict(Counter(d.get('supplement_ids',{}).values())),
                  working_percent=round(100*good/len(routes),1) if routes else None,
                  source_status=dict(Counter(h['status'] for h in routes)),
                  unavailable_ids=sorted(h['source_id'] for h in routes if not usable_source(h)),
                  chars=d['markdown']['chars'],attempted=len(routes),working=good,
                  direct_percent=round(100*d['direct_count']/n,1) if n and 'direct_count' in d else None)
        if n+item['extra']+item['aliases']+item['parked']!=item['raw']:
            raise ValueError('incomplete routing: '+k)
        result[k]=item
    return result

def timing(runs,day,now):
    items=[]
    for r in runs:
        created=utc(r['created_at'])
        if not utc_clock(day,0,0)<=created<utc_clock(day,6,0): continue
        title=r.get('display_title','')
        m=re.fullmatch(r'news / schedule / (\d+) ([\d,]+) \* \* \*',title)
        slot=None
        if m:
            candidates=[created.replace(hour=int(h),minute=int(m[1]),second=0,microsecond=0)
                        for h in m[2].split(',')]
            slot=max(t if t<=created else t-timedelta(days=1) for t in candidates)
        start=utc(r['run_started_at']) if r.get('run_started_at') else None
        end=utc(r['updated_at']) if r['status']=='completed' else None
        local=lambda t:t.astimezone(JST).isoformat() if t else None
        dispatch=r['event']=='workflow_dispatch'
        items.append(dict(id=r['id'],attempt=r.get('run_attempt',1),rescue=dispatch and title=='news / rescue / '+str(day),
            supplement=dispatch and title=='news / supplement / '+str(day),trigger=r['event'],state=r.get('conclusion') or r['status'],
            scheduled_jst=local(slot),created_jst=local(created),started_jst=local(start),
            schedule_delay_seconds=int((created-slot).total_seconds()) if slot else None,
            queue_seconds=int(((start or now)-created).total_seconds()),
            run_seconds=int((end-start).total_seconds()) if start and end else None,
            stalled=not end and (now-created).total_seconds()>=900))
    return items

def collection_state(manifest):
    return dict(generated_jst=utc(manifest['generated_at_utc']).astimezone(JST).isoformat(),
                coverage=coverage(manifest['source_health']),remaining=manifest.get('recheck'))


def compare_latest(day, published, now):
    """Check the immutable checkout, including scheduled runs without dispatch receipts."""
    head=git('rev-parse','HEAD').decode().strip()
    load=lambda name:commit_file(head,name)
    raw=load('data/latest/manifest.json')
    latest=json.loads(raw)
    if latest['target_date_jst']!=str(day) or latest['scope']!='all':
        return dict(status='different_day_or_scope')
    if utc(latest['generated_at_utc'])<utc(published['generated_at_utc']):
        return dict(status='older_checkout')
    if latest!=published:
        verify_snapshot(load,day,now)
    return dict(status='same' if latest==published else 'verified',checkout=head,
                **collection_state(latest))


def check(day,out):
    ref='refs/remotes/origin/work-reference'
    git('fetch','--no-tags','--depth=1','origin','refs/heads/work-reference:'+ref)
    path=f'data/work/pickup/{day}.json'
    if not git('ls-tree',ref,'--',path):
        raise ValueError('missing date-specific reference')
    pin=json.loads(commit_file(ref,path))
    if pin.get('validation_status')!='verified':
        raise ValueError('no verified reference (web fallback)')
    receipt=pin['publication_run']
    done=completed_step(receipt['id'],receipt['attempt'],'Publish Work reference')
    if done:
        out['publication_margin_minutes']={f'{h:02}:{m:02}':round((utc_clock(day,h,m)-done).total_seconds()/60,1)
            for h,m in ((6,0),(6,30),(7,0),(7,30))}
        for item in out.get('dispatch_details',[]):
            item['selected_pickup']=(str(item['run']),str(item['attempt']))==(str(receipt['id']),str(receipt['attempt']))
    stamp=utc(pin['published_at_utc'])
    if not usable_record(pin,day,done) or stamp>utc_clock(day,5,45) or done<stamp:
        raise ValueError('publication missing, late or wrong day')
    sha=pin['sha']
    if not re.fullmatch('[a-f0-9]{40}',sha): raise ValueError('bad SHA')
    out.update(publication_run=receipt,finished_jst=done.astimezone(JST).isoformat(),sha=sha)
    git('fetch','--no-tags','--depth=1','origin',sha)
    load=lambda name:commit_file(sha,name)
    snapshot=verify_snapshot(load,day,stamp)
    from work_pickup import RAW
    if (pin['manifest_url']!=f'{RAW}/{sha}/data/latest/manifest.json'
        or pin['index_url']!=f"{RAW}/{sha}/{snapshot['index']['path']}"
        or snapshot['manifest_sha256']!=pin['manifest_sha256'] or snapshot['index']['sha256']!=pin['index_sha256']
        or snapshot['scope']!=pin['scope'] or pin['scope'] not in ('all','core')
        or snapshot['delivery_parts']!=pin['delivery']['groups']
        or snapshot['supplements']!=pin['delivery'].get('supplements',{})):
        raise ValueError('pinned package differs from verified snapshot')
    manifest=json.loads(load('data/latest/manifest.json'))
    groups=summary(json.loads(load(snapshot['index']['path'])),manifest)
    gh=github_failures(manifest['source_health'])
    out.setdefault('quality',[]).extend(findings(groups,gh,out.get('runs',[])))
    out['github_failures']=gh
    out['measurements']=manifest.get('measurements',{})
    out['remaining']=manifest.get('recheck')
    out['published_collection']=collection_state(manifest)
    try:
        out['latest_collection']=compare_latest(day,manifest,datetime.now(UTC))
    except Exception as error:
        # Optional diagnostics must never suppress the checks on the actual pickup.
        out['latest_collection']=dict(status='unknown',error=type(error).__name__)
    if out['latest_collection']['status'] not in ('same','verified'):
        out['quality'].append(dict(metric='latest_collection_unverified',level='warning',value=1))
    out['timing']=manifest.get('timing')
    out['repeated_failures']=manifest.get('repeated_failures',{})
    if out['repeated_failures']:
        out['quality'].append(dict(metric='sources_with_repeated_failures',level='warning',
                                   value=len(out['repeated_failures'])))
    out['initial_sha']=pin.get('initial_sha',sha)
    out.update(groups=groups,scope=pin['scope'],rates_asof=manifest.get('fx',{}).get('day'),
               host_deferred=sum(manifest.get('detail_deferred',{}).values()))
    out['alerts'].extend('no working route: '+k for k,v in groups.items() if not v['working'])
    if pin.get('carryover_status')!='ready':
        out['alerts'].append('carryover unavailable')
    else:
        with tempfile.TemporaryDirectory() as tmp:
            folder=f'data/work/inputs/{day}/one_day'
            for name in git('ls-tree','-r','--name-only',ref,'--',folder).decode().splitlines():
                if re.fullmatch(folder+r'/[a-z0-9_]+\.(?:json|md)',name):
                    dest=Path(tmp)/name
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    dest.write_bytes(commit_file(ref,name))
            if pin['carryover_index']['path']!=folder+'/index.json' or carry_routes(Path(tmp),pin,day)!=pin['delivery']['carry']:
                raise ValueError('carryover mismatch')

def audit_state(audits,day):
    # workflow_dispatch is evidence of a request, not proof of its origin.
    matching=[r for r in audits if r.get('display_title')=='delivery / workflow_dispatch / '+str(day)
              and r.get('head_branch','main')=='main']
    if any(r.get('conclusion')=='success' for r in matching):
        return 'success'
    if not matching:
        return 'missing'
    if any(not r.get('conclusion') and r.get('status')!='completed' for r in matching):
        return 'pending'
    return 'failed'

def main():
    now=datetime.now(UTC)
    day=now.astimezone(JST).date()-timedelta(days=1)
    if os.getenv('TARGET_DAY'):day=date.fromisoformat(os.environ['TARGET_DAY'])
    if not utc_clock(day,6,0)<=now<utc_clock(day,23,59)+timedelta(minutes=1):
        raise ValueError('expected the previous JST day after 06:00')
    out={'day':str(day),'checked_jst':now.astimezone(JST).isoformat(),'alerts':[]}
    if os.getenv('AUTH_WARNING')=='expiring':out['alerts'].append('renew watchdog token within 7 days')
    try:
        if not os.getenv('TARGET_DAY'):
            try:
                audits=api('actions/workflows/news-health.yml/runs?event=workflow_dispatch&branch=main&per_page=30')['workflow_runs']
                state=audit_state(audits,day)
            except Exception:
                # A failed history lookup must not suppress the data check.
                state='unknown'
            out['external_audit']=state
            if state=='success':
                print('Already verified by external check')
                return
            out['alerts'].append({
                'missing':'06:05 audit request not found at backup check; check Cron, token or dispatch delay',
                'pending':'06:05 audit queued or running at backup check',
                'failed':'06:05 audit did not succeed; inspect its run',
                'unknown':'06:05 audit history unavailable',
            }[state])
        else:
            out['external_audit']='dispatched'
        runs=api('actions/workflows/collect.yml/runs?branch=main&per_page=100')['workflow_runs']
        out['runs']=timing(runs,day,now)
        out['quality']=unobserved_slots(out['runs'],day,now)
        out['supplement_requests']=sum(r['supplement'] for r in out['runs'])
        out['rescue_requests']=sum(r['rescue'] for r in out['runs'])
        if any(r['stalled'] for r in out['runs']):out['alerts'].append('long-running or queued collector')
        out['dispatch_details']=recovery_audit.audit(out['runs'],day)
        out['dispatch_outcomes']=recovery_audit.summarize(out['dispatch_details'],out['quality'])
        check(day,out)
    except Exception as error:
        out['alerts'].append(str(error)[:150] if type(error) is ValueError else type(error).__name__)
    for item in out.get('quality',[]):
        print(f"::warning::Collection quality {item['level']} {item['metric']} = {item['value']}")
    data=json.dumps(out,ensure_ascii=False,indent=2)
    Path('news-health.json').write_text(data+'\n')
    print(data)
    with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as stream:
        print('## 配信準備確認 '+str(day)+'\n\n~~~json\n'+data+'\n~~~',file=stream)
    if out['alerts']:
        print('::error::News delivery check needs attention. See job summary.')
        raise SystemExit(1)

if __name__=='__main__':main()
