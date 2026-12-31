"""Bounded history and a conservative gate for the Work reference workflow."""
from datetime import timedelta
import json
import os
from pathlib import Path
import re
import subprocess
from zoneinfo import ZoneInfo

from state_maintenance import article_start, dated

TRACKING='refs/remotes/origin/work-reference'
MAIN='refs/remotes/origin/main'
MANIFEST='data/latest/manifest.json'


def git(*args):
    return subprocess.check_output(['git',*args])


def sparse():
    return os.environ.get('REFERENCE_SPARSE')=='1'


def prefetch(commits,*paths):
    """Fetch exact blobs in one round trip instead of one lazy fetch per file."""
    if not sparse() or not commits:
        return
    objects=set()
    for sha in commits:
        for row in git('ls-tree','-r',sha,'--',*paths).splitlines():
            header=row.split(b'\t',1)[0].split()
            if header[1]==b'blob':
                objects.add(header[2])
    if objects:
        checked=subprocess.check_output(['git','--no-lazy-fetch','cat-file','--batch-check=%(objectname)'],
                                        input=b'\n'.join(sorted(objects))+b'\n')
        objects={line.split()[0] for line in checked.splitlines() if line.endswith(b' missing')}
    if objects:
        subprocess.run(['git','-c','fetch.negotiationAlgorithm=noop','fetch','--no-tags','--no-write-fetch-head','--filter=blob:none',
                        '--recurse-submodules=no','--stdin','origin'],
                       input=b'\n'.join(sorted(objects))+b'\n',check=True)


def load_pack(sha,day):
    if not sparse():
        return
    if not re.fullmatch('[0-9a-f]{40}',sha):
        raise ValueError('Invalid snapshot commit')
    if subprocess.run(['git','cat-file','-e',sha+'^{commit}'],stderr=subprocess.DEVNULL).returncode:
        git('fetch','--depth=1','--filter=blob:none','--no-tags','origin',sha)
    prefetch([sha],MANIFEST,f'data/archive/{day}/work_four_domains')


def recent(ref,day):
    from work_pickup import generations
    # Increase the shallow boundary only when the two news days do not fit.
    for depth in (32,64,128,256):
        if depth>32:
            git('fetch','--no-tags','--filter=blob:none','--depth='+str(depth),
                'origin','+refs/heads/main:'+MAIN)
        groups=generations(ref)
        if (not sparse() or any(d<day-timedelta(days=1) for d in groups)
                or sum(map(len,groups.values()))>=100 or
                git('rev-parse','--is-shallow-repository').strip()!=b'true'):
            break
    return groups


def pending(lines,pin,processed):
    """First-parent log is newest first. Ignore generations at or behind the pin."""
    for sha,_ in lines:
        if sha==pin:
            return False
        if sha not in processed:
            return True
    return bool(lines and pin)  # pinned commit beyond the visible history


def retention_due(paths,day):
    cutoff=article_start(day)
    for path in paths:
        m=re.fullmatch(r'data/work/(?:(?:late|pickup)/(\d{4}-\d\d-\d\d)\.json|inputs/(\d{4}-\d\d-\d\d)/.+\.(?:md|json))',path)
        if m and (value:=dated(m[1] or m[2])) and value<cutoff:
            return True
    return False


def needed(day,groups,paths,read,confirmed):
    if retention_due(paths,day):
        return True
    for target in (day,day-timedelta(days=1)):
        lines=groups.get(target,[])
        pin_path=f'data/work/pickup/{target}.json'
        if target==day and not lines:
            return True
        if pin_path not in paths:
            if lines or target==day:
                return True
            continue
        pin=read(pin_path)
        sha=pin.get('sha')
        if not sha or not confirmed(target,pin):
            return True
        ledger_path=f'data/work/late/{target}.json'
        ledger=read(ledger_path) if ledger_path in paths else {}
        if ledger and ledger.get('date_jst')!=str(target):
            return True
        if pending(lines,sha,set(ledger.get('processed',[]))):
            return True
    return False


def main():
    from work_pickup import dispatch_time, usable_record, completed_step, utc, utc_clock
    def confirmed(target,pin):
        receipt=pin['publication_run']
        done=completed_step(receipt['id'],receipt['attempt'],'Publish Work reference')
        return (usable_record(pin,target,done) and pin.get('carryover_status')=='ready'
                and utc(pin['published_at_utc'])<=min(done,utc_clock(target,5,45)))
    run=True
    try:
        day=dispatch_time(os.environ['GITHUB_RUN_ID']).astimezone(ZoneInfo('Asia/Tokyo')).date()-timedelta(days=1)
        git('fetch','--no-tags','--depth=1','origin','+refs/heads/work-reference:'+TRACKING)
        paths=set(git('ls-tree','-r','--name-only',TRACKING,'--','data/work').decode().splitlines())
        files=[f'data/work/{part}/{target}.json' for part in ('pickup','late')
               for target in (day,day-timedelta(days=1))]
        prefetch([TRACKING],*files)
        run=needed(day,recent(MAIN,day),paths,
                   lambda p:json.loads(git('show',TRACKING+':'+p)),confirmed)
    except (ValueError,KeyError,TypeError,AttributeError,subprocess.CalledProcessError,OSError) as e:
        print('Proceeding with full publication checks:',type(e).__name__)
    print('Reference update required' if run else 'No pending publication, delta or retention work')
    with Path(os.environ['GITHUB_OUTPUT']).open('a') as f:
        print('needed='+str(run).lower(),file=f)


if __name__=='__main__':
    main()
