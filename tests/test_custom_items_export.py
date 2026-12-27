"""#1878 (piece B): custom sets in the own export file, and what its import needs from the store. Invented data."""
import hashlib
import io
import json
from types import SimpleNamespace
import zipfile

from PIL import Image
import pytest

from brickwork.core import add as adding
from brickwork.core import custom_version, errors, own_export
from brickwork.core.transaction import transaction
from brickwork.store4 import copies
from brickwork.store4 import custom_items as store
from brickwork.store4.errors import Store4Error
from tests.test_custom_items_import import (AS, NO_COLOUR, _all_lines, _cli, _copy, _create, _item, _line, _media_files,  # noqa: F401
                                            _mixed, _part, _parts, _stored, _undo, _versions, db)
from tests.test_model_parts import world  # noqa: F401
from tests.test_own_export import add_own_model

STAMP = '2020-02-02T00:00:00.000Z'
OTHER_SET = 'This parts list belongs to another set'
REFUSED_EXPORT = 'Export contains credential material'


def _members(db, sections=None):
    """`{member name: text}` of a built export."""
    built = own_export.build(db, sections=sections)
    with zipfile.ZipFile(io.BytesIO(built['content'])) as zf:
        return {name: zf.read(name).decode('utf-8') for name in zf.namelist()}


def _rows(members, table):
    return [json.loads(line) for line in members[f'data/{table}.jsonl'].splitlines()]


def _change(db, item_id, **values):
    with transaction(db):
        store.change(db, item_id, values, STAMP)


def _version(db, item_id, *lines, digest='second-digest', **more):
    with transaction(db):
        return store.add_version(db, item_id, dict(_parts(*lines), digest=digest), STAMP, **more)


def _wish(db, item_id):
    proposal = adding.resolve(db, [dict(item_id=item_id, quantity=1)], 'wishlist')['items']
    adding.confirm(db, adding.validate_edits(db, proposal, [dict(condition='new', decision='another')]), batch=f'wish-{item_id}', via='app')


def _own_model(db, copy_id):
    def sql(statement, values):
        with transaction(db):
            db.execute(statement, values)

    add_own_model(SimpleNamespace(db=db, sql=sql), copy_id, f'own-{copy_id}')


def _item_ref(db, item_id):
    row = db.execute('SELECT * FROM main.item WHERE id=?', (item_id,)).fetchone()
    return {'provider': row['born_provider'], 'namespace': row['born_namespace'], 'key': row['born_key'],
            'local': row['origin'] == 'local', 'kind': row['kind'], 'name': row['name']}


def _color_ref(db, color_id):
    row = db.execute('SELECT * FROM main.color WHERE id=?', (color_id,)).fetchone()
    return {'provider': row['born_provider'], 'key': row['born_key'], 'name': row['name']}


def _expected_line(db, line):
    matched = line['state'] != 'unmatched'
    return {**{k: line[k] for k in ('position', 'raw_provider', 'raw_type', 'raw_no', 'raw_color', 'raw_name', 'quantity', 'state')},
            'is_spare': bool(line['is_spare']),
            'item': _item_ref(db, line['item_id']) if matched else None,
            'color': _color_ref(db, line['color_id']) if matched else None}


def _expected_set(db, item_id, name, versions):
    row = db.execute('SELECT * FROM main.custom_item WHERE item_id=?', (item_id,)).fetchone()
    return {'number': row['number'], 'name': name, 'is_own': bool(row['is_own']), 'designer': row['designer'], 'link': row['link'],
            'licence': row['licence'], 'created_at': row['created_at'], 'versions': versions}


def _expected_version(db, version, seq, is_latest, parts):
    return {'seq': seq, 'is_latest': is_latest, 'made_from': version['made_from'], 'format': version['format'],
            'file_name': version['file_name'], 'digest': version['digest'], 'created_at': version['created_at'],
            'lines': [_expected_line(db, line) for line in parts['lines']]}


def test_the_member_holds_every_live_set_with_its_versions_and_lines(db):
    first = _mixed(db)
    made = _create(db, parts=first)
    _change(db, made['item_id'], designer='A. Builder', link='https://example.invalid/harbour', licence='CC BY 4.0')
    second = dict(_parts(_line(0, _part(db, '3023'), 7)), digest='second-digest')
    _version(db, made['item_id'], *second['lines'], made_from='edit')
    bare = _create(db, name='Atoll', number='moc-050')                      # before MOC-100 only without regard to case
    old, new = _versions(db, made['item_id'])
    members = _members(db)
    assert _rows(members, 'custom_set') == [
        _expected_set(db, bare['item_id'], 'Atoll', []),
        _expected_set(db, made['item_id'], 'Harbour', [_expected_version(db, old, 1, False, first),
                                                        _expected_version(db, new, 2, True, second)]),
    ]
    manifest = json.loads(members['manifest.json'])
    assert manifest['counts']['custom_set'] == 2 and manifest['format_version'] == 1
    names = list(members)
    assert names.index('data/custom_set.jsonl') == names.index('data/copy.jsonl') - 1


def test_the_references_of_a_custom_set_carry_its_number(db):
    made = _create(db, parts=_mixed(db))
    _wish(db, made['item_id'])
    _own_model(db, made['copy_id'])
    members = _members(db)
    found = {}
    for table in ('copy', 'wish', 'set_model'):
        [found[table]] = [row for row in _rows(members, table) if row['item']['name'] == 'Harbour']     # the world has rows of its own
        assert found[table]['item'] == {**_item_ref(db, made['item_id']), 'custom_number': 'MOC-100'}, table
    assert all('custom_number' not in line['item'] for line in found['copy']['lines']['parts'])


def test_a_copy_names_its_version_by_seq(db):
    made = _create(db, parts=_mixed(db))
    _version(db, made['item_id'], _line(0, _part(db, '3023'), 7))
    newer = copies.create_copy(db, made['item_id'], None, via='app')['copy']['id']
    none = copies.create_copy(db, made['item_id'], {'custom_version': None}, via='app')['copy']['id']
    ordinary = copies.create_copy(db, _item(db, '6081-1'), {'source': 'rebrickable', 'version': 1}, via='app')['copy']['id']
    rows = {row['id']: row for row in _rows(_members(db), 'copy')}
    assert [rows[i]['custom_version'] for i in (made['copy_id'], newer, none)] == [1, 2, None]
    assert 'custom_version' not in rows[ordinary]


def test_all_versions_are_there_after_the_undo_of_the_newest(db):
    made = _create(db, parts=_mixed(db))
    [first] = _versions(db, made['item_id'])
    parts = dict(_parts(_line(0, _part(db, '3023'), 7)), digest='second-digest')
    done = custom_version.import_version(db, made['item_id'], parts, base_version_id=first['id'], **AS)
    _undo(db, done['event_id'])
    [row] = _rows(_members(db), 'custom_set')
    assert [(v['seq'], v['is_latest'], v['digest']) for v in row['versions']] == [
        (1, True, 'invented-digest'), (2, False, 'second-digest')]


def test_without_a_live_custom_set_the_file_is_as_before(db):
    ordinary = copies.create_copy(db, _item(db, '6081-1'), {'source': 'rebrickable', 'version': 1}, via='app')['copy']['id']
    _wish(db, _item(db, '6081-1'))
    _own_model(db, ordinary)
    removed = _create(db, parts=_mixed(db))
    _undo(db, removed['event_id'])
    _own_model(db, removed['copy_id'])                                      # still names the removed set
    members = _members(db)
    assert len(_rows(members, 'set_model')) == 2
    assert 'data/custom_set.jsonl' not in members
    assert 'custom_set' not in json.loads(members['manifest.json'])['counts']
    assert not any(key in text for text in members.values() for key in ('custom_number', 'custom_version'))


def test_no_file_of_a_photo_or_pdf_is_named(db, monkeypatch, capsys, tmp_path):
    photo, booklet = tmp_path / 'harbour.jpg', tmp_path / 'harbour.pdf'
    buffer = io.BytesIO()
    Image.new('RGB', (8, 8), 'red').save(buffer, 'JPEG')
    photo.write_bytes(buffer.getvalue())
    booklet.write_bytes(b'%PDF-1.4\n%%EOF\n')
    before = set(_media_files(db))
    assert _cli(db, monkeypatch, '--photo', str(photo), '--instructions', str(booklet), '--json') == 0
    added = set(_media_files(db)) - before
    assert added
    hidden = {'harbour.jpg', 'harbour.pdf'}
    for path in added:
        hidden |= {path.name, hashlib.sha256(path.read_bytes()).hexdigest()}
    for content in (photo.read_bytes(), booklet.read_bytes()):
        hidden.add(hashlib.sha256(content).hexdigest())
    for table in ('photo', 'instruction_file'):
        rows = [dict(r) for r in db.execute(f'SELECT * FROM main.{table}')]
        assert rows, table
        hidden |= {value for row in rows for key, value in row.items()
                   if isinstance(value, str) and ('.' in value or '/' in value or len(value) >= 32)
                   and any(w in key for w in ('path', 'file', 'sha', 'hash', 'checksum', 'digest'))}
    members = _members(db)
    assert 'data/custom_set.jsonl' in members
    assert [(name, value) for name, text in members.items() for value in hidden if value in text] == []


def test_a_secret_in_the_designer_refuses_the_export(db, monkeypatch):
    secret = ''.join(('synthetic', '-export-', 'value-1878'))  # built at runtime: a literal trips gitleaks
    monkeypatch.setenv('BW_REBRICKABLE_API_KEY', secret)
    made = _create(db)
    _change(db, made['item_id'], designer=f'by {secret}')
    with pytest.raises(errors.Conflict, match=REFUSED_EXPORT):
        own_export.build(db, sections=['collection'])


def _secret(monkeypatch, value):
    """The export's only known secret. Set here, not in the environment: `known_secrets` passes over a value as short as `hand`."""
    monkeypatch.setattr(own_export, 'known_secrets', lambda _db: [value])


def test_a_secret_that_is_a_raw_provider_does_not_refuse_but_one_in_a_raw_name_does(db, monkeypatch):
    name = ''.join(('synthetic', '-line-', 'value-1878'))
    line = dict(_line(0, _part(db, '3023'), 2), raw_provider='hand', raw_name=name)
    _create(db, parts=_parts(line))
    _secret(monkeypatch, 'hand')
    [row] = _rows(_members(db, ['collection']), 'custom_set')
    assert row['versions'][0]['lines'][0]['raw_provider'] == 'hand'
    _secret(monkeypatch, name)
    with pytest.raises(errors.Conflict, match=REFUSED_EXPORT):
        own_export.build(db, sections=['collection'])


@pytest.mark.parametrize('value', ['unmatched', 'rebrickable_csv', 'edit'])
def test_a_secret_that_is_a_listed_value_does_not_refuse(db, monkeypatch, value):
    made = _create(db)
    with transaction(db):
        store.add_version(db, made['item_id'], dict(_parts(_line(0, None, 1, state='unmatched')), format='rebrickable_csv'), STAMP,
                          made_from='edit')
    _secret(monkeypatch, value)
    assert 'data/custom_set.jsonl' in _members(db, ['collection'])


# ---------- the store ----------

def _marks(db, item_id):
    return [(v['seq'], v['is_latest'], v['created_at']) for v in _versions(db, item_id)]


def test_a_given_version_keeps_its_seq_mark_and_date_and_leaves_the_others(db):
    made = _create(db, parts=_mixed(db))
    [first] = _versions(db, made['item_id'])
    _version(db, made['item_id'], _line(0, _part(db, '3023'), 7), given=dict(seq=5, is_latest=False))
    assert _marks(db, made['item_id']) == [(1, 1, first['created_at']), (5, 0, STAMP)]
    bare = _create(db, name='Atoll', number='MOC-200')
    _version(db, bare['item_id'], _line(0, _part(db, '3023'), 7), given=dict(seq=3, is_latest=True))
    assert _marks(db, bare['item_id']) == [(3, 1, STAMP)]


@pytest.mark.parametrize('given, created', [('2019-01-01T00:00:00.000Z', '2019-01-01T00:00:00.000Z'), (None, STAMP)])
def test_create_takes_the_date_of_the_file(db, given, created):
    with transaction(db):
        item_id = store.create(db, name='Harbour', number='MOC-100', is_own=True, designer=None, link=None, licence=None, stamp=STAMP,
                               created_at=given)
    row = db.execute('SELECT created_at, updated_at FROM main.custom_item WHERE item_id=?', (item_id,)).fetchone()
    assert tuple(row) == (created, STAMP)


def _expected_lines(db):
    """What the matched lines of `_mixed` hold."""
    plate, figure = _part(db, '3023'), _item(db, 'fig-000001')
    return {(*plate, 0): 5, (*plate, 1): 1}, {figure: 2}


def test_version_of_and_version_lines_read_one_version(db):
    made = _create(db, parts=_mixed(db))
    other = _create(db, name='Atoll', number='MOC-200')
    newer = _version(db, made['item_id'], _line(0, _part(db, '3023'), 7))
    first = _versions(db, made['item_id'])[0]['id']
    assert store.version_of(db, made['item_id'], 1) == (first, 'invented-digest')
    assert store.version_of(db, made['item_id'], 2) == (newer, 'second-digest')
    assert store.version_of(db, made['item_id'], 3) is None
    assert store.version_of(db, other['item_id'], 1) is None
    assert store.version_lines(db, first) == _expected_lines(db)
    assert len(_stored(db, first)) == 6


def test_build_target_takes_the_named_version_or_none(db):
    made = _create(db, parts=_mixed(db))
    first = _versions(db, made['item_id'])[0]['id']
    newer = _version(db, made['item_id'], _line(0, _part(db, '3023'), 7))
    target = copies.build_target(db, made['item_id'], {'custom_version': first})
    parts, figures = _expected_lines(db)
    assert (target.custom_version_id, target.source, target.parts) == (first, 'none', parts)
    assert {f.item_id: f.quantity for f in target.figures} == figures
    assert copies.build_target(db, made['item_id'], None).custom_version_id == newer
    empty = copies.build_target(db, made['item_id'], {'custom_version': None})
    assert (empty.custom_version_id, empty.parts, empty.figures) == (None, {}, [])


def test_build_target_refuses_another_sets_version_and_any_other_choice(db):
    made = _create(db, parts=_mixed(db))
    other = _create(db, name='Atoll', number='MOC-200', parts=_parts(_line(0, (_item(db, 'fig-000001'), NO_COLOUR), 1)))
    theirs = _versions(db, other['item_id'])[0]['id']
    with pytest.raises(Store4Error) as refused:
        copies.build_target(db, made['item_id'], {'custom_version': theirs})
    assert str(refused.value) == OTHER_SET
    mine = _versions(db, made['item_id'])[0]['id']
    for wrong in (str(mine), True, [mine]):
        with pytest.raises(Store4Error) as refused:
            copies.build_target(db, made['item_id'], {'custom_version': wrong})
        assert str(refused.value) == OTHER_SET
    for choice in ({'source': 'rebrickable'}, {'custom_version': mine, 'source': 'rebrickable'}, {}, 5, True, ['custom_version']):
        with pytest.raises(copies.NoPartList) as refused:
            copies.build_target(db, made['item_id'], choice)
        assert str(refused.value) == store.REFUSED['choice']
    with pytest.raises(Store4Error, match='unknown part list source'):
        copies.build_target(db, _item(db, '6081-1'), {'custom_version': mine})


def test_add_copy_takes_the_version_of_the_row(db):
    made = _create(db, parts=_mixed(db))
    row = dict(item_id=made['item_id'], condition='new', completeness='', note=None)
    with transaction(db):
        without, _ = adding._add_copy(db, dict(row, custom_version=None), 'app', None)
        latest, _ = adding._add_copy(db, row, 'app', None)
    assert (_copy(db, without)['custom_version_id'], _all_lines(db, without)) == (None, [])
    assert _copy(db, latest)['custom_version_id'] == _versions(db, made['item_id'])[0]['id']
    assert _all_lines(db, latest) == _all_lines(db, made['copy_id'])
