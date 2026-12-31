"""Keep ten news dates and thirty JST log dates on disposable Actions checkouts."""
import gzip
import hashlib
import json
from datetime import date, datetime, timedelta
from pathlib import Path
import re
import sqlite3
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
MIB = 1024 * 1024
KEEP_DAYS = 10
LOG_DAYS = 30
WARN = 65 * MIB
LIMIT = 90 * MIB
LEGACY = re.compile(r'(articles|archive_seen|archive_baselines|late_candidates|runs)-([0-9a-f]{64})\.jsonl\.gz')
RUN_COLUMNS = ('run_time_utc', 'scope', 'successes', 'empties', 'failures',
               'skipped', 'new_items', 'status_json')


def today_jst():
    return datetime.now(JST).date()


def article_start(target):
    return target - timedelta(days=KEEP_DAYS-1)


def dated(name):
    try:
        day = date.fromisoformat(name)
        return day if day.isoformat() == name else None
    except ValueError:
        return None


def children(folder):
    if folder.is_dir() and not folder.is_symlink():
        yield from sorted(folder.iterdir())


def dated_outputs(folder, cutoff, *, single=False):
    """Only generated Markdown/JSON below ISO dates. Never follow links."""
    for path in children(folder):
        if path.is_symlink():
            continue
        if single:
            day = dated(path.stem)
            if day and day < cutoff and path.is_file() and path.suffix == '.json':
                yield path
        else:
            day = dated(path.name)
            if not day or day >= cutoff or not path.is_dir():
                continue
            for item in children(path):
                if item.is_symlink():
                    continue
                if item.is_file() and item.suffix in ('.md', '.json'):
                    yield item
                elif item.name in ('one_day', 'work_four_domains'):
                    for sub in children(item):
                        if not sub.is_symlink() and sub.is_file() and sub.suffix in ('.md', '.json'):
                            yield sub


def remove(files):
    count = size = 0
    for path in files:
        size += path.stat().st_size
        path.unlink()
        count += 1
        # Empty directories are not tracked by Git.
    return {'removed_files': count, 'removed_bytes': size}


def clean_reference(root, target):
    work = root / 'data' / 'work'
    if (root/'data').is_symlink() or work.is_symlink():
        raise ValueError('Unsafe reference directory')
    cutoff = article_start(min(target, today_jst()-timedelta(days=1)))
    stats = {key: remove(dated_outputs(work/key, cutoff, single=key != 'inputs'))
             for key in ('inputs', 'late', 'pickup')}
    print('Reference retention:', cutoff, json.dumps(stats), flush=True)
    return stats


def migrate_history(db, data, cutoff, log_start):
    """v0.7.1 archives are dated by the export day, not the individual rows."""
    expired = []
    restored = 0
    for folder in children(data/'history'):
        exported = dated(folder.name)
        if not exported:
            continue
        for path in children(folder):
            match = LEGACY.fullmatch(path.name)
            if not match or path.is_symlink() or not path.is_file():
                continue
            table, digest = match.groups()
            # The previous exporter saved only rows older than its ten-day window.
            if table != 'runs' and article_start(exported) > cutoff:
                continue
            raw = gzip.decompress(path.read_bytes())
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError(f'Archive integrity error: {path.name}')
            if table == 'runs':
                lines = iter(raw.splitlines())
                if tuple(json.loads(next(lines))) != RUN_COLUMNS:
                    raise ValueError('Unexpected legacy runs schema')
                for line in lines:
                    row = json.loads(line)
                    ts = datetime.fromisoformat(row[0])
                    if ts.tzinfo is None or len(row) != len(RUN_COLUMNS):
                        raise ValueError('Invalid archived run')
                    if ts.astimezone(JST).date() >= log_start:
                        old = db.execute('SELECT * FROM runs WHERE run_time_utc=?',(row[0],)).fetchone()
                        if old is None:
                            db.execute('INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)',row)
                            restored += 1
                        elif list(old) != row:
                            raise ValueError('Conflicting archived run')
            expired.append(path)
    return expired, restored


def check(db):
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise ValueError('SQLite integrity check failed')


def maintain(data: Path, target: str, *, today=None):
    """Run once per successful collection, before git add data. No history rewrite."""
    today = today or today_jst()
    day = date.fromisoformat(target)
    if day >= today:
        raise ValueError('Expected a completed JST day')
    cutoff = article_start(day)
    log_start = today - timedelta(days=LOG_DAYS-1)
    path = data/'news.sqlite'
    if data.is_symlink() or path.is_symlink():
        raise ValueError('Unsafe database path')
    before = path.stat().st_size
    deleted = {}
    db = sqlite3.connect(path)
    try:
        check(db)
        with db:
            db.execute('BEGIN IMMEDIATE')
            history, restored = migrate_history(db, data, cutoff, log_start)
            # Observation of an old story does not extend its life. Unknown-date
            # entries age from their first observation. Keep listing/alias state.
            rules = {
                'articles': "coalesce(date(date_jst),date(first_seen_utc,'+9 hours'))",
                'runs': "date(run_time_utc,'+9 hours')",
                'source_metrics': 'date(day)',
                'late_candidates': 'date(day)',
                'archive_seen': 'date(day)',
                'archive_baselines': 'date(day)',
            }
            for table, expr in rules.items():
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    bound = log_start if table in ('runs','source_metrics') else cutoff
                    deleted[table] = db.execute(f'DELETE FROM {table} WHERE {expr} < ?',
                                                (bound.isoformat(),)).rowcount
                    if db.execute(f'SELECT 1 FROM {table} WHERE {expr} < ? LIMIT 1',
                                  (bound.isoformat(),)).fetchone():
                        raise ValueError(f'Retention check failed: {table}')
            # Compensate for both removals and one-time imports when rotating search lanes.
            delta = (deleted['runs'] - restored) % 4
            if delta:
                db.execute("""INSERT INTO collector_state VALUES ('rotation_offset',?)
                    ON CONFLICT(key) DO UPDATE SET value=(CAST(value AS INTEGER)+excluded.value)%4""",
                           (delta,))
            row = db.execute("SELECT value FROM collector_state WHERE key='morning_prefetch_v1'").fetchone()
            if row:
                from prefetch import decode
                stamp = decode(row).get('day')
                if isinstance(stamp, str) and dated(stamp) and dated(stamp) < cutoff:
                    db.execute("DELETE FROM collector_state WHERE key='morning_prefetch_v1'")
            check(db)
        free = db.execute('PRAGMA freelist_count').fetchone()[0]
        page = db.execute('PRAGMA page_size').fetchone()[0]
        if free * page >= 4 * MIB or before >= WARN:
            db.execute('VACUUM')
        check(db)
        counts = {table: db.execute(f'SELECT count(*),min({rules[table]}) FROM {table}').fetchone()
                  for table in ('articles','runs')}
    finally:
        db.close()
    after = path.stat().st_size
    if after >= WARN:
        print('::warning::SQLite exceeds 65 MiB after maintenance. Review the active state.')
    if after >= LIMIT:
        raise ValueError('SQLite safety limit reached; refusing to push oversized state')
    stats = dict(before_bytes=before, after_bytes=after, articles_since=str(cutoff),
                 logs_since=str(log_start), restored_runs=restored, deleted_rows=deleted,
                 retained_count_and_oldest=counts, legacy=remove(history),
                 archive=remove(dated_outputs(data/'archive',cutoff)))
    print('DB maintenance:', json.dumps(stats), flush=True)
    return stats
