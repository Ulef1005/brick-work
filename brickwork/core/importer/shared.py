"""Helpers the import of another app's database and the import of Brick Work's own file share."""
import json


def norm(text):
    return ' '.join(str(text or '').casefold().split())


def mark_lines(db, table, owner, marks):
    """Put BrickTracker's marks on the lines they name (a copy's, or a loose figure's). Returns the marks with no such line."""
    lost = []
    for m in marks:
        if table == 'copy_part':
            scope = 'AND copy_figure_id IS NULL' if m['figure'] is None else 'AND copy_figure_id=(SELECT id FROM main.copy_figure WHERE copy_id=? AND item_id=? AND retired_at IS NULL)'
            args = (owner, m['part'], m['colour'], m['spare']) + (() if m['figure'] is None else (owner, m['figure']))
            row = db.execute(f'SELECT id, quantity FROM main.copy_part WHERE copy_id=? AND item_id=? AND color_id=? AND is_spare=? AND retired_at IS NULL {scope}', args).fetchone()
        else:
            row = db.execute('SELECT id, quantity FROM main.stock_part WHERE stock_id=? AND item_id=? AND color_id=? AND is_spare=? AND retired_at IS NULL',
                             (owner, m['part'], m['colour'], m['spare'])).fetchone()
        if row is None:
            lost.append(m)
            continue
        db.execute(f'UPDATE main.{table} SET missing=?, damaged=?, checked=? WHERE id=?',
                   (min(m['missing'], row['quantity']), min(m['damaged'], row['quantity']), m['checked'], row['id']))
    return lost


def line_digest(db, copy_id):
    rows = [list(r) for r in db.execute('SELECT id, missing, damaged, checked, retired_at FROM main.copy_part WHERE copy_id=? ORDER BY id', (copy_id,))]
    rows += [list(r) for r in db.execute('SELECT id, missing, retired_at FROM main.copy_figure WHERE copy_id=? ORDER BY id', (copy_id,))]
    return json.dumps(rows)


def flag_ids(db, copy_id):
    return sorted(r[0] for r in db.execute('SELECT flag_id FROM main.copy_flag WHERE copy_id=?', (copy_id,)))


def used(db, sql, ident):
    return db.execute(sql, (ident,)).fetchone() is not None


def reverse_wishes(db, r, stamp, via, actor):
    # single place for the wish reversal of an import undo, use it rather than writing a copy
    from ..admin import audit      # here, not at the top: admin imports the importers through undo, so shared stays a leaf
    for entry in reversed(r['wishes']):
        row = db.execute('SELECT * FROM main.wish WHERE id=?', (entry['id'],)).fetchone()
        if entry['created']:
            db.execute('UPDATE main.wish SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, entry['id']))
        else:
            b = entry['before']
            db.execute('UPDATE main.wish SET quantity=?, updated_at=? WHERE id=?', (b['quantity'], b['updated_at'], entry['id']))
        audit(db, 'wish:' + entry['id'], 'undo_import', dict(row), dict(db.execute('SELECT * FROM main.wish WHERE id=?', (entry['id'],)).fetchone()), via=via, actor=actor)


def archive_copies(db, r, stamp, via, actor):
    # single place for the copy archive loop of an import undo, use it rather than writing a copy
    from ...store4 import pending
    from ..admin import audit
    for copy_id in reversed(r['copies']):
        row = db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone()
        if row['archived_at'] is not None:
            continue                                             # archived since: nothing to undo
        if row['inventory_pending']:
            pending.cancel_pending_in(db, copy_id, via=via, actor=actor)
        db.execute('UPDATE main.copy SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, copy_id))
        audit(db, 'copy:' + copy_id, 'archived_at', None, stamp, via=via, actor=actor)


def record_undo(db, r, event, via, actor):
    # single place for the closing record of an import undo, use it rather than writing a copy
    from ..admin import audit
    audit(db, 'import:' + r['plan'], 'undo', None, {'undoes': event['id']}, via=via, actor=actor)
    undo_id = db.execute('SELECT last_insert_rowid()').fetchone()[0]
    db.execute('INSERT INTO main.event_undo(event_id, undo_event_id) VALUES(?, ?)', (event['id'], undo_id))
    return {'event_id': undo_id}
