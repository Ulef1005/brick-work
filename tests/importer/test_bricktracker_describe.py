"""Lookup.describe of the import reads an item's kind, name and born key: the collection's row first, then the catalogue's (P018)."""
from brickwork.core.importer import bricktracker
from brickwork.store4 import fetched, identity
from tests.app4 import coll, pair  # noqa: F401 (fixtures)


def test_describe_returns_exactly_kind_name_and_born_key(coll):
    db = coll.db
    local = fetched.create_local_item(db, kind='part', born_provider='bricklink', born_namespace='P', born_key='only-main', name='Main only')
    cat_only, shared = coll.item('parts', '3001'), coll.item('parts', '3023')
    identity.project(db, shared)
    db.execute('UPDATE main.item SET name=? WHERE id=?', ('Main name', shared))
    db.commit()
    lookup = bricktracker.Lookup(db)
    assert lookup.describe(local) == {'kind': 'part', 'name': 'Main only', 'born_key': 'only-main'}
    cat = db.execute('SELECT kind, name, born_key FROM catalogue.item WHERE id=?', (cat_only,)).fetchone()
    assert lookup.describe(cat_only) == dict(cat) and set(lookup.describe(cat_only)) == {'kind', 'name', 'born_key'}
    assert lookup.describe(shared) == {'kind': 'part', 'name': 'Main name', 'born_key': '3023'}
    assert lookup.describe(123456789) is None
