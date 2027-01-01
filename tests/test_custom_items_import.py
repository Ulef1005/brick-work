"""#1872 (slice 5 of #13): the parts list of a custom set."""
from contextlib import closing
import copy as copying
import io
import json
from pathlib import Path
import sqlite3
import zipfile

from flask import Flask, g
from PIL import Image
import pytest
import requests

from brickwork import api2, limits
from brickwork.api2 import write_collection, writes
from brickwork.core import add as adding
from brickwork.core import collection, custom_items, errors, io_file, items, media, model_parts, undo
from brickwork.core.mcp import Adapter
from brickwork.core.mcp.client import HTTPClient
from brickwork.core.transaction import transaction
from brickwork.store4 import copies, fetched, found_copy, jobs, ldraw_library
from brickwork.store4 import custom_items as store
from brickwork.store4.audit import Events
from brickwork.store4.cli import Paths
from brickwork.web import admin_ops
from brickwork.web.cli import main
from tests.test_custom_items_create import URL, _changes, _post, client, mcp  # noqa: F401
from tests.test_model_parts import FIXTURE_MPD, _set_flag_bit, world  # noqa: F401
from tests.test_own_model_store import _open_db

AS = {'via': 'app', 'actor': None}
CHANGED = 'Item changed · undo the later save first'
NO_LIST = 'This custom set has no parts list to build from.'
TABLES = ('item', 'custom_item', 'custom_item_version', 'custom_item_line', 'copy', 'copy_part', 'copy_figure', 'event')
LINE_KEYS = ('position', 'raw_provider', 'raw_type', 'raw_no', 'raw_color', 'raw_name', 'quantity', 'is_spare', 'item_id', 'color_id', 'state')
NO_COLOUR = 1


class Broken(Exception):
    """A failure made by a test."""


def _activate(db):
    """Records the attached catalogue's builds as activated: nothing of a build may be projected into the collection before that.
    Only the build id matters here, so every other required column gets a filler and the column checks are off for these rows."""
    builds = [r[0] for r in db.execute('''SELECT build_id FROM catalogue.item WHERE build_id IS NOT NULL
                                          UNION SELECT build_id FROM catalogue.inventory WHERE build_id IS NOT NULL''')]
    columns = [dict(r) for r in db.execute('PRAGMA main.table_info(catalogue_build)')]
    needed = [c for c in columns if c['name'] == 'id' or (c['notnull'] and c['dflt_value'] is None)]
    names = ', '.join(c['name'] for c in needed)
    marks = ', '.join('?' for _ in needed)
    db.execute('PRAGMA ignore_check_constraints=ON')
    for build in builds:
        filler = {'INTEGER': build, 'INT': build, 'REAL': 0.0, 'BLOB': b''}
        values = [build if c['name'] == 'id' else filler.get(c['type'].upper(), f'test-{build}') for c in needed]
        db.execute(f'INSERT OR IGNORE INTO main.catalogue_build({names}) VALUES({marks})', values)
    db.commit()
    db.execute('PRAGMA ignore_check_constraints=OFF')


@pytest.fixture
def db(world):  # noqa: F811
    with closing(_open_db(world.tmp)) as connection:
        _activate(connection)
        yield connection


def _create(db, name='Harbour', number='MOC-100', **more):
    return custom_items.add(db, name=name, number=number, **{**AS, **more})


def _undo(db, event_id):
    return undo.undo_event(db, event_id, **AS)


def _count(db, table):
    return db.execute(f'SELECT count(*) FROM main.{table}').fetchone()[0]


def _item(db, born_key):
    return db.execute('SELECT id FROM catalogue.item WHERE born_key=?', (born_key,)).fetchone()[0]


def _part(db, born_key):
    """(item, colour) of a part as some catalogue list holds it (tests/store4_dump.py)."""
    item = _item(db, born_key)
    colour = db.execute('SELECT min(color_id) FROM catalogue.inventory_part WHERE item_id=?', (item,)).fetchone()[0]
    return item, colour


def _line(position, found, quantity, *, spare=False, state='matched'):
    item, colour = found or (None, None)
    return dict(position=position, raw_provider='rebrickable', raw_type=None, raw_no=f'no-{position}', raw_color='4', raw_name=f'Line {position}',
                quantity=quantity, is_spare=spare, item_id=item, color_id=colour, state=state)


def _parts(*lines):
    return dict(format='csv', file_name='harbour.csv', digest='invented-digest', lines=list(lines))


def _mixed(db):
    plate, brick, figure = _part(db, '3023'), _part(db, '3001'), (_item(db, 'fig-000001'), NO_COLOUR)
    return _parts(_line(0, plate, 2), _line(1, plate, 3), _line(2, plate, 1, spare=True), _line(3, brick, 4, state='inferred'),
                  _line(4, None, 5, state='unmatched'), _line(5, figure, 2))


def _copy(db, copy_id):
    return dict(db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone())


def _set_lines(db, copy_id):
    """The copy's own part lines (no figure's)."""
    return sorted(tuple(r) for r in db.execute(
        'SELECT item_id, color_id, is_spare, quantity FROM main.copy_part WHERE copy_id=? AND copy_figure_id IS NULL', (copy_id,)))


def _all_lines(db, copy_id):
    return sorted(tuple(r) for r in db.execute(
        '''SELECT coalesce(f.item_id, 0), p.item_id, p.color_id, p.is_spare, p.quantity FROM main.copy_part p
           LEFT JOIN main.copy_figure f ON f.id=p.copy_figure_id WHERE p.copy_id=?''', (copy_id,)))


def _versions(db, item_id):
    return [dict(r) for r in db.execute('SELECT * FROM main.custom_item_version WHERE item_id=? ORDER BY seq', (item_id,))]


def _stored(db, version_id):
    return [dict(r) for r in db.execute('SELECT * FROM main.custom_item_line WHERE version_id=? ORDER BY position', (version_id,))]


def test_create_with_parts_writes_the_version_the_lines_and_the_copy_under_one_event(db):
    parts, events = _mixed(db), _count(db, 'event')
    made = _create(db, parts=parts)
    [version] = _versions(db, made['item_id'])
    assert (version['seq'], version['is_latest'], version['made_from'], version['format'], version['file_name'], version['digest']) == (
        1, 1, 'file', 'csv', 'harbour.csv', 'invented-digest')
    assert [{k: row[k] for k in LINE_KEYS} for row in _stored(db, version['id'])] == parts['lines']
    copy = _copy(db, made['copy_id'])
    assert (copy['inventory_source'], copy['custom_version_id'], copy['inventory_digest'], copy['materialised_at']) == (
        'none', version['id'], None, None)
    assert _count(db, 'event') == events + 1


def test_the_copy_carries_the_matched_lines_only_summed_and_the_figure_with_its_own_list(db):
    made = _create(db, parts=_mixed(db))
    plate, leg, figure = _part(db, '3023'), _part(db, '970c03'), _item(db, 'fig-000001')
    assert _set_lines(db, made['copy_id']) == sorted([(*plate, 0, 5), (*plate, 1, 1)])      # no inferred and no unmatched line
    [row] = db.execute('SELECT * FROM main.copy_figure WHERE copy_id=?', (made['copy_id'],)).fetchall()
    assert (row['item_id'], row['quantity'], row['inventory_source']) == (figure, 2, 'rebrickable')
    assert (figure, *leg, 0, 2) in _all_lines(db, made['copy_id'])
    [version] = _versions(db, made['item_id'])
    inferred = _stored(db, version['id'])[3]
    assert (inferred['state'], inferred['item_id']) == ('inferred', _item(db, '3001'))


def test_parts_without_a_line_add_nothing(db):
    before = [_count(db, table) for table in TABLES]
    with pytest.raises(ValueError) as refused:
        _create(db, parts=_parts())
    assert str(refused.value) == 'No parts were found in this file. Nothing was added.'
    assert [_count(db, table) for table in TABLES] == before


def test_apply_choices_confirms_and_refuses_inferred_lines():
    parts = _parts(_line(0, (10, 4), 1, state='inferred'), _line(1, (11, 4), 1, state='inferred'), _line(2, (12, 4), 1))
    given = copying.deepcopy(parts)
    answered = custom_items.apply_choices(parts, [{'position': 0, 'answer': 'confirm'}, {'position': 1, 'answer': 'refuse'}])
    assert [(x['state'], x['item_id'], x['color_id']) for x in answered['lines']] == [
        ('matched', 10, 4), ('unmatched', None, None), ('matched', 12, 4)]
    assert parts == given


@pytest.mark.parametrize('choices, message', [
    ([{'position': 1, 'answer': 'confirm'}], 'Line 2 has nothing to confirm.'),
    ([{'position': 7, 'answer': 'refuse'}], 'Line 8 has nothing to confirm.'),
    ([{'position': 0, 'answer': 'confirm'}, {'position': 0, 'answer': 'refuse'}], 'Line 1 is answered twice.'),
    ([{'position': 0, 'answer': 'maybe'}], 'Line 1 can only be confirmed or refused.'),
])
def test_apply_choices_refuses_a_wrong_answer(choices, message):
    parts = _parts(_line(0, (10, 4), 1, state='inferred'), _line(1, (11, 4), 1))
    with pytest.raises(errors.ValidationFailed) as refused:
        custom_items.apply_choices(parts, choices)
    assert str(refused.value) == message


def test_a_failure_in_the_last_step_leaves_no_row(db, monkeypatch):
    def broken(*args, **kwargs):
        raise Broken

    parts = _mixed(db)
    before = [_count(db, table) for table in TABLES]
    with monkeypatch.context() as patched:
        patched.setattr(collection, 'receipt', broken)
        with pytest.raises(Broken):
            _create(db, parts=parts)
    assert [_count(db, table) for table in TABLES] == before


def test_one_undo_archives_copy_and_set_and_a_restore_brings_all_back(db):
    made = _create(db, parts=_mixed(db))
    [version] = _versions(db, made['item_id'])
    lines, copied = _stored(db, version['id']), _all_lines(db, made['copy_id'])
    _undo(db, made['event_id'])
    assert _copy(db, made['copy_id'])['archived_at'] is not None
    assert store.taken_back(db, made['item_id'])
    assert (_versions(db, made['item_id']), _stored(db, version['id'])) == ([version], lines)
    collection.restore(db, 'copy', made['copy_id'])
    assert _copy(db, made['copy_id'])['archived_at'] is None
    assert not store.taken_back(db, made['item_id'])
    assert (_stored(db, version['id']), _all_lines(db, made['copy_id'])) == (lines, copied)


@pytest.mark.parametrize('with_file', [True, False])
def test_undo_is_refused_after_a_later_version(db, with_file):
    made = _create(db, parts=_mixed(db) if with_file else None)
    with transaction(db):
        store.add_version(db, made['item_id'], _parts(_line(0, _part(db, '3023'), 1)), '2026-01-01T00:00:00Z', made_from='edit')
    assert [(v['seq'], v['is_latest']) for v in _versions(db, made['item_id'])] == ([(1, 0), (2, 1)] if with_file else [(1, 1)])
    with pytest.raises(errors.UndoBlocked) as refused:
        _undo(db, made['event_id'])
    assert str(refused.value) == CHANGED
    assert _copy(db, made['copy_id'])['archived_at'] is None


def test_a_second_copy_has_the_same_version_and_lines(db):
    made = _create(db, parts=_mixed(db))
    receipt = copies.create_copy(db, made['item_id'], None, via='app')
    second = receipt['copy']['id']
    assert receipt['copy']['custom_version_id'] == _copy(db, made['copy_id'])['custom_version_id']
    assert _copy(db, second)['custom_version_id'] == receipt['copy']['custom_version_id']
    assert _all_lines(db, second) == _all_lines(db, made['copy_id'])


def test_a_choice_is_still_refused_for_a_custom_set(db):
    made = _create(db, parts=_mixed(db))
    with pytest.raises(copies.NoPartList):
        copies.create_copy(db, made['item_id'], {'source': 'rebrickable'}, via='app')


def test_found_parts_make_a_copy_of_a_custom_set(db):
    made = _create(db, parts=_mixed(db))
    with transaction(db):
        found = found_copy.make_copy_in(db, made['item_id'], [], via='app')
    copy = _copy(db, found['copy_id'])
    assert (copy['inventory_source'], copy['custom_version_id'], copy['materialised_at']) == (
        'none', _copy(db, made['copy_id'])['custom_version_id'], None)
    assert _all_lines(db, found['copy_id']) == _all_lines(db, made['copy_id'])


@pytest.mark.parametrize('listed', [False, True])
def test_found_parts_refuse_a_custom_set_without_a_list(db, listed):
    made = _create(db, parts=_parts(_line(0, None, 1, state='unmatched')) if listed else None)
    before = _count(db, 'copy')
    with pytest.raises(found_copy.NothingToBuild) as refused:
        with transaction(db):
            found_copy.make_copy_in(db, made['item_id'], [], via='app')
    assert str(refused.value) == NO_LIST
    assert _count(db, 'copy') == before


@pytest.mark.parametrize('source', ['rebrickable', 'rebrickable_api'])
def test_a_custom_copy_is_never_reported_as_changed(db, source):
    made = _create(db, parts=_mixed(db))
    ordinary = copies.create_copy(db, _item(db, '6081-1'), {'source': 'rebrickable', 'version': 1}, via='app')['copy']['id']
    with transaction(db):
        figure, fetched_id = _item(db, 'fig-000001'), None
        if source == 'rebrickable_api':
            fetched_id = db.execute('''INSERT INTO main.fetched_inventory(item_id, source, seq, is_latest, fetched_at, digest, part_lines, figure_lines)
                                       VALUES(?, ?, 1, 1, 'x', 'older', 0, 0)''', (figure, source)).lastrowid
        db.execute('''UPDATE main.copy_figure SET inventory_digest='older', inventory_source=?, inventory_version=?, fetched_inventory_id=?
                      WHERE item_id=?''', (source, None if fetched_id else 1, fetched_id, figure))
    reported = {entry['copy_id'] for entry in copies.part_list_changes(db)}
    assert ordinary in reported
    assert made['copy_id'] not in reported
    assert copies.part_list_changes(db, made['copy_id']) == []


def test_without_parts_the_copy_and_the_receipt_are_as_before(db):
    made = _create(db, note='')
    copy = _copy(db, made['copy_id'])
    assert (copy['inventory_source'], copy['custom_version_id'], copy['inventory_digest'], copy['materialised_at'], copy['note']) == (
        'none', None, None, None, None)
    assert copy['created_at'] == copy['updated_at']
    event = db.execute('SELECT new_value FROM main.event WHERE id=?', (made['event_id'],)).fetchone()
    assert {entry['table'] for entry in json.loads(event['new_value'])} == {'custom_item', 'copy', 'item'}
    assert (_versions(db, made['item_id']), _all_lines(db, made['copy_id'])) == ([], [])


# ---------- reading the parts list from a file ----------

def _colour(db, born_key):
    return db.execute('SELECT id FROM catalogue.color WHERE born_key=?', (born_key,)).fetchone()[0]


def _link(db, born_key, kind, number):
    """A confirmed BrickLink number of a catalogue item, in the collection."""
    item = _item(db, born_key)
    with transaction(db):
        items.ensure(db, item)
        fetched.add_item_link(db, item, provider='bricklink', provider_kind=items.type_of_kind(kind), provider_key=number,
                              status=next(iter(items.CONFIRMED)), method='typed', origin='user', events=Events(db, 'app', None))


@pytest.fixture
def bricklink(db, monkeypatch):
    """The test catalogue has no BrickLink mapping: two invented colour numbers, and the collection's links for the numbers."""
    known = {'5': _colour(db, '4'), '1': _colour(db, '15')}

    def colour(_db, key):
        if str(key) not in known:
            raise ValueError('Colour needs manual matching')
        return known[str(key)]

    monkeypatch.setattr(adding, '_bricklink_colour', colour)
    monkeypatch.setattr(adding.identity, 'resolve_inverse', lambda *args, **kwargs: None)
    _link(db, '3001', 'part', '3001')
    _link(db, 'fig-000001', 'minifigure', 'cas002')


def _xml_item(kind, number, colour=None, quantity=1, name=None, tag='QTY'):
    fields = dict(ITEMTYPE=kind, ITEMID=number, COLOR=colour, ITEMNAME=name)
    fields[tag] = quantity
    return '<ITEM>' + ''.join(f'<{k}>{v}</{k}>' for k, v in fields.items() if v is not None) + '</ITEM>'


def _xml(*entries, root='INVENTORY'):
    return f'<{root}>{"".join(entries)}</{root}>'.encode()


def _csv(*rows):
    return '\n'.join(('part_num,minifig_num,color_id,quantity,Is Spare', *rows, '')).encode()


def _io(text):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        zf.writestr('model.ldr', text)
    return buffer.getvalue()


def _ldraw(*placements):
    return ''.join(f'1 {colour} {n * 100} 0 0 1 0 0 0 1 0 0 0 1 {name}\n' for n, (name, colour) in enumerate(placements)).encode()


def _state(db):
    return db.total_changes, list(db.iterdump())


def _found(parts):
    return [(x['raw_no'], x['state'], x['item_id'], x['color_id'], x['quantity']) for x in parts['lines']]


ROWS = ('3023,,4,2,False', '3023,,4,1,True', '2456x,,4,3,f', ',fig-000001,,2,', '3001,,9876,1,False', '3001,,,1,False',
        'no-such,,4,5,False')


@pytest.mark.parametrize('root, tag', [('INVENTORY', 'QTY'), ('WANTEDLIST', 'MINQTY')])
def test_read_parts_of_a_bricklink_list(db, bricklink, root, tag):
    content = _xml(*(_xml_item(*entry, tag=tag) for entry in (
        ('P', '3001', 5, 2, 'Brick 2 x 4'), ('P', '3023', 5, 1, 'Plate 1 x 2'), ('M', 'cas002', 0, 1, 'King'),
        ('S', '6081-1', None, 1), ('Q', 'odd', None, 3), ('P', 'zz999', 5, 4), ('P', '3001', 999, 1))), root=root)
    parts = custom_items.read_parts(db, content, 'C:\\lists\\wanted.XML')
    assert (parts['format'], parts['file_name']) == ('bricklink_xml', 'wanted.XML')
    assert all(set(line) == set(LINE_KEYS) for line in parts['lines'])
    assert [x['position'] for x in parts['lines']] == list(range(7))
    red = _colour(db, '4')
    assert _found(parts) == [
        ('3001', 'matched', _item(db, '3001'), red, 2), ('3023', 'inferred', _item(db, '3023'), red, 1),
        ('cas002', 'matched', _item(db, 'fig-000001'), NO_COLOUR, 1), ('6081-1', 'unmatched', None, None, 1),
        ('odd', 'unmatched', None, None, 3), ('zz999', 'unmatched', None, None, 4), ('3001', 'unmatched', None, None, 1)]
    first = parts['lines'][0]
    assert (first['raw_provider'], first['raw_type'], first['raw_color'], first['raw_name'], first['is_spare']) == (
        'bricklink', 'P', '5', 'Brick 2 x 4', False)
    assert (parts['lines'][3]['raw_color'], parts['lines'][3]['raw_name']) == ('', None)


def test_read_parts_of_a_rebrickable_csv(db):
    _link(db, '3001', 'part', '2456x')
    parts = custom_items.read_parts(db, _csv(*ROWS), 'harbour.csv')
    red, plate = _colour(db, '4'), _item(db, '3023')
    assert parts['format'] == 'rebrickable_csv'
    assert _found(parts) == [
        ('3023', 'matched', plate, red, 2), ('3023', 'matched', plate, red, 1), ('2456x', 'inferred', _item(db, '3001'), red, 3),
        ('fig-000001', 'matched', _item(db, 'fig-000001'), NO_COLOUR, 2), ('3001', 'unmatched', None, None, 1),
        ('3001', 'unmatched', None, None, 1), ('no-such', 'unmatched', None, None, 5)]
    assert [x['is_spare'] for x in parts['lines']] == [False, True, False, False, False, False, False]
    assert [x['raw_type'] for x in parts['lines'][2:4]] == ['part', 'minifigure']


@pytest.mark.parametrize('file_format', ['ldr', 'mpd', 'io'])
def test_read_parts_of_a_model_file(db, file_format):
    text = FIXTURE_MPD.read_bytes()
    content = _io(text) if file_format == 'io' else text
    parts = custom_items.read_parts(db, content, f'fixture.{file_format}')
    assert parts['format'] == file_format
    assert [(x['position'], x['raw_provider'], x['raw_no'], x['raw_color'], x['quantity'], x['state']) for x in parts['lines']] == [
        (0, 'ldraw', 'bwt-box.dat', '2', 2, 'matched'), (1, 'ldraw', 'bwt-box.dat', '4', 3, 'matched'),
        (2, 'ldraw', 'bwt-combo.dat', '1', 1, 'unmatched'), (3, 'ldraw', 'bwt-wedge.dat', '1', 2, 'matched')]
    assert all(set(line) == set(LINE_KEYS) and line['raw_type'] is None and line['raw_name'] is None for line in parts['lines'])


def test_the_digest_is_over_the_lines_as_read(db):
    content = _csv('2456x,,4,3,False')
    before = custom_items.read_parts(db, content, 'a.csv')
    assert custom_items.read_parts(db, content, 'b.csv')['digest'] == before['digest']
    assert custom_items.read_parts(db, _csv('2456x,,4,4,False'), 'a.csv')['digest'] != before['digest']
    _link(db, '3001', 'part', '2456x')
    after = custom_items.read_parts(db, content, 'a.csv')
    assert (before['lines'][0]['state'], after['lines'][0]['state']) == ('unmatched', 'inferred')
    assert after['digest'] == before['digest']


def test_a_number_with_several_items_is_unmatched(db):
    _link(db, '3001', 'part', 'shared')
    _link(db, '3023', 'part', 'shared')
    parts = custom_items.read_parts(db, _csv('shared,,4,1,False'), 'a.csv')
    assert _found(parts) == [('shared', 'unmatched', None, None, 1)]


def test_a_bricklink_number_of_several_parts_offers_the_one_with_the_same_number(db, bricklink, monkeypatch):
    brick, plate = _item(db, '3001'), _item(db, '3023')

    def several(*args, **kwargs):
        raise adding.AmbiguousIdentity('several parts', [brick, plate])

    monkeypatch.setattr(adding.identity, 'resolve_inverse', several)
    parts = custom_items.read_parts(db, _xml(_xml_item('P', '3001', 5, 2), _xml_item('P', 'shared', 5, 1)), 'a.xml')
    assert _found(parts) == [('3001', 'inferred', brick, _colour(db, '4'), 2), ('shared', 'unmatched', None, None, 1)]
    confirmed = custom_items.apply_choices(parts, [dict(position=0, answer='confirm')])
    assert [x['state'] for x in confirmed['lines']] == ['matched', 'unmatched']


def test_a_link_the_user_removed_is_not_the_parts_own_number(db):
    brick = _item(db, '3001')
    path = next(row[2] for row in db.execute('PRAGMA database_list') if row[1] == 'catalogue')         # read-only for the app
    with closing(sqlite3.connect(path)) as catalogue, catalogue:
        catalogue.execute('''INSERT INTO item_link(item_id, provider, provider_kind, provider_key, status, method, origin, evidence_digest, build_id)
                             VALUES(?, 'bricklink', 'P', 'old-3001', 'matched', 'external_ids', 'shipped', 'x', (SELECT max(id) FROM build))''', (brick,))
    assert custom_items._own_number(db, 'bricklink', 'part', 'old-3001', brick)
    with transaction(db):
        items.ensure(db, brick)                                             # in the collection now, where the link is not
        db.execute("DELETE FROM main.item_link WHERE provider_key='old-3001'")
    assert not custom_items._own_number(db, 'bricklink', 'part', 'old-3001', brick)


def test_an_inferred_ldraw_line_keeps_its_match_and_is_not_on_the_copy(db, world):  # noqa: F811
    library = Path(ldraw_library.current(Paths(world.tmp))['dir'])
    source = next(library.rglob('bwt-box.dat'))
    (source.parent / '3001p01.dat').write_bytes(source.read_bytes())          # a print of a part the catalogue has
    parts = custom_items.chosen_parts(db, _ldraw(('3001p01.dat', 4), ('bwt-box.dat', 4)), 'print.ldr')
    [line] = [x for x in parts['lines'] if x['raw_no'] == '3001p01.dat']
    assert (line['state'], line['item_id'], line['color_id']) == ('inferred', _item(db, '3001'), _colour(db, '4'))
    made = _create(db, parts=parts)
    assert [row[0] for row in _set_lines(db, made['copy_id'])] == [_item(db, 'bwt-box')]
    [version] = _versions(db, made['item_id'])
    assert _stored(db, version['id'])[line['position']]['state'] == 'inferred'


def test_a_spare_line_gives_a_spare_part(db):
    made = _create(db, parts=custom_items.chosen_parts(db, _csv('3023,,4,2,False', '3023,,4,1,Yes'), 'a.csv'))
    plate, red = _item(db, '3023'), _colour(db, '4')
    assert _set_lines(db, made['copy_id']) == [(plate, red, 0, 2), (plate, red, 1, 1)]


@pytest.mark.parametrize('content, name, message', [
    (b'<inventory><lot></lot></inventory>', 'owl.xml', custom_items.BAD_FILE),
    (b'SetID,Number,Variant\n1,6081,1\n', 'sets.csv', custom_items.BAD_FILE),
    (b'part_num\n3023\n', 'a.txt', custom_items.BAD_FILE),
    (b'part_num\n3023\n', '', custom_items.BAD_FILE),
    (b'part_num\n3023\n', None, custom_items.BAD_FILE),
    (b'<INVENTORY><ITEM>', 'broken.xml', custom_items.BAD_FILE),
    (b'\xff\xfe\xfd', 'bad.csv', custom_items.BAD_FILE),
    (b'x' * (model_parts.MAX_MODEL_BYTES + 1), 'big.csv', 'The file is larger than 5 MB.'),
    (b'<INVENTORY></INVENTORY>', 'none.xml', custom_items.NO_PARTS),
    (b'part_num,quantity\n', 'none.csv', custom_items.NO_PARTS),
    (b'0 Castle\n', 'none.ldr', custom_items.NO_PARTS),
    (_set_flag_bit(_io(b'1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n')), 'locked.io', io_file.LOCKED),
])
def test_a_refused_file_changes_nothing(db, content, name, message):
    before = _state(db)
    with pytest.raises(ValueError) as refused:
        custom_items.read_parts(db, content, name)
    assert str(refused.value) == message
    assert _state(db) == before


def test_a_model_needs_the_parts_library_and_a_csv_does_not(db, monkeypatch):
    monkeypatch.setattr(ldraw_library, 'current', lambda _paths: None)
    before = _state(db)
    with pytest.raises(errors.PartsLibraryMissing):
        custom_items.read_parts(db, _ldraw(('bwt-box.dat', 4)), 'a.ldr')
    assert custom_items.read_parts(db, _csv('3023,,4,1,False'), 'a.csv')['lines'][0]['state'] == 'matched'
    assert _state(db) == before


def test_preview_groups_the_lines_and_writes_nothing(db):
    _link(db, '3001', 'part', '2456x')
    before = _state(db)
    shown = custom_items.preview(db, _csv(*ROWS), 'harbour.csv')
    assert _state(db) == before
    assert (shown['format'], shown['file_name']) == ('rebrickable_csv', 'harbour.csv')
    groups = ('matched', 'to_confirm', 'not_matched')
    totals = {g: dict(lines=shown[g]['lines'], parts=shown[g]['parts']) for g in groups}
    assert totals == dict(matched=dict(lines=3, parts=5), to_confirm=dict(lines=1, parts=3), not_matched=dict(lines=3, parts=7))
    assert totals == custom_items.counts(custom_items.read_parts(db, _csv(*ROWS), 'harbour.csv'))
    assert [[e['position'] for e in shown[g]['entries']] for g in groups] == [[0, 1, 3], [2], [4, 5, 6]]
    [entry] = shown['to_confirm']['entries']
    assert (entry['raw_number'], entry['raw_color'], entry['raw_name'], entry['quantity'], entry['is_spare']) == (
        '2456x', '4', None, 3, False)
    assert (entry['item']['id'], entry['item']['kind'], entry['item']['color']) == (
        _item(db, '3001'), 'part', dict(id=_colour(db, '4'), name='Red'))
    assert set(entry['item']) == {'id', 'kind', 'number', 'name', 'color'}
    assert all(e['item'] is None for e in shown['not_matched']['entries'])


@pytest.mark.parametrize('answer, state', [('confirm', 'matched'), ('refuse', 'unmatched')])
def test_chosen_parts_takes_the_answers(db, answer, state):
    _link(db, '3001', 'part', '2456x')
    content = _csv('2456x,,4,3,False')
    digest = custom_items.preview(db, content, 'a.csv')['digest']
    parts = custom_items.chosen_parts(db, content, 'a.csv', choices=[{'position': 0, 'answer': answer}], digest=digest)
    assert parts['lines'][0]['state'] == state


def test_chosen_parts_refuses_a_changed_file(db):
    digest = custom_items.preview(db, _csv('3023,,4,1,False'), 'a.csv')['digest']
    with pytest.raises(errors.Conflict) as refused:
        custom_items.chosen_parts(db, _csv('3023,,4,2,False'), 'a.csv', digest=digest)
    assert str(refused.value) == 'The file changed since the preview. Check the preview again.'


def test_one_undo_takes_back_a_create_from_a_file(db):
    made = _create(db, parts=custom_items.chosen_parts(db, _csv('3023,,4,2,False', ',fig-000001,,1,'), 'a.csv'))
    [version] = _versions(db, made['item_id'])
    lines, copied = _stored(db, version['id']), _all_lines(db, made['copy_id'])
    _undo(db, made['event_id'])
    assert _copy(db, made['copy_id'])['archived_at'] is not None
    assert store.taken_back(db, made['item_id'])
    collection.restore(db, 'copy', made['copy_id'])
    assert _copy(db, made['copy_id'])['archived_at'] is None
    assert not store.taken_back(db, made['item_id'])
    assert (_stored(db, version['id']), _all_lines(db, made['copy_id'])) == (lines, copied)


@pytest.mark.parametrize('bricklink_on', [False, True])
def test_copies_through_add_have_the_version_and_lines(db, monkeypatch, bricklink_on):
    made = _create(db, parts=_mixed(db))
    if bricklink_on:                                                    # a key and the BrickLink preference
        monkeypatch.setattr(jobs, '_configured', lambda *args, **kwargs: True)
        monkeypatch.setattr(copies, 'part_list_preference', lambda *args, **kwargs: {'source': 'bricklink', 'version': None})
    queued = _count(db, 'job')
    with transaction(db):
        second, waiting = adding._add_copy(db, dict(item_id=made['item_id'], condition='new', completeness='', note=None), 'app', None)
    assert (waiting, _count(db, 'job')) == (None, queued)
    proposal = adding.resolve(db, [dict(item_id=made['item_id'], quantity=1)], 'owned')['items']
    rows = adding.validate_edits(db, proposal, [dict(condition='new', decision='another')])
    [receipt] = adding.confirm(db, rows, batch='bought', via='app')
    [third] = receipt['copies']
    assert receipt['pending'] == []
    for copy_id in (second, third):
        copy = _copy(db, copy_id)
        assert (copy['custom_version_id'], copy['inventory_source'], copy['pending_job_id']) == (
            _copy(db, made['copy_id'])['custom_version_id'], 'none', None)
        assert _all_lines(db, copy_id) == _all_lines(db, made['copy_id'])


def test_file_rows_marks_only_a_spare_row():
    plain = adding.file_rows(b'part_num,color_id,quantity\n3023,4,1\n', 'a.csv', 'part')
    assert [set(row) for row in plain] == [{'kind', 'number', 'quantity', 'rb_color'}]
    spare = adding.file_rows(_csv('3023,,4,1,False', '3023,,4,1,T'), 'a.csv', 'part')
    assert [row.get('is_spare') for row in spare] == [None, True]


def test_found_parts_make_a_copy_of_a_set_of_figures_without_a_list(db):
    figure = _item(db, 'fig-000002')
    made = _create(db, parts=_parts(_line(0, (figure, NO_COLOUR), 2)))
    with transaction(db):
        found = found_copy.make_copy_in(db, made['item_id'], [], via='app')
    rows = db.execute('SELECT item_id, quantity, missing FROM main.copy_figure WHERE copy_id=?', (found['copy_id'],)).fetchall()
    assert [tuple(row) for row in rows] == [(figure, 2, 2)]


# ---------- API, MCP and command line ----------

PREVIEW = URL + '/preview'
COUNTS = dict(matched=dict(lines=3, parts=5), to_confirm=dict(lines=1, parts=3), not_matched=dict(lines=3, parts=7))      # of ROWS
CONFIRM = [{'position': 2, 'answer': 'confirm'}]                        # the inferred line of ROWS, once 2456x is linked


def _upload(content, name='harbour.csv'):
    return io.BytesIO(content), name


def _preview(client, key=None, **fields):
    headers = {'Idempotency-Key': key} if key else {}
    return client.post(PREVIEW, data=fields, content_type='multipart/form-data', headers=headers)


def test_api_preview_gives_three_groups_and_writes_nothing(client, db):
    _link(db, '3001', 'part', '2456x')
    before = _state(db)
    for key in (None, 'one', 'one'):
        response = _preview(client, key=key, parts_file=_upload(_csv(*ROWS)))
        assert response.status_code == 200, response.get_json()
        shown = response.get_json()['data']
        assert {g: dict(lines=shown[g]['lines'], parts=shown[g]['parts']) for g in COUNTS} == COUNTS
    assert _state(db) == before


@pytest.mark.parametrize('name, message', [(None, None), ('parts.txt', custom_items.BAD_FILE)])
def test_api_preview_refuses(client, db, name, message):
    before = _state(db)
    response = _preview(client, **({} if name is None else {'parts_file': _upload(_csv(*ROWS), name)}))
    assert response.status_code == 422, response.get_json()
    if message:
        assert response.get_json()['detail'] == message
    assert _state(db) == before


def test_api_preview_needs_the_write_scope():
    assert api2.scope_of(f'{api2.NAME}.post_custom_sets_preview', 'POST') == 'write'


@pytest.mark.parametrize('path, megabytes', [(PREVIEW, 5), (URL, 45)])
def test_the_size_limit_of_a_custom_set_upload(path, megabytes):
    with Flask(__name__).test_request_context(path, method='POST', content_type='multipart/form-data; boundary=x'):
        assert limits.body_limit() == megabytes * limits.MB + limits.FRAMING


def test_api_create_from_a_file_and_undo(client, db):
    _link(db, '3001', 'part', '2456x')
    digest = _preview(client, parts_file=_upload(_csv(*ROWS))).get_json()['data']['digest']
    events = _changes(db)
    response = _post(client, name='Harbour', number='MOC-100', parts_file=_upload(_csv(*ROWS)), choices=json.dumps(CONFIRM),
                     parts_digest=digest)
    assert response.status_code == 201, response.get_json()
    made = response.get_json()['data']
    [version] = _versions(db, made['item_id'])
    assert (version['format'], version['file_name'], version['digest']) == ('rebrickable_csv', 'harbour.csv', digest)
    assert _stored(db, version['id'])[2]['state'] == 'matched'
    plate, brick, red = _item(db, '3023'), _item(db, '3001'), _colour(db, '4')
    assert _set_lines(db, made['copy_id']) == sorted([(plate, red, 0, 2), (plate, red, 1, 1), (brick, red, 0, 3)])
    assert _changes(db) == events + 1
    _undo(db, response.get_json()['event_id'])
    assert _copy(db, made['copy_id'])['archived_at'] is not None
    assert store.taken_back(db, made['item_id'])


@pytest.mark.parametrize('fields, with_file, status', [
    ({'parts_digest': 'other'}, True, 409),
    ({'choices': json.dumps(CONFIRM)}, False, 422),
    ({'choices': json.dumps(CONFIRM)}, True, 422),                       # the answers without the digest of their preview
    ({'parts_digest': 'other'}, False, 422),
    ({'choices': 'confirm all', 'parts_digest': 'same'}, True, 422),
    ({'choices': json.dumps([{'position': 0, 'answer': 'confirm'}]), 'parts_digest': 'same'}, True, 422),
    ({'choices': json.dumps(CONFIRM * 2), 'parts_digest': 'same'}, True, 422),
])
def test_api_create_from_a_file_refuses(client, db, fields, with_file, status):
    _link(db, '3001', 'part', '2456x')
    if fields.get('parts_digest') == 'other':                           # the digest of another file
        fields = dict(fields, parts_digest=custom_items.read_parts(db, _csv('3023,,4,9,False'), 'a.csv')['digest'])
    if fields.get('parts_digest') == 'same':
        fields = dict(fields, parts_digest=custom_items.read_parts(db, _csv(*ROWS), 'a.csv')['digest'])
    if with_file:
        fields = dict(fields, parts_file=_upload(_csv(*ROWS)))
    before = _state(db)
    response = _post(client, name='Harbour', number='MOC-100', **fields)
    assert response.status_code == status, response.get_json()
    assert _state(db) == before


def test_api_the_same_key_and_file_create_one_set(client, db):
    def send(content):
        return _post(client, key='one', name='Harbour', number='MOC-100', parts_file=_upload(content))

    first = send(_csv(*ROWS))
    assert first.status_code == 201, first.get_json()
    again = send(_csv(*ROWS))
    assert (again.status_code, again.get_json()['idempotent_replay']) == (201, True)
    assert again.get_json()['data'] == first.get_json()['data']
    other = send(_csv('3023,,4,1,False'))
    assert (other.status_code, other.get_json()['code']) == (409, 'idempotency_conflict')
    assert _count(db, 'custom_item') == 1


def test_mcp_previews_and_adds_a_set_from_a_text_file(mcp, db):
    _link(db, '3001', 'part', '2456x')
    file = {'name': 'harbour.csv', 'text': _csv(*ROWS).decode()}
    shown = mcp.call_tool('preview_custom_set_parts', {'parts_file': file})
    assert not shown.is_error, shown.content[0].text
    digest = json.loads(shown.content[0].text)['data']['digest']
    result = mcp.call_tool('add_custom_set', {'name': 'Harbour', 'own_design': True, 'parts_file': file, 'choices': CONFIRM,
                                              'parts_digest': digest})
    assert not result.is_error, result.content[0].text
    [version] = _versions(db, json.loads(result.content[0].text)['data']['item_id'])
    assert (version['file_name'], _stored(db, version['id'])[2]['state']) == ('harbour.csv', 'matched')


@pytest.mark.parametrize('field', ['name', 'text'])
def test_mcp_refuses_a_lone_surrogate_in_a_file(mcp, db, field):
    file = {'name': 'a.csv', 'text': 'part_num\n', field: 'a\ud800.csv'}
    before = _state(db)
    result = mcp.call_tool('preview_custom_set_parts', {'parts_file': file})
    assert result.is_error and json.loads(result.content[0].text)['code'] == 'validation_failed'
    assert _state(db) == before


def test_the_http_client_sends_a_file_part(monkeypatch):
    calls = []

    def request(method, url, **kwargs):
        calls.append(kwargs)
        response = requests.Response()
        response.status_code = 200
        response._content = b'{"data": {"scopes": ["write"]}}'
        return response

    monkeypatch.setattr(requests, 'request', request)
    adapter = Adapter(HTTPClient('http://127.0.0.1:9/api/v2', 'synthetic'), allow_write=True)
    adapter.call_tool('add_custom_set', {'name': 'Harbour', 'parts_file': {'name': 'a.csv', 'text': 'part_num\n'}, 'choices': CONFIRM})
    sent = dict(calls[-1]['files'])
    assert sent['parts_file'] == ('a.csv', b'part_num\n')
    assert sent['name'] == (None, 'Harbour')
    assert (sent['choices'][0], json.loads(sent['choices'][1])) == (None, CONFIRM)
    assert 'data' not in calls[-1] and 'json' not in calls[-1]


def _cli(db, monkeypatch, *arguments):
    path = Path(next(row[2] for row in db.execute('PRAGMA database_list') if row[1] == 'main'))
    monkeypatch.setattr(admin_ops, 'brickwork_path', lambda: path)
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    return main(['custom-set', 'add', 'Harbour', '--number', 'MOC-100', *arguments])


def test_the_command_line_takes_a_parts_file_and_confirms_nothing(db, monkeypatch, capsys, tmp_path):
    _link(db, '3001', 'part', '2456x')
    file = tmp_path / 'harbour.csv'
    file.write_bytes(_csv(*ROWS))
    assert _cli(db, monkeypatch, '--parts', str(file), '--json') == 0
    made = json.loads(capsys.readouterr().out)
    assert made['parts'] == COUNTS
    [version] = _versions(db, made['item_id'])
    assert _stored(db, version['id'])[2]['state'] == 'inferred'
    assert _item(db, '3001') not in [line[0] for line in _set_lines(db, made['copy_id'])]


def test_the_command_line_refuses_a_file_it_cannot_open(db, monkeypatch, capsys, tmp_path):
    before = _state(db)
    assert _cli(db, monkeypatch, '--parts', str(tmp_path / 'missing.csv')) == 1
    [line] = capsys.readouterr().err.strip().splitlines()
    assert 'Cannot open the file' in line
    assert _state(db) == before


def _jpeg():
    buffer = io.BytesIO()
    Image.new('RGB', (8, 8), 'red').save(buffer, 'JPEG')
    return buffer.getvalue()


def _media_files(db):
    path = Path(next(row[2] for row in db.execute('PRAGMA database_list') if row[1] == 'main'))
    return sorted(p for p in (media.root_for(path) / 'data').rglob('*') if p.is_file())


def test_the_command_line_takes_a_photo_and_instructions_under_one_event(db, monkeypatch, capsys, tmp_path):
    photo, booklet = tmp_path / 'harbour.jpg', tmp_path / 'harbour.pdf'
    photo.write_bytes(_jpeg())
    booklet.write_bytes(b'%PDF-1.4\n%%EOF\n')
    events = _count(db, 'event')
    assert _cli(db, monkeypatch, '--photo', str(photo), '--instructions', str(booklet), '--json') == 0
    made = json.loads(capsys.readouterr().out)
    [picture] = db.execute('SELECT * FROM main.photo').fetchall()
    assert (picture['item_id'], picture['copy_id']) == (made['item_id'], None)
    [pdf] = db.execute('SELECT * FROM main.instruction_file').fetchall()
    assert pdf['item_id'] == made['item_id']
    assert _count(db, 'event') == events + 1
    event = db.execute('SELECT new_value FROM main.event WHERE id=?', (made['event_id'],)).fetchone()
    assert {'photo', 'instruction_file'} <= {entry['table'] for entry in json.loads(event['new_value'])}


@pytest.mark.parametrize('option, name, content, message', [
    ('--photo', 'missing.jpg', None, 'Cannot open the file'),
    ('--instructions', 'missing.pdf', None, 'Cannot open the file'),
    ('--instructions', 'notes.txt', b'not a PDF', ''),
])
def test_the_command_line_refuses_a_wrong_photo_or_pdf(db, monkeypatch, capsys, tmp_path, option, name, content, message):
    file = tmp_path / name
    if content is not None:
        file.write_bytes(content)
    before, files = _state(db), _media_files(db)
    assert _cli(db, monkeypatch, option, str(file)) == 1
    [line] = capsys.readouterr().err.strip().splitlines()
    assert line.startswith('Web error: ') and message in line
    assert (_state(db), _media_files(db)) == (before, files)


def test_a_bought_wish_becomes_a_copy_with_the_version_and_lines(db, monkeypatch):
    made = _create(db, parts=_mixed(db))
    monkeypatch.setattr(jobs, '_configured', lambda *args, **kwargs: True)              # a BrickLink key
    with transaction(db):
        copies.set_prefer_bricklink_in(db, True, via='app')                             # and the setting on
    proposal = adding.resolve(db, [dict(item_id=made['item_id'], quantity=1)], 'wishlist')['items']
    adding.confirm(db, adding.validate_edits(db, proposal, [dict(condition='new', decision='another')]), batch='wished', via='app')
    [wish] = db.execute('SELECT id FROM main.wish WHERE item_id=? AND archived_at IS NULL', (made['item_id'],)).fetchall()
    app = Flask(__name__)
    app.before_request(lambda: setattr(g, 'api_identity', {'name': 'test'}))
    monkeypatch.setattr(writes, 'database', lambda: db)
    monkeypatch.setattr(writes, 'wake_worker', lambda: None)
    app.add_url_rule('/api/v2/wishes/<id>/to-owned', view_func=write_collection.post_wishes_by_id_to_owned, methods=['POST'])
    response = app.test_client().post(f"/api/v2/wishes/{wish['id']}/to-owned", json={'condition': 'new'}, headers={'Idempotency-Key': 'bought'})
    assert response.status_code == 200, response.get_json()
    [copy_id] = response.get_json()['data']['ids']
    assert copy_id != made['copy_id']
    copy = _copy(db, copy_id)
    assert (copy['custom_version_id'], copy['inventory_source'], copy['pending_job_id']) == (_copy(db, made['copy_id'])['custom_version_id'], 'none', None)
    assert _all_lines(db, copy_id) == _all_lines(db, made['copy_id'])
    assert db.execute('SELECT 1 FROM main.job WHERE item_id=?', (made['item_id'],)).fetchone() is None      # its parts may have jobs, the set has none
