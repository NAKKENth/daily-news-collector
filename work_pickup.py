"""Select a verified daily Work generation and retain subsequent candidate changes."""
import argparse
import reference_plan
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.error import URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from work_prepare import VERSION as PREP_VERSION
from work_four_domains import (
    COMPACT, DOMAINS, READY, archive_path, build_section, build_prepared, daily_rows, prepared_rows, file_info, json_text, read_json, write_atomic, write_file,
)
from work_v04 import canonical, clean, digest, direct, title
from urllib.parse import urlsplit

JST = ZoneInfo('Asia/Tokyo')
UTC = timezone.utc
REPO = 'NAKKENth/daily-news-collector'
RAW = f'https://raw.githubusercontent.com/{REPO}'
PIN_BRANCH = 'work-reference'
HISTORY_DAYS = 7
HEALTH_STATES = {'partial', 'sources_fetched_not_fact_checked'}


def utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError('Timezone required')
    return stamp.astimezone(UTC)


def git(*args):
    return subprocess.check_output(['git', *args], stderr=subprocess.PIPE)


def commit_file(sha, path):
    return git('show', f'{sha}:{path}')


def api(path):
    headers = {'Accept': 'application/vnd.github+json'}
    if token := os.getenv('GITHUB_TOKEN'):
        headers['Authorization'] = f'Bearer {token}'
    with urlopen(Request(f'https://api.github.com/repos/{REPO}/{path}', headers=headers), timeout=15) as response:
        return json.load(response)


def dispatch_time(run):
    try:
        return utc(api(f'actions/runs/{int(run)}')['created_at'])
    except (URLError, TimeoutError):
        print('GitHub run metadata is unavailable; using runner time', file=sys.stderr, flush=True)
        return datetime.now(UTC)


@lru_cache(maxsize=128)
def completed_step(run, attempt, step_name):
    jobs = api(f'actions/runs/{int(run)}/attempts/{int(attempt)}/jobs')['jobs']
    return next((
        utc(step['completed_at']) for job in jobs for step in job.get('steps', [])
        if step['name'] == step_name and step['conclusion'] == 'success'
        and step.get('completed_at')
    ), None)


def utc_clock(day, hour, minute):
    return datetime.combine(day + timedelta(days=1), time(hour, minute), JST).astimezone(UTC)


def scheduled_target(dispatched, cron):
    """Use the latest matching UTC slot before dispatch, even across JST midnight."""
    minute, hours, *_ = cron.split()
    slots = [
        datetime.combine(dispatched.date() - timedelta(days=offset), time(int(hour), int(minute)), UTC)
        for offset in (0, 1) for hour in hours.split(',')
    ]
    slot = max(slot for slot in slots if slot <= dispatched)
    return slot.astimezone(JST).date() - timedelta(days=1)


def collection_window(day, published, now):
    return now<utc_clock(day,6,0) and published<=min(now,utc_clock(day,5,45))


def verified_text(load, path, metadata):
    raw = load(path)
    decoded = raw.decode('utf-8')
    info = file_info(path, decoded)
    if any(info[key] != metadata[key] for key in ('sha256', 'bytes', 'chars')):
        raise ValueError(f'Package integrity mismatch: {path}')
    return decoded


def verify_snapshot(load, day, published):
    """Validate the complete package and separate collection health from publication health."""
    manifest_text = load('data/latest/manifest.json').decode('utf-8')
    manifest = json.loads(manifest_text)
    entry = manifest['work_four_domains']
    generated = utc(manifest['generated_at_utc'])
    day_string = day.isoformat()
    if (
        manifest['target_date_jst'] != day_string
        or manifest['scope'] not in ('all', 'core', 'retry')
        or manifest['overall_status'] not in HEALTH_STATES
        or generated.astimezone(JST).date() < day + timedelta(days=1)
        or generated > published
        or entry['status'] != READY
        or entry['date_jst'] != day_string
        or entry['generated_at_utc'] != manifest['generated_at_utc']
    ):
        raise ValueError('Target day, creation time or manifest status mismatch')
    folder = archive_path(day_string)
    index_meta = entry['index']
    if index_meta['path'] != f'{folder}/index.json':
        raise ValueError('Unexpected index location')
    contents = {}

    def checked(meta, path):
        if path not in contents:
            contents[path] = verified_text(load, path, meta)
        elif any(file_info(path, contents[path])[key] != meta[key] for key in ('sha256', 'bytes', 'chars')):
            raise ValueError(f'Conflicting metadata for {path}')
        return contents[path]

    def file(meta):
        name = meta['path']
        if not re.fullmatch(r'[a-z0-9_]+\.(?:md|json)', name):
            raise ValueError('Invalid package filename')
        return checked(meta, f'{folder}/{name}')

    def same_generation(document):
        return (
            document['format'] == 'work_four_domains'
            and document['schema_version'] == 1
            and document['date_jst'] == day_string
            and document['generated_at_utc'] == entry['generated_at_utc']
        )

    index = json.loads(checked(index_meta, index_meta['path']))
    if not same_generation(index) or index['status'] != READY or set(index['groups']) != set(DOMAINS):
        raise ValueError('Index generation or groups mismatch')
    coverage = json.loads(file(index['coverage']))
    if (
        not same_generation(coverage)
        or len(coverage['catalog']) != manifest['catalog_sources']
        or coverage['scope'] != manifest['scope']
        or coverage['overall_status'] != manifest['overall_status']
        or coverage['source_health'] != manifest['source_health']
    ):
        raise ValueError('Coverage and manifest disagree')

    if (coverage.get('selection_policy') != manifest.get('selection_policy')
            or coverage.get('fx') != manifest.get('fx')):
        raise ValueError('Selection policy or exchange rates differ')
    current, recovery = {}, {}
    seen = set()
    for group, sections in index['groups'].items():
        for kind, target in (('current', current), ('recovery', recovery)):
            section = sections[kind]
            details = json.loads(file(section['audit']))
            rows = details['candidates']
            if not same_generation(details) or details['group'] != group or details['kind'] != kind:
                raise ValueError('Candidate file generation mismatch')
            pattern = r'^[CR]\d+ .*$'
            full = re.findall(pattern, file(section['markdown']), re.M)
            parts = [file(part) for part in section['parts']]
            ids = [r['candidate_id'] for r in rows]
            if (
                not parts
                or full != re.findall(pattern, ''.join(parts), re.M)
                or len(full) != section['candidate_count']
                or len(ids) != len(set(ids))
                or sorted(ids) != sorted(line.split(' ', 1)[0] for line in full)
            ):
                raise ValueError('Split candidate files disagree')
            for member in rows:
                row = member['candidate']
                day_value = date.fromisoformat(row['date_jst']) if row.get('date_jst') else None
                if (kind == 'current' and day_value not in (day, None)) or (
                    kind == 'recovery' and not day - timedelta(days=HISTORY_DAYS) <= (day_value or day) < day
                ) or row['id'] in seen:
                    raise ValueError('Duplicate candidate or invalid candidate date')
                seen.add(row['id'])
            target[group] = rows
        # Optional in old archived snapshots; new snapshots must validate the
        # exact deterministic daily representation and every split digest.
        if manifest.get('collector_version') in ('0.5', '0.5.1', '0.7.0', COMPACT, PREP_VERSION) and 'daily' not in sections:
            raise ValueError('Missing daily candidate package')
        if 'daily' in sections:
            daily = sections['daily']
            if manifest.get('collector_version') in (PREP_VERSION, '0.7.0', COMPACT):
                sidecar = {}
                expected, stats = prepared_rows(group, current[group], entry['generated_at_utc'], day_string, coverage,
                                                compact=manifest['collector_version'] == COMPACT,sidecar=sidecar)
                if daily.get('supplement') != stats.get('supplement'):
                    raise ValueError('Unexpected supplement')
                for name,text in sidecar.items():
                    if file(daily['supplement']) != text:
                        raise ValueError('Supplement content mismatch')
                if any(daily.get(key) != value for key, value in stats.items()):
                    raise ValueError('Prepared candidate package mismatch')
                # Assert every raw candidate belongs to one selected unit,
                # alias or parked record, including IDs in the split files.
                aliases = stats['aliases']
                units = stats['confirmation_units']
            else:
                expected, aliases = daily_rows(
                    group, current[group], entry['generated_at_utc'], day_string, coverage,
                )
                units = len(current[group]) - sum(map(len, aliases.values()))
            rendered = file(daily['markdown'])
            parts = [file(part) for part in daily['parts']]
            if (
                daily['policy'] != 'current_only'
                or daily['candidate_count'] != len(current[group])
                or daily['aliases'] != aliases
                or daily['confirmation_units'] != units
                or rendered != expected
                or not parts
                or re.findall(r'^C\d+ .*$', rendered, re.M) != re.findall(r'^C\d+ .*$', ''.join(parts), re.M)
            ):
                raise ValueError('Daily candidate package mismatch')
    return {
        'scope': manifest['scope'], 'collection_status': manifest['overall_status'],
        'recheck':manifest.get('recheck'), 'pass_kind':manifest.get('pass_kind'),
        'source_health':manifest['source_health'],
        'generated_at_utc': entry['generated_at_utc'],
        'manifest_sha256': digest(manifest_text), 'index': index_meta,
        'current': current, 'recovery': recovery,
        'collector_version': manifest.get('collector_version'),
        'selection_policy': manifest.get('selection_policy'),
        'supplements': {g:s['daily']['supplement'] for g,s in index['groups'].items()
                        if 'supplement' in s.get('daily',{}) and manifest.get('selection_policy')},
        'delivery_parts': route_parts(index, 'current_only') if manifest.get('collector_version') == COMPACT else None,
        'daily_available': all('daily' in sections for sections in index['groups'].values()),
    }


def route_parts(index, policy):
    """Only copy verified paths and digests. Never include raw or rolling inputs."""
    routes = {}
    for group in DOMAINS:
        section = index['groups'][group]
        if policy == 'current_only':
            section = section['daily']
        if section['policy'] != policy or not section['parts']:
            raise ValueError('Invalid delivery policy')
        stem = group + ('_daily' if policy == 'current_only' else '_recovery_prepared')
        parts = section['parts']
        paths = [part['path'] for part in parts]
        if paths != [stem + '.md'] and paths != [f'{stem}_part{i+1}.md' for i in range(len(parts))]:
            raise ValueError('Wrong delivery group or part order')
        routes[group] = [{k: part[k] for k in ('path', 'sha256')} for part in section['parts']]
    return routes


def carry_routes(root, picked, day):
    meta = picked['carryover_index']
    load = lambda path: (root / path).read_bytes()
    index = json.loads(verified_text(load, meta['path'], meta))
    if (index['date_jst'] != str(day) or index['collection_sha'] != picked['sha']
            or index['policy'] != 'previous_day_only'
            or index['recovery_date_jst'] != str(day - timedelta(days=1))):
        raise ValueError('Carryover generation mismatch')
    for section in index['groups'].values():
        for part in section['parts'] + ([section['supplement']] if section.get('supplement') else []):
            verified_text(load, str(Path(meta['path']).parent / part['path']), part)
    return route_parts(index, 'previous_day_only')


def select(snapshots, cutoff):
    eligible = [x for x in snapshots if x['published'] <= cutoff and x['scope'] in ('all', 'core')]
    return max(eligible, key=lambda x: (x['scope'] == 'all', x['published'], x['sha']), default=None)


def pickup_record(day, snapshots, now, run=None, *, early=False):
    cutoff = utc_clock(day, 5, 45)
    if not early and now < cutoff:
        raise ValueError('Pickup cannot be fixed before 05:45 JST')
    if early:
        snapshots = [snapshot for snapshot in snapshots if snapshot['scope'] == 'all']
    selected = select(snapshots, min(now, cutoff)) if now < utc_clock(day, 6, 0) else None
    # Leave the date open for the scheduled fallback when this path has no all.
    if early and not selected:
        return None
    result = dict.fromkeys((
        'sha', 'generated_at_utc', 'published_at_utc', 'manifest_url', 'manifest_sha256',
        'index_url', 'index_sha256', 'collection_status',
    ))
    result.update(
        schema_version=1, target_date_jst=day.isoformat(), cutoff_at_utc=cutoff.isoformat(),
        fixed_at_utc=now.isoformat(), scope='none', validation_status='web_only', fallback='web',
        publication_run=run,
    )
    if selected:
        sha, index = selected['sha'], selected['index']
        result.update(
            sha=sha, scope=selected['scope'], collection_status=selected['collection_status'],
            generated_at_utc=selected['generated_at_utc'], published_at_utc=selected['published'].isoformat(),
            manifest_url=f'{RAW}/{sha}/data/latest/manifest.json',
            manifest_sha256=selected['manifest_sha256'],
            index_url=f'{RAW}/{sha}/{index["path"]}', index_sha256=index['sha256'],
            validation_status='verified', fallback='core' if selected['scope'] == 'core' else None,
        )
        if selected.get('recheck'):
            result['recheck']=selected['recheck']
        if selected.get('delivery_parts'):
            result['delivery'] = dict(version=COMPACT, status=READY, policy='current_only',
                                      groups=selected['delivery_parts'])
            if selected.get('supplements'):
                result['delivery']['supplements'] = selected['supplements']
    return result


def usable_record(record, day, completed_at):
    """Match the common consumer decision even if the reference branch advances midday."""
    return (
        record['target_date_jst'] == day.isoformat()
        and record['validation_status'] == 'verified'
        and completed_at is not None
        and completed_at < utc_clock(day, 6, 0)
    )


def generations(ref):
    rows = git('log', '--first-parent', '-100', '--format=%H%x09%(trailers:key=Collection-Run,valueonly,separator=%x2C)',
               ref, '--', 'data/latest/manifest.json').decode().splitlines()
    by_day = defaultdict(list)
    reference_plan.prefetch([row.split('\t')[0] for row in rows if '\t' in row],reference_plan.MANIFEST)
    for line in rows:
        sha, _, receipt = line.partition('\t')
        if not re.fullmatch(r'\d+/\d+', receipt.strip()):
            continue
        day = day_from_commit(sha)
        by_day[day].append((sha, receipt.strip().split('/')))
    return by_day


def history(lines, earliest=None, latest=None, excluded=()):
    for sha, run in lines:
        if sha in excluded:
            continue
        try:
            published = completed_step(*run, 'Commit updated public candidate index')
            if not published or (earliest and published <= earliest) or (latest and published > latest):
                continue
            reference_plan.load_pack(sha,day_from_commit(sha))
            package = verify_snapshot(lambda path: commit_file(sha, path), day_from_commit(sha), published)
        except (KeyError, ValueError, TypeError, URLError, TimeoutError, subprocess.CalledProcessError) as error:
            print(f'Ignoring invalid generation {sha}: {error}', flush=True)
            continue
        yield dict(package, published=published, sha=sha)


@lru_cache(maxsize=100)
def day_from_commit(sha):
    return date.fromisoformat(json.loads(commit_file(sha, 'data/latest/manifest.json'))['target_date_jst'])


def article_keys(row):
    keys = {('id', row['id'])}
    if row.get('timestamp_basis') != 'page_change_observed':
        for url in (row.get('url'), row.get('discovery_url')):
            if url:
                keys.add(('url', canonical(url).removeprefix('http:').removeprefix('https:')))
    return keys


def facts(row):
    headline = clean(row.get('title'))
    suffix = ' - ' + clean(row.get('publisher'))
    if row.get('publisher') and headline.casefold().endswith(suffix.casefold()):
        headline = headline[:-len(suffix)]
    brief = clean(row.get('description'))
    if row.get('link_role') == 'discovery_link' and brief.casefold() in (
        headline.casefold(), f'{headline} {clean(row.get("publisher"))}'.casefold(),
    ):
        brief = ''
    return headline.casefold(), brief.casefold()


def make_deltas(baseline, later, known_events, previous_events=()):
    """Keep article changes as review candidates. Delivery is decided by Work."""
    rows_by_key = {}
    for entries in baseline.values():
        for entry in entries:
            row = entry['candidate']
            for key in article_keys(row):
                rows_by_key[key] = row
    for event in previous_events:
        row = event['candidate']
        for key in article_keys(row):
            rows_by_key[key] = row

    for owner, entries in later['current'].items():
        for entry in entries:
            row = entry['candidate']
            keys = article_keys(row)
            previous = next((rows_by_key[key] for key in sorted(keys) if key in rows_by_key), None)
            headline, brief = facts(row)
            if previous:
                old_headline, old_brief = facts(previous)
                if headline == old_headline and (not brief or brief == old_brief):
                    continue

            # Different URLs for a resolved discovery row share the baseline identity.
            identity = previous['id'] if previous else row['id']
            fingerprint = digest(json_text([headline, brief]))
            if any((key, fingerprint) in known_events for key in keys):
                continue
            for key in keys:
                known_events.add((key, fingerprint))
            yield {
                'event_id': digest(json_text([identity, fingerprint])),
                'owner': owner, 'change_kind': 'possible_new_fact' if previous else 'new_candidate',
                'candidate': row, 'previous_candidate': previous, 'entry': entry,
                'generation_sha': later['sha'], 'published_at_utc': later['published'].isoformat(),
                'delivery_status': 'unverified',
            }


def refresh_deltas(root, day, lines, pin):
    path = root / 'data/work/late' / f'{day}.json'
    ledger = read_json(path) if path.exists() else {'date_jst': day.isoformat(), 'processed': [], 'events': []}
    earliest=utc(pin['published_at_utc'] if pin['sha'] else pin['cutoff_at_utc'])
    processed=set(ledger['processed'])
    if not reference_plan.pending(lines,pin['sha'],processed) and lines:
        return
    if pin['sha'] and any(sha==pin['sha'] for sha,_ in lines):
        lines=lines[:next(i for i,(sha,_) in enumerate(lines) if sha==pin['sha'])]
    latest=sorted(history(lines,earliest=earliest,excluded=processed),key=lambda x:x['published'])
    if not latest:
        return
    baseline={}
    if pin['sha']:
        reference_plan.load_pack(pin['sha'],day)
        baseline=verify_snapshot(lambda f:commit_file(pin['sha'],f),day,earliest)['current']
    known = {(key, digest(json_text(facts(event['candidate']))))
             for event in ledger['events'] for key in article_keys(event['candidate'])}
    known.update((key, digest(json_text(facts(entry['candidate']))))
                 for entries in baseline.values() for entry in entries for key in article_keys(entry['candidate']))
    seen = {event['event_id'] for event in ledger['events']}
    for snapshot in latest:
        for event in make_deltas(baseline, snapshot, known, ledger['events']):
            if event['event_id'] not in seen:
                ledger['events'].append(event)
                seen.add(event['event_id'])
        ledger['processed'].append(snapshot['sha'])
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, json_text(ledger))


def freeze_delta_input(root, day, selected, now):
    folder = root / 'data/work/inputs' / str(day)
    folder.mkdir(parents=True, exist_ok=True)
    # Include ordinary recovery first. Only add independently new or updated rows.
    recovery = [entry['candidate'] for rows in (selected or {}).get('recovery', {}).values() for entry in rows]
    existing = {(key, facts(row)) for row in recovery for key in article_keys(row)}
    entries = defaultdict(list)
    cutoff = utc_clock(day, 5, 45)
    for offset in range(1, HISTORY_DAYS + 1):
        ledger = root / 'data/work/late' / f'{day - timedelta(days=offset)}.json'
        if not ledger.exists():
            continue
        for event in read_json(ledger)['events']:
            row = event['candidate']
            if utc(event['published_at_utc']) > cutoff:
                continue
            if any((key, facts(row)) in existing for key in article_keys(row)):
                continue
            existing.update((key, facts(row)) for key in article_keys(row))
            label = '同記事の差分・追加事実は原典で確認' if event['previous_candidate'] else '新規候補・既報照合'
            candidate = dict(row, title=f'【{label}】{row["title"]}')
            entry = dict(event['entry'], candidate=candidate, kind='recovery', change=event)
            entries[event['owner']].append(entry)
    state = {'target_date_jst': day.isoformat(), 'generated_at_utc': now.isoformat()}
    groups = {group: build_section(folder, group, entries[group], state, {}, recovery=True) for group in DOMAINS}
    payload = {'date_jst': day.isoformat(), 'generated_at_utc': now.isoformat(), 'groups': groups}
    meta = write_file(folder, 'index.json', json_text(payload))
    meta['path'] = (folder / 'index.json').relative_to(root).as_posix()
    return meta


def freeze_one_day_input(root, day, selected, now):
    """Publish ordinary recovery + added facts for D-1, never the rolling seven days.

    This is a candidate list, not a verified missing-delivery list. Keep the
    original archive/ledger intact, and omit unknown or different original days.
    The fixed snapshot and index hashes bind every consumer to the same package.
    """
    recovery_day = (day - timedelta(days=1)).isoformat()
    folder = root / 'data/work/inputs' / str(day) / 'one_day'
    folder.mkdir(parents=True, exist_ok=True)
    entries = defaultdict(list)
    existing = set()
    source_counts = {group: {'ordinary': 0, 'late': 0, 'duplicate': 0} for group in DOMAINS}

    def add(owner, member, source, event=None):
        row = member['candidate']
        if row.get('date_jst') != recovery_day:
            return
        keys = {(key, facts(row)) for key in article_keys(row)}
        if keys & existing:
            source_counts[owner]['duplicate'] += 1
            return
        existing.update(keys)
        # Copy: build_section adds candidate IDs and must not mutate the verified
        # ordinary archive or original ledger entry.
        copy = dict(member, kind='recovery')
        if event is not None:
            label = '同記事の差分・追加事実は原典で確認' if event['previous_candidate'] else '新規候補・既報照合'
            copy.update(candidate=dict(row, title=f'【{label}】{row["title"]}'), change=event)
        entries[owner].append(copy)
        source_counts[owner][source] += 1

    pending = [
        (owner, member, 'ordinary', None)
        for owner, rows in selected.get('recovery', {}).items()
        for member in rows if member['candidate'].get('date_jst') == recovery_day
    ]
    ledger_path = root / 'data/work/late' / f'{recovery_day}.json'
    cutoff = min(now, utc_clock(day, 5, 45))
    if ledger_path.exists():
        ledger = read_json(ledger_path)
        if ledger['date_jst'] != recovery_day:
            raise ValueError('One-day delta ledger date mismatch')
        for event in ledger['events']:
            row = event['candidate']
            if row.get('date_jst') != recovery_day or utc(event['published_at_utc']) > cutoff:
                continue
            pending.append((event['owner'], dict(event['entry'], candidate=row), 'late', event))
    # Prefer a resolved primary URL when the same fact is represented by both
    # a discovery result and a direct article; retain independent new facts.
    pending.sort(key=lambda item: not direct(item[1]['candidate']))
    for owner, member, source, event in pending:
        add(owner, member, source, event)

    state = {'target_date_jst': day.isoformat(), 'generated_at_utc': now.isoformat(),
             'collector_version': selected.get('collector_version'), 'selection_policy': selected.get('selection_policy')}
    groups = {}
    for group in DOMAINS:
        section = build_section(folder, group, entries[group], state, {}, recovery=True)
        prepared = build_prepared(folder, group, entries[group], state, {}, recovery=True)
        # The full raw Markdown remains independently addressable; only the
        # carryover delivery parts become the selected version.
        section['raw_markdown'], section['raw_parts'] = section['markdown'], section['parts']
        section.update(prepared)
        section['source_counts'] = source_counts[group]
        groups[group] = section
    payload = {
        'policy': 'previous_day_only', 'date_jst': day.isoformat(),
        'recovery_date_jst': recovery_day, 'generated_at_utc': now.isoformat(),
        'collection_sha': selected['sha'], 'late_ledger_available': ledger_path.exists(),
        'groups': groups,
    }
    meta = write_file(folder, 'index.json', json_text(payload))
    meta['path'] = (folder / 'index.json').relative_to(root).as_posix()
    return meta


def publish(root, day, by_day, mode, now, run=None, clock=None, *, snapshots=None):
    pin_path = root / 'data/work/pickup' / f'{day}.json'
    if mode in ('pin', 'early', 'repair'):
        if pin_path.exists():
            from external_start import protected
            if mode != 'repair' or protected(pin_path.read_bytes(), day):
                print(f'Pickup already fixed for {day}')
                return
        cutoff = utc_clock(day, 5, 45)
        if snapshots is None:
            snapshots = list(history(by_day[day], latest=cutoff)) if now < utc_clock(day, 6, 0) else []
        picked = pickup_record(day, snapshots, clock() if clock else now, run, early=mode in ('early', 'repair'))
        if picked is None:
            return
        selected = next((x for x in snapshots if x['sha'] == picked['sha']), None)
        # Daily consumers get only D-1 recovery candidates, even when the
        # verified collection snapshot is from v0.4. No rolling-history input
        # is generated. Original archives and delta ledgers stay intact.
        picked['recovery_policy'] = 'previous_day_only'
        if selected:
            # One-day recovery is optional. A broken ledger or carryover pack
            # must never prevent delivery of an otherwise verified current day.
            try:
                picked['carryover_index'] = freeze_one_day_input(root, day, selected, now)
                if 'delivery' in picked:
                    picked['delivery']['carry'] = carry_routes(root, picked, day)
                    picked['delivery']['recovery_date_jst'] = str(day - timedelta(days=1))
                picked['carryover_status'] = 'ready'
            except Exception as exc:
                picked.pop('carryover_index', None)
                picked['carryover_status'] = 'unavailable'
                picked['carryover_error'] = type(exc).__name__
                print('One-day carryover unavailable:', type(exc).__name__)
        pin_path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(pin_path, json_text(picked))
        if picked['validation_status'] == 'web_only':
            print(f'::warning::No verified daily reference for {day}. Web fallback only.')
        print(json.dumps(picked, ensure_ascii=False))
        return

    if not pin_path.exists():
        if now < utc_clock(day, 6, 0):
            return
        pin_path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(pin_path, json_text(pickup_record(day, [], now, run)))
        print(f'::warning::No verified daily reference for {day}. Web fallback only.')
    pin = read_json(pin_path)
    if pin['sha'] and (receipt := pin['publication_run']):
        confirmed = completed_step(receipt['id'], receipt['attempt'], 'Publish Work reference')
        if not usable_record(pin, day, confirmed):
            pin = dict(pin, sha=None)
    refresh_deltas(root, day, by_day[day], pin)


def publish_completed_collection(root, day, grouped, now, receipt, clock=None):
    # Repair a missed early pin while it can still be shared by all four tasks.
    today_pin = root / 'data/work/pickup' / f'{day}.json'
    created = False
    if now < utc_clock(day, 6, 0) and not today_pin.exists():
        publish(root, day, grouped, 'early', now, receipt, clock)
        created = today_pin.exists()
    for target, lines in list(grouped.items()):
        if created and target == day:
            # This step's publication receipt is still pending.
            continue
        if day - timedelta(days=1) <= target <= day and lines:
            publish(root, target, grouped, 'delta', now, receipt)


def promote(root,day,new,now,receipt,clock,report=None):
    """One commit updates the validated pickup and matching carry files or neither."""
    path=root/'data/work/pickup'/f'{day}.json'
    cutoff=utc_clock(day,5,45)
    report = {} if report is None else report
    if new.get('pass_kind')!='incremental' or not path.exists() or now>=cutoff:
        report['reason']='cutoff' if now>=cutoff else 'not_incremental_or_no_pin'
        return False
    old=read_json(path)
    sha=old.get('sha') or ''
    if (not re.fullmatch('[0-9a-f]{40}',sha) or old.get('target_date_jst')!=str(day)
            or old.get('validation_status')!='verified' or new['scope']!='all' or not new.get('delivery_parts')
            or not utc(old['published_at_utc'])<new['published']<=now):
        report['reason']='ineligible_snapshot'
        return False
    run=old['publication_run']
    if not usable_record(old,day,completed_step(run['id'],run['attempt'],'Publish Work reference')):
        report['reason']='previous_publication_unverified'
        return False
    git('fetch','--no-tags','--depth=1','origin',sha)
    prev=verify_snapshot(lambda p:commit_file(sha,p),day,utc(old['published_at_utc']))
    if prev['manifest_sha256']!=old['manifest_sha256']:
        report['reason']='previous_manifest_mismatch'
        return False
    if not improves(prev,new,report):
        return False
    # publish() regenerates carry files in the disposable worktree; a failed
    # validation exits before the script can stage anything.
    path.unlink()
    publish(root,day,{},'early',now,receipt,clock,snapshots=[new])
    picked=read_json(path)
    if (picked['sha']!=new['sha'] or picked.get('carryover_status')!='ready'
            or picked['delivery']['carry']!=carry_routes(root,picked,day)
            or clock()>=cutoff):
        raise ValueError('Keeping previous reference: incomplete or late supplement')
    picked['previous_sha']=sha
    picked['initial_sha']=old.get('initial_sha',sha)
    write_atomic(path,json_text(picked))
    return True

def duplicate_identity(row):
    # A long, exact publisher headline, including numbers and punctuation.
    name=title(row).casefold()
    source=clean(row.get('source')).casefold()
    publisher=clean(row.get('publisher') or source).casefold().removesuffix(' official')
    if source and len(name)>=24 and row.get('date_jst'):
        return row['date_jst'],source,publisher,name


def originals(rows):
    index=defaultdict(set)
    for row in rows:
        key=duplicate_identity(row)
        if (key and row.get('link_role')=='source_article' and direct(row)
                and row.get('timestamp_basis') in ('article_published','source_feed_published')):
            index[key].add(canonical(row['url']))
    return index


def improves(old,new,report=None):
    """Keep dated evidence in every domain. A redundant search hit may disappear."""
    from recovery_plan import usable
    def good(pack):
        return {h['source_id'] for h in pack['source_health'] if usable(h)}
    before,after=good(old),good(new)
    report={} if report is None else report
    report.update(lost_routes=sorted(before-after),reconciled=0,missing_count=0,missing=[])
    gained=bool(after-before)
    for group in DOMAINS:
        a,b=([e['candidate'] for e in pack['current'][group] if e['candidate'].get('date_jst')]
             for pack in (old,new))
        def keys(rows):
            return {(r['date_jst'],k) for r in rows for k in article_keys(r)}
        retained=keys(b)
        gained |= bool(retained-keys(a))
        prior,remaining=originals(a),originals(b)
        for row in a:
            if any((row['date_jst'],k) in retained for k in article_keys(row)):
                continue
            key=duplicate_identity(row)
            if (key and row.get('timestamp_basis')=='google_news_index'
                    and row.get('link_role')=='discovery_link' and not facts(row)[1]
                    and urlsplit(row.get('url') or '').hostname=='news.google.com'
                    and len(prior.get(key,()))==1 and prior[key]==remaining.get(key)):
                report['reconciled']+=1
                continue
            report['missing_count']+=1
            if len(report['missing'])<12:
                report['missing'].append(dict(group=group,id=row['id'],day=row['date_jst']))
    gained |= (new.get('recheck') or {}).get('pending',0)<(old.get('recheck') or {}).get('pending',0)
    report['reason']=('route_loss' if report['lost_routes'] else
                      'dated_article_loss' if report['missing_count'] else
                      'improved' if gained else 'no_gain')
    return report['reason']=='improved'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['early', 'pin', 'delta', 'repair'])
    parser.add_argument('--ref', default='origin/main')
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--run', type=int, required=True)
    parser.add_argument('--attempt', type=int, required=True)
    parser.add_argument('--date', type=date.fromisoformat)
    parser.add_argument('--sha')
    parser.add_argument('--published-at', type=utc)
    args = parser.parse_args()

    def clock():
        return datetime.now(UTC)

    receipt = {'id': args.run, 'attempt': args.attempt}
    if args.mode in ('early','repair'):
        from news_observe import decision
        if not args.sha or not args.published_at:
            parser.error('early requires --sha and --published-at')
        day = day_from_commit(args.sha)
        now = clock()
        if not collection_window(day,args.published_at,now):
            decision('outside_window')
            print(f'Outside the all publication window for {day}')
            return
        # The immediately preceding collection step pushed this SHA. Verify it
        # belongs to the fetched public main and validate its complete pack.
        git('merge-base', '--is-ancestor', args.sha, args.ref)
        from time import perf_counter
        started=perf_counter()
        package = verify_snapshot(lambda path: commit_file(args.sha, path), day, args.published_at)
        if output:=os.getenv('GITHUB_OUTPUT'):
            with open(output,'a') as stream:
                print(f'validation_ms={(perf_counter()-started)*1000:.2f}',file=stream)
        record=dict(package, sha=args.sha, published=args.published_at)
        report={}
        promoted=promote(args.state,day,record,now,receipt,clock,report)
        if record.get('pass_kind')=='incremental':
            from news_observe import update_file
            print('Promotion check:',json.dumps(report))
            try:
                update_file(promotion_check=report)
            except (ValueError,TypeError,OSError,AttributeError):
                print('::warning::Could not record promotion details')
        if promoted:
            decision('promoted')
            print('Verified incremental update before cutoff',day)
            return
        path=args.state/'data/work/pickup'/f'{day}.json'
        before=path.read_bytes() if path.exists() else None
        publish(args.state, day, {}, args.mode, now, receipt, clock,snapshots=[record])
        if not path.exists():
            decision('no_eligible_snapshot')
        elif path.read_bytes()==before:
            decision('kept_cutoff' if now>=utc_clock(day,5,45) else
                     'kept_no_safe_gain' if record.get('pass_kind')=='incremental' else 'kept_existing')
        elif read_json(path).get('sha')==args.sha:
            decision('repaired' if before else 'published')
        else:
            decision('unverified')
        return
    dispatched = dispatch_time(args.run)
    day = args.date or (
        scheduled_target(dispatched, '45 20 * * *') if args.mode == 'pin'
        else dispatched.astimezone(JST).date() - timedelta(days=1)
    )
    if args.mode=='pin' and (args.state/'data/work/pickup'/f'{day}.json').exists():
        print('Pickup already fixed for',day)
        return
    grouped = reference_plan.recent(args.ref,day)
    now = clock()
    if args.mode == 'pin':
        publish(args.state, day, grouped, 'pin', now, receipt, clock)
    else:
        publish_completed_collection(args.state, day, grouped, now, receipt, clock)
        # Only the post-collection worker prunes old files, after publishing deltas.
        from state_maintenance import clean_reference
        clean_reference(args.state, day)


if __name__ == '__main__':
    main()
