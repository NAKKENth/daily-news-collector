"""Move cold rows out of the live DB without losing their original values."""
import gzip
import hashlib
import json
import os
import sqlite3
import tempfile
from datetime import date, timedelta
from pathlib import Path

MIB = 1024 * 1024
PART = 8 * MIB
KEEP_DAYS = 10  # More than the 7 prior days used by archive_v03.
WARN = 65 * MIB
LIMIT = 90 * MIB


def encoded(fields):
    return (json.dumps(list(fields), ensure_ascii=False, separators=(',', ':')) + '\n').encode()


def save_batch(folder, table, columns, rows):
    raw = encoded(columns) + b''.join(rows)
    name = f'{table}-{hashlib.sha256(raw).hexdigest()}.jsonl.gz'
    dest = folder / name
    folder.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            tmp.write(gzip.compress(raw, compresslevel=5, mtime=0))
        try:
            if gzip.decompress(Path(tmp.name).read_bytes()) != raw:
                raise ValueError('Archive readback failed')
            os.replace(tmp.name, dest)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    if gzip.decompress(dest.read_bytes()) != raw:
        raise ValueError(f'Archive mismatch: {name}')
    return name


def archive_rows(db, folder, table, where, cutoff):
    cur = db.execute(f'SELECT * FROM {table} WHERE {where} ORDER BY rowid', (cutoff,))
    columns = [d[0] for d in cur.description]
    batch, size, count = [], 0, 0
    for row in cur:
        line = encoded(row)
        if len(line) > PART:
            raise ValueError(f'Oversize row: {table}')
        if size + len(line) > PART:
            save_batch(folder, table, columns, batch)
            batch, size = [], 0
        batch.append(line)
        count += 1
        size += len(line)
    if batch:
        save_batch(folder, table, columns, batch)
    if count:
        removed = db.execute(f'DELETE FROM {table} WHERE {where}', (cutoff,)).rowcount
        if count != removed:
            raise ValueError(f'Archive count mismatch: {table}')
    return count


def check(db):
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise ValueError('SQLite integrity check failed')


def maintain(data, target):
    """Called on a closed, disposable runner checkout before staging all of data/."""
    path = data / 'news.sqlite'
    before = path.stat().st_size
    cutoff = (date.fromisoformat(target) - timedelta(days=KEEP_DAYS-1)).isoformat()
    folder = data / 'history' / target
    moved = {}
    db = sqlite3.connect(path)
    try:
        check(db)
        with db:
            db.execute('BEGIN IMMEDIATE')
            rules = {
                'articles': "coalesce(date_jst,substr(first_seen_utc,1,10)) < ?1 AND last_seen_utc < ?1",
                'runs': """run_time_utc < ?1 AND run_time_utc NOT IN
                    (SELECT max(run_time_utc) FROM runs GROUP BY scope)""",
                'late_candidates': 'day < ?1',
                'archive_seen': 'day < ?1',
                'archive_baselines': 'day < ?1',
            }
            for table, rule in rules.items():
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    moved[table] = archive_rows(db, folder, table, rule, cutoff)
            if moved.get('runs'):
                db.execute("""INSERT INTO collector_state VALUES ('rotation_offset',?)
                    ON CONFLICT(key) DO UPDATE SET value=(CAST(value AS INTEGER)+excluded.value)%4""",
                           (moved['runs'] % 4,))
        free = db.execute('PRAGMA freelist_count').fetchone()[0]
        page = db.execute('PRAGMA page_size').fetchone()[0]
        if free * page >= 4 * MIB or before >= WARN:
            db.execute('VACUUM')
        check(db)
    finally:
        db.close()
    after = path.stat().st_size
    stats = dict(before_bytes=before, after_bytes=after, retained_since=cutoff, archived_rows=moved)
    print('DB maintenance:', json.dumps(stats), flush=True)
    if after >= WARN:
        print('::warning::SQLite exceeds 65 MiB after maintenance. Review the active state.')
    if after >= LIMIT:
        raise ValueError('SQLite safety limit reached; refusing to push oversized state')
    return stats
