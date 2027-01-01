"""#1876: importing a new version of a custom set's parts list, the comparison shown before it, and the Undo of it.

The plan and the row work live in store4.custom_version; here are the writes with their one receipt, the refusal sentences and the
undoer. Other core modules are imported inside the functions, as in core.custom_match."""
from collections import defaultdict
from contextlib import nullcontext
import json
import sqlite3

from ..store4 import copies, custom_items as store, custom_match as match_store, custom_version as row_store, identity
from ..store4.connect import as_current, now
from ..store4.custom_items import taken_back
from . import custom_items, errors
from .transaction import transaction

SAME_FILE = 'This is the parts list {name} already has. Nothing was changed.'
LENT = 'Parts of {copy} are lent. Return them first, then import the new version.'
BORROWS = '{copy} holds parts lent by a donor. Return them first, then import the new version.'
SEALED = '{copy} is marked sealed. Change its completeness first, then import the new version.'
USED_SINCE = 'The new version cannot be undone any more. Parts that moved to your loose stock have been used since.'
STALE = 'The parts list changed since the comparison. Nothing was imported. Compare again.'
_ROW_TABLES = ('copy_part', 'copy_figure')
_STOCK_TABLES = ('stock', 'stock_part')
_REQUEST_PREFIX = 'custom-version:'
_NO_COLOUR = 1                                                  # the colour of a minifigure line


def _raw_key(line):
    return line['raw_provider'], line['raw_type'], line['raw_no'], line['raw_color']


def carried(db, item_id, parts):
    """A new `parts` in which the earlier answers of the latest version hold, so a match or a refusal is not asked again; `parts`
    itself is not changed."""
    lines = [dict(line) for line in parts['lines']]
    latest = store.latest_version(db, item_id)
    earlier = {}
    if latest is not None:
        for row in db.execute('''SELECT position, raw_provider, raw_type, raw_no, raw_color, is_spare, item_id, color_id, state
                                 FROM main.custom_item_line WHERE version_id=? AND state IN ('matched', 'unmatched')''', (latest['id'],)):
            earlier.setdefault(_raw_key(row), []).append(row)
    for line in lines:
        found = earlier.get(_raw_key(line))
        if not found:
            continue
        best = min(found, key=lambda r: (r['is_spare'] != int(line['is_spare']), r['state'] != 'matched', r['position']))
        if best['state'] == 'matched':
            line.update(item_id=best['item_id'], color_id=best['color_id'], state='matched')
        elif line['state'] == 'inferred':
            line.update(item_id=None, color_id=None, state='unmatched')
    return dict(parts, lines=lines)


def _copy_labels(db, copy_ids):
    from . import collection, workbench

    labels = collection.copy_labels(db, copy_ids)
    return {copy_id: workbench._reader_label(labels[copy_id]) for copy_id in copy_ids}


def _same_of(latest, parts):
    return latest['id'] if latest is not None and latest['digest'] == parts['digest'] else None


def older_copies(db, item_id):
    """The reader's labels of the live copies that do not hold the set's latest parts list, in the order of `live_copies`."""
    latest = store.latest_version(db, item_id)
    if latest is None:
        return []
    copy_rows = row_store.live_copies(db, item_id)
    older = [copy['id'] for copy in copy_rows if copy['custom_version_id'] != latest['id']]
    if not older:
        return []
    labels = _copy_labels(db, [copy['id'] for copy in copy_rows])
    return [labels[copy_id] for copy_id in older]


def _refuse(db, item_id, latest, parts):
    """The refusals the comparison and the import share, in this order."""
    from . import lending

    copy_rows = row_store.live_copies(db, item_id)
    if _same_of(latest, parts) is not None and all(copy['custom_version_id'] == latest['id'] for copy in copy_rows):
        raise errors.Conflict(SAME_FILE.format(name=custom_items._item_name(db, item_id)))
    ids = [copy['id'] for copy in copy_rows]
    for asked, sentence in ((lending.copy_has_open_lendings, LENT), (lending.borrows_open, BORROWS)):
        for copy_id in ids:
            if asked(db, copy_id):
                raise errors.Conflict(sentence.format(copy=_copy_labels(db, ids)[copy_id]))


def _plans(db, item_id, lines, stamp, same_of=None, only=None, keep_sealed=False):
    """`(target, [(copy, checked as a whole, plan)])` for every live copy of the set, or those of them in `only`; reads only.
    With `keep_sealed`, a sealed copy that would get or lose pieces is `errors.Conflict`."""
    from . import build_state, items

    copy_rows = [copy for copy in row_store.live_copies(db, item_id) if only is None or copy['id'] in only]
    ids = [copy['id'] for copy in copy_rows]
    part_rows, figure_rows = (row_store.rows_of(db, table, ids) for table in _ROW_TABLES)
    given = row_store.stand_ins(db, ids)
    pairs = {(line['item_id'], line['color_id']) for line in lines if line['state'] == 'matched'}
    kinds = {pair[0]: label.kind for pair, label in items.labels(db, pairs).items()}
    target = row_store.target_of(db, item_id, lines, kinds)
    plans = []
    for copy in copy_rows:
        parts = part_rows.get(copy['id'], [])
        line_ids = {row['id'] for row in parts}
        subs = [r for r in given if r['copy_part_id'] in line_ids]
        sealed = keep_sealed and build_state.shown(copy) == 'sealed'
        plan = None
        if same_of is not None or sealed:                            # no whole check: such a plan holds only what changes pieces
            plan = row_store.plan_copy(parts, figure_rows.get(copy['id'], []), subs, target, False, stamp)
            if sealed and not plan.is_empty:
                raise errors.Conflict(SEALED.format(copy=_copy_labels(db, ids)[copy['id']]))
            if same_of is not None and plan.is_empty:                # the same file: a copy it changes nothing on keeps every mark
                plans.append((copy, False, plan))
                continue
        whole = copies.is_checked(db, copy['id'])
        if plan is None or whole:
            plan = row_store.plan_copy(parts, figure_rows.get(copy['id'], []), subs, target, whole, stamp)
        plans.append((copy, whole, plan))
    return target, plans


def _prepared(db, item_id, latest, parts, choices, stamp):
    """`(answered parts, target, plans)` after every refusal. One way for the comparison and the import, so they cannot disagree."""
    _refuse(db, item_id, latest, parts)
    answered = custom_items.apply_choices(carried(db, item_id, parts), choices or [])
    target, plans = _plans(db, item_id, answered['lines'], stamp, _same_of(latest, parts), keep_sealed=True)
    return answered, target, plans


def _summaries(db, plans):
    labels = _copy_labels(db, [copy['id'] for copy, _, _ in plans]) if plans else {}
    return [dict(copy_id=copy['id'], label=labels[copy['id']], **plan.counts) for copy, _, plan in plans]


def _differences(db, before, after):
    """`new`, `different`, `removed` and `unchanged` between two `{(item, colour, spare): quantity}`."""
    from . import items

    labels = items.labels(db, {key[:2] for key in set(before) | set(after)})
    colours = custom_items._colour_names(db, {key[1] for key in set(before) | set(after) if key[1] is not None})
    groups = {name: dict(lines=0, pieces=0, entries=[]) for name in ('new', 'different', 'removed')}
    unchanged = dict(lines=0, pieces=0)

    def order(key):
        label = labels[key[:2]]
        return label.kind, label.number or '', key[1] or 0, key[2]

    for key in sorted(set(before) | set(after), key=order):
        old, new = before.get(key, 0), after.get(key, 0)
        if old == new:
            unchanged['lines'] += 1
            unchanged['pieces'] += new
            continue
        group = groups['new' if key not in before else 'removed' if key not in after else 'different']
        group['lines'] += 1
        group['pieces'] += abs(new - old)
        label = labels[key[:2]]
        item = dict(id=key[0], kind=label.kind, number=label.number, name=label.name, color=dict(id=key[1], name=colours.get(key[1])))
        group['entries'].append(dict(item=item, is_spare=bool(key[2]), before=old, after=new))
    return dict(groups, unchanged=unchanged)


def _with_figures(parts, figures):
    """One mapping of the parts and the figures; a figure counts by item only."""
    return {**parts, **{(item_id, _NO_COLOUR, 0): quantity for item_id, quantity in figures.items()}}


def compare(db, item_id, parts, choices=None):
    """What importing `parts` would do; writes nothing. Gives `dict(format, file_name, digest, base_version_id, matched, to_confirm,
    not_matched, new, different, removed, unchanged, copies)`; `base_version_id` goes back to `import_version`."""
    custom_items._require_live(db, item_id)
    latest = store.latest_version(db, item_id)
    answered, target, plans = _prepared(db, item_id, latest, parts, choices, now())
    _, old_parts, old_figures = store.latest_lines(db, item_id)
    differences = _differences(db, _with_figures(old_parts, old_figures),
                               _with_figures(target.parts, {f.item_id: f.quantity for f in target.figures}))
    return dict(format=parts['format'], file_name=parts['file_name'], digest=parts['digest'],
                base_version_id=None if latest is None else latest['id'], **custom_items.grouped(db, answered), **differences,
                copies=_summaries(db, plans))


def _project(db, target):
    """Every item and colour a new row may name is in the collection first."""
    listed = [*target.parts, *(key for figure in target.figures for key in figure.parts)]
    identity.project_all(db, [key[0] for key in listed] + [figure.item_id for figure in target.figures], [key[1] for key in listed])


def _state(db, copy_ids):
    """`{table: rows}` of everything on these copies that an import may write, retired rows too."""
    from .collection import snapshot

    state = {table: snapshot(db, table, match_store.row_ids(db, table, copy_ids)) for table in _ROW_TABLES}
    given = [row['id'] for row in row_store.stand_ins(db, copy_ids)]
    return dict(state, copy=snapshot(db, 'copy', copy_ids), copy_flag=match_store.flag_rows(db, copy_ids),
                copy_part_substitute=snapshot(db, 'copy_part_substitute', given))


def _write_copy(db, tracker, copy, whole, plan, version_id, stamp):
    from . import lending, workbench

    for row, amount in plan.give_back:                              # first: a line may not end below its stand-ins
        workbench._remove_stand_in(db, tracker, row, amount)
    row_store.apply(db, copy['id'], plan, stamp)
    lending._parts_to_loose(db, tracker, copy['storage_id'], plan.loose, stamp)
    if plan.loose_figures:
        lending._figures_to_loose(db, tracker, copy['storage_id'], [figure for figure, _ in plan.loose_figures],
                                  {figure['id']: rows for figure, rows in plan.loose_figures})
    if whole:                                                       # the plan put the mark on every line that stays the same
        row_store.clear_checked_flag(db, copy['id'])
    row_store.set_copy(db, copy['id'], version_id, None if whole else copy['checked_by'], stamp)
    match_store.finish_copy(db, copy['id'], stamp)


def _stock_changes(db, tracker):
    """The receipt entries of the loose stock the tracker saw; a row the import made is on the after side only."""
    from .collection import snapshot

    changes = []
    for table in _STOCK_TABLES:
        seen = tracker.before.get(table, {})
        if seen:
            before = sorted((row for row in seen.values() if row is not None), key=lambda r: r['id'])
            changes.append((table, before, snapshot(db, table, list(seen))))
    return changes


def _added_version(before, after):
    """The version row the receipt added."""
    old_ids = {row['id'] for row in before.get('custom_item_version', [])}
    [new] = [row for row in after['custom_item_version'] if row['id'] not in old_ids]
    return new


def imported_by(db, item_id, request_key):
    """`dict(item_id, version_id, event_id)` of the import this request key made for this set, or None; ValueError when it was undone."""
    from . import undo as undoing

    event = db.execute('''SELECT id, old_value, new_value FROM main.event
                          WHERE entity_kind='custom_set' AND entity_id=? AND field='new_version' AND operation_key=?
                          ORDER BY id DESC LIMIT 1''', (str(item_id), _REQUEST_PREFIX + request_key)).fetchone()
    if event is None:
        return None
    if undoing.is_undone(db, event['id']):
        raise ValueError(custom_items.USED_REQUEST)
    before, after = custom_items._receipt_rows(event['old_value']), custom_items._receipt_rows(event['new_value'])
    return dict(item_id=item_id, version_id=_added_version(before, after)['id'], event_id=event['id'])


def import_version(db, item_id, parts, *, choices=None, base_version_id=None, request_key=None, via, actor):
    """Store `parts` (as `custom_items.read_parts` gives it) as the set's next version and bring every live copy to it, under one
    event. Gives `dict(item_id, version_id, event_id, copies)`. `base_version_id` is the one the comparison gave; when the latest
    version is another by now, it is `errors.Conflict`."""
    from . import admin, workbench
    from .collection import snapshot

    operation = nullcontext() if request_key is None else admin.operation(_REQUEST_PREFIX + request_key)
    with operation, transaction(db):
        if request_key is not None:
            earlier = imported_by(db, item_id, request_key)
            if earlier is not None:
                return earlier
        custom_items._require_live(db, item_id)
        latest = store.latest_version(db, item_id)
        latest_id = None if latest is None else latest['id']
        if latest_id != base_version_id:
            raise errors.Conflict(STALE)
        stamp = now()
        same_of = _same_of(latest, parts)
        answered, target, plans = _prepared(db, item_id, latest, parts, choices, stamp)
        summaries = _summaries(db, plans)
        _project(db, target)
        copy_ids = [copy['id'] for copy, _, _ in plans]
        old_ids = [] if latest_id is None else [latest_id]
        version_before = snapshot(db, 'custom_item_version', old_ids)
        before = _state(db, copy_ids)
        version_id = store.add_version(db, item_id, answered, stamp)
        tracker = workbench.Tracker(db)
        for copy, whole, plan in plans:
            if same_of is not None and plan.is_empty:
                row_store.set_copy(db, copy['id'], version_id, copy['checked_by'], stamp)
            else:
                _write_copy(db, tracker, copy, whole, plan, version_id, stamp)
        after = _state(db, copy_ids)
        # one entry per table: a second one would be lost when the receipt is read
        changes = [('custom_item_version', version_before, snapshot(db, 'custom_item_version', [*old_ids, version_id])),
                   ('custom_item_line', [], snapshot(db, 'custom_item_line', custom_items._line_ids(db, [version_id])))]
        changes += [(table, before[table], after[table]) for table in after if before[table] or after[table]]
        changes += _stock_changes(db, tracker)
        event_id = custom_items._write_receipt(db, item_id, changes, 'new_version', via, actor)
    return dict(item_id=item_id, version_id=version_id, event_id=event_id, copies=summaries)


# ---------- a restored copy ----------

def _only_adds(plan, before):
    """Whether the plan adds pieces to the copy and takes nothing away; `before` is `{table: {id: row}}`."""
    if plan.loose or plan.loose_figures or plan.give_back:
        return False
    added = bool(plan.new_parts or plan.new_figures)
    for table, rows in zip(_ROW_TABLES, (plan.parts, plan.figures)):
        for row in rows:
            old = before[table][row['id']]
            if row['retired_at'] is not None or (old['retired_at'] is None and row['quantity'] < old['quantity']):
                return False
            added = added or old['retired_at'] is not None or row['quantity'] > old['quantity']
    return added


def fill_restored(db, copy_ids, stamp):
    """Give restored copies of a custom set the pieces matched while they were removed, only where that takes nothing away. Runs in the
    caller's transaction; returns the receipt changes of the rows and flag links, without the `copy` rows."""
    from . import workbench
    from .collection import links, snapshot

    if not copy_ids:
        return []
    sets = defaultdict(list)
    for row in db.execute('''SELECT c.id, c.item_id, v.id AS version_id FROM main.copy c
                             JOIN main.custom_item_version v ON v.id=c.custom_version_id AND v.is_latest=1
                             JOIN main.custom_item s ON s.item_id=v.item_id AND s.archived_at IS NULL
                             WHERE c.archived_at IS NULL AND c.id IN (SELECT value FROM json_each(?))''', (json.dumps(copy_ids),)):
        sets[row['item_id'], row['version_id']].append(row['id'])
    changed = {table: ([], [], []) for table in _ROW_TABLES}        # rows before, the same rows after, created rows
    flags = []
    for (item_id, version_id), ids in sorted(sets.items()):
        lines = [dict(r) for r in db.execute('''SELECT item_id, color_id, is_spare, quantity, state FROM main.custom_item_line
                                                WHERE version_id=? ORDER BY position''', (version_id,))]
        target, plans = _plans(db, item_id, lines, stamp, only=ids)
        projected = False
        for copy, whole, plan in plans:
            before = {table: {r['id']: r for r in snapshot(db, table, match_store.row_ids(db, table, [copy['id']]))}
                      for table in _ROW_TABLES}
            if not _only_adds(plan, before):
                continue
            if not projected:
                _project(db, target)
                projected = True
            flags_before = links(db, 'copy_flag', copy['id'])
            _write_copy(db, workbench.Tracker(db), copy, whole, plan, version_id, stamp)
            flags_after = links(db, 'copy_flag', copy['id'])
            if flags_before != flags_after:
                flags.append(('copy_flag', flags_before, flags_after))
            for table in _ROW_TABLES:
                old, new, created = changed[table]
                for row in snapshot(db, table, match_store.row_ids(db, table, [copy['id']])):
                    was = before[table].get(row['id'])
                    if was is None:
                        created.append(row)
                    elif was != row:
                        old.append(was)
                        new.append(row)
    changes = []
    for table, (old, new, created) in changed.items():              # by id, as `snapshot` reads them back
        for rows_before, rows_after in ((old, new), ([], created)):
            if rows_after:
                changes.append((table, sorted(rows_before, key=lambda r: r['id']), sorted(rows_after, key=lambda r: r['id'])))
    return changes + flags


# ---------- undo ----------

def _unstamped(row):
    return {key: value for key, value in row.items() if key != 'updated_at'}


def _held(db, side, table):
    """The receipt's rows of one table, in today's columns."""
    return [as_current(table, row, db) for row in side.get(table, [])]


def _copies_unchanged(db, item_id, after):
    """Whether the copies and their rows are still as the import left them, so no mark and no use made since is lost."""
    from . import lending
    from .collection import snapshot

    held = _held(db, after, 'copy')
    ids = [row['id'] for row in held]
    if {copy['id'] for copy in row_store.live_copies(db, item_id)} != set(ids):
        return False
    flagged = {row['copy_id'] for row in after.get('copy_flag', [])}
    current = {row['id']: row for row in snapshot(db, 'copy', ids)}
    for row in held:
        found = current[row['id']]
        if (any(found[column] != row[column] for column in ('checked_by', 'custom_version_id', 'completeness_source'))
                or (row['completeness_source'] == 'manual' and found['completeness'] != row['completeness'])
                or copies.is_checked(db, row['id']) != (row['id'] in flagged or row['checked_by'] is not None)
                or lending.copy_has_open_lendings(db, row['id']) or lending.borrows_open(db, row['id'])):
            return False
    state = _state(db, ids)
    if {row['copy_id'] for row in state['copy_flag']} != flagged:
        return False
    for table in (*_ROW_TABLES, 'copy_part_substitute'):
        if ({row['id']: _unstamped(row) for row in state[table]}
                != {row['id']: _unstamped(row) for row in _held(db, after, table)}):
            return False
    return True


def _loose_unused(db, before, after):
    """Whether the loose stock the import wrote is as it left it, and nothing names a row it made."""
    if any(not custom_items._same_rows(db, table, [row['id'] for row in after[table]], after[table])
           for table in _STOCK_TABLES if table in after):
        return False
    old = {row['id'] for row in before.get('stock', [])}
    made = json.dumps([row['id'] for row in after.get('stock', []) if row['id'] not in old])
    return db.execute('''SELECT 1 FROM main.stock_transfer WHERE stock_id IN (SELECT value FROM json_each(:made))
                             OR stock_part_id IN (SELECT id FROM main.stock_part WHERE stock_id IN (SELECT value FROM json_each(:made)))
                         UNION ALL SELECT 1 FROM main.allocation WHERE stock_id IN (SELECT value FROM json_each(:made)) LIMIT 1''',
                      {'made': made}).fetchone() is None


def _differing(db, table, before, after):
    """`(rows of the before side that differ from the after side, ids the import inserted)`."""
    old = {row['id']: row for row in _held(db, before, table)}
    new = {row['id']: row for row in _held(db, after, table)}
    changed = [row for key, row in old.items() if key not in new or _unstamped(new[key]) != _unstamped(row)]
    return changed, [key for key in new if key not in old]


def _restore_stock(db, before, after, stamp):
    """The loose stock as it was: rows the import made are archived (their part lines deleted), changed ones written back."""
    from .collection import columns

    restored = {table: _differing(db, table, before, after) for table in _STOCK_TABLES}
    try:
        db.execute('UPDATE main.stock SET archived_at=?, updated_at=? WHERE id IN (SELECT value FROM json_each(?))',
                   (stamp, stamp, json.dumps(restored['stock'][1])))
        db.execute('DELETE FROM main.stock_part WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(restored['stock_part'][1]),))
        for table in _STOCK_TABLES:
            row_store.put_rows(db, table, [c for c in columns(db, table) if c != 'id'], restored[table][0])
    except sqlite3.IntegrityError:                                  # something names one of these rows since
        raise ValueError(USED_SINCE) from None


def _restore_copies(db, before, after, stamp):
    """Lines and figures first, then the stand-ins on them, the check marks and the copies. Only rows that differ are written: a
    lending may hang on an untouched one."""
    from .collection import columns

    figures, new_figures = _differing(db, 'copy_figure', before, after)
    row_store.put_rows(db, 'copy_figure', row_store.FIGURE_COLUMNS, [dict(row, updated_at=stamp) for row in figures])
    lines, new_lines = _differing(db, 'copy_part', before, after)
    row_store.put_rows(db, 'copy_part', row_store.PART_COLUMNS, lines)
    for table, ids in (('copy_figure', new_figures), ('copy_part', new_lines)):
        for row_id in ids:
            match_store.retire(db, table, row_id, stamp)
    given, _ = _differing(db, 'copy_part_substitute', before, after)
    left = {row['id'] for row in after.get('copy_part_substitute', [])}
    names = columns(db, 'copy_part_substitute')
    row_store.insert_rows(db, 'copy_part_substitute', names, [row for row in given if row['id'] not in left])
    row_store.put_rows(db, 'copy_part_substitute', [c for c in names if c != 'id'], [row for row in given if row['id'] in left])
    flagged = {(row['copy_id'], row['flag_id']) for row in match_store.flag_rows(db, [row['id'] for row in before.get('copy', [])])}
    for row in before.get('copy_flag', []):
        if (row['copy_id'], row['flag_id']) not in flagged:
            match_store.put_flag(db, row)
    for row in _held(db, before, 'copy'):
        row_store.set_copy(db, row['id'], row['custom_version_id'], row['checked_by'], stamp)
        match_store.finish_copy(db, row['id'], stamp)


def _undo_version(db, event, via, actor):
    """Put the copies, the loose stock and the latest version back; the new version's row and lines stay."""
    from . import undo as undoing
    from .collection import UNDO_CHANGED

    before, after = custom_items._receipt_rows(event['old_value']), custom_items._receipt_rows(event['new_value'])
    old_ids = [row['id'] for row in before.get('custom_item_version', [])]
    versions = after['custom_item_version']
    new = _added_version(before, after)
    item_id, lines = new['item_id'], after.get('custom_item_line', [])
    latest = store.latest_version(db, item_id)
    if (taken_back(db, item_id) or latest is None or latest['id'] != new['id']
            or not custom_items._same_rows(db, 'custom_item_version', [row['id'] for row in versions], versions)
            or not custom_items._same_rows(db, 'custom_item_line', custom_items._line_ids(db, [new['id']]), lines)
            or not _copies_unchanged(db, item_id, after)):
        raise ValueError(UNDO_CHANGED)
    if not _loose_unused(db, before, after):
        raise ValueError(USED_SINCE)
    stamp = now()
    _restore_stock(db, before, after, stamp)
    _restore_copies(db, before, after, stamp)
    row_store.set_latest(db, item_id, old_ids[0] if old_ids else None)
    return undoing.mark_undone(db, event, f'custom_set:{item_id}', via=via, actor=actor)


def register_undoers():
    """Called by core.custom_items.register_undoers."""
    from . import undo as undoing

    undoing.register('custom_set', 'new_version', _undo_version)
