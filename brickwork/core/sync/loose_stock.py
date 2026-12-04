"""The steps the three loose-stock pulls (BrickLink stock, Brick Owl lots, Rebrickable part lists) and the set-fields pull share (#968).

A leaf module: it imports `sync/__init__` only lazily, inside `load_or_done`, so every pull can use it."""
from uuid import uuid4

from ...store4 import origins
from .. import stock
from ..admin import audit, audit_returning_id
from .removal import CHANGED


def _live_lot(db, lot_id):
    # single place for "is this lot live", use it rather than writing a copy
    return db.execute('SELECT 1 FROM main.lot WHERE id=? AND archived_at IS NULL', (lot_id,)).fetchone() is not None


def _make_lot(db, name, note, stamp, via, actor):
    # single place to make a pull's lot and audit it, use it rather than writing a copy
    lot_id = uuid4().hex
    db.execute('INSERT INTO main.lot(id, name, note, created_at, updated_at) VALUES(?, ?, ?, ?, ?)', (lot_id, name, note, stamp, stamp))
    audit(db, 'lot:' + lot_id, 'created', None, dict(db.execute('SELECT * FROM main.lot WHERE id=?', (lot_id,)).fetchone()), via=via, actor=actor)
    return lot_id


def _already(db, plan_id, field=None):
    # single place for the loose-stock applies' (lots, part lists, set fields) answer to a plan applied before, use it rather than writing a copy; apply_pull keeps its own _already, which adds the placed report
    # `field`: the receipt this apply writes. Every sync apply marks `sync_pull`, so a plan whose file is gone is this apply's only when its receipt is (#1309)
    from .. import plans
    done = plans.applied(db, 'sync', plan_id)
    if done and field and not db.execute("SELECT 1 FROM main.event WHERE id=? AND entity_kind='sync' AND field=?", (done['event_id'], field)).fetchone():
        done = None
    if done:
        return dict(event_id=done['event_id'], already_applied=True, counts=done['counts'])
    return None


def load_or_done(db, plan_id, direction, field=None):
    # single place for the loose-stock applies' first step, use it rather than writing a copy: `(plan, None)`, or `(None, reply)` when the plan's file is gone or too old and the plan was applied before (#1205)
    from .. import sync
    try:
        return sync.load_plan(db, plan_id, direction), None
    except sync.PlanExpired:
        done = _already(db, plan_id, field)
        if done:
            return None, done
        raise


def _record_applied(db, plan_id, field, receipt, counts, stamp, source, created_at, via, actor):
    # single place for a plan's receipt and applied marker inside its transaction (the plan file is written after it), use it rather than writing a copy
    from .. import plans
    event = audit_returning_id(db, 'sync:' + plan_id, field, None, receipt, via=via, actor=actor)
    plans.mark(db, 'sync', plan_id, dict(event_id=event, counts=counts, at=stamp), source=source, created_at=created_at)
    return event


def _add_tagged(db, receipt, flag, change):
    # single place to tag a stock row the pull added, use it rather than writing a copy
    if not db.execute('SELECT 1 FROM main.stock_flag WHERE stock_id=? AND flag_id=?', (change['id'], flag)).fetchone():
        db.execute('INSERT INTO main.stock_flag(stock_id, flag_id) VALUES(?, ?)', (change['id'], flag))
        receipt['stock_flags'].append([change['id'], flag])


def _undo_stock(db, r, via, actor):
    # single place to take back a pull's Last synced from, stock and tag links (in that order), use it rather than writing a copy
    for entry in reversed(r['synced']):
        origins.untouch(db, entry)
    for change in reversed(r['stock']):
        try:
            stock.undo_added(db, change, via=via, actor=actor)
        except ValueError:
            raise ValueError(CHANGED) from None
        if [change['id'], r['flag']] in r['stock_flags']:
            db.execute('DELETE FROM main.stock_flag WHERE stock_id=? AND flag_id=?', (change['id'], r['flag']))


def _archive_if_empty(db, lot_id, stamp, via, actor):
    # single place to archive a lot the pull made once it holds no stock, use it rather than writing a copy
    if _live_lot(db, lot_id) and not db.execute('SELECT 1 FROM main.stock WHERE lot_id=? AND archived_at IS NULL', (lot_id,)).fetchone():
        db.execute('UPDATE main.lot SET archived_at=?, updated_at=? WHERE id=? AND archived_at IS NULL', (stamp, stamp, lot_id))
        audit(db, 'lot:' + lot_id, 'archived_at', None, stamp, via=via, actor=actor)
        return True
    return False


def _drop_unused_flag(db, flag_id):
    # single place to delete a tag the pull made once nothing carries it, use it rather than writing a copy
    if any(db.execute(f'SELECT 1 FROM main.{t} WHERE flag_id=? LIMIT 1', (flag_id,)).fetchone() for t in ('copy_flag', 'stock_flag', 'wish_flag')):
        return False
    db.execute('DELETE FROM main.flag WHERE id=?', (flag_id,))
    return True
