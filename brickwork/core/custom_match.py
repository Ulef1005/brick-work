"""#1875: matching an open line of a custom set's parts list, so its pieces reach every live copy of the set, and the Undo of it.

The row work lives in store4.custom_match; here are the writes with their one receipt, the refusal sentences and the undoers."""
from ..store4 import copies, custom_match as store, identity
from ..store4.connect import as_current, now
from ..store4.custom_items import taken_back
from . import custom_items, errors
from .transaction import transaction

LINE_GONE = 'This line is no longer open'
OLD_VERSION = 'This line is from an older version of the parts list. Reload the page.'
ALREADY_MATCHED = 'This line is already matched'
NOT_INFERRED = 'No similar part was found for this line · choose a part'
CHOOSE_PART = 'Choose a part or a minifigure from the catalogue'
CHOOSE_COLOUR = 'Choose a colour from the catalogue'
_ROW_TABLES = ('copy_part', 'copy_figure')


def open_lines(db):
    """The open lines of the latest version of every live custom set, by set name and position. `item_id` is the set; `suggested` is
    `dict(item_id, color_id)` for an inferred line, else None."""
    return [dict(id=r['id'], item_id=r['set_id'], set_name=r['set_name'], set_number=r['set_number'], state=r['state'], raw_no=r['raw_no'],
                 raw_color=r['raw_color'], raw_name=r['raw_name'], quantity=r['quantity'], is_spare=bool(r['is_spare']),
                 suggested=dict(item_id=r['part_id'], color_id=r['color_id']) if r['state'] == 'inferred' else None)
            for r in store.open_lines(db)]


def count_open(db, item_id=None):
    return store.count_open(db, item_id)


def _open_line(db, line_id):
    """The line when it can still be answered. Needs the write transaction, so of two presses only one finds it open."""
    line = store.line(db, line_id)
    if line is None:
        raise errors.NotFound(LINE_GONE)
    custom_items._require_live(db, line['set_id'])
    if not line['is_latest']:
        raise errors.Conflict(OLD_VERSION)
    if line['state'] == 'matched':
        raise errors.Conflict(ALREADY_MATCHED)
    return line


def _chosen(db, item_id, color_id):
    """`(item id, colour id)` to store for the part or minifigure asked for."""
    found = custom_items._live(db, item_id, color_id)
    if found is None:
        # with any colour a part is found, so only the colour was missing
        raise errors.ValidationFailed(CHOOSE_PART if custom_items._live(db, item_id, 1) is None else CHOOSE_COLOUR)
    if custom_items._colour_name(db, found[1]) is None:
        raise errors.ValidationFailed(CHOOSE_COLOUR)
    return found


def _copy_state(db, copy_ids):
    """`{table: rows}` of everything on these copies that a match may write."""
    from .collection import snapshot

    state = {table: snapshot(db, table, store.row_ids(db, table, copy_ids)) for table in _ROW_TABLES}
    return dict(state, copy=snapshot(db, 'copy', copy_ids), copy_flag=store.flag_rows(db, copy_ids))


def match(db, line_id, item_id=None, color_id=None, *, via, actor):
    """Match an open line and put its pieces on every live copy of the set. Without `item_id` the similar part of an inferred line is
    confirmed. Gives `dict(line_id, item_id, event_id, copies, quantity)`, `item_id` the set and `copies` how many were reached."""
    from .collection import snapshot

    with transaction(db):
        line = _open_line(db, line_id)
        if item_id is None:
            if color_id is not None:                                     # a colour alone would confirm the similar part unseen
                raise errors.ValidationFailed(CHOOSE_PART)
            if line['state'] != 'inferred':
                raise errors.Conflict(NOT_INFERRED)
            item_id, color_id = line['item_id'], line['color_id']
        item_id, color_id = _chosen(db, item_id, color_id)
        identity.project(db, item_id)
        identity.project_color(db, color_id)
        set_id, quantity, stamp = line['set_id'], line['quantity'], now()
        kind = db.execute('SELECT kind FROM main.item WHERE id=?', (item_id,)).fetchone()['kind']
        copy_ids = store.live_copies(db, set_id, line['version_id'])
        line_before = snapshot(db, 'custom_item_line', [line_id])
        before = _copy_state(db, copy_ids)
        store.set_line(db, line_id, item_id, color_id, 'matched')
        figure = store.figure_target(db, set_id, item_id, quantity) if kind == 'minifigure' and copy_ids else None
        whole = {copy_id for copy_id in copy_ids if copies.is_checked(db, copy_id)}
        for copy_id in copy_ids:
            if copy_id in whole:
                store.check_lines_not_copy(db, copy_id)
            if figure is None:
                store.add_part(db, copy_id, item_id, color_id, line['is_spare'], quantity)
            else:
                store.add_figure(db, copy_id, figure, stamp)
            store.finish_copy(db, copy_id, stamp)
        after = _copy_state(db, copy_ids)
        changes = [('custom_item_line', line_before, snapshot(db, 'custom_item_line', [line_id]))]
        changes += [(table, before[table], after[table]) for table in ('copy', 'copy_flag') if before[table] or after[table]]
        for table in _ROW_TABLES:
            old = {row['id']: row for row in before[table]}
            # a copy that was checked as a whole keeps all its live rows in the receipt: Undo refuses when that set of rows changes
            held = [row for row in after[table]
                    if (row['copy_id'] in whole and row['retired_at'] is None) or old.get(row['id']) != row]
            if held:
                changes.append((table, [old[row['id']] for row in held if row['id'] in old], held))
        event_id = custom_items._write_receipt(db, set_id, changes, 'match', via, actor)
    return dict(line_id=line_id, item_id=set_id, event_id=event_id, copies=len(copy_ids), quantity=quantity)


def refuse(db, line_id, *, via, actor):
    """"Not this part": an inferred line becomes unmatched; no copy is touched. Gives `dict(line_id, item_id, event_id)`."""
    from .collection import snapshot

    with transaction(db):
        line = _open_line(db, line_id)
        if line['state'] != 'inferred':
            raise errors.Conflict(NOT_INFERRED)
        before = snapshot(db, 'custom_item_line', [line_id])
        store.set_line(db, line_id, None, None, 'unmatched')
        changes = [('custom_item_line', before, snapshot(db, 'custom_item_line', [line_id]))]
        event_id = custom_items._write_receipt(db, line['set_id'], changes, 'refuse_match', via, actor)
    return dict(line_id=line_id, item_id=line['set_id'], event_id=event_id)


# ---------- undo ----------

def _unstamped(row):
    return {key: value for key, value in row.items() if key != 'updated_at'}


def _check_line(db, held):
    """The line as it is now, when it, its version and its set are still as the receipt left them."""
    from .collection import UNDO_CHANGED

    line = store.line(db, held['id'])
    if (line is None or not custom_items._same_rows(db, 'custom_item_line', [held['id']], [held])
            or not line['is_latest'] or taken_back(db, line['set_id'])):
        raise ValueError(UNDO_CHANGED)
    return line


def _restore_line(db, row):
    store.set_line(db, row['id'], row['item_id'], row['color_id'], row['state'])


def _copies_unchanged(db, line, before, after):
    """Whether the copies and their rows are still as the match left them, so no mark and no use made since is lost."""
    from .collection import snapshot

    held = [as_current('copy', row, db) for row in after.get('copy', [])]
    ids = [row['id'] for row in held]
    if set(store.live_copies(db, line['set_id'], line['version_id'])) - set(ids):
        return False
    current = {row['id']: row for row in snapshot(db, 'copy', ids)}
    for row in held:
        found = current.get(row['id'])
        if (found is None or found['archived_at'] is not None
                or any(found[column] != row[column] for column in ('checked_by', 'custom_version_id', 'completeness_source'))
                or (row['completeness_source'] == 'manual' and found['completeness'] != row['completeness'])     # sealed by hand since
                or copies.is_checked(db, row['id'])):                    # a match leaves no reached copy checked as a whole
            return False
    for table in _ROW_TABLES:
        rows = [as_current(table, row, db) for row in after.get(table, [])]
        found = {row['id']: _unstamped(row) for row in snapshot(db, table, [row['id'] for row in rows])}
        if any(found.get(row['id']) != _unstamped(row) for row in rows):
            return False
    whole = {row['id'] for row in before.get('copy', []) if row['checked_by'] is not None}
    whole |= {row['copy_id'] for row in before.get('copy_flag', [])}
    for copy_id in whole:
        for table in _ROW_TABLES:
            held_live = {row['id'] for row in after.get(table, []) if row['copy_id'] == copy_id and row.get('retired_at') is None}
            if set(store.row_ids(db, table, [copy_id], live=True)) != held_live:
                return False
    return True


def _undo_match(db, event, via, actor):
    """Put every row back; the rows the match inserted are retired."""
    from . import undo as undoing
    from .collection import UNDO_CHANGED

    before, after = custom_items._receipt_rows(event['old_value']), custom_items._receipt_rows(event['new_value'])
    line = _check_line(db, after['custom_item_line'][0])
    if not _copies_unchanged(db, line, before, after):
        raise ValueError(UNDO_CHANGED)
    stamp = now()
    for table, put in (('copy_part', copies._put_line), ('copy_figure', copies._put_figure)):
        old = {row['id']: as_current(table, row, db) for row in before.get(table, [])}
        for row in (as_current(table, row, db) for row in after.get(table, [])):
            if row['id'] not in old:
                store.retire(db, table, row['id'], stamp)
            elif _unstamped(old[row['id']]) != _unstamped(row):          # an untouched row is not written: a lending may hang on it
                put(db, dict(old[row['id']], updated_at=stamp))
    _restore_line(db, before['custom_item_line'][0])
    for row in before.get('copy_flag', []):
        store.put_flag(db, row)
    for row in before.get('copy', []):
        store.set_checked_by(db, row['id'], row['checked_by'])
        store.finish_copy(db, row['id'], stamp)
    return undoing.mark_undone(db, event, f'custom_set:{line["set_id"]}', via=via, actor=actor)


def _undo_refuse(db, event, via, actor):
    from . import undo as undoing

    before, after = custom_items._receipt_rows(event['old_value']), custom_items._receipt_rows(event['new_value'])
    line = _check_line(db, after['custom_item_line'][0])
    _restore_line(db, before['custom_item_line'][0])
    return undoing.mark_undone(db, event, f'custom_set:{line["set_id"]}', via=via, actor=actor)


def register_undoers():
    """Called by core.custom_items.register_undoers."""
    from . import undo as undoing

    undoing.register('custom_set', 'match', _undo_match)
    undoing.register('custom_set', 'refuse_match', _undo_refuse)
