"""Recheck a Cloudflare wake-up inside the serialized collector job."""
from datetime import date, datetime, timedelta
from pathlib import Path
import json
import os
import re
import subprocess
import sys

from work_pickup import (JST, UTC, completed_step, commit_file, generations, utc_clock,
                         verify_snapshot, git, api)


def inside_window(day, now):
    return (day == now.astimezone(JST).date()-timedelta(days=1)
            and utc_clock(day, 1, 17) <= now < utc_clock(day, 5, 35))


def protected(raw, day):
    """Keep a successful or still-publishing reference. API failures stop the job."""
    try:
        pin = json.loads(raw)
        receipt = pin['publication_run']
        if not (pin['target_date_jst'] == str(day) and pin['validation_status'] == 'verified'
                and pin['scope'] in ('all','core') and re.fullmatch('[0-9a-f]{40}',pin['sha'])
                and datetime.fromisoformat(pin['published_at_utc']) <= utc_clock(day,5,45)):
            return False
        run, attempt = int(receipt['id']), int(receipt['attempt'])
    except (TypeError, ValueError, KeyError):
        return False
    jobs = api(f'actions/runs/{run}/attempts/{attempt}/jobs')['jobs']
    if not jobs:
        raise RuntimeError('Missing publication job status')
    return any(job['status'] != 'completed' or any(
        step['name'] == 'Publish Work reference' and step['conclusion'] == 'success'
        and step.get('completed_at') and datetime.fromisoformat(step['completed_at']) < utc_clock(day,6,0)
        for step in job.get('steps', [])) for job in jobs)


def decision(day, now):
    if not inside_window(day, now):
        return {'action':'skip'}
    ref = 'refs/remotes/origin/work-reference'
    git('fetch','--no-tags','--depth=1','origin','refs/heads/work-reference:'+ref)
    name = f'data/work/pickup/{day}.json'
    if git('ls-tree',ref,'--',name) and protected(commit_file(ref,name),day):
        return {'action':'skip'}
    # A completed all may have been followed by a core run or code-only commit.
    for sha, run in generations('HEAD')[day]:
        if json.loads(commit_file(sha,'data/latest/manifest.json'))['scope'] != 'all':
            continue
        stamp = completed_step(*run, 'Commit updated public candidate index')
        if not stamp or stamp > min(now, utc_clock(day,5,45)):
            continue
        try:
            verify_snapshot(lambda name: commit_file(sha,name),day,stamp)
        except (KeyError, ValueError, TypeError, subprocess.CalledProcessError):
            print('Cannot reuse damaged generation',sha,flush=True)
            continue
        return {'action':'publish','sha':sha,'published_at':stamp.isoformat()}
    return {'action':'collect'}


def main():
    raw = sys.argv[1]
    day = date.fromisoformat(raw)
    if str(day) != raw:
        raise ValueError('Expected YYYY-MM-DD')
    result = decision(day,datetime.now(UTC))
    if not inside_window(day,datetime.now(UTC)):
        result = {'action':'skip'}
    print('External wake-up',day,result,flush=True)
    with Path(os.environ['GITHUB_OUTPUT']).open('a') as output:
        for k,v in result.items():
            print(f'{k}={v}',file=output)


if __name__ == '__main__':
    main()
