"""Pick the first available morning runner. Only verified snapshots suppress a rescue."""
from datetime import date, timedelta
from pathlib import Path
from work_pickup import JST, utc_clock, verify_snapshot


def full_ready(root, day, now):
    try:
        snapshot = verify_snapshot(lambda p: (root / p).read_bytes(), day, now)
        return snapshot['scope'] == 'all'
    except (OSError, KeyError, ValueError, TypeError, AttributeError, IndexError):
        return False


def discovery_slot(now):
    local = now.astimezone(JST)
    if (local.hour, local.minute) < (0,47):
        return 'prefetch'
    if (local.hour, local.minute) < (5,35):
        return 'all'
    return 'skip'


def choose(root: Path, now, target, scope, budget, enrich):
    today = now.astimezone(JST).date()
    day = today - timedelta(days=1)
    # Only scheduled work may be redirected. Do not re-date any published content.
    # Reserve ten minutes for the full fetch, packaging, verification, and git push.
    if (scope not in ('core', 'all') or date.fromisoformat(target) not in (day, day-timedelta(days=1))
            or now >= utc_clock(day, 5, 35)):
        return target, scope, budget, enrich
    if not full_ready(root, day, now):
        return str(day), 'all', 64, 140
    # A delayed previous-day run should not overwrite latest after a good all.
    if target != str(day) or scope == 'all':
        return None
    return target, scope, budget, enrich
