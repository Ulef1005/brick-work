"""#1875: the parts of a custom set without a copy."""
from brickwork.core import collection
from brickwork.core.transaction import transaction
from brickwork.store4 import custom_items as store_custom, fetched
from brickwork.store4.connect import now
from tests.test_custom_set_add_page import (  # noqa: F401
    HEADER, _add, _item_id, _ok, app4, call, coll, env, pair, v2, web, world)

# 3023 before 3001, so the order of the file is not the order of the items; one spare line and one unmatched line
CSV = '\n'.join((HEADER, '3023,,4,3,False', '3001,,4,2,False', '3001,,4,7,True', 'no-such,,4,5,False', '')).encode()


def _without_copy(env):
    """A custom set with a parts list whose only copy was deleted (the Add page always makes one)."""
    item_id = _item_id(_ok(_add(env, files={'parts_file': (CSV, 'dock.csv')})))
    [copy] = env['db'].execute('SELECT id FROM copy WHERE item_id=?', (item_id,)).fetchall()
    collection.save(env['db'], 'copy', [copy['id']], {}, archive=True)
    return item_id


def test_a_custom_set_without_a_copy_lists_its_matched_parts_without_spares(env):
    consists = collection.detail(env['db'], _without_copy(env))['consists']
    assert sorted((line['item_no'], line['quantity']) for line in consists) == [('3001', 2), ('3023', 3)]
    assert [line['item_id'] for line in consists] == sorted(line['item_id'] for line in consists)


def test_a_custom_set_without_a_copy_lists_its_figures(env):
    item_id = _without_copy(env)
    db = env['db']
    lines = [dict(row) for row in db.execute('''SELECT l.* FROM custom_item_line l JOIN custom_item_version v ON v.id=l.version_id
                                                WHERE v.item_id=? ORDER BY l.position''', (item_id,))]
    version = dict(db.execute('SELECT format, file_name, digest FROM custom_item_version WHERE item_id=?', (item_id,)).fetchone())
    with transaction(db):
        figure = fetched.create_local_item(db, kind='minifigure', born_provider=None, born_namespace=None, born_key=None,
                                           name='Docker', kind_source='manual', events=None)
        lines[0]['item_id'] = figure          # the line of 3023 is now a figure's; a matched line keeps a colour
        store_custom.add_version(db, item_id, dict(version, lines=lines), now())
    consists = collection.detail(db, item_id)['consists']
    assert [(line['item_type'], line['quantity']) for line in consists] == [('P', 2), ('M', 3)]
    assert consists[1]['item_id'] == figure
