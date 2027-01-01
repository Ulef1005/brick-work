"""Issue #1745: `catalogue rebuild` must keep the part list, theme and picture address of a set Rebrickable no longer lists when the
collection has a copy of it. Invented dumps only, no network."""
from contextlib import closing
import hashlib
import logging
import sqlite3
import sys

import pytest

from brickwork.store4 import build_child, builder, cli, copies, crosscheck, identity
from brickwork.store4.activate import activate
from brickwork.store4.connect import connect
from brickwork.store4.dump import HEADERS, Dump
from brickwork.store4.errors import BuildKilled, CatalogueMismatch
from brickwork.store4.kept import KeptCatalogue
from brickwork.store4.seeds import CollectionSeed
from tests.store4_dump import default, write_dump, write_mappings
from tests.test_builder_memory import generated
from tests.test_catalogue_child import HOOK
from tests.test_store4_cli import World
from tests.test_store4_reconcile import ids, q, tables

LATER = '2026-11-30T12:00:00.000Z'
NOT_KEPT = 'The lists of retired sets could not be kept: '
RETIRING = ('7100-1', '7200-1', 'fig-000009', '3999')


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def without(tables_, *keys, colors=(), themes=(), categories=()):
    """The dump `tables_` as Rebrickable would ship it once the sets, figures or parts `keys` (and these colours, themes and part
    categories) are no longer listed."""
    gone = {i[0] for i in tables_['inventories'] if i[2] in keys}
    return {**tables_,
            'colors': [c for c in tables_['colors'] if c[0] not in colors],
            'themes': [t for t in tables_['themes'] if t[0] not in themes],
            'part_categories': [c for c in tables_['part_categories'] if c[0] not in categories],
            'sets': [s for s in tables_['sets'] if s[0] not in keys],
            'parts': [p for p in tables_['parts'] if p[0] not in keys],
            'minifigs': [f for f in tables_['minifigs'] if f[0] not in keys],
            'inventories': [i for i in tables_['inventories'] if i[0] not in gone],
            'inventory_parts': [p for p in tables_['inventory_parts'] if p[0] not in gone and p[1] not in keys and str(p[2]) not in colors],
            'inventory_minifigs': [m for m in tables_['inventory_minifigs'] if m[0] not in gone and m[1] not in keys],
            'inventory_sets': [s for s in tables_['inventory_sets'] if s[0] not in gone and s[1] not in keys],
            'elements': [e for e in tables_['elements'] if e[1] not in keys and str(e[2]) not in colors],
            'part_relationships': [r for r in tables_['part_relationships'] if r[1] not in keys and r[2] not in keys]}


def extended():
    """The invented dump with a set that has its own figure, part, colour, category and child theme, and a second set nobody owns."""
    t = tables()
    return {**t,
            'colors': t['colors'] + [('99', 'Old Green', '00AA00', 'False')],
            'themes': t['themes'] + [('700', 'Old Parent', ''), ('701', 'Old Child', '700'), ('702', 'Other Theme', '')],
            'part_categories': t['part_categories'] + [('77', 'Old Category')],
            'parts': t['parts'] + [('3999', 'Old Part', '77', 'Rubber')],
            'minifigs': t['minifigs'] + [('fig-000009', 'Old Knight', '1', 'https://img/fig9.jpg')],
            'sets': t['sets'] + [('7100-1', 'Old Set', '1990', '701', '2', 'https://img/7100.jpg'),
                                 ('7200-1', 'Unowned Set', '1991', '702', '1', '')],
            'inventories': t['inventories'] + [(10, 1, '7100-1'), (11, 1, 'fig-000009'), (12, 1, '7200-1')],
            'inventory_parts': t['inventory_parts'] + [(10, '3999', 99, 2, 'False', ''), (10, '3023', 4, 1, 'False', ''),
                                                       (11, '3999', 99, 1, 'False', ''), (12, '3001', 15, 1, 'False', '')],
            'inventory_minifigs': t['inventory_minifigs'] + [(10, 'fig-000009', 1)]}


def all_retired():
    return without(extended(), *RETIRING, colors=('99',), themes=('700', '701', '702'), categories=('77',))


def own(world, number='7100-1'):
    """Import the extended dump and add a copy of `number`; returns its item id."""
    world.make_download('2026-10-23', **extended())
    assert cli.main(['--data', str(world.data), 'catalogue', 'import'], mappings_dir=world.maps, now='2026-10-23T12:00:00.000Z') == 0
    item_id = ids(world.cat)[number]
    with closing(connect(world.col, world.cat)) as db:
        copies.create_copy(db, item_id, {'source': 'rebrickable', 'version': 1}, via='cli')
    return item_id


def row(world, table, value, column='born_key'):
    [found] = q(world.cat, f'SELECT * FROM {table} WHERE {column}=?', value)
    return found


def same(found):
    return {k: v for k, v in found.items() if k not in ('retired_at', 'build_id')}


def state(world, item_id):
    with closing(connect(world.col, world.cat)) as db:
        return catalogue_state(db, item_id)


def assert_sound(world):
    assert q(world.cat, 'PRAGMA foreign_key_check') == []
    with closing(connect(world.col, world.cat)) as db:
        failing = [check for check in crosscheck.run(db) if not check['ok']]
    assert not failing, failing


def not_kept_lines(caplog):
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING and NOT_KEPT in r.getMessage()]


def assert_as_without_lists(world, item_id):
    assert row(world, 'item', item_id, 'id')['retired_at']
    assert q(world.cat, 'SELECT id FROM inventory WHERE item_id=?', item_id) == []


def catalogue_state(db, item_id):
    """The set's catalogue row and, by version, each of its part lists: digest, part lines and figure lines."""
    item = dict(db.execute('SELECT id, name, theme_id, img_url, retired_at FROM catalogue.item WHERE id=?', (item_id,)).fetchone())
    lists = {}
    for inv in db.execute('SELECT id, version, digest FROM catalogue.inventory WHERE item_id=? ORDER BY version', (item_id,)).fetchall():
        parts = db.execute('''SELECT item_id, color_id, is_spare, quantity FROM catalogue.inventory_part WHERE inventory_id=?
                              ORDER BY item_id, color_id, is_spare''', (inv['id'],)).fetchall()
        figures = db.execute('SELECT item_id, quantity FROM catalogue.inventory_figure WHERE inventory_id=? ORDER BY item_id',
                             (inv['id'],)).fetchall()
        lists[inv['version']] = (inv['digest'], [tuple(r) for r in parts], [tuple(r) for r in figures])
    return item, lists


def test_rebuild_keeps_a_retired_set_the_collection_has_a_copy_of(world, capsys):
    world.make_download('2026-10-23')
    world.run(capsys, 'import')
    item_id = ids(world.cat)['6081-1']
    with closing(connect(world.col, world.cat)) as db:
        copies.create_copy(db, item_id, {'source': 'rebrickable', 'version': 1}, via='cli')
        before, lists = catalogue_state(db, item_id)
    assert before['theme_id'] == 186 and before['img_url'] and before['retired_at'] is None and sorted(lists) == [1, 2]

    world.make_download('2026-10-24', **without(tables(), '6081-1'))
    world.run(capsys, 'rebuild')

    with closing(connect(world.col, world.cat)) as db:
        failing = [check for check in crosscheck.run(db) if not check['ok']]
        assert not failing, failing
        after, lists_after = catalogue_state(db, item_id)
    assert {**after, 'retired_at': None} == before
    assert after['retired_at']
    assert lists_after == lists


def test_a_retired_set_keeps_its_figure_part_colour_and_themes_and_nothing_unowned(world, capsys, caplog):
    item_id = own(world)
    wanted = [('item', '7100-1', 'born_key'), ('item', 'fig-000009', 'born_key'), ('item', '3999', 'born_key'),
              ('color', '99', 'born_key'), ('theme', 700, 'id'), ('theme', 701, 'id'), ('part_category', 77, 'id')]
    before = [row(world, *w) for w in wanted]
    figure_id = ids(world.cat)['fig-000009']
    lists = state(world, item_id)[1], state(world, figure_id)[1]
    assert lists[0] and lists[1]
    world.make_download('2026-10-24', **all_retired())
    world.run(capsys, 'rebuild')
    for was, w in zip(before, wanted):
        now = row(world, *w)
        assert same(now) == same(was) and now['retired_at'], w
    assert (state(world, item_id)[1], state(world, figure_id)[1]) == lists
    assert_sound(world)
    assert q(world.cat, "SELECT id FROM item WHERE born_key='7200-1'") == []
    assert q(world.cat, 'SELECT id FROM theme WHERE id=702') == []
    assert not_kept_lines(caplog) == []


def test_a_loose_part_and_figure_keep_category_material_picture_and_list(world, capsys):
    world.make_download('2026-10-23', **extended())
    world.run(capsys, 'import')
    world.project('3999', 'fig-000009')
    part, figure = row(world, 'item', '3999'), row(world, 'item', 'fig-000009')
    lists = state(world, figure['id'])[1]
    world.make_download('2026-10-24', **all_retired())
    world.run(capsys, 'rebuild')
    assert same(row(world, 'item', '3999')) == same(part) and part['category_id'] == 77 and part['material'] == 'Rubber'
    assert same(row(world, 'item', 'fig-000009')) == same(figure) and figure['img_url']
    assert state(world, figure['id'])[1] == lists and lists
    assert row(world, 'part_category', 77, 'id')['retired_at']
    assert_sound(world)


def test_a_vanished_version_of_a_listed_set_is_kept(world, capsys):
    item_id = own(world, '6081-1')
    lists = state(world, item_id)[1]
    t = extended()
    world.make_download('2026-10-24', **{**t, 'inventories': [i for i in t['inventories'] if i[0] != 1],
                                         'inventory_parts': [p for p in t['inventory_parts'] if p[0] != 1],
                                         'inventory_minifigs': [m for m in t['inventory_minifigs'] if m[0] != 1]})
    world.run(capsys, 'rebuild')
    item, after = state(world, item_id)
    assert item['retired_at'] is None and after[1] == lists[1]
    found = q(world.cat, 'SELECT version, is_latest FROM inventory WHERE item_id=? ORDER BY version', item_id)
    assert [(r['version'], r['is_latest']) for r in found] == [(1, 0), (2, 1)]
    assert_sound(world)


def test_the_download_wins_over_what_a_kept_list_names(world, capsys):
    own(world)
    part, colour, theme = row(world, 'item', '3023'), row(world, 'color', '4'), row(world, 'theme', 700, 'id')
    t = without(extended(), '7100-1', themes=('701',))
    t['parts'] = [(p[0], 'Plate renamed', *p[2:]) if p[0] == '3023' else p for p in t['parts']]
    t['colors'] = [(c[0], 'Crimson', *c[2:]) if c[0] == '4' else c for c in t['colors']]
    t['themes'] = [(x[0], 'Parent renamed', x[2]) if x[0] == '700' else x for x in t['themes']]
    world.make_download('2026-10-24', **t)
    world.run(capsys, 'rebuild')
    for was, now, name in ((part, row(world, 'item', '3023'), 'Plate renamed'), (colour, row(world, 'color', '4'), 'Crimson'),
                           (theme, row(world, 'theme', 700, 'id'), 'Parent renamed')):
        assert (now['id'], now['name'], now['retired_at']) == (was['id'], name, None)
    assert row(world, 'theme', 701, 'id')['retired_at']
    assert_sound(world)


def test_two_rebuilds_keep_the_same_and_a_returning_set_is_ordinary_again(world, capsys):
    item_id = own(world)
    world.make_download('2026-10-24', **all_retired())
    world.run(capsys, 'rebuild')
    first = state(world, item_id)
    assert cli.main(['--data', str(world.data), 'catalogue', 'rebuild'], mappings_dir=world.maps, now=LATER) == 0
    assert state(world, item_id) == first and first[0]['retired_at'] != LATER and first[1]
    assert row(world, 'theme', 700, 'id')['retired_at'] == first[0]['retired_at']
    world.make_download('2026-10-25', **extended())
    world.run(capsys, 'rebuild')
    item, lists = state(world, item_id)
    assert item['retired_at'] is None and lists == first[1]
    assert_sound(world)


def test_no_id_is_given_twice(world, capsys):
    own(world)
    old_items = {r['id']: r['born_key'] for r in q(world.cat, 'SELECT id, born_key FROM item')}
    old_colors = {r['id']: r['born_key'] for r in q(world.cat, 'SELECT id, born_key FROM color')}
    t = all_retired()
    t['parts'] = [('0000', 'A new part', '5', 'Plastic')] + t['parts']
    t['sets'] = [('1000-1', 'A new set', '2026', '186', '1', '')] + t['sets']
    t['colors'] = t['colors'] + [('1', 'Blue', '0000FF', 'False')]
    world.make_download('2026-10-24', **t)
    world.run(capsys, 'rebuild')
    for table, old in (('item', old_items), ('color', old_colors)):
        found = q(world.cat, f'SELECT id, born_key FROM {table}')
        assert len({r['id'] for r in found}) == len(found)
        assert all(old.get(r['id'], r['born_key']) == r['born_key'] for r in found), table
    assert ids(world.cat)['0000'] not in old_items and ids(world.cat, 'color')['1'] not in old_colors


def edit(path, *statements):
    with closing(sqlite3.connect(path)) as db:
        for sql in statements:
            db.execute(sql)
        db.commit()


def spoil(world, case, item_id):
    if case == 'missing':
        world.cat.unlink()
    elif case == 'junk':
        world.cat.write_bytes(b'not a database' * 100)
    elif case == 'schema':
        edit(world.cat, "UPDATE meta SET value='catalogue-0' WHERE key='schema_version'")
    elif case == 'other':
        edit(world.cat, "UPDATE meta SET value='another' WHERE key='catalogue_id'")
    elif case == 'digest':
        edit(world.cat, f'UPDATE inventory_part SET quantity=quantity+1 WHERE inventory_id IN '
                        f'(SELECT id FROM inventory WHERE item_id={item_id})')
    else:
        edit(world.cat, f'UPDATE item SET id=900 WHERE id={item_id}', f'UPDATE inventory SET item_id=900 WHERE item_id={item_id}',
             "UPDATE meta SET value='900' WHERE key='item_high_water'")


@pytest.mark.parametrize('case, reason', [
    ('missing', 'there is no present catalogue'), ('junk', 'it cannot be read'), ('schema', 'it has another schema'),
    ('other', 'it does not belong to this collection'), ('digest', 'its data do not fit'), ('conflict', 'its data do not fit')])
def test_a_catalogue_that_cannot_be_kept_from_costs_the_lists_only(world, capsys, caplog, case, reason):
    item_id = own(world)
    spoil(world, case, item_id)
    world.make_download('2026-10-24', **all_retired())
    caplog.clear()
    world.run(capsys, 'rebuild')
    assert_as_without_lists(world, item_id)
    assert not_kept_lines(caplog) == [NOT_KEPT + reason]


def test_a_rebuild_without_retired_items_logs_nothing(world, capsys, caplog):
    own(world)
    caplog.clear()
    world.run(capsys, 'rebuild')
    assert not_kept_lines(caplog) == []
    assert_sound(world)


def count_builds(monkeypatch, fail_first=False):
    real, calls = builder._build_new, []

    def counted(*args):
        calls.append(args)
        report = real(*args)
        if fail_first and len(calls) == 1:
            raise sqlite3.IntegrityError('invented')
        return report

    monkeypatch.setattr(builder, '_build_new', counted)
    return calls


def test_a_build_that_fails_with_the_kept_data_is_built_again_without_them(world, capsys, caplog, monkeypatch):
    item_id = own(world)
    world.make_download('2026-10-24', **all_retired())
    calls = count_builds(monkeypatch, fail_first=True)
    caplog.clear()
    world.run(capsys, 'rebuild')
    assert len(calls) == 2 and calls[0][-1] is not None and calls[1][-1] is None
    assert_as_without_lists(world, item_id)
    assert not_kept_lines(caplog) == [NOT_KEPT + 'its data do not fit']


def test_a_broken_download_fails_once_and_puts_the_catalogue_back(world, capsys, caplog, monkeypatch):
    own(world)
    original = world.cat.read_bytes()
    d = world.make_download('2026-10-24')
    (d / 'themes.csv.gz').write_bytes(b'junk')
    entries = [dict(name=f'{n}.csv.gz', bytes=(d / f'{n}.csv.gz').stat().st_size,
                    sha256=hashlib.sha256((d / f'{n}.csv.gz').read_bytes()).hexdigest(), last_modified=None) for n in HEADERS]
    cli.write_manifest(d, entries, '2026-10-24')
    calls = count_builds(monkeypatch)
    caplog.clear()
    err = world.run(capsys, 'rebuild', expect=1).err
    assert 'error:' in err and 'themes.csv.gz' in err and 'Traceback' not in err
    assert calls == [] and not_kept_lines(caplog) == [] and world.cat.read_bytes() == original


def test_a_merge_during_the_build_is_raised_and_does_not_cost_the_lists(world, capsys, caplog, monkeypatch):
    own(world)
    original = world.cat.read_bytes()
    world.make_download('2026-10-24', **all_retired())
    calls = count_builds(monkeypatch)

    def merged(*_):
        raise CatalogueMismatch('an invented merge')

    monkeypatch.setattr(builder, 'recheck_merged', merged)
    caplog.clear()
    assert 'an invented merge' in world.run(capsys, 'rebuild', expect=1).err
    assert len(calls) == 1 and not_kept_lines(caplog) == [] and world.cat.read_bytes() == original


def test_the_file_moved_aside_is_not_changed(world, capsys):
    own(world)
    original = world.cat.read_bytes()
    world.make_download('2026-10-24', **all_retired())
    world.run(capsys, 'rebuild')
    [aside] = world.data.glob('catalogue.db.damaged-*')
    assert aside.read_bytes() == original
    assert not aside.with_name(aside.name + '-journal').exists() and not aside.with_name(aside.name + '-wal').exists()


def test_only_what_is_needed_is_held_in_python(tmp_path):
    full = {**default(), **generated()}
    target, maps = tmp_path / 'catalogue.db', write_mappings(tmp_path / 'maps')
    builder.build(write_dump(tmp_path / 'first', **full), target, app_version='t', mappings_dir=maps)
    col = tmp_path / 'brickwork.db'
    item_id = ids(target)['5-1']
    with closing(connect(col, target)) as db:
        activate(db)
        identity.project(db, item_id)
        db.commit()
    coll = CollectionSeed(col)
    known = {b['id'] for b in coll.builds}
    dump = Dump(write_dump(tmp_path / 'second', **without(full, '5-1')))
    with closing(KeptCatalogue(target, coll, dump, known, max(known) + 1)) as kept:
        whole = {t: q(target, f'SELECT count(*) AS n FROM {t}')[0]['n'] for t in ('item', 'inventory')}
        assert sorted(kept.inventories) == [(item_id, 1), (item_id, 2)] and whole['inventory'] > 100
        assert len(kept.items) < whole['item']
        assert [k for k, r in kept.items.items() if 'born_key' in r] == [('sets', '5-1')]
        assert kept.themes == {} and kept.categories == {}


def test_the_lists_are_kept_through_the_child_process(world, capsys):
    item_id = own(world)
    lists = state(world, item_id)[1]
    world.make_download('2026-10-24', **all_retired())
    cli.do_rebuild(cli.Paths(world.data), mappings_dir=world.maps, run=build_child.run)
    item, after = state(world, item_id)
    assert item['retired_at'] and after == lists


def chain():
    """`extended` where the set 7100-1 lists the set 7300-1, whose list has a figure with a part list of its own."""
    t = extended()
    return {**t,
            'sets': t['sets'] + [('7300-1', 'Inner Set', '1992', '701', '1', '')],
            'minifigs': t['minifigs'] + [('fig-000010', 'Old Squire', '1', '')],
            'inventories': t['inventories'] + [(13, 1, '7300-1'), (14, 1, 'fig-000010')],
            'inventory_parts': t['inventory_parts'] + [(14, '3023', 4, 1, 'False', '')],
            'inventory_minifigs': t['inventory_minifigs'] + [(13, 'fig-000010', 1)],
            'inventory_sets': t['inventory_sets'] + [(10, '7300-1', 1)]}


def own_chain(world):
    """`own` with the dump of `chain`."""
    world.make_download('2026-10-23', **chain())
    assert cli.main(['--data', str(world.data), 'catalogue', 'import'], mappings_dir=world.maps, now='2026-10-23T12:00:00.000Z') == 0
    item_id = ids(world.cat)['7100-1']
    with closing(connect(world.col, world.cat)) as db:
        copies.create_copy(db, item_id, {'source': 'rebrickable', 'version': 1}, via='cli')
    return item_id


def test_a_chain_of_retired_lists_is_kept_to_its_end(world, capsys, caplog):
    own_chain(world)
    chained = [ids(world.cat)[k] for k in ('7100-1', '7300-1', 'fig-000010')]
    lists = [state(world, i)[1] for i in chained]
    assert all(lists)
    assert q(world.col, "SELECT id FROM item WHERE born_key='fig-000010'") == []
    world.make_download('2026-10-24', **without(chain(), '7100-1', '7300-1', 'fig-000010'))
    caplog.clear()
    world.run(capsys, 'rebuild')
    assert [state(world, i)[1] for i in chained] == lists
    assert all(state(world, i)[0]['retired_at'] for i in chained)
    assert not_kept_lines(caplog) == []
    assert_sound(world)


def test_a_kept_row_of_a_build_the_new_file_lacks_names_the_new_build(world, capsys, caplog):
    item_id = own(world)
    lists = state(world, item_id)[1]
    edit(world.cat,
         'INSERT INTO build SELECT 50, kind, seeded_from, started_at, finished_at, app_version, mapping_version, files_json, '
         'counts_json, job_id, note FROM build ORDER BY id LIMIT 1',
         f'UPDATE item SET build_id=50 WHERE id={item_id}',
         f'UPDATE inventory SET build_id=50 WHERE item_id={item_id}',
         "UPDATE color SET build_id=50 WHERE born_key='99'",
         'UPDATE theme SET build_id=50 WHERE id IN (700, 701)',
         'UPDATE part_category SET build_id=50 WHERE id=77')
    world.make_download('2026-10-24', **all_retired())
    caplog.clear()
    world.run(capsys, 'rebuild')
    assert state(world, item_id)[1] == lists and lists
    assert q(world.cat, 'PRAGMA foreign_key_check') == []
    assert not_kept_lines(caplog) == []


def test_a_retired_colour_no_kept_list_names_keeps_its_first_retired_at(world, capsys, caplog):
    own(world, '6081-1')
    colour_id = ids(world.cat, 'color')['99']
    with closing(connect(world.col, world.cat)) as db:
        identity.project_color(db, colour_id)
        db.commit()
    world.make_download('2026-10-24', **all_retired())
    caplog.clear()
    world.run(capsys, 'rebuild')
    first = row(world, 'color', '99')['retired_at']
    assert first and first != LATER
    assert q(world.cat, 'SELECT 1 FROM inventory_part WHERE color_id=?', colour_id) == []
    assert cli.main(['--data', str(world.data), 'catalogue', 'rebuild'], mappings_dir=world.maps, now=LATER) == 0
    assert row(world, 'color', '99')['retired_at'] == first
    assert not_kept_lines(caplog) == []


def test_the_download_wins_over_the_old_kind_of_a_set_a_kept_list_names(world, capsys, caplog):
    own_chain(world)
    assert q(world.col, "SELECT id FROM item WHERE born_key='7300-1'") == []
    edit(world.cat, "UPDATE item SET kind='gear', kind_source='bricklink' WHERE born_key='7300-1'")
    world.make_download('2026-10-24', **without(chain(), '7100-1'))
    caplog.clear()
    world.run(capsys, 'rebuild')
    found = row(world, 'item', '7300-1')
    assert (found['kind'], found['kind_source'], found['retired_at']) == ('set', 'namespace', None)
    assert not_kept_lines(caplog) == []


def test_the_stand_in_is_read_only_and_closed_after_the_rebuild(world, capsys, monkeypatch):
    own(world)
    world.make_download('2026-10-24', **all_retired())
    real, opened, refused = builder.open_kept, [], []

    def captured(*args):
        kept = real(*args)
        opened.append(kept)
        try:
            kept.db.execute('UPDATE main.item SET name=name')
        except sqlite3.OperationalError as exc:
            refused.append(str(exc))
        return kept

    monkeypatch.setattr(builder, 'open_kept', captured)
    world.run(capsys, 'rebuild')
    [kept] = opened
    assert len(refused) == 1 and 'readonly' in refused[0]
    with pytest.raises(sqlite3.ProgrammingError):
        kept.db.execute('SELECT 1')


KILL_AFTER_KEPT = '''
from brickwork.store4 import builder
def die(*args):
    if args[-1] is None:
        raise CatalogueError('the stand-in was not opened')
    os.kill(os.getpid(), signal.SIGKILL)
builder._build_new = die
'''


def test_a_child_killed_with_the_stand_in_open_leaves_the_old_catalogue(world, capsys, monkeypatch):
    own(world)
    original = world.cat.read_bytes()
    world.make_download('2026-10-24', **all_retired())
    monkeypatch.setattr(build_child, '_command', lambda: [sys.executable, '-c', HOOK.format(patch=KILL_AFTER_KEPT)])
    with pytest.raises(BuildKilled):
        cli.do_rebuild(cli.Paths(world.data), mappings_dir=world.maps, run=build_child.run)
    assert world.cat.read_bytes() == original and not list(world.data.glob('catalogue.db.damaged-*'))
