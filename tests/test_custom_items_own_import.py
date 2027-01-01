"""#1878 (piece B): the import of custom sets from the own export file. Invented data."""
from contextlib import closing
import copy as copying
import hashlib
import io
import json
from pathlib import Path
import shutil
import sqlite3
import zipfile

import pytest

from brickwork.core import add as adding
from brickwork.core import collection, errors, import_page, own_export, own_import, pictures
from brickwork.core.connect import connect as connect_pair
from brickwork.core.transaction import transaction
from brickwork.store4 import copies, stock
from brickwork.store4 import custom_items as store
from brickwork.store4.errors import Store4Error
from brickwork.web import admin_ops
from brickwork.web.cli import main
from tests.app4 import make_pair
from tests.test_custom_items_export import STAMP, _change, _members, _wish
from tests.test_custom_items_import import (NO_COLOUR, _activate, _all_lines, _copy, _create, _item, _line, _part, _parts,  # noqa: F401
                                            _undo, _versions, db)
from tests.test_custom_items_match import _insert
from tests.test_model_parts import world  # noqa: F401
from tests.test_own_model_store import connect

CHANGED = 'Something from this import has changed since · undo the later change first'
NOT_IN_FILE = 'The parts list this copy was built from is not in the file'
NOT_IN_APP = 'The parts list this copy was built from is not in this app'
RELEASED = Path(__file__).parent / 'fixtures' / 'released'
TABLES = ('custom_item', 'custom_item_version', 'custom_item_line', 'copy', 'wish')


@pytest.fixture
def other(db, world, tmp_path_factory):  # noqa: F811
    """A second install with the same catalogue, taken before the test makes its custom sets.

    It is a copy of the first one's folder, so it has that install's rows already: connect only, do not fill it again."""
    folder = tmp_path_factory.mktemp('second') / 'install'
    shutil.copytree(world.tmp, folder)
    with closing(connect(folder / 'brickwork.db', folder / 'catalogue.db')) as connection:
        _activate(connection)
        yield connection


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _list(name, *lines):
    return dict(_parts(*lines), format='rebrickable_csv', digest=_digest(name))


def _figure(db):
    return _item(db, 'fig-000001'), NO_COLOUR


def _first_list(db):
    plate, brick = _part(db, '3023'), _part(db, '3001')
    return _list('first', _line(0, plate, 2), _line(1, plate, 3), _line(2, plate, 1, spare=True), _line(3, brick, 4, state='inferred'),
                 _line(4, None, 5, state='unmatched'), _line(5, _figure(db), 2))


def _add_version(db, item_id, parts):
    with transaction(db):
        return store.add_version(db, item_id, parts, STAMP)


def _run(db, sql, *values):
    with transaction(db):
        db.execute(sql, values)


def _world_of_sets(db):
    """Two custom sets: one with two versions, three copies, marks and a wish, and one without a version."""
    made = _create(db, parts=_first_list(db))
    item_id = made['item_id']
    _change(db, item_id, designer='A. Builder', link='https://example.invalid/harbour', licence='CC BY 4.0')
    _add_version(db, item_id, _list('second', _line(0, _part(db, '3023'), 7)))
    latest = copies.create_copy(db, item_id, None, via='app')['copy']['id']
    bare = copies.create_copy(db, item_id, {'custom_version': None}, via='app')['copy']['id']
    _run(db, 'UPDATE main.copy_part SET checked=1, missing=2, damaged=1 WHERE copy_id=? AND copy_figure_id IS NULL AND is_spare=0',
         made['copy_id'])
    _run(db, 'UPDATE main.copy_part SET missing=1 WHERE copy_id=? AND copy_figure_id IS NULL AND is_spare=1', made['copy_id'])
    _run(db, 'UPDATE main.copy_figure SET missing=1 WHERE copy_id=?', made['copy_id'])
    _wish(db, item_id)
    atoll = _create(db, name='Atoll', number='MOC-050')
    return dict(item_id=item_id, atoll=atoll['item_id'], copies=[made['copy_id'], latest, bare])


def _sets(db):
    return own_export.custom_set_rows(db, own_export._items(db), own_export._colors(db))


def _rows(content, table):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return [json.loads(line) for line in archive.read(f'data/{table}.jsonl').decode('utf-8').splitlines()]


def _edited(content, **tables):
    """The export with `change(rows)` as the rows of each named member (made when absent), the manifest counting them."""
    with zipfile.ZipFile(io.BytesIO(content)) as source:
        members = {name: source.read(name) for name in source.namelist()}
    manifest = json.loads(members['manifest.json'])
    for table, change in tables.items():
        name = f'data/{table}.jsonl'
        rows = change([json.loads(line) for line in members.get(name, b'').decode('utf-8').splitlines()])
        members[name] = ''.join(json.dumps(row) + '\n' for row in rows).encode('utf-8')
        manifest['counts'][table] = len(rows)
    members['manifest.json'] = json.dumps(manifest).encode('utf-8')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as target:
        for name, data in members.items():
            target.writestr(name, data)
    return buffer.getvalue()


def _export(db, sections=None):
    return own_export.build(db, sections=sections)['content']


def _import(db, content, queue=False):
    planned = own_import.plan(db, content)
    return planned, own_import.apply(db, planned['id'], queue=queue)


def _custom_copies(db):
    """The custom sets' copies of an export without their ids and dates."""
    rows = [r for r in _rows(_export(db), 'copy') if 'custom_number' in r['item']]
    return sorted(((r['item']['custom_number'], r['custom_version'], r['lines']) for r in rows), key=lambda r: json.dumps(r, sort_keys=True))


def _seqs(db):
    return sorted((r['number'], r['seq'] or 0) for r in db.execute(
        '''SELECT ci.number, v.seq FROM main.copy c JOIN main.custom_item ci ON ci.item_id=c.item_id
           LEFT JOIN main.custom_item_version v ON v.id=c.custom_version_id WHERE c.archived_at IS NULL'''))


def _live(db):
    return [db.execute(f'SELECT count(*) FROM main.{t} WHERE archived_at IS NULL').fetchone()[0] for t in ('custom_item', 'copy', 'wish')]


def _everything(db):
    return {t: [tuple(r) for r in db.execute(f'SELECT * FROM main.{t} ORDER BY id')] for t in TABLES}


def _set_id(db, number='MOC-100'):
    [item_id] = store.find(db, number)
    return item_id


def _receipt(db, event_id):
    return json.loads(db.execute('SELECT new_value FROM main.event WHERE id=?', (event_id,)).fetchone()[0])


# ---------- round trip ----------

def test_a_round_trip_into_an_empty_install(db, other):
    _world_of_sets(db)
    content = _export(db)
    planned, applied = _import(other, content)
    assert planned['counts']['custom_set'] == {'new': 2, 'here': 0, 'difference': 0, 'unresolved': 0, 'lines_unmatched': 0}
    assert next(iter(planned['counts'])) == next(iter(planned['rows'])) == 'custom_set'
    counts = applied['counts']
    assert (counts['custom_sets'], counts['copies'], counts['wishes'], counts['list_lines_unmatched'], counts['lines_unmatched']) == (
        2, 4, 1, 0, 0)
    assert _sets(other) == _sets(db)
    assert _custom_copies(other) == _custom_copies(db)
    assert _seqs(other) == _seqs(db) == [('MOC-050', 0), ('MOC-100', 0), ('MOC-100', 1), ('MOC-100', 2)]
    assert _members(other)['data/custom_set.jsonl'] == _members(db)['data/custom_set.jsonl']
    [wish] = other.execute('SELECT quantity FROM main.wish WHERE item_id=? AND archived_at IS NULL', (_set_id(other),)).fetchall()
    assert wish['quantity'] == 1


def _stored_and_loose(db, item_id):
    """A storage in a place, a copy of the custom set in it, and loose parts and a loose figure, one of them there too."""
    _insert(db, 'place', id='attic', name='Attic')
    _insert(db, 'storage', id='box', name='Box 7', place_id='attic')
    _run(db, "UPDATE main.copy SET storage_id='box', note='Shelf copy' WHERE item_id=?", item_id)
    with transaction(db):
        for (item, color), more in ((_part(db, '3023'), dict(quantity=9, storage_id='box', condition='used')),
                                    (_part(db, '3001'), dict(quantity=4, condition='new', note='Spare bricks')),
                                    ((_figure(db)[0], None), dict(quantity=1, condition='used'))):
            stock.add_loose(db, item_id=item, color_id=color, record=False, **more)


def _comparable(content):
    """Every table of an export: parents by name, without row ids, dates and the way a row was added, in a fixed order."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        tables = {n[len('data/'):-len('.jsonl')]: [json.loads(line) for line in archive.read(n).decode('utf-8').splitlines()]
                  for n in archive.namelist() if n.startswith('data/')}
    names = {row['id']: row.get('name') for rows in tables.values() for row in rows if 'id' in row}

    def plain(row):
        kept = {k: v for k, v in row.items() if k not in ('id', 'created_at', 'updated_at', 'added_at', 'added_via')}
        return {k: names[v] if k.endswith('_id') and v is not None else v for k, v in kept.items()}

    return {table: sorted((plain(row) for row in rows), key=lambda r: json.dumps(r, sort_keys=True)) for table, rows in tables.items()}


@pytest.mark.parametrize('counters', [(None, None, None), (0, 0, 0), (None, 0, None)])
def test_a_loose_figure_keeps_null_apart_from_zero(db, other, counters):
    with transaction(db):
        made = stock.add_loose(db, item_id=_figure(db)[0], color_id=None, quantity=1, condition='used', record=False)
    _run(db, 'UPDATE main.stock SET missing=?, damaged=?, checked=? WHERE id=?', *counters, made['id'])
    source = tuple(db.execute('SELECT missing, damaged, checked FROM main.stock WHERE id=?', (made['id'],)).fetchone())
    assert source == counters

    def part_lines(conn, stock_id):
        return sorted(tuple(r) for r in conn.execute(
            'SELECT item_id, color_id, is_spare, quantity FROM main.stock_part WHERE stock_id=? AND retired_at IS NULL',
            (stock_id,),
        ))

    source_parts = part_lines(db, made['id'])
    assert source_parts
    _import(other, _export(db))
    [row] = other.execute("SELECT id, missing, damaged, checked FROM main.stock WHERE kind='minifigure' AND archived_at IS NULL").fetchall()
    got = (row['missing'], row['damaged'], row['checked'])
    assert got == source and all((a is None) == (b is None) for a, b in zip(got, source))
    assert part_lines(other, row['id']) == source_parts


def test_export_import_export_gives_the_same_collection(db, other):
    made = _world_of_sets(db)
    _stored_and_loose(db, made['item_id'])
    first = _export(db)
    planned, applied = _import(other, first)
    assert all(c['unresolved'] == c['difference'] == 0 for c in planned['counts'].values())
    before, after = _comparable(first), _comparable(_export(other))
    assert {t: len(before[t]) for t in ('custom_set', 'copy', 'stock', 'storage', 'place', 'wish')} == dict(
        custom_set=2, copy=5, stock=3, storage=1, place=1, wish=1)
    lines = [line for s in before['custom_set'] for v in s['versions'] for line in v['lines']]
    assert {line['state'] for line in lines} >= {'unmatched', 'inferred'}
    assert after == before


def test_an_export_of_1_3_1_still_comes_in(tmp_path):
    """`export-v1.3.1.zip` was written by the code of the tag v1.3.1 from the synthetic rows of `tests/app4.py`."""
    content = (RELEASED / 'export-v1.3.1.zip').read_bytes()
    with closing(connect_pair(make_pair(tmp_path, rich=True))) as target:
        planned, applied = _import(target, content)
        assert 'custom_set' not in planned['counts']
        assert (applied['counts']['copies'], applied['counts']['wishes']) == (3, 2)
        assert planned['counts']['copy']['unresolved'] == planned['counts']['wish']['unresolved'] == 0
        old, new = _comparable(content), _comparable(_export(target))
        assert [row.pop('build_state') for row in new['copy']] == [None] * 3             # 1.3.1 did not know it
        assert (new['copy'], new['wish']) == (old['copy'], old['wish'])
        known = [r for r in old['stock'] if r['item']['key'] and not r['item']['local']]           # the rest has no number to find it by
        assert len(known) == planned['counts']['stock']['new'] and new['stock'] == known


def test_the_same_file_twice_adds_nothing(db, other):
    _world_of_sets(db)
    content = _export(db)
    _import(other, content)
    before = _everything(other)
    planned, applied = _import(other, content)
    assert planned['counts']['custom_set']['here'] == 2 and planned['counts']['custom_set']['new'] == 0
    assert (applied['counts']['custom_sets'], applied['counts']['copies'], applied['counts']['wishes']) == (0, 0, 0)
    assert _everything(other) == before


def test_without_a_custom_set_nothing_is_new_in_the_file_or_the_answer(db, other):
    copies.create_copy(db, _item(db, '6081-1'), {'source': 'rebrickable', 'version': 1}, via='app')
    content = _export(db)
    assert 'data/custom_set.jsonl' not in _members(db)
    assert all(set(r['item']) == {'provider', 'namespace', 'key', 'local', 'kind', 'name'} for r in _rows(content, 'copy'))
    planned, applied = _import(other, content)
    assert 'custom_set' not in planned['counts'] and 'custom_set' not in planned['rows']
    assert applied['counts']['copies'] == 1
    assert not {'custom_sets', 'list_lines_unmatched'} & set(applied['counts'])


# ---------- undo ----------

def test_one_undo_takes_all_back_and_a_restore_brings_the_set_back(db, other):
    _world_of_sets(db)
    before = _live(other)
    _planned, applied = _import(other, _export(db))
    item_id = _set_id(other)
    copy = dict(other.execute('SELECT * FROM main.copy WHERE item_id=? AND custom_version_id IS NOT NULL LIMIT 1', (item_id,)).fetchone())
    _undo(other, applied['event_id'])
    assert _live(other) == before
    assert store.taken_back(other, item_id)
    collection.restore(other, 'copy', copy['id'])
    assert not store.taken_back(other, item_id)
    assert _copy(other, copy['id'])['custom_version_id'] == copy['custom_version_id']


def _rename(db):
    _change(db, _set_id(db), name='Renamed')


def _designer(db):
    _change(db, _set_id(db), designer='Someone else')


def _match_line(db):
    item, colour = _part(db, '3023')
    _run(db, "UPDATE main.custom_item_line SET state='matched', item_id=?, color_id=? WHERE state='unmatched'", item, colour)


def _another_copy(db):
    copies.create_copy(db, _set_id(db, 'MOC-050'), None, via='app')


def _another_wish(db):
    _wish(db, _set_id(db, 'MOC-050'))


def _new_version(db):
    _add_version(db, _set_id(db), _list('third', _line(0, _part(db, '3023'), 1)))


def _first_version(db):
    _add_version(db, _set_id(db, 'MOC-050'), _list('third', _line(0, _part(db, '3023'), 1)))


@pytest.mark.parametrize('later', [_rename, _designer, _match_line, _another_copy, _another_wish, _new_version, _first_version])
def test_undo_is_refused_as_a_whole_after_a_later_change(db, other, later):
    _world_of_sets(db)
    _planned, applied = _import(other, _export(db))
    later(other)
    before = _everything(other)
    with pytest.raises(ValueError, match=CHANGED):
        _undo(other, applied['event_id'])
    assert _everything(other) == before


# ---------- differences and refused numbers ----------

def _other_designer(row):
    return dict(row, designer='Someone else'), ['designer']


def _other_digest(row):
    row['versions'][0]['digest'] = _digest('changed')
    return row, ['versions']


def _other_latest(row):
    for version in row['versions']:
        version['is_latest'] = not version['is_latest']
    return row, ['versions']


def _other_file_name(row):
    row['versions'][0]['file_name'] = 'another.csv'
    return row, ['versions']


def _other_name(row):
    return dict(row, name='Quay'), ['name']


def _other_is_own(row):
    return dict(row, is_own=not row['is_own']), ['is_own']


def _other_link(row):
    return dict(row, link='https://example.invalid/quay'), ['link']


def _other_licence(row):
    return dict(row, licence='CC0 1.0'), ['licence']


@pytest.mark.parametrize('change', [_other_designer, _other_digest, _other_file_name, _other_latest, _other_name, _other_is_own, _other_link,
                                    _other_licence])
def test_a_difference_is_reported_and_nothing_is_written(db, change):
    _world_of_sets(db)
    changed, fields = change(copying.deepcopy(_sets(db)[1]))
    content = _edited(_export(db), custom_set=lambda rows: [rows[0], changed])
    before = _sets(db)
    planned, applied = _import(db, content)
    assert planned['counts']['custom_set']['difference'] == 1 and planned['counts']['custom_set']['here'] == 1
    assert [(r['id'], r['name'], r['differs']) for r in planned['rows']['custom_set'] if r['status'] == 'difference'] == [
        ('MOC-100', f"MOC-100 {changed['name']}", fields)]
    assert applied['counts']['custom_sets'] == 0 and _sets(db) == before


def test_the_number_is_compared_without_regard_to_case(db):
    _world_of_sets(db)

    def lower(rows):
        for row in rows:
            if 'number' in row:
                row['number'] = row['number'].lower()
            elif 'custom_number' in row['item']:
                row['item']['custom_number'] = row['item']['custom_number'].lower()
        return rows

    content = _edited(_export(db), custom_set=lower, copy=lower, wish=lower)
    planned = own_import.plan(db, content)
    assert planned['counts']['custom_set']['here'] == 2
    assert planned['counts']['copy']['difference'] == planned['counts']['wish']['difference'] == 0


def test_a_copy_of_another_version_differs(db):
    _world_of_sets(db)

    def moved(rows):
        return [dict(r, custom_version=2) if r.get('custom_version') == 1 else r for r in rows]

    planned = own_import.plan(db, _edited(_export(db), copy=moved))
    assert [r['differs'] for r in planned['rows']['copy'] if r['status'] == 'difference'] == [['custom_version']]


def test_a_number_the_catalogue_has_is_unresolved_and_so_is_its_copy(db, other):
    _create(db, parts=_first_list(db))

    def renumbered(rows):
        for row in rows:
            if 'number' in row:
                row['number'] = '6081-1'
            elif 'custom_number' in row['item']:
                row['item']['custom_number'] = '6081-1'
        return rows

    with pytest.raises(Store4Error) as refused:
        store.refuse_number(other, '6081-1')
    planned, applied = _import(other, _edited(_export(db), custom_set=renumbered, copy=renumbered))
    [row] = planned['rows']['custom_set']
    assert (row['status'], row['reason']) == ('unresolved', str(refused.value))
    assert [r['reason'] for r in planned['rows']['copy'] if r['status'] == 'unresolved'] == ['Custom set 6081-1 is not in this app']
    assert (applied['counts']['custom_sets'], applied['counts']['copies']) == (0, 0)


def test_a_copy_that_names_another_custom_number_differs_in_its_item(db):
    _world_of_sets(db)
    content = _export(db)

    def renamed(number_of):
        def change(rows):
            for row in rows:
                if 'custom_number' in row['item']:
                    row['item']['custom_number'] = number_of(row['item']['custom_number'])
            return rows
        return own_import.plan(db, _edited(content, copy=change), store=False)

    other_number = renamed(lambda _number: 'MOC-999')
    differs = [r['differs'] for r in other_number['rows']['copy'] if r['status'] == 'difference']
    assert len(differs) == 4 and all('item' in fields for fields in differs)     # three copies of one set, one of the other
    assert renamed(str.lower)['counts']['copy']['difference'] == 0


def test_a_part_wish_that_names_a_custom_set_is_unresolved(db):
    made = _create(db, parts=_first_list(db))
    _wish(db, made['item_id'])
    content = _export(db)
    colour = _rows(content, 'custom_set')[0]['versions'][0]['lines'][0]['color']

    def as_part(rows):
        [row] = rows
        return [dict(row, id='asked', kind='part', color=colour, item=dict(row['item'], kind='part'))]

    before = _everything(db)
    planned, applied = _import(db, _edited(content, wish=as_part))
    assert [(r['status'], r['reason']) for r in planned['rows']['wish']] == [('unresolved', 'No number to find it by')]
    assert applied['counts']['wishes'] == 0 and _everything(db) == before


def test_a_refused_custom_number_is_in_the_unresolved_list(db, other):
    _create(db, parts=_first_list(db))

    def renumbered(rows):
        return [dict(row, number='6081-1') for row in rows]

    with pytest.raises(Store4Error) as refused:
        store.refuse_number(other, '6081-1')
    _planned, applied = _import(other, _edited(_export(db), custom_set=renumbered, copy=lambda _rows: []))
    assert _receipt(other, applied['event_id'])['unresolved'] == [
        {'table': 'custom_set', 'id': '6081-1', 'reason': str(refused.value)}]


# ---------- a part new to the collection ----------

def _add_catalogue_part(db, born_key, like):
    """A further part in the catalogue file of this install, a copy of the part `like` under its own id and number."""
    path = next(row[2] for row in db.execute('PRAGMA database_list') if row[1] == 'catalogue')
    with closing(sqlite3.connect(path)) as catalogue, catalogue:
        catalogue.row_factory = sqlite3.Row
        row = dict(catalogue.execute('SELECT * FROM item WHERE born_key=?', (like,)).fetchone())
        ident = catalogue.execute('SELECT max(id) + 1 FROM item').fetchone()[0]
        row.update(id=ident, born_key=born_key)
        catalogue.execute(f"INSERT INTO item({', '.join(row)}) VALUES({', '.join('?' * len(row))})", tuple(row.values()))
    return ident


def test_a_matched_part_that_is_not_in_the_collection_yet_is_put_there(db, other):
    _create(db, parts=_list('one', _line(0, _part(db, '3023'), 2)))
    main_path, catalogue_path = (next(row[2] for row in other.execute('PRAGMA database_list') if row[1] == name)
                                 for name in ('main', 'catalogue'))
    part = _add_catalogue_part(other, 'zz-new', '3023')

    def new_part(rows):
        rows[0]['versions'][0]['lines'][0]['item']['key'] = 'zz-new'
        return rows

    content = _edited(_export(db), custom_set=new_part, copy=lambda _rows: [])
    with closing(connect(main_path, catalogue_path)) as target:                 # opened after the catalogue was changed
        in_collection = 'SELECT count(*) FROM main.item WHERE id=?'
        assert target.execute(in_collection, (part,)).fetchone()[0] == 0
        _import(target, content)
        assert target.execute(in_collection, (part,)).fetchone()[0] == 1
        [version] = _versions(target, _set_id(target))
        assert [tuple(r) for r in target.execute(
            'SELECT state, item_id FROM main.custom_item_line WHERE version_id=?', (version['id'],))] == [('matched', part)]


# ---------- unknown parts and the copy's parts list ----------

def _unknown(rows):
    lines = rows[0]['versions'][0]['lines']
    lines[0]['item']['key'] = 'zz-unknown'
    lines[1]['color']['key'] = '999999'
    lines[2]['color'] = {'provider': None, 'key': None, 'name': None}         # a figure's colour is not looked up
    return rows


def _unmarked(rows):
    return [dict(row, lines={'figures': [], 'parts': []}) if 'custom_number' in row['item'] else row for row in rows]


def _three_lines(db):
    return _list('three', _line(0, _part(db, '3023'), 2), _line(1, _part(db, '3001'), 3), _line(2, _figure(db), 1))


def test_an_unknown_part_or_colour_leaves_that_line_unmatched(db, other):
    _create(db, parts=_three_lines(db))
    planned, applied = _import(other, _edited(_export(db), custom_set=_unknown, copy=_unmarked))
    assert planned['counts']['custom_set']['lines_unmatched'] == 2
    assert (applied['counts']['list_lines_unmatched'], applied['counts']['lines_unmatched']) == (2, 2)
    [version] = _versions(other, _set_id(other))
    stored = [tuple(r) for r in other.execute(
        'SELECT state, item_id, color_id FROM main.custom_item_line WHERE version_id=? ORDER BY position', (version['id'],))]
    assert stored == [('unmatched', None, None), ('unmatched', None, None), ('matched', _item(other, 'fig-000001'), NO_COLOUR)]
    [copy] = other.execute('SELECT id FROM main.copy WHERE item_id=?', (_set_id(other),)).fetchall()
    assert other.execute('SELECT count(*) FROM main.copy_part WHERE copy_id=? AND copy_figure_id IS NULL', (copy['id'],)).fetchone()[0] == 0


def test_a_copy_whose_parts_list_is_not_here_is_unresolved(db):
    made = _create(db, parts=_first_list(db))
    _add_version(db, made['item_id'], _list('second', _line(0, _part(db, '3023'), 7)))

    def sets(rows):
        rows[0]['versions'][1]['digest'] = _digest('changed')
        rows[0]['versions'].append(dict(rows[0]['versions'][0], seq=3, is_latest=False))
        return rows

    wanted = {'one': 1, 'none': None, 'other-digest': 2, 'not-live': 3, 'not-filed': 7, 'not-a-number': True}

    def asked(rows):
        [own] = [r for r in rows if 'custom_number' in r['item']]
        new = [dict(own, id=name, custom_version=seq) for name, seq in wanted.items()]
        new.append({k: v for k, v in dict(own, id='no-key').items() if k != 'custom_version'})
        return new

    planned, applied = _import(db, _edited(_export(db), custom_set=sets, copy=asked))
    refused = {r['id']: r['reason'] for r in planned['rows']['copy'] if r['status'] == 'unresolved'}
    assert refused == {'other-digest': NOT_IN_APP, 'not-live': NOT_IN_APP,
                       'not-filed': NOT_IN_FILE, 'not-a-number': NOT_IN_FILE, 'no-key': NOT_IN_FILE}
    assert applied['counts']['copies'] == 2
    receipt = _receipt(db, applied['event_id'])
    one, none = (receipt['origin'][name] for name in ('one', 'none'))
    assert _copy(db, one)['custom_version_id'] == _versions(db, made['item_id'])[0]['id']
    assert _all_lines(db, one) == _all_lines(db, made['copy_id'])
    assert (_copy(db, none)['custom_version_id'], _all_lines(db, none)) == (None, [])


# ---------- a malformed file ----------

def _good_line(position=0):
    ref = {'provider': 'rebrickable', 'namespace': 'parts', 'key': '3023', 'local': False, 'kind': 'part', 'name': 'Plate'}
    return {'position': position, 'raw_provider': 'rebrickable', 'raw_type': None, 'raw_no': '3023', 'raw_color': '4', 'raw_name': None,
            'quantity': 1, 'is_spare': False, 'state': 'matched', 'item': ref, 'color': {'provider': 'rebrickable', 'key': '4', 'name': 'Red'}}


def _good_version(seq=1, is_latest=True):
    return {'seq': seq, 'is_latest': is_latest, 'made_from': 'file', 'format': 'rebrickable_csv', 'file_name': 'a.csv',
            'digest': _digest('a'), 'created_at': STAMP, 'lines': [_good_line()]}


def _good_set(number):
    return {'number': number, 'name': 'Invented', 'is_own': True, 'designer': None, 'link': None, 'licence': None, 'created_at': STAMP,
            'versions': [_good_version()]}


def _set(**values):
    return lambda row: row.update(values)


def _version(**values):
    return lambda row: row['versions'][0].update(values)


def _line_of(**values):
    return lambda row: row['versions'][0]['lines'][0].update(values)


BAD = [
    _set(number=None), _set(number=''), _set(number=' MOC-2'), _set(number=5), _set(number='\ud800'), _set(number='moc-1'),
    _set(number='MOC-' + 'x' * 37), _set(number='MOC\x01-1'),
    _set(name=None), _set(name=''), _set(name=' Invented '), _set(name=5), _set(designer=''), _set(designer=5), _set(licence=['x']),
    _set(link=''), _set(link=5), _set(is_own=1), _set(created_at='yesterday'), _set(created_at=None), _set(versions=None),
    _set(versions=['x']), _set(versions=[_good_version(1, False), _good_version(1, False)]),
    _set(versions=[_good_version(1), _good_version(2)]),
    _version(seq=0), _version(seq=True), _version(seq=2**31), _version(is_latest=1), _version(made_from='x'), _version(made_from=['file']),
    _version(format='x'), _version(file_name=''), _version(file_name=5), _version(digest='A' * 64),
    _version(digest='a' * 63), _version(digest=None), _version(created_at='x'), _version(lines=None), _version(lines=['x']),
    _version(lines=[_good_line(), _good_line()]),
    _line_of(position=-1), _line_of(position=True), _line_of(position=2**31), _line_of(raw_provider='x'), _line_of(state='x'),
    _line_of(raw_no=None), _line_of(raw_color=None), _line_of(raw_type=5),
    _line_of(quantity=0), _line_of(quantity=True), _line_of(quantity=2**31), _line_of(is_spare=0), _line_of(item=None),
    _line_of(color=None), _line_of(state='unmatched'), _line_of(item={'kind': 'set'}), _line_of(item={'kind': 'part', 'key': ['x']}),
    _line_of(color={'key': {}}),
]


@pytest.mark.parametrize('spoil', BAD)
def test_a_malformed_member_refuses_the_file_and_stores_no_plan(db, monkeypatch, spoil):
    stored = []
    monkeypatch.setattr(own_import.sync, '_save_plan', lambda *args: stored.append(args))
    row = _good_set('MOC-2')
    spoil(row)
    content = _edited(_export(db), custom_set=lambda _rows: [_good_set('MOC-1'), row])
    with pytest.raises(errors.ValidationFailed) as refused:
        own_import.plan(db, content)
    assert str(refused.value) == 'data/custom_set.jsonl line 2: not a valid custom set'
    assert not stored


def test_the_good_rows_of_the_malformed_cases_are_accepted(db):
    content = _edited(_export(db), custom_set=lambda _rows: [_good_set('MOC-1'), _good_set('MOC-2')])
    assert own_import.plan(db, content, store=False)['counts']['custom_set']['new'] == 2


def test_long_texts_the_app_takes_from_a_file_come_in_again(db, other):
    made = _create(db, parts=dict(_list('long', dict(_line(0, _part(db, '3023'), 2), raw_no='n' * 3000, raw_name='t' * 3000)), file_name='f' * 300))
    _import(other, _export(db))
    assert _sets(other) == _sets(db) and made['copy_id']


def test_the_declared_count_and_member_must_match(db):
    content = _edited(_export(db), custom_set=lambda _rows: [_good_set('MOC-1')])

    def with_count(count, keep_member=True):
        with zipfile.ZipFile(io.BytesIO(content)) as source:
            members = {name: source.read(name) for name in source.namelist()}
        manifest = json.loads(members['manifest.json'])
        manifest['counts']['custom_set'] = count
        members['manifest.json'] = json.dumps(manifest).encode()
        if not keep_member:
            del members['data/custom_set.jsonl']
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as target:
            for name, data in members.items():
                target.writestr(name, data)
        return buffer.getvalue()

    with pytest.raises(errors.ValidationFailed, match=r'data/custom_set\.jsonl holds 1 rows and the manifest says 2'):
        own_import.plan(db, with_count(2), store=False)
    with pytest.raises(errors.ValidationFailed, match=r'Export file is missing data/custom_set\.jsonl'):
        own_import.plan(db, with_count(1, keep_member=False), store=False)


# ---------- a wishes-only file ----------

def test_only_the_wishes_of_a_file_that_has_the_custom_set(db, other):
    _wish(db, _create(db)['item_id'])
    planned = own_import.plan(other, _export(db), sections=['wishes'])
    assert [r['reason'] for r in planned['rows']['wish'] if r['status'] == 'unresolved'] == ['Custom set MOC-100 is not in this app']


def test_a_wish_of_a_wishes_only_file_goes_to_the_live_set(db, other):
    made = _create(db)
    _wish(db, made['item_id'])
    content = _export(db, sections=['wishes'])
    missing = own_import.plan(other, content)
    assert [r['reason'] for r in missing['rows']['wish'] if r['status'] == 'unresolved'] == ['Custom set MOC-100 is neither in this app nor in the file']
    here = _create(other)['item_id']
    planned, applied = _import(other, content)
    assert 'custom_set' not in planned['counts'] and applied['counts']['wishes'] == 1
    assert other.execute('SELECT count(*) FROM main.wish WHERE item_id=? AND archived_at IS NULL', (here,)).fetchone()[0] == 1


# ---------- the page, the command line and the queues ----------

def test_the_import_page_lists_and_counts_the_custom_sets(db, other):
    _create(db, parts=_three_lines(db))

    def one_unknown(rows):
        rows[0]['versions'][0]['lines'][0]['item']['key'] = 'zz-unknown'
        return rows

    meta = import_page.create(other, 'brickwork_zip', 'export.zip', data=_edited(_export(db), custom_set=one_unknown, copy=_unmarked))
    shown = import_page.preview(other, meta['id'])
    assert [(r['label'], r['state']) for r in shown['items'] if r['where'] == 'Custom set'] == [('MOC-100 Harbour', 'new')]
    assert [r['label'] for r in shown['items'] if r['where'] == 'Set copy' and r['state'] == 'new'] == ['MOC-100 Harbour']
    assert shown['counts']['new'] == 2
    result = import_page.run(other, meta['id'])
    assert result['counts']['new'] == 2
    assert '1 parts-list line not matched' in result['summary']
    assert 'missing-part' not in result['summary']


def test_the_command_line_plans_and_applies_custom_sets(db, other, monkeypatch, capsys, tmp_path):
    _world_of_sets(db)
    target = tmp_path / 'export.zip'
    target.write_bytes(_export(db))
    path = Path(next(row[2] for row in other.execute('PRAGMA database_list') if row[1] == 'main'))
    monkeypatch.setattr(admin_ops, 'brickwork_path', lambda: path)
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    assert main(['import-file', str(target), '--json']) == 0
    assert '"custom_set"' in capsys.readouterr().out
    assert main(['import-file', str(target), '--apply', '--json']) == 0
    assert json.loads(capsys.readouterr().out)['counts']['custom_sets'] == 2


def test_no_job_is_queued_for_a_custom_set(db, other, monkeypatch):
    _world_of_sets(db)
    models, pictured = [], []
    monkeypatch.setattr(adding, 'queue_models', lambda _db, ids, *args, **kwargs: models.append((list(ids), list(kwargs['wish_item_ids']))))
    monkeypatch.setattr(pictures, 'queue_missing', lambda _db, ids, **kwargs: pictured.append(list(ids)))
    _planned, applied = _import(other, _export(db), queue=True)
    custom = {_set_id(other), _set_id(other, 'MOC-050')}
    receipt = _receipt(other, applied['event_id'])
    assert len(receipt['copies']) == 4
    assert models and not any(set(ids) & set(receipt['copies']) or set(wished) & custom for ids, wished in models)
    assert pictured and not any(set(ids) & custom for ids in pictured)
    assert receipt['items'] == []
    assert not [r for r in other.execute('SELECT item_id FROM main.job') if r[0] in custom]
