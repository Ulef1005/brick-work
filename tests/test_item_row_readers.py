"""The item row read for pictures and an order's booklet: the collection's row first, then the catalogue's (P018)."""
import sqlite3

import pytest

from brickwork.core import errors, orders, pictures
from brickwork.store4 import fetched, identity
from tests.app4 import app4, coll, pair, world  # noqa: F401 (fixtures)


def both(coll):
    """(an item only in the collection, one only in the catalogue, one in both files under different names)."""
    db = coll.db
    local = fetched.create_local_item(db, kind='part', born_provider='bricklink', born_namespace='P', born_key='only-main', name='Main only')
    cat_only = coll.item('parts', '3001')
    shared = coll.item('parts', '3023')
    identity.project(db, shared)
    db.execute('UPDATE main.item SET name=? WHERE id=?', ('Main name', shared))
    db.commit()
    return local, cat_only, shared


def test_the_item_row_comes_from_the_collection_first_then_the_catalogue(coll):
    local, cat_only, shared = both(coll)
    got = pictures._item(coll.db, local)
    assert (got['id'], got['kind'], got['name'], got['born_provider'], got['born_namespace'], got['born_key']) == (
        local, 'part', 'Main only', 'bricklink', 'P', 'only-main')
    got = pictures._item(coll.db, cat_only)
    cat = coll.db.execute('SELECT id, kind, name, born_provider, born_namespace, born_key FROM catalogue.item WHERE id=?', (cat_only,)).fetchone()
    assert tuple(got[k] for k in ('id', 'kind', 'name', 'born_provider', 'born_namespace', 'born_key')) == tuple(cat)
    got = pictures._item(coll.db, shared)
    assert (got['id'], got['name'], got['born_provider'], got['born_namespace'], got['born_key']) == (shared, 'Main name', 'rebrickable', 'parts', '3023')
    with pytest.raises(errors.NotFound, match='No item 123456789'):
        pictures._item(coll.db, 123456789)


def test_a_booklet_is_reused_by_born_key_only_as_a_bricklink_born_collection_item(coll, pair):
    held = fetched.create_local_item(coll.db, kind='instructions', born_provider='bricklink', born_namespace='I', born_key='7946-1', name='Booklet')
    coll.db.commit()
    with sqlite3.connect(pair.with_name('catalogue.db')) as cat:
        build = cat.execute('SELECT max(id) FROM build').fetchone()[0]
        cat.execute("INSERT INTO item(id, kind, kind_source, name, name_key, size_key, year, num_parts, category_id, born_provider, born_namespace,"
                    " born_key, build_id, digest) VALUES(900001, 'instructions', 'bricklink', 'Cat booklet', 'cat booklet', '', 1993, 0, NULL, 'rebrickable', 'sets',"
                    " '7947-1', ?, 'd')", (build,))
    assert orders._listed_local(coll.db, 'I', '7946-1') == held
    assert orders._listed_local(coll.db, 'I', '7947-1') is None             # the catalogue's row is read, and is not BrickLink-born
