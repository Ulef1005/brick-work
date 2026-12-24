"""Taking a copy off here because the site has fewer (#798, frame 22): "Take 1 from Rebrickable" and "Remove here".

The copy that goes is the newest with no record of a person's work on it: no marked part or figure, no part check (finished or not),
no Take or Give (stock transfer), no active allocation, no live status flag, no live photo and none of the copy's own user columns
(a tag is not a record, and neither is the pull's own `checked_by` label). The shared check passes `live_only`, so retired lines,
undone allocations and archived flags are ignored. On top of that shared rule a copy is in use when it has a pending inventory
fetch (`inventory_pending`), an allocation in one of the active states or an open lending (#1822: it lent parts or has parts lent to it).
A copy has no lot or build of its own, so those two are not looked at. Each copy goes by the existing `copy.archived_at`; the pull's receipt keeps what it archived, and Undo clears
`archived_at` again, refused when the copy changed since. Kept apart from `__init__.py` so that file gains only the calls."""
from datetime import datetime

from ...store4.connect import as_current, now as store_now
from .. import errors, lending

CHANGED = 'Something from this sync has changed since · undo the later change first'


def _copies(db, item_id):
    """The live copies of a set, newest first."""
    return [dict(r) for r in db.execute(
        'SELECT id, created_at FROM main.copy WHERE item_id=? AND archived_at IS NULL ORDER BY created_at DESC, id DESC', (item_id,))]


def in_use(db, copy_id):
    """The shared user-record check with `live_only` (retired lines, undone allocations and archived flags ignored), plus the
    checks only removal has: a pending inventory fetch (`inventory_pending`), an allocation in an active state and an open lending,
    as donor or as borrower."""
    from ..add import copy_has_user_records
    return copy_has_user_records(db, copy_id, live_only=True) or any(db.execute(sql, (copy_id,)).fetchone() for sql in (
        'SELECT 1 FROM main.copy WHERE id=? AND inventory_pending IS NOT NULL',
        "SELECT 1 FROM main.allocation WHERE copy_id=? AND state IN ('applied','pending','conflict','undoing') LIMIT 1")) or (
        lending.copy_has_open_lendings(db, copy_id) or lending.borrows_open(db, copy_id))


def date_words(stamp):
    """`12.03.`: the day a copy was added, as the preview names it."""
    try:
        return datetime.fromisoformat(stamp.replace('Z', '+00:00')).strftime('%d.%m.')
    except (AttributeError, ValueError):
        return stamp or ''


def plan_row(db, item_id, count):
    """What taking `count` copies of this set off here would do: `dict(removable, remove, remove_ids, remove_dates, remove_reason)`."""
    copies = _copies(db, item_id)
    free = [c for c in copies if not in_use(db, c['id'])]
    chosen = free[:count]
    out = dict(removable=len(chosen) == count and count > 0, remove=count, remove_ids=[c['id'] for c in chosen],
               remove_dates=[date_words(c['created_at']) for c in chosen], remove_reason=None)
    if not out['removable']:
        n = len(copies)
        loose = count - n                                   # `h` counts set-like loose stock as well as copies; the rest is stock, not copies
        out['remove_ids'], out['remove_dates'] = [], []
        out['remove_reason'] = (
            f"Brick Work counts {loose} of these as loose stock; remove {'it' if loose == 1 else 'them'} by hand" if loose > 0 or n == 0
            else f"All {n} {'copy is' if n == 1 else 'copies are'} in use here; remove {'it' if n == 1 else 'one'} by hand" if not free
            else f"Only {len(free)} of the {count} copies to remove are free here; remove them by hand")
    return out


def note(row):
    """The preview's words for the copies a row takes off."""
    dates = row.get('remove_dates') or []
    if len(dates) == 1:
        return f'removes the copy added {dates[0]}'
    return f"removes {len(dates)} copies, added {' and '.join(dates)}"


def archive(db, plan_row_, via, actor, stamp=None):
    """Archive the copies a ticked row names, as the plan chose them; each must still be live and free. Returns the receipt entries
    `dict(id, before, after)`, or raises `ValueError` when a copy changed since the plan was made (nothing is written for that row)."""
    from ..admin import audit
    stamp = stamp or store_now()
    out = []
    for copy_id in plan_row_['remove_ids']:
        row = db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone()
        if row is None or row['archived_at'] is not None or in_use(db, copy_id):
            raise errors.ValidationFailed('A copy to remove changed since the plan was made; check again')
        before = dict(row)
        db.execute('UPDATE main.copy SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, copy_id))
        audit(db, 'copy:' + copy_id, 'archived_at', None, stamp, via=via, actor=actor)
        out.append(dict(id=copy_id, before=before, after=dict(db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone())))
    return out


def restore(db, entries, via, actor):
    """Undo `archive`: each copy is as the pull left it, else the whole undo is refused; then `archived_at` is cleared."""
    from ..admin import audit
    for entry in entries:
        row = db.execute('SELECT * FROM main.copy WHERE id=?', (entry['id'],)).fetchone()
        if row is None or dict(row) != as_current('copy', entry['after']) or in_use(db, entry['id']):
            raise ValueError(CHANGED)
    for entry in reversed(entries):
        before = entry['before']
        db.execute('UPDATE main.copy SET archived_at=NULL, updated_at=? WHERE id=?', (before['updated_at'], entry['id']))
        audit(db, 'copy:' + entry['id'], 'archived_at', entry['after']['archived_at'], None, via=via, actor=actor)
