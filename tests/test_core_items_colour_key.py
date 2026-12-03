"""The BrickLink colour number rule has one answer: `items._colour_key` and `items._colour_keys` agree for a projected colour with a confirmed
link in the collection, a projected colour with a link only in the catalogue (None: a projected colour is the collection's), a catalogue-only
colour with two confirmed links of different status (best by status, then key) and no colour at all. Invented data only."""
from contextlib import closing
import sqlite3

from brickwork.core import identity_admin, items
from brickwork.core.connect import connect
from tests.app4 import Coll, coll, pair  # noqa: F401  (the fixtures)

CATALOGUE_ONLY = 90      # a catalogue colour that activation did not project


def add_catalogue_only_colour(pair):
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as cat:
        cat.execute("INSERT INTO color(id,name,rgb,is_trans,born_provider,born_key,build_id) VALUES(?,'Syn Teal','00AAAA',0,'rebrickable','9090',1)", (CATALOGUE_ONLY,))
        for key, status in (('70', 'inferred'), ('95', 'matched'), ('12', 'to_check')):
            cat.execute("INSERT INTO color_link(color_id,provider,provider_key,status,method,origin,inverse_preferred,build_id) VALUES(?,'bricklink',?,?,'external_ids','shipped',0,1)",
                        (CATALOGUE_ONLY, key, status))
        cat.commit()


def test_one_colour_key_per_colour_whichever_reader_asks(pair):
    add_catalogue_only_colour(pair)
    with closing(connect(pair)) as db:
        coll = Coll(db)
        red, white = coll.colour('4'), coll.colour('15')
        coll.sql("DELETE FROM main.color_link WHERE color_id=? AND provider='bricklink'", (white,))     # white keeps its catalogue link '1', which must not count
        assert db.execute('SELECT 1 FROM main.color WHERE id=?', (CATALOGUE_ONLY,)).fetchone() is None
        expected = {red: '5', white: None, CATALOGUE_ONLY: '95', None: None}
        for colour, key in expected.items():
            assert items._colour_key(db, colour) == key
            assert items._colour_keys(db, [colour]).get(colour) == key

        local = coll.local('part', 'Only on BrickLink', born_key='x999')
        for colour, key in expected.items():
            label = items.label(db, local, colour)
            assert (label.bricklink[2] if label.bricklink else None) == key
            link = dict(provider='bricklink', provider_kind='P', provider_key='3001', color_id=colour)
            picture = identity_admin._guess(db, link, {}, None)['picture']
            assert picture is None or picture['colour'] == int(key or 0)
        batch = items.labels(db, [(local, c) for c in expected])
        assert {c: batch[local, c].bricklink[2] for c in expected} == expected
