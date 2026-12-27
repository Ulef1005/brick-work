"""#58: bulk edit of a copy of a custom set ("Harbour" MOC-100), in its own module because `test_custom_items_world` defines fixtures named
`db`, `coll` and `world` that clash with `tests/app4.py`. Invented data only, no network."""
from brickwork.core import collection, undo
from tests.app4 import table_digest
from tests.test_custom_items_world import coll, db, harbour, world  # noqa: F401 (fixtures)


def test_bulk_edit_and_undo_on_a_copy_of_a_custom_set(db, coll, harbour):  # noqa: F811
    shelf = coll.storage('Shelf A', type='Shelf')
    shop = coll.place('Shop', kind='Shop')
    tag = coll.flag('custom', 'tag')
    before = table_digest(db)
    result = collection.bulk_update(db, 'copy', [harbour.copy], {
        'storage_id': shelf, 'condition': 'used', 'place_id': shop, 'build_state': 'built',
        'tags': {'mode': 'add', 'ids': [tag]}})
    assert result['rows'] == 1 and result['changed'] == 1 and result['event_id']
    saved = dict(db.execute('SELECT * FROM main.copy WHERE id=?', (harbour.copy,)).fetchone())
    assert (saved['storage_id'], saved['condition'], saved['place_id'], saved['build_state']) == (shelf, 'used', shop, 'built')
    assert [r[0] for r in db.execute('SELECT flag_id FROM main.copy_flag WHERE copy_id=?', (harbour.copy,))] == [tag]
    undo.undo_event(db, result['event_id'], via='cli')
    assert table_digest(db) == before
