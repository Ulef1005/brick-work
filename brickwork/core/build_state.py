"""The build state of a copy (#1819): what a copy is right now, built, in progress or disassembled, or nothing when nobody said.

"Sealed" is never stored: it is derived from `copy.completeness`, so the two can never disagree. `parted_out` is a stored state too, but a
person cannot set it here: it arrives with lending in a later step. A change is one receipt of `core/collection.py`, undone by its undoer."""
import json

from ..store4.connect import now as stamp_now
from .transaction import transaction

STATES = ('built', 'in_progress', 'disassembled', 'parted_out')                               # what copy.build_state stores
SETTABLE = ('built', 'in_progress', 'disassembled')                                           # what a person can set here
BACKLOG = ('sealed', 'disassembled')                                                          # what still waits to be built, as `shown` says it
ORDER = ('sealed', 'in_progress', 'built', 'disassembled', 'parted_out', '')                  # how a list sorts what `shown` says; '' = not set, last
SEALED = 'This copy is sealed'
LENT = 'Parts of this copy are lent · return them first'                                      # the words of the trigger copy_lending_donor_guard


def shown(copy):
    """What a screen says about a copy: 'sealed' first, whatever the column holds, else its stored state or None. Takes a dict or a
    sqlite3.Row (which has no `.get`), also one that was read without one of the two columns."""
    names = copy.keys()
    if 'completeness' in names and copy['completeness'] == 'sealed':
        return 'sealed'
    return (copy['build_state'] or None) if 'build_state' in names else None


def _has_lent_parts(db, copy_id):
    """Whether a copy has an open lending of one of its parts."""
    return db.execute('''SELECT 1 FROM main.copy_lending l JOIN main.copy_part p ON p.id=l.copy_part_id
                         WHERE p.copy_id=? AND p.retired_at IS NULL AND l.ended_at IS NULL LIMIT 1''', (copy_id,)).fetchone() is not None


def set_many(db, copy_ids, state):
    """Set (or with None clear) the build state of copies under one receipt. Returns `dict(event_id, changed, skipped)`, both lists in the
    order of `copy_ids`; a sealed copy and one with lent parts are skipped with a reason, one that has the state already is in neither list.
    An unknown or archived copy refuses the whole request. Nothing to change writes nothing: `event_id` is None."""
    from . import collection                                                                  # not at the top: collection imports this module
    if state is not None and (not isinstance(state, str) or state not in SETTABLE):
        raise ValueError('Choose built, in progress or disassembled')
    if (not isinstance(copy_ids, list) or not copy_ids or len(copy_ids) > 2000 or not all(isinstance(i, str) for i in copy_ids)
            or len(set(copy_ids)) != len(copy_ids)):
        raise ValueError('Choose copies or loose stock')
    with transaction(db):
        rows = {r['id']: r for r in collection.snapshot(db, 'copy', copy_ids)}
        if len(rows) != len(copy_ids) or any(r['archived_at'] for r in rows.values()):
            raise ValueError('Instance is unavailable')
        changed, skipped = [], []
        for copy_id in copy_ids:
            row = rows[copy_id]
            if row['completeness'] == 'sealed':
                skipped.append(dict(copy_id=copy_id, reason=SEALED))
            elif row['build_state'] == state:
                continue
            elif row['build_state'] == 'parted_out' and _has_lent_parts(db, copy_id):          # only a parted-out copy lends its parts
                skipped.append(dict(copy_id=copy_id, reason=LENT))
            else:
                changed.append(copy_id)
        if not changed:
            return dict(event_id=None, changed=changed, skipped=skipped)
        db.execute('UPDATE main.copy SET build_state=?, updated_at=? WHERE id IN (SELECT value FROM json_each(?))', (state, stamp_now(), json.dumps(changed)))
        after = collection.snapshot(db, 'copy', changed)
        event_id = collection.receipt(db, [('copy', [rows[r['id']] for r in after], after)], 'save')
        return dict(event_id=event_id, changed=changed, skipped=skipped)


def set_one(db, copy_id, state):
    """`set_many` for one copy, where a skip is a refusal. Returns the event id, None when the copy had the state already."""
    result = set_many(db, [copy_id], state)
    if result['skipped']:
        raise ValueError(result['skipped'][0]['reason'])
    return result['event_id']
