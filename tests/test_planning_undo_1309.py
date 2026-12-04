"""#1309 item 1 (review #930): Undo of a Planning save puts back the stored text, however long. Invented data."""
import json

from brickwork.core import planning, undo
from tests.app4 import coll, pair, world  # noqa: F401 (fixtures)

LONG = '1' * 80                                     # over price_settings.MAX_STORED: a pre-#1224 save could store it
VALUES = dict(repair_shipping='3', repair_fees='1', repair_min_order='10', repair_use_loose_stock='0', incomplete_discount_pct='20')


def setting(db, key):
    row = db.execute('SELECT value FROM setting WHERE key=?', (key,)).fetchone()
    return row[0] if row else None


def test_undo_of_a_planning_save_over_an_oversized_setting_puts_the_old_text_back(coll):      # item 1
    db = coll.db
    db.execute('INSERT OR REPLACE INTO setting(key,value) VALUES(?,?)', ('repair_fees', LONG))
    db.commit()
    event = planning.save(db, 'settings', dict(values=VALUES))
    before = json.loads(db.execute('SELECT old_value FROM event WHERE id=?', (event,)).fetchone()[0])
    assert before['repair_fees'] == LONG
    undo.undo_event(db, event, via='app', actor=None)
    assert setting(db, 'repair_fees') == LONG


def test_undo_of_a_planning_save_over_an_unset_setting_still_removes_it(coll):
    db = coll.db
    db.execute("DELETE FROM setting WHERE key='repair_fees'")
    db.commit()
    event = planning.save(db, 'settings', dict(values=VALUES))
    undo.undo_event(db, event, via='app', actor=None)
    assert setting(db, 'repair_fees') is None
