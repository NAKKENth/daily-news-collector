"""Correlate a dispatch with the exact run attempt, never infer Worker origin."""
from collections import Counter
from io import BytesIO
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

import requests
from work_pickup import REPO,api,utc_clock,utc

QUALITY='collection-quality.json'


def finalize(stats,env):
    day=env.get('TARGET_JST') or stats.get('target_date_jst')
    if stats and day!=stats.get('target_date_jst'):
        raise ValueError('Unexpected target')
    wake=env.get('WAKE_ACTION','')
    decision=env.get('COLLECTION_DECISION','')
    fetch=env.get('FETCH_RESULT')
    publish=env.get('PUBLISH_RESULT')
    publication=env.get('PUBLICATION_DECISION') or 'unknown'
    if publish!='success':
        publication=('outside_window' if env.get('WITHIN_WINDOW')=='false' and publish=='skipped'
                     else publish or 'unknown')
    if wake=='skip':
        action='skip'
    elif wake=='publish':
        action='republish'
    elif fetch in ('failure','cancelled'):
        action='collection_'+fetch
    elif fetch=='success' and stats.get('pass_kind'):
        action=stats['pass_kind']
    elif decision in ('incremental','all','core','retry'):
        action='unverified_collection'
    elif decision:
        action='prefetch' if decision=='prefetch' else 'skip'
    else:
        action='unknown'
    measures=stats.get('measurements')
    gained={g:v['new_priority'] for g,v in measures.items()} if measures else None
    validation=env.get('PUBLICATION_VALIDATION_MS','')
    stats['receipt']=dict(publication_validation_ms=float(validation) if validation else None,
        run=int(env['GITHUB_RUN_ID']),attempt=int(env['GITHUB_RUN_ATTEMPT']),
        day=day,requested=env.get('REQUESTED_SCOPE') or 'schedule',action=action,
        reason=decision or wake or None,fetch=fetch,commit=env.get('COMMIT_RESULT'),
        publication=publication,publication_step=publish,sha=env.get('COLLECTION_SHA') or None,
        coverage=stats.get('route_change'),new_priority=gained,
        promotion_check=stats.get('promotion_check'),remaining=stats.get('recheck'),
        new_priority_total=sum(gained.values()) if gained is not None else None)
    return stats


def download(artifact_id):
    # Never forward the API credentials to the temporary artifact store.
    url=f'https://api.github.com/repos/{REPO}/actions/artifacts/{int(artifact_id)}/zip'
    headers={'Authorization':'Bearer '+os.environ['GITHUB_TOKEN']}
    with requests.get(url,headers=headers,allow_redirects=False,timeout=(3,8),stream=True) as r:
        if r.status_code!=302:
            raise RuntimeError('Artifact redirect unavailable')
        location=r.headers['Location']
    target=urlsplit(location)
    if (target.scheme!='https' or target.username or target.port not in (None,443)
            or not (target.hostname or '').endswith(('.blob.core.windows.net','.githubusercontent.com',
                                                      '.actions.githubusercontent.com','.amazonaws.com'))):
        raise ValueError('Unexpected storage host')
    with requests.get(location,allow_redirects=False,stream=True,timeout=(3,10)) as r:
        if r.status_code!=200:
            raise RuntimeError('Artifact download unavailable')
        raw=BytesIO()
        for chunk in r.iter_content(65536):
            raw.write(chunk)
            if raw.tell()>2_000_000:
                raise ValueError('Oversized archive')
        return raw.getvalue()


def read_receipt(run,attempt,day,scope):
    name=f'recovery-{run}-{attempt}'
    entries=api(f'actions/runs/{int(run)}/artifacts?per_page=100')['artifacts']
    matches=[a for a in entries if a['name']==name and not a['expired']]
    if len(matches)!=1:
        raise LookupError('No unique attempt artifact')
    with ZipFile(BytesIO(download(matches[0]['id']))) as z:
        if z.namelist().count(QUALITY)!=1 or z.getinfo(QUALITY).file_size>500_000:
            raise ValueError('Invalid receipt')
        data=json.loads(z.read(QUALITY))
    rec=data['receipt']
    if (rec['run'],rec['attempt'],rec['day'],rec['requested'])!=(run,attempt,str(day),scope):
        raise ValueError('Wrong receipt identity')
    return rec


def audit(runs,day):
    output=[]
    for row in sorted(runs,key=lambda x:x['created_jst']):
        if row['trigger']!='workflow_dispatch' or not (row['rescue'] or row['supplement']):
            continue
        run=row['id']
        attempt=row['attempt']
        scope='rescue' if row['rescue'] else 'supplement'
        detail=dict(run=run,attempt=attempt,requested=scope,status=row['state'],
                    minutes_to_0600_at_request=round((utc_clock(day,6,0)-utc(row['created_jst'])).total_seconds()/60,1))
        output.append(detail)
        if row['state'] in ('queued','in_progress','waiting','pending','requested'):
            detail['evidence']='pending'
            continue
        if len(output)>6:
            detail['evidence']='inspection_limit'
            continue
        try:
            detail.update(read_receipt(run,attempt,day,scope),evidence='receipt')
        except Exception as err:
            # Never report signed URLs, HTTP headers or exception messages.
            detail.update(evidence='unknown',receipt_error=type(err).__name__)
            try:
                jobs=api(f'actions/runs/{int(run)}/attempts/{int(attempt)}/jobs')['jobs']
                steps={s['name']:s.get('conclusion') for j in jobs for s in j.get('steps',[])
                       if s['name'] in ('Fetch and compile','Publish Work reference','Check external wake-up')}
                if steps:
                    detail.update(evidence='steps_only',steps=steps)
            except Exception:
                pass
    return output


def summarize(details,quality):
    counts=Counter()
    streak=worst=0
    for d in details:
        counts[d.get('action','unconfirmed')]+=1
        if d.get('publication_step')=='failure':
            counts['publication_errors']+=1
        if d.get('requested')=='supplement':
            if d['status'] in ('failure','cancelled','timed_out') or d.get('publication_step')=='failure':
                streak+=1
                worst=max(streak,worst)
            elif d.get('action')=='incremental':
                streak=0
    if worst:
        quality.append(dict(metric='supplement_failures',level='critical' if worst>=2 else 'warning',value=worst))
    for key in ('unconfirmed','publication_errors','unverified_collection','unknown'):
        if counts[key]:
            quality.append(dict(metric=key,level='warning',value=counts[key]))
    return dict(counts)


if __name__=='__main__':
    path=Path(QUALITY)
    stats=json.loads(path.read_text()) if path.exists() else {}
    path.write_text(json.dumps(finalize(stats,os.environ),ensure_ascii=False,indent=2))
