"""Brickset set notes and flags into Brick Work (#690): pull only.

Notes land on live copies of the set (or on its live wish in the linked wishlist when no copy exists).
Each Brickset flag maps to one Brick Work tag (via setting `brickset_flag_tags`); fallback names
`Brickset flag N` rename once when a label appears later."""
import json
from collections import Counter
from uuid import uuid4

from ...store4 import origins
from ...store4.connect import now as store_now
from .. import errors, items, stock
from .. import undo as undoing
from ..admin import origin
from ..transaction import transaction
from . import loose_stock, minifig_fields

FIELD = 'fields_receipt'
FALLBACK = 'Brickset flag {n}'
MAP_KEY = 'brickset_flag_tags'


def _sync():
    from .. import sync                                   # the package imports this module
    return sync


def _get_map(db):
    row = db.execute('SELECT value FROM main.setting WHERE key=?', (MAP_KEY,)).fetchone()
    return json.loads(row[0]) if row and row[0] else {}


def _put_map(db, mapping):
    if not mapping:
        db.execute('DELETE FROM main.setting WHERE key=?', (MAP_KEY,))
    else:
        db.execute(
            'INSERT INTO main.setting(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
            (MAP_KEY, json.dumps(mapping)),
        )


def _label_for(labels, n):
    if not labels:
        return None
    val = labels.get(n)
    if not val:
        val = labels.get(str(n))
    return val or None


def _tag_name(n, labels):
    return _label_for(labels, n) or FALLBACK.format(n=n)


def _live_copies(db, item_id):
    return db.execute(
        'SELECT id, note, rating, condition, completeness, created_at FROM main.copy WHERE item_id=? AND archived_at IS NULL ORDER BY id',
        (item_id,),
    ).fetchall()


def _live_wishes(db, item_id, wish_list):
    return db.execute(
        'SELECT id, note, priority FROM main.wish WHERE wishlist_id=? AND item_id=? AND color_key=0 AND archived_at IS NULL ORDER BY id',
        (wish_list, item_id),
    ).fetchall()


def _field_row(kind, table, target_id, item_id, number, name, remote, here):
    is_add = here is None
    return dict(
        key=f'{kind}:{table}:{target_id}', kind=kind, table=table, target_id=target_id,
        item_id=item_id, number=number, name=name, flag=None, remote=remote,
        here=here, state='add' if is_add else 'conflict',
        options=[] if is_add else ['keep', 'take'],
        default=None if is_add else 'keep', tickable=is_add,
    )


def _plan_scalar(rows, not_kept, not_kept_key, kind, table, targets, item_id, number, name, remote):
    if not targets:
        not_kept[not_kept_key] += 1
        return
    for r in targets:
        target_id, local_val = r[0], r[2]
        if local_val == remote:
            continue
        rows.append(_field_row(kind, table, target_id, item_id, number, name, remote, local_val))


def _copy_label(copy_id, created_at, before, after):
    date = str(created_at)[:10] if created_at else ''
    prefix = f'{str(copy_id)[:8]} ({date})' if date else str(copy_id)[:8]
    return f'{prefix}: {before} to {after}'


def _find_tag(db, flag_map, n, tag_name):
    """Existing tag id for Brickset flag `n`, or None if it has not been created yet."""
    mapped = flag_map.get(str(n))
    if mapped is not None:
        row = db.execute("SELECT id FROM main.flag WHERE id=? AND kind='tag' AND archived_at IS NULL", (mapped,)).fetchone()
        if row is not None:
            return row[0]
    row = db.execute("SELECT id FROM main.flag WHERE lower(name)=lower(?) AND kind='tag' AND archived_at IS NULL", (tag_name,)).fetchone()
    return row[0] if row is not None else None


def _has_flag(db, table, target_id, flag_id):
    link_tbl, col = ('main.copy_flag', 'copy_id') if table == 'copy' else ('main.wish_flag', 'wish_id')
    return db.execute(f'SELECT 1 FROM {link_tbl} WHERE {col}=? AND flag_id=?', (target_id, flag_id)).fetchone() is not None


def _rename_if_fallback(db, flag_id, new_name, n):
    """Rename `flag_id` once if its current name is still the fallback `Brickset flag N`."""
    row = db.execute("SELECT name FROM main.flag WHERE id=? AND kind='tag' AND archived_at IS NULL", (flag_id,)).fetchone()
    if row is None:
        return None
    fallback = FALLBACK.format(n=n)
    if row[0] == fallback and new_name != fallback:
        if db.execute("SELECT 1 FROM main.flag WHERE kind='tag' AND archived_at IS NULL AND lower(name)=lower(?) AND id<>?", (new_name, flag_id)).fetchone():
            return None                                    # another live tag already has that name: keep the fallback rather than make two
        db.execute('UPDATE main.flag SET name=? WHERE id=?', (new_name, flag_id))
        return dict(flag_id=flag_id, before=row[0], after=new_name)
    return None


def _ensure_tag(db, flag_map, n, tag_name):
    """Return `(flag_id, created, renamed_entry)` for Brickset flag `n`."""
    key = str(n)
    mapped = flag_map.get(key)
    if mapped is not None:
        row = db.execute("SELECT id FROM main.flag WHERE id=? AND kind='tag' AND archived_at IS NULL", (mapped,)).fetchone()
        if row is not None:
            return row[0], False, _rename_if_fallback(db, row[0], tag_name, n)
    row = db.execute("SELECT id FROM main.flag WHERE lower(name)=lower(?) AND kind='tag' AND archived_at IS NULL", (tag_name,)).fetchone()
    if row is not None:
        flag_map[key] = row[0]
        return row[0], False, None
    fid = uuid4().hex
    db.execute("INSERT INTO main.flag(id, name, kind, shown_on_grid, created_at) VALUES(?, ?, 'tag', 0, ?)", (fid, tag_name, store_now()))
    flag_map[key] = fid
    return fid, True, None


def _note_rows(rows, not_kept, targets, item_id, number, name, remote_note):
    """Single place, use it rather than writing a copy: the note rows of one set, or one 'not kept' when it has no target."""
    if not remote_note:
        return
    if not targets:
        not_kept['notes'] += 1
        return
    for table, target_id, local_note in targets:
        if local_note == remote_note:
            continue
        rows.append(_field_row('note', table, target_id, item_id, number, name, remote_note, local_note or None))


def _flag_rows(db, rows, not_kept, new_names, flag_map, labels, targets, item_id, number, name, remote_flags):
    """Single place, use it rather than writing a copy: the flag rows of one set; `new_names` takes the names apply will create."""
    for n in remote_flags:
        if not targets:
            not_kept['flags'] += 1
            continue
        tag_name = _tag_name(n, labels)
        existing_fid = _find_tag(db, flag_map, n, tag_name)
        if existing_fid is None:
            new_names.add(tag_name.lower())                   # apply creates this tag, so no rename may take its name
        shown = tag_name
        if existing_fid is not None:                    # apply links this tag, so the preview names it, whatever the label is now
            got = db.execute('SELECT name FROM main.flag WHERE id=?', (existing_fid,)).fetchone()
            shown = got[0] if got else tag_name
        for table, target_id, _ in targets:
            if existing_fid is not None and _has_flag(db, table, target_id, existing_fid):
                continue
            rows.append(dict(
                key=f'flag{n}:{table}:{target_id}', kind='flag', table=table, target_id=target_id,
                item_id=item_id, number=number, name=name, flag=n, remote=shown,
                here=None, state='add', options=[], default=None, tickable=True,
            ))


_NOT_KEPT = 'not kept'


def _counts_row(copies, remote_counts, item_id, number, name):
    """Single place, use it rather than writing a copy: the counts conflict row of one set, `_NOT_KEPT`, or None when there is nothing to plan."""
    if not (isinstance(remote_counts, dict) and copies):
        return None
    rn, ru = remote_counts.get('new'), remote_counts.get('used')
    if not (type(rn) is int and type(ru) is int and rn >= 0 and ru >= 0):
        return None
    ordered = sorted(copies, key=lambda r: (r[5] or '', r[0]))
    if any(r[3] is None for r in ordered):
        return _NOT_KEPT
    local_new = sum(1 for r in ordered if r[3] == 'new')
    local_used = sum(1 for r in ordered if r[3] == 'used')
    if (local_new, local_used) == (rn, ru):
        return None
    if rn + ru != len(ordered):
        return _NOT_KEPT
    if rn > local_new:
        picked = [r for r in ordered if r[3] == 'used'][:rn - local_new]
        after = 'new'
    else:
        candidates = [r for r in ordered if r[3] == 'new' and r[4] != 'sealed']
        need = ru - local_used
        picked = candidates[:need] if len(candidates) >= need else None
        after = 'used'
    if picked is None:
        return _NOT_KEPT
    changes = [dict(id=r[0], before=r[3], after=after) for r in picked]
    copy_names = [_copy_label(r[0], r[5], r[3], after) for r in picked]
    return dict(
        key=f'counts:{item_id}', kind='counts', table='copy', target_id=item_id,
        item_id=item_id, number=number, name=name, flag=None,
        remote=f'New {rn}, used {ru}', here=f'New {local_new}, used {local_used}',
        changes=changes, names=copy_names,
        state='conflict', options=['keep', 'take'], default='keep', tickable=False,
    )


def _renames(db, flag_map, plan_labels, new_names):
    """Single place, use it rather than writing a copy: a tag still named `Brickset flag N` whose flag has a label now; apply renames it, whatever is ticked."""
    renames = []
    for str_n, label in sorted(plan_labels.items()):
        fid = flag_map.get(str_n)
        row = db.execute("SELECT name FROM main.flag WHERE id=? AND kind='tag' AND archived_at IS NULL", (fid,)).fetchone() if fid else None
        if row and row[0] == FALLBACK.format(n=int(str_n)) and label != row[0] and label.lower() not in new_names and not db.execute("SELECT 1 FROM main.flag WHERE kind='tag' AND archived_at IS NULL AND lower(name)=lower(?) AND id<>?", (label, fid)).fetchone():
            renames.append(dict(flag=int(str_n), flag_id=fid, before=row[0], after=label))
    return renames


def plan(db, remote_fields, labels, *, wish_list='default', minifigs=None, minifig_error=None, minifig_partial=None):
    """Preview a pull of Brickset set notes and flags. Writes nothing to the collection. A minifig read that failed is kept on the plan
    so the Choose page can say why no figures came in, even when there are no field rows. New branches go into the helpers above, not back into this body."""
    sync = _sync()
    numbers = sorted(remote_fields or {})
    translated = sync.translate(db, numbers) if numbers else {}
    item_ids = sorted({iid for iid in translated.values() if iid is not None})
    names = sync._names(db, item_ids) if item_ids else {}
    flag_map = _get_map(db)
    rows, unmatched = [], []
    new_names = set()
    not_kept = dict(notes=0, flags=0, ratings=0, priorities=0, counts=0)
    for number in numbers:
        item_id = translated.get(number)
        if item_id is None:
            unmatched.append(number)
            continue
        entry = remote_fields[number] or {}
        copies = _live_copies(db, item_id)
        wishes = _live_wishes(db, item_id, wish_list)
        targets = [('copy', r[0], r[1]) for r in copies] if copies else [('wish', r[0], r[1]) for r in wishes]
        _, name = names.get(item_id, (number, ''))
        _note_rows(rows, not_kept, targets, item_id, number, name, entry.get('notes') or '')
        _flag_rows(db, rows, not_kept, new_names, flag_map, labels, targets, item_id, number, name, sorted(set(entry.get('flags') or ())))
        remote_rating = entry.get('rating')
        if type(remote_rating) is int and 1 <= remote_rating <= 5:        # the store's own range: anything else is not a rating
            _plan_scalar(rows, not_kept, 'ratings', 'rating', 'copy', copies, item_id, number, name, remote_rating)
        remote_priority = entry.get('priority')
        if type(remote_priority) is int and 1 < remote_priority <= 999:  # 1 is Brickset's default; the store's range is 1 to 999
            _plan_scalar(rows, not_kept, 'priorities', 'priority', 'wish', wishes, item_id, number, name, remote_priority)
        counts = _counts_row(copies, entry.get('counts'), item_id, number, name)
        if counts == _NOT_KEPT:
            not_kept['counts'] += 1
        elif counts is not None:
            rows.append(counts)
    minifig_unmatched = []
    if minifigs is not None:
        mrows, munmatched = minifig_fields.rows(db, minifigs, wish_list)
        rows.extend(mrows)
        minifig_unmatched = [
            dict(key=f'minifig:unmatched:{number}', kind='minifig', number=number, name='Not matched',
                 remote=None, here=0, remote_no=number, reason='No minifigure here with this number', state='unmatched')
            for number in munmatched
        ]
    plan_labels = {str(n): lbl for n, lbl in (labels or {}).items() if lbl}
    renames = _renames(db, flag_map, plan_labels, new_names)
    by_kind = Counter(r['kind'] for r in rows)
    by_state = Counter(r['state'] for r in rows)
    value = dict(
        id=uuid4().hex, created_at=sync.now().isoformat(), direction='fields', source='brickset',
        rows=rows, unmatched=unmatched, minifig_unmatched=minifig_unmatched, not_kept=not_kept, labels=plan_labels, renames=renames,
        summary=dict(
            add=by_state['add'], conflict=by_state['conflict'],
            notes=by_kind['note'], flags=by_kind['flag'], ratings=by_kind['rating'],
            priorities=by_kind['priority'], counts=by_kind['counts'],
            unmatched=len(unmatched), renames=len(renames),
        ),
    )
    if minifigs is not None:
        value['wish_list'] = wish_list
    if minifig_error is not None:
        value['minifig_error'] = minifig_error
    if minifig_partial is not None:
        value['minifig_partial'] = minifig_partial
    return sync._save_plan(db, value)


def _ticked_keys(value, ticked):
    """Single place, use it rather than writing a copy: the keys of the default ticks, or of the validated ticked list."""
    tickable_rows = [r for r in value['rows'] if r.get('tickable')]
    if ticked is None:
        return {r['key'] for r in tickable_rows if r.get('default') is not False}
    if isinstance(ticked, (str, bytes)) or not isinstance(ticked, (list, tuple, set)):
        raise errors.ValidationFailed('Send the ticked rows as a list of row keys')
    tickable_keys = {r['key'] for r in tickable_rows}
    if any(not isinstance(k, str) for k in ticked) or any(k not in tickable_keys for k in ticked):
        raise errors.ValidationFailed('Unknown set-field rows')
    return set(ticked)


def _taken_keys(value, choices):
    """Single place, use it rather than writing a copy: the keys of the conflict rows whose validated choice (or default) says take."""
    conflict_rows = [r for r in value['rows'] if r['state'] == 'conflict']
    choices = {} if choices is None else choices
    if not isinstance(choices, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in choices.items()):
        raise errors.ValidationFailed('Send choices as an object of row key to option')
    conflict_by_key = {r['key']: r for r in conflict_rows}
    for k, v in choices.items():
        if k not in conflict_by_key or v not in conflict_by_key[k]['options']:
            raise errors.ValidationFailed('Unknown or invalid conflict choice')
    return {r['key'] for r in conflict_rows if choices.get(r['key'], r['default']) == 'take'}


def _select_rows(value, ticked, choices):
    """New branches go into the helpers above, not back into this body."""
    chosen_keys = _ticked_keys(value, ticked) | _taken_keys(value, choices)
    return [r for r in value['rows'] if r['key'] in chosen_keys]


def _apply_scalar(db, r, receipt, stamp, via, actor, wish_list, flag_map):
    """Single place, use it rather than writing a copy: a note, rating or priority row, never over what changed since the plan."""
    tbl = 'main.copy' if r['table'] == 'copy' else 'main.wish'
    col = r['kind']
    cur = db.execute(f'SELECT {col} FROM {tbl} WHERE id=? AND archived_at IS NULL', (r['target_id'],)).fetchone()
    if cur is None:                                       # archived since the plan
        receipt['skipped'].append(dict(table=r['table'], id=r['target_id']))
        return
    cur_val = (cur[0] or None) if col == 'note' else cur[0]
    here_val = (r['here'] or None) if col == 'note' else r['here']
    if cur_val != here_val:                              # changed since the plan: never overwrite what the person wrote meanwhile
        receipt['skipped'].append(dict(table=r['table'], id=r['target_id']))
        return
    if cur[0] != r['remote']:
        db.execute(f'UPDATE {tbl} SET {col}=?, updated_at=? WHERE id=?', (r['remote'], stamp, r['target_id']))
        entry = dict(id=r['target_id'], before=cur[0], after=r['remote'])
        if col == 'note':
            entry['table'] = r['table']
            receipt['notes'].append(entry)
        elif col == 'rating':
            receipt['ratings'].append(entry)
        else:
            receipt['priorities'].append(entry)


def _apply_counts(db, r, receipt, stamp, via, actor, wish_list, flag_map):
    """Single place, use it rather than writing a copy: the condition changes of a counts row."""
    for ch in r.get('changes') or ():
        cur = db.execute(
            'SELECT condition, completeness FROM main.copy WHERE id=? AND archived_at IS NULL',
            (ch['id'],),
        ).fetchone()
        if cur is None or cur[0] != ch['before']:
            receipt['skipped'].append(dict(table='copy', id=ch['id']))
            continue
        if ch['after'] == 'used' and cur[1] == 'sealed':
            receipt['skipped'].append(dict(table='copy', id=ch['id']))
            continue
        db.execute('UPDATE main.copy SET condition=?, updated_at=? WHERE id=?', (ch['after'], stamp, ch['id']))
        receipt['conditions'].append(dict(table='copy', id=ch['id'], before=ch['before'], after=ch['after']))


def _apply_loose(db, r, receipt, stamp, via, actor, wish_list, flag_map):
    """Single place, use it rather than writing a copy: a minifigure loose-stock row, merged, restored or added."""
    if minifig_fields._loose_count(db, r['item_id']) != r['here']:
        receipt['skipped'].append(dict(table='stock', id=r['item_id']))
        return
    existing = db.execute(
        "SELECT id, quantity, archived_at FROM main.stock"
        " WHERE item_id=? AND color_key=0 AND condition_key='' AND lot_key='' AND storage_key=''"
        " ORDER BY archived_at IS NULL DESC, id",
        (r['item_id'],),
    ).fetchone()
    with origins.adding('brickset'):
        items.ensure(db, r['item_id'])
        if existing is not None and existing[2] is None:
            new_qty = existing[1] + r['quantity']
            db.execute('UPDATE main.stock SET quantity=?, updated_at=? WHERE id=?', (new_qty, stamp, existing[0]))
            receipt['stock_merged'].append(dict(id=existing[0], before=existing[1], after=new_qty))
        elif existing is not None:
            db.execute('UPDATE main.stock SET archived_at=NULL, quantity=?, updated_at=? WHERE id=?', (r['quantity'], stamp, existing[0]))
            receipt['stock_restored'].append(dict(id=existing[0], before=existing[1], quantity=r['quantity']))
        else:
            change = stock.add_loose(db, item_id=r['item_id'], quantity=r['quantity'], condition=None, via=via, actor=actor)
            receipt['stock_added'].append(change)


def _apply_wish(db, r, receipt, stamp, via, actor, wish_list, flag_map):
    """Single place, use it rather than writing a copy: a minifigure wish row, a wish of quantity one unless one is live."""
    from .. import wishlists
    existing = minifig_fields._live_wishes(db, r['item_id'], wish_list)
    if existing:
        receipt['skipped'].append(dict(table='wish', id=existing[0][0]))
        return
    with origins.adding('brickset'):
        wishlists.require(db, wish_list)
        items.ensure(db, r['item_id'])
        wid = uuid4().hex
        db.execute(
            "INSERT INTO main.wish(id, wishlist_id, kind, item_id, quantity, added_at, updated_at, added_via)"
            " VALUES(?, ?, 'minifigure', ?, 1, ?, ?, ?)",
            (wid, wish_list, r['item_id'], stamp, stamp, origins.current()),
        )
        receipt['wishes_added'].append(dict(id=wid, quantity=1))


def _apply_remove(db, r, receipt, stamp, via, actor, wish_list, flag_map):
    """Single place, use it rather than writing a copy: a minifigure wish row to archive."""
    cur = db.execute(
        'SELECT 1 FROM main.wish WHERE id=? AND archived_at IS NULL',
        (r['target_id'],),
    ).fetchone()
    if cur is None:
        receipt['skipped'].append(dict(table='wish', id=r['target_id']))
        return
    db.execute(
        'UPDATE main.wish SET archived_at=?, updated_at=? WHERE id=?',
        (stamp, stamp, r['target_id']),
    )
    receipt['wishes_archived'].append(dict(id=r['target_id'], quantity=r['here']))


def _apply_fewer(db, r, receipt, stamp, via, actor, wish_list, flag_map):
    """Single place, use it rather than writing a copy: a fewer-at-Brickset row is information and writes nothing."""


def _apply_flag(db, r, receipt, stamp, via, actor, wish_list, flag_map):
    """Single place, use it rather than writing a copy: a flag row, the tag made or renamed and its link added."""
    tbl = 'main.copy' if r['table'] == 'copy' else 'main.wish'
    if db.execute(f'SELECT 1 FROM {tbl} WHERE id=? AND archived_at IS NULL', (r['target_id'],)).fetchone() is None:
        receipt['skipped'].append(dict(table=r['table'], id=r['target_id']))      # archived since the plan
        return
    fid, created, renamed_entry = _ensure_tag(db, flag_map, r['flag'], r['remote'])
    if created:
        receipt['tags_created'].append(fid)
    if renamed_entry is not None:
        receipt['renamed'].append(renamed_entry)
    link_tbl, col = ('main.copy_flag', 'copy_id') if r['table'] == 'copy' else ('main.wish_flag', 'wish_id')
    if db.execute(f'SELECT 1 FROM {link_tbl} WHERE {col}=? AND flag_id=?', (r['target_id'], fid)).fetchone() is None:
        db.execute(f'INSERT INTO {link_tbl}({col}, flag_id) VALUES(?, ?)', (r['target_id'], fid))
        receipt['links'].append(dict(table=r['table'], id=r['target_id'], flag_id=fid))


_APPLY_BY_KIND = dict(
    note=_apply_scalar, rating=_apply_scalar, priority=_apply_scalar, counts=_apply_counts, minifig_loose=_apply_loose,
    minifig_wish=_apply_wish, minifig_remove=_apply_remove, minifig_fewer=_apply_fewer,
)
_OPTIONAL_COUNTS = ('ratings', 'priorities', 'conditions', 'stock_added', 'stock_merged', 'stock_restored', 'wishes_added', 'wishes_archived', 'skipped')


def apply(db, plan_id, ticked=None, *, choices=None, via=None, actor=None):
    """Apply ticked rows and chosen conflict takes in one transaction with one receipt (`sync:<plan>` / `fields_receipt`). New branches go into the helpers above, not back into this body."""
    sync = _sync()
    value, done = loose_stock.load_or_done(db, plan_id, 'fields', FIELD)      # a plan applied before answers even when its file is gone (#1205)
    if done:
        return done
    done = loose_stock._already(db, plan_id)
    if done:
        return done
    rows = _select_rows(value, ticked, choices)
    if via is None:
        via, actor = origin()
    stamp = store_now()
    wish_list = value.get('wish_list', 'default')
    receipt = dict(plan=plan_id, notes=[], ratings=[], priorities=[], conditions=[], links=[], tags_created=[], renamed=[], skipped=[], stock_added=[], stock_merged=[], stock_restored=[], wishes_added=[], wishes_archived=[], map_before=None)
    with transaction(db):
        done = loose_stock._already(db, plan_id)
        if done:
            return done
        map_before = _get_map(db)
        receipt['map_before'] = map_before
        flag_map = dict(map_before)
        for r in rows:
            _APPLY_BY_KIND.get(r['kind'], _apply_flag)(db, r, receipt, stamp, via, actor, wish_list, flag_map)
        for str_n, label in sorted((value.get('labels') or {}).items()):
            if label and str_n in flag_map:
                renamed_entry = _rename_if_fallback(db, flag_map[str_n], label, int(str_n))
                if renamed_entry is not None and renamed_entry not in receipt['renamed']:
                    receipt['renamed'].append(renamed_entry)
        receipt['map_added'] = sorted(k for k in flag_map if k not in map_before)
        receipt['map_changed'] = {k: v for k, v in map_before.items() if flag_map.get(k) != v}
        if flag_map != map_before:
            _put_map(db, flag_map)
        counts = dict(notes=len(receipt['notes']), flags=len(receipt['links']),
                      tags_created=len(receipt['tags_created']), renamed=len(receipt['renamed']))
        for k in _OPTIONAL_COUNTS:
            if receipt[k]:
                counts[k] = len(receipt[k])      # skipped: rows whose note changed, or whose copy or wish was archived, after the plan: left as they are
        receipt['counts'] = counts
        event = loose_stock._record_applied(db, plan_id, FIELD, receipt, counts, stamp, 'brickset', value['created_at'], via, actor)
    value['applied'] = dict(event_id=event, counts=counts, at=stamp)
    sync._store_plan(db, value)
    return dict(event_id=event, already_applied=False, counts=counts)


def _check_fields(db, r, undo_fields):
    """Single place, use it rather than writing a copy: the check phase of the field and rename entries, `(left, sealed)`; it raises before any write."""
    left = 0                                               # archived targets: nothing to restore on them
    sealed = set()                                         # copies sealed since: their used condition stays as it is
    for key, fixed_tbl, col in undo_fields:
        extra = ', completeness' if key == 'conditions' else ''
        for entry in r.get(key) or ():
            tbl = fixed_tbl or ('main.copy' if entry['table'] == 'copy' else 'main.wish')
            row = db.execute(f'SELECT {col}{extra} FROM {tbl} WHERE id=? AND archived_at IS NULL', (entry['id'],)).fetchone()
            if row is None:
                left += 1                                  # archived since: its values stay as they are, and that is no reason to refuse the rest
                continue
            if row[0] != entry['after']:
                raise ValueError('Something from this sync has changed since · undo the later change first')
            if extra and entry['before'] == 'used' and row[1] == 'sealed':
                left += 1                                  # sealed since: do not put used back on it, and that is no reason to refuse the rest
                sealed.add((key, entry['id']))
                continue
    for entry in r['renamed']:
        row = db.execute('SELECT name FROM main.flag WHERE id=?', (entry['flag_id'],)).fetchone()
        if row is None:
            continue                                       # the tag is gone: nothing to restore
        if (entry.get('after') is not None and row[0] != entry['after']) or db.execute("SELECT 1 FROM main.flag WHERE kind='tag' AND archived_at IS NULL AND lower(name)=lower(?) AND id<>?", (entry['before'], entry['flag_id'])).fetchone():
            raise ValueError('Something from this sync has changed since · undo the later change first')
    return left, sealed


def _check_rows(db, r):
    """Single place, use it rather than writing a copy: the check phase of the added, restored, merged rows, `(to_archive, to_undo_stock, to_unmerge, left)`; it raises before any write."""
    left = 0
    to_archive = []
    to_undo_stock = []
    for key, tbl in (('stock_added', 'main.stock'), ('stock_restored', 'main.stock'), ('wishes_added', 'main.wish')):
        for entry in r.get(key) or ():
            row = db.execute(f'SELECT quantity, archived_at FROM {tbl} WHERE id=?', (entry['id'],)).fetchone()
            if row is None or row[1] is not None:
                left += 1
                continue
            if row[0] != entry.get('quantity', 1):
                raise ValueError('Something from this sync has changed since · undo the later change first')
            if key == 'stock_added' and 'created' in entry:
                to_undo_stock.append(entry)
            elif key == 'stock_restored' and 'before' in entry:
                to_archive.append((tbl, entry['id'], entry['before']))
            else:
                to_archive.append((tbl, entry['id'], None))
    to_unmerge = []
    for entry in r.get('stock_merged') or ():
        row = db.execute('SELECT quantity, archived_at FROM main.stock WHERE id=?', (entry['id'],)).fetchone()
        if row is None:
            left += 1
            continue
        if row[1] is not None or row[0] != entry['after']:
            raise ValueError('Something from this sync has changed since · undo the later change first')
        to_unmerge.append((entry['id'], entry['before']))
    return to_archive, to_undo_stock, to_unmerge, left


def _restore_map(db, r, deleted_tags):
    """Single place, use it rather than writing a copy: put the tag map back as the pull found it, keeping the entry of a tag still in use."""
    current_map = _get_map(db)
    restored = dict(current_map)
    for k, v in list(restored.items()):
        if v in deleted_tags:
            restored.pop(k, None)
    surviving = set(r.get('tags_created') or ()) - deleted_tags
    for k in r.get('map_added') or ():
        if restored.get(k) not in surviving:             # a reused tag of the person's: the entry goes; a tag this pull made and that is in use keeps its entry
            restored.pop(k, None)
    for k, v in (r.get('map_changed') or {}).items():
        if restored.get(k) not in surviving:
            restored[k] = v
    for k, v in (r['map_before'] or {}).items():
        if k not in restored:
            restored[k] = v
    if restored != current_map:
        _put_map(db, restored)


def _undo(db, event, via, actor):
    """Reverse one set-fields pull: restore notes when unchanged since, remove added links, unused created tags, renames, and map. New branches go into the phases above, not back into this body."""
    r = json.loads(event['new_value'])
    stamp = store_now()
    undo_fields = (('notes', None, 'note'), ('ratings', 'main.copy', 'rating'), ('priorities', 'main.wish', 'priority'), ('conditions', 'main.copy', 'condition'))
    left, sealed = _check_fields(db, r, undo_fields)
    to_archive, to_undo_stock, to_unmerge, rows_left = _check_rows(db, r)
    left += rows_left
    for key, fixed_tbl, col in undo_fields:
        for entry in reversed(r.get(key) or ()):
            if (key, entry['id']) in sealed:
                continue
            tbl = fixed_tbl or ('main.copy' if entry['table'] == 'copy' else 'main.wish')
            db.execute(f'UPDATE {tbl} SET {col}=?, updated_at=? WHERE id=? AND archived_at IS NULL', (entry['before'], stamp, entry['id']))
    for link in reversed(r['links']):                      # links go even from an archived copy, so a tag this pull made can be removed
        link_tbl, col = ('main.copy_flag', 'copy_id') if link['table'] == 'copy' else ('main.wish_flag', 'wish_id')
        db.execute(f'DELETE FROM {link_tbl} WHERE {col}=? AND flag_id=?', (link['id'], link['flag_id']))
    for entry in reversed(r['renamed']):
        db.execute('UPDATE main.flag SET name=? WHERE id=?', (entry['before'], entry['flag_id']))
    deleted_tags = set()
    for fid in r['tags_created']:
        if loose_stock._drop_unused_flag(db, fid):
            deleted_tags.add(fid)
    for entry in reversed(to_undo_stock):
        stock.undo_added(db, entry, via=via, actor=actor)
    for tbl, row_id, before_qty in reversed(to_archive):
        if before_qty is not None:
            db.execute(f'UPDATE {tbl} SET archived_at=?, quantity=?, updated_at=? WHERE id=?', (stamp, before_qty, stamp, row_id))
        else:
            db.execute(f'UPDATE {tbl} SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, row_id))
    for row_id, before in reversed(to_unmerge):
        db.execute('UPDATE main.stock SET quantity=?, updated_at=? WHERE id=?', (before, stamp, row_id))
    for entry in reversed(r.get('wishes_archived') or ()):
        row = db.execute('SELECT archived_at, item_id, wishlist_id FROM main.wish WHERE id=?', (entry['id'],)).fetchone()
        if row is None or row[0] is None:
            left += 1
            continue
        if minifig_fields._live_wishes(db, row[1], row[2]):
            left += 1
            continue
        db.execute('UPDATE main.wish SET archived_at=NULL, updated_at=? WHERE id=?', (stamp, entry['id']))
    _restore_map(db, r, deleted_tags)
    return undoing.mark_undone(db, event, 'sync:' + r['plan'], dict({'undoes': event['id']}, **({'skipped': left} if left else {})), via=via, actor=actor)


undoing.register('sync', FIELD, _undo)
