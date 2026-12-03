"""Characterisation (#994): the lines of a catalogue part list, read through the attached catalogue (crosscheck) and through the
catalogue file opened read-only (OldCatalogue), are the same three lists of tuples and hash to the stored inventory digest."""
from contextlib import closing
import sqlite3

from brickwork.store4 import crosscheck
from brickwork.store4.bldigest import inventory_digest
from brickwork.store4.seeds import OldCatalogue
from tests.app4 import coll, pair, world  # noqa: F401  (fixtures)


def test_both_readers_give_the_same_tuples_and_the_stored_digest(coll, world, pair):
    catalogue = pair.with_name('catalogue.db')
    with closing(sqlite3.connect(catalogue)) as cat:
        inv = cat.execute('SELECT id, item_id, digest FROM inventory WHERE item_id=? AND is_latest=1', (world.keep,)).fetchone()
        other = cat.execute('SELECT id FROM item WHERE id<>? ORDER BY id LIMIT 1', (world.keep,)).fetchone()[0]
        cat.execute('INSERT INTO inventory_set(inventory_id, item_id, quantity) VALUES(?,?,2)', (inv[0], other))
        cat.commit()
    attached = crosscheck._lines(coll.db, inv[0])
    old = OldCatalogue(catalogue)
    try:
        opened = old.lines(inv[0])
    finally:
        old.close()
    parts, figures, sets = attached
    assert any(p[2] == 1 for p in parts) and figures and sets == [(other, 2)]
    assert all(isinstance(x, list) and all(type(t) is tuple for t in x) for x in attached)
    assert [sorted(x) for x in attached] == [sorted(x) for x in opened]
    assert inventory_digest(parts, figures) == inv[2]                  # the stored digest, sets aside (the fixture has no set line)
    assert inventory_digest(*attached) == inventory_digest(*opened)
