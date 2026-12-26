"""#1875: the row work of matching an open line of a custom set's parts list.

The writers run inside the caller's transaction and write no event: the caller's receipt records them."""
import json

from . import copies

# A live custom set's latest version and its lines that do not count yet.
_OPEN = """FROM main.custom_item_line l
    JOIN main.custom_item_version v ON v.id=l.version_id AND v.is_latest=1
    JOIN main.custom_item c ON c.item_id=v.item_id AND c.archived_at IS NULL
    JOIN main.item i ON i.id=v.item_id
    WHERE l.state!='matched'"""


def open_lines(db):
    """The open lines, ordered by set name, then position; `part_id` and `color_id` are the line's suggestion."""
    return db.execute(f"""SELECT l.id, v.item_id AS set_id, i.name AS set_name, c.number AS set_number, l.state, l.raw_no, l.raw_color,
        l.raw_name, l.quantity, l.is_spare, l.item_id AS part_id, l.color_id {_OPEN}
        ORDER BY i.name COLLATE NOCASE, v.item_id, l.position""").fetchall()


def count_open(db, item_id=None):
    only, params = ('', ()) if item_id is None else (' AND v.item_id=?', (item_id,))
    return db.execute(f'SELECT count(*) {_OPEN}{only}', params).fetchone()[0]


def line(db, line_id):
    """The line with its set (`set_id`) and whether its version is the latest, or None."""
    return db.execute("""SELECT l.*, v.item_id AS set_id, v.is_latest FROM main.custom_item_line l
                         JOIN main.custom_item_version v ON v.id=l.version_id WHERE l.id=?""", (line_id,)).fetchone()


def set_line(db, line_id, item_id, color_id, state):
    db.execute('UPDATE main.custom_item_line SET item_id=?, color_id=?, state=? WHERE id=?', (item_id, color_id, state, line_id))


def live_copies(db, set_id, version_id):
    return [r[0] for r in db.execute('SELECT id FROM main.copy WHERE item_id=? AND custom_version_id=? AND archived_at IS NULL ORDER BY id',
                                     (set_id, version_id))]


def row_ids(db, table, copy_ids, *, live=False):
    """The ids of these copies' rows in `copy_part` or `copy_figure`, retired ones too unless `live`."""
    only = ' AND retired_at IS NULL' if live else ''
    return [r[0] for r in db.execute(f'SELECT id FROM main.{table} WHERE copy_id IN (SELECT value FROM json_each(?)){only} ORDER BY id',
                                     (json.dumps(copy_ids),))]


def _checked_flags_sql():
    return f"SELECT id FROM main.flag WHERE kind='status' AND name='{copies.CHECKED_FLAG}' AND archived_at IS NULL"


def flag_rows(db, copy_ids):
    """The `copy_flag` rows of the flag "Set is checked" on these copies."""
    return [dict(r) for r in db.execute(f"""SELECT * FROM main.copy_flag WHERE copy_id IN (SELECT value FROM json_each(?))
                                            AND flag_id IN ({_checked_flags_sql()}) ORDER BY copy_id, flag_id""", (json.dumps(copy_ids),))]


def put_flag(db, row):
    db.execute(f'INSERT INTO main.copy_flag({", ".join(row)}) VALUES({", ".join("?" for _ in row)})', tuple(row.values()))


def check_lines_not_copy(db, copy_id):
    """A copy checked as a whole gets the mark on each live line instead, so lines added next are not counted as checked."""
    db.execute('UPDATE main.copy_part SET checked=1 WHERE copy_id=? AND retired_at IS NULL', (copy_id,))
    db.execute(f'DELETE FROM main.copy_flag WHERE copy_id=? AND flag_id IN ({_checked_flags_sql()})', (copy_id,))
    db.execute('UPDATE main.copy SET checked_by=NULL WHERE id=?', (copy_id,))


def retire(db, table, row_id, stamp):
    """Retire a `copy_part` or `copy_figure` row; it is never deleted, other rows may refer to it."""
    if table == 'copy_figure':
        db.execute('UPDATE main.copy_figure SET retired_at=?, updated_at=? WHERE id=?', (stamp, stamp, row_id))
    else:
        db.execute('UPDATE main.copy_part SET retired_at=? WHERE id=?', (stamp, row_id))


def _add_part(db, copy_id, figure_id, item_id, color_id, is_spare, quantity):
    """Raise the live row with this key, else re-activate its retired one (the unique index covers it), else insert."""
    found = db.execute('''SELECT * FROM main.copy_part WHERE copy_id=? AND copy_figure_id IS ? AND item_id=? AND color_id=?
                          AND is_spare=?''', (copy_id, figure_id, item_id, color_id, is_spare)).fetchone()
    if found is None:
        copies._insert_part(db, copy_id, figure_id, item_id, color_id, is_spare, quantity)
    elif found['retired_at'] is None:
        # one mark covers the whole row, and the new pieces need a check
        copies._put_line(db, dict(found, quantity=found['quantity'] + quantity, checked=0))
    else:
        copies._put_line(db, dict(found, quantity=quantity, missing=0, damaged=0, checked=0, retired_at=None))


def figure_target(db, set_id, item_id, quantity):
    """The figure's own list, with its items and colours in the collection."""
    target = copies._figure_target(db, item_id, quantity)
    copies._project(db, copies.Target(set_id, 'none', None, None, None, {}, [target]))
    return target


def add_part(db, copy_id, item_id, color_id, is_spare, quantity):
    _add_part(db, copy_id, None, item_id, color_id, is_spare, quantity)


def add_figure(db, copy_id, target, stamp):
    """Put `target.quantity` more of a figure on a copy, its component rows included."""
    found = db.execute('SELECT * FROM main.copy_figure WHERE copy_id=? AND item_id=?', (copy_id, target.item_id)).fetchone()
    if found is not None and found['retired_at'] is None and found['quantity']:      # a live row may hold 0 figures: filled like a retired one
        total = found['quantity'] + target.quantity
        for part in db.execute('SELECT * FROM main.copy_part WHERE copy_figure_id=? AND retired_at IS NULL', (found['id'],)).fetchall():
            # in proportion to the copy's own stored list, which may differ from today's
            copies._put_line(db, dict(part, quantity=part['quantity'] * total // found['quantity'], checked=0))
        copies._put_figure(db, dict(found, quantity=total, updated_at=stamp))
        return
    row = dict(item_id=target.item_id, inventory_source=target.source, inventory_version=target.version,
               fetched_inventory_id=target.fetched_inventory_id, inventory_digest=target.digest, quantity=target.quantity, updated_at=stamp)
    if found is None:
        figure_id = copies._insert_figure(db, copy_id, row)
    else:
        figure_id = found['id']
        copies._put_figure(db, dict(found, **row, missing=0, retired_at=None))
    for (item_id, color_id, is_spare), each in sorted(target.parts.items()):
        if each > 0:
            _add_part(db, copy_id, figure_id, item_id, color_id, is_spare, each * target.quantity)


def set_checked_by(db, copy_id, checked_by):
    db.execute('UPDATE main.copy SET checked_by=? WHERE id=?', (checked_by, copy_id))


def finish_copy(db, copy_id, stamp):
    copies.store_derived_completeness(db, copy_id)
    db.execute('UPDATE main.copy SET updated_at=? WHERE id=?', (stamp, copy_id))
