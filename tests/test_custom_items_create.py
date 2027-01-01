"""#1871 (slice 4 of #13): creating, changing, removing and restoring a custom set, in the core."""
from contextlib import closing
import io
import json
from pathlib import Path
import socket

from flask import Flask, g, request
import pytest

from brickwork import api2
from brickwork.api2 import custom_sets, writes
from brickwork.core import add, admin, collection, custom_items, errors, own_models, undo
from brickwork.core.mcp import Adapter
from brickwork.core.mcp.client import InProcessClient
from brickwork.core.transaction import transaction
from brickwork.store4 import fetched
from brickwork.store4.connect import has_catalogue
from brickwork.web import admin_ops
from brickwork.web.cli import main
from tests.test_model_parts import world  # noqa: F401
from tests.test_own_model_store import _open_db

AS = {'via': 'app', 'actor': None}
CHANGED = 'Item changed · undo the later save first'
REMOVED = 'This custom set was removed. Restore its copy first.'


class Broken(Exception):
    """A failure made by a test."""


@pytest.fixture
def db(world):  # noqa: F811
    with closing(_open_db(world.tmp)) as connection:
        yield connection


def _create(db, name='Harbour', number='MOC-100', **more):
    return custom_items.add(db, name=name, number=number, **{**AS, **more})


def _undo(db, event_id):
    return undo.undo_event(db, event_id, **AS)


def _count(db, table):
    return db.execute(f'SELECT count(*) FROM main.{table}').fetchone()[0]


def _custom(db, item_id):
    return dict(db.execute('SELECT * FROM main.custom_item WHERE item_id=?', (item_id,)).fetchone())


def _copy(db, copy_id):
    return dict(db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone())


def _name(db, item_id):
    return db.execute('SELECT name FROM main.item WHERE id=?', (item_id,)).fetchone()[0]


def _live(db, made):
    return _custom(db, made['item_id'])['archived_at'] is None, _copy(db, made['copy_id'])['archived_at'] is None


def _state(db):
    return tuple(_count(db, table) for table in ('item', 'custom_item', 'copy', 'event'))


def _catalogue(db, born_key):
    """A catalogue of one set, in place of whatever the store has beside it."""
    if has_catalogue(db):
        db.execute('DETACH DATABASE catalogue')
    db.execute("ATTACH DATABASE ':memory:' AS catalogue")
    db.execute('CREATE TABLE catalogue.item(id INTEGER PRIMARY KEY, kind TEXT, born_key TEXT, retired_at TEXT)')
    db.execute("INSERT INTO catalogue.item(id, kind, born_key) VALUES(1, 'set', ?)", (born_key,))
    db.commit()


def test_create_makes_the_item_the_row_and_the_copy_under_one_event(db, monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError('no network here')

    monkeypatch.setattr(socket.socket, 'connect', no_network)
    events, jobs = _count(db, 'event'), _count(db, 'job')
    made = _create(db, designer=' Anna ', link='https://example.test/h', licence='CC BY 4.0', condition='used', note='shelf')
    item = db.execute('SELECT * FROM main.item WHERE id=?', (made['item_id'],)).fetchone()
    assert (item['kind'], item['kind_source'], item['born_key'], item['name']) == ('set', 'manual', None, 'Harbour')
    row = _custom(db, made['item_id'])
    assert (row['number'], row['is_own'], row['designer'], row['link'], row['licence']) == (
        'MOC-100', 0, 'Anna', 'https://example.test/h', 'CC BY 4.0')
    copy = _copy(db, made['copy_id'])
    assert (copy['inventory_source'], copy['custom_version_id'], copy['condition'], copy['note']) == ('none', None, 'used', 'shelf')
    assert _count(db, 'event') == events + 1
    assert _count(db, 'job') == jobs
    event = db.execute('SELECT entity_kind, entity_id, field FROM main.event WHERE id=?', (made['event_id'],)).fetchone()
    assert (event['entity_kind'], str(event['entity_id']), event['field']) == ('custom_set', str(made['item_id']), 'create')


def test_own_designs_get_consecutive_numbers_and_an_undone_number_is_not_given_again(db):
    first = _create(db, number=None, own_design=True)
    second = _create(db, number=None, own_design=True)
    assert [_custom(db, m['item_id'])['number'] for m in (first, second)] == ['BW-1', 'BW-2']
    _undo(db, second['event_id'])
    third = _create(db, number=None, own_design=True)
    assert _custom(db, third['item_id'])['number'] == 'BW-3'


def test_a_number_is_not_given_again_after_the_set_got_another_one(db):
    made = _create(db, number=None, own_design=True)
    custom_items.change(db, made['item_id'], number='MOC-9', **AS)
    second = _create(db, number=' ', own_design=True)                                # a field left blank
    assert _custom(db, second['item_id'])['number'] == 'BW-2'


def test_the_next_number_passes_over_a_taken_one(db):
    with transaction(db):
        item_id = fetched.create_local_item(db, kind='set', born_provider=None, born_namespace=None, born_key=None, name='Typed',
                                            kind_source='manual')
        fetched.add_item_link(db, item_id, provider='bricklink', provider_kind='S', provider_key='BW-1', status='to_check',
                              method='typed', origin='user')
    made = _create(db, number=None, own_design=True)
    assert _custom(db, made['item_id'])['number'] == 'BW-2'


def test_the_next_number_follows_a_long_one(db):
    _create(db, name='Longest', number='BW-' + '9' * 37)                             # must not end the numbering
    _create(db, number='BW-999999999')
    made = [_create(db, number=None, own_design=True) for _ in range(2)]
    assert [_custom(db, m['item_id'])['number'] for m in made] == ['BW-1000000000', 'BW-1000000001']


def test_no_number_needs_an_own_design(db):
    before = _state(db)
    with pytest.raises(errors.ValidationFailed) as refused:
        _create(db, number=None)
    assert str(refused.value) == 'Enter the number of the design.'
    assert _state(db) == before


@pytest.mark.parametrize('number', ['', '  ', 'x' * 41, 'a\x07b'])
def test_a_bad_number_is_refused(db, number):
    before = _state(db)
    with pytest.raises(errors.ValidationFailed) as refused:
        _create(db, number=number)
    assert str(refused.value) == 'Enter a number of up to 40 characters.'
    assert _state(db) == before


def test_a_number_of_a_custom_set_is_refused_in_any_case_of_letters(db):
    _create(db)
    before = _state(db)
    with pytest.raises(errors.Conflict) as refused:
        _create(db, name='Other', number='moc-100')
    assert str(refused.value) == 'You already have MOC-100, Harbour. To change its parts list, import a new version there.'
    assert _state(db) == before


@pytest.mark.parametrize('number', ['87654', '87654-1'])
def test_a_number_of_a_catalogue_set_is_refused(db, number):
    _catalogue(db, '87654-1')
    before = _state(db)
    with pytest.raises(errors.Conflict) as refused:
        _create(db, number=number)
    assert str(refused.value) == f'{number} is a set in the catalogue. Use a number that starts with MOC- or BW-.'
    assert _state(db) == before


def test_a_number_typed_for_an_unidentified_set_is_refused(db):
    with transaction(db):
        item_id = fetched.create_local_item(db, kind='set', born_provider=None, born_namespace=None, born_key=None, name='Typed',
                                            kind_source='manual')
        fetched.add_item_link(db, item_id, provider='bricklink', provider_kind='S', provider_key='Zz-Typed', status='to_check',
                              method='typed', origin='user')
    before = _state(db)
    with pytest.raises(errors.Conflict) as refused:
        _create(db, number='zz-typed')
    assert str(refused.value) == 'zz-typed is a set you already have. Use a number that starts with MOC- or BW-.'
    assert _state(db) == before


def test_a_failure_in_the_middle_leaves_no_row(db, monkeypatch):
    def broken(*args, **kwargs):
        raise Broken

    before = _state(db)
    with monkeypatch.context() as patched:
        patched.setattr(collection, 'receipt', broken)
        with pytest.raises(Broken):
            _create(db)
    assert _state(db) == before


def test_undo_of_create_archives_the_set_and_the_copy_and_keeps_the_item(db):
    made = _create(db)
    _undo(db, made['event_id'])
    assert _live(db, made) == (False, False)
    assert _name(db, made['item_id']) == 'Harbour'
    with pytest.raises(ValueError) as refused:
        collection.want(db, made['item_id'])
    assert str(refused.value) == REMOVED
    with pytest.raises(ValueError) as refused:
        add._identify(db, {'item_id': made['item_id']})
    assert str(refused.value) == REMOVED


def _second_copy(db, made):
    with transaction(db):
        db.execute("""INSERT INTO main.copy(id, item_id, inventory_source, created_at, updated_at)
                      VALUES('second-copy', ?, 'none', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')""", (made['item_id'],))


def _wish(db, made):
    collection.want(db, made['item_id'])


def _changed_copy(db, made):
    collection.save(db, 'copy', [made['copy_id']], {'note': 'changed'})


@pytest.mark.parametrize('later', [_second_copy, _wish, _changed_copy])
def test_undo_of_create_is_refused_after_later_use(db, later):
    made = _create(db)
    later(db, made)
    with pytest.raises(errors.UndoBlocked) as refused:
        _undo(db, made['event_id'])
    assert str(refused.value) == CHANGED
    assert _live(db, made) == (True, True)


def test_restoring_the_copy_brings_the_set_back_in_one_event_and_its_undo_takes_both(db):
    made = _create(db)
    _undo(db, made['event_id'])
    events = _count(db, 'event')
    restored = collection.restore(db, 'copy', made['copy_id'])
    assert _count(db, 'event') == events + 1
    assert _live(db, made) == (True, True)
    _undo(db, restored)
    assert _live(db, made) == (False, False)


@pytest.mark.parametrize('later', [_second_copy, _wish])
def test_undo_of_a_restore_is_refused_while_something_else_uses_the_set(db, later):
    made = _create(db)
    _undo(db, made['event_id'])
    restored = collection.restore(db, 'copy', made['copy_id'])
    later(db, made)
    with pytest.raises(errors.UndoBlocked) as refused:
        _undo(db, restored)
    assert str(refused.value) == CHANGED
    assert _live(db, made) == (True, True)


@pytest.mark.parametrize('table', ['wish', 'copy'])
def test_nothing_comes_back_to_a_removed_set(db, table):
    made = _create(db)
    if table == 'wish':
        _wish(db, made)
        row_id = db.execute('SELECT id FROM main.wish WHERE item_id=?', (made['item_id'],)).fetchone()[0]
    else:
        _second_copy(db, made)
        row_id = 'second-copy'
    archived = collection.save(db, table, [row_id], {}, archive=True)
    _undo(db, made['event_id'])
    before = _state(db)
    with pytest.raises(errors.UndoBlocked) as refused:
        _undo(db, archived)
    assert str(refused.value) == REMOVED
    if table == 'wish':
        with pytest.raises(errors.Conflict) as refused:
            collection.restore(db, 'wish', row_id)
        assert str(refused.value) == REMOVED
    assert _state(db) == before


def test_no_own_model_comes_back_to_a_removed_set(db, tmp_path):
    made = _create(db)
    item_id = made['item_id']
    own_models.add(db, tmp_path, item_id, b'0 FILE a.ldr\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n', 'a.ldr', **AS)
    model_id = db.execute('SELECT id FROM main.set_model WHERE item_id=?', (item_id,)).fetchone()[0]
    removed = own_models.remove(db, item_id, model_id, **AS)
    _undo(db, made['event_id'])
    with pytest.raises(errors.Conflict) as refused:
        own_models.restore(db, item_id, model_id, **AS)
    assert str(refused.value) == REMOVED
    with pytest.raises(errors.UndoBlocked) as refused:
        _undo(db, removed)
    assert str(refused.value) == REMOVED
    with pytest.raises(errors.Conflict) as refused:
        own_models._require_set(db, item_id)
    assert str(refused.value) == REMOVED
    assert db.execute('SELECT removed_at FROM main.set_model WHERE id=?', (model_id,)).fetchone()[0] is not None


def test_restore_is_refused_when_the_number_was_taken_meanwhile(db):
    made = _create(db)
    _undo(db, made['event_id'])
    _create(db, name='Newer', number='moc-100')
    before = _state(db)
    with pytest.raises(errors.Conflict) as refused:
        collection.restore(db, 'copy', made['copy_id'])
    assert str(refused.value) == 'You already have moc-100, Newer. To change its parts list, import a new version there.'
    assert _live(db, made) == (False, False)
    assert _state(db) == before


def _details(db, item_id):
    row = _custom(db, item_id)
    return (_name(db, item_id), row['number'], row['designer'], row['link'], row['licence'])


def test_change_and_its_undo(db):
    made = _create(db, designer='Anna', link='https://example.test/a', licence='CC0')
    item_id = made['item_id']
    before = _details(db, item_id)
    changed = custom_items.change(db, item_id, name='Dock', number='MOC-200', designer='Ben', link='https://example.test/b',
                                  licence='', **AS)
    assert _details(db, item_id) == ('Dock', 'MOC-200', 'Ben', 'https://example.test/b', None)
    events = _count(db, 'event')
    assert custom_items.change(db, item_id, number='MOC-200', **AS)['event_id'] is None
    assert _count(db, 'event') == events
    _undo(db, changed['event_id'])
    assert _details(db, item_id) == before
    _undo(db, made['event_id'])                       # the set is as it was made, so its creation can still be undone
    assert _live(db, made) == (False, False)


def test_undo_of_a_change_is_refused_when_the_old_number_was_taken(db):
    made = _create(db)
    changed = custom_items.change(db, made['item_id'], number='MOC-200', **AS)
    _create(db, name='Newer', number='MOC-100')
    with pytest.raises(errors.UndoBlocked) as refused:
        _undo(db, changed['event_id'])
    assert str(refused.value) == 'You already have MOC-100, Newer. To change its parts list, import a new version there.'
    assert _custom(db, made['item_id'])['number'] == 'MOC-200'


# ---------- API ----------

URL = '/api/v2/custom-sets'


def _app(db, monkeypatch, actor):
    """The custom set views on this store, with the v2 error answers. The token check and its hooks are left out (the scope each
    operation needs has its own test below); `actor` gives the name of the request's identity."""
    monkeypatch.setattr(writes, 'database', lambda: db)
    monkeypatch.setattr(custom_sets, 'database', lambda: db)
    monkeypatch.setattr(writes, 'wake_worker', lambda: None)
    app = Flask(__name__)

    @app.before_request
    def identity():
        g.api_identity = {'name': actor(), 'scopes': ['write']}

    for rule, method, view in ((URL, 'POST', custom_sets.post_custom_sets),
                               (URL + '/preview', 'POST', custom_sets.post_custom_sets_preview),
                               (URL + '/<id>', 'PATCH', custom_sets.patch_custom_sets_by_id)):
        app.add_url_rule(rule, f'{api2.NAME}.{view.__name__}', view, methods=[method])
    app.register_error_handler(Exception, api2.any_problem)
    return app


@pytest.fixture
def client(db, monkeypatch):
    """The identity is the actor the store records, because a replay is found by it."""
    return _app(db, monkeypatch, lambda: admin.origin()[1]).test_client()


def _post(client, key=None, **fields):
    headers = {'Idempotency-Key': key} if key else {}
    return client.post(URL, data=fields, content_type='multipart/form-data', headers=headers)


@pytest.mark.parametrize('endpoint, method', [('post_custom_sets', 'POST'), ('patch_custom_sets_by_id', 'PATCH')])
def test_api_writes_need_the_write_scope(endpoint, method):
    assert api2.scope_of(f'{api2.NAME}.{endpoint}', method) == 'write'


def test_api_create_and_change(client, db):
    response = _post(client, name='Harbour', own_design='true', designer='Anna')
    assert response.status_code == 201, response.get_json()
    made = response.get_json()['data']
    assert made == {'item_id': made['item_id'], 'copy_id': made['copy_id'], 'number': 'BW-1', 'name': 'Harbour',
                    'own_design': True, 'designer': 'Anna', 'link': None, 'licence': None}
    changed = client.patch(f"{URL}/{made['item_id']}", json={'name': 'Dock', 'designer': ''})
    assert changed.status_code == 200, changed.get_json()
    assert changed.get_json()['data'] == {'item_id': made['item_id'], 'number': 'BW-1', 'name': 'Dock', 'own_design': True,
                                          'designer': None, 'link': None, 'licence': None}


def test_api_the_same_key_creates_one_set(client, db):
    first = _post(client, key='one', name='Harbour', number='MOC-100')
    assert first.status_code == 201, first.get_json()
    before = _state(db)
    again = _post(client, key='one', name='Harbour', number='MOC-100')
    assert again.status_code == 201, again.get_json()
    assert again.get_json()['idempotent_replay'] is True
    assert again.get_json()['data'] == first.get_json()['data']
    other = _post(client, key='one', name='Other', number='MOC-200')
    assert (other.status_code, other.get_json()['code']) == (409, 'idempotency_conflict')
    assert _state(db) == before


@pytest.mark.parametrize('fields, status', [({'number': 'moc-100'}, 409), ({}, 422), ({'number': ''}, 422),
                                            ({'number': 'x' * 41}, 422)])
def test_api_create_with_a_refused_number(client, db, fields, status):
    _create(db)
    before = _state(db)
    response = _post(client, name='Other', **fields)
    assert response.status_code == status, response.get_json()
    assert _state(db) == before


@pytest.mark.parametrize('number, status', [('moc-100', 409), ('', 422), ('x' * 41, 422)])
def test_api_change_to_a_refused_number(client, db, number, status):
    _create(db)
    made = _create(db, name='Other', number='MOC-200')
    before = _state(db)
    response = client.patch(f"{URL}/{made['item_id']}", json={'number': number})
    assert response.status_code == status, response.get_json()
    assert _state(db) == before
    assert _custom(db, made['item_id'])['number'] == 'MOC-200'


@pytest.mark.parametrize('fields', [
    {}, {'name': ' '}, {'name': 'x' * 121}, {'name': 'A', 'condition': 'worn'}, {'name': 'A', 'own_design': 'yes'},
    {'name': 'A', 'storage_id': '1'}, {'name': 'A', 'note': 'x' * 10001}, {'name': 'A', 'link': 'ftp://example.test'},
])
def test_api_bad_fields_are_422(client, db, fields):
    before = _state(db)
    response = _post(client, **{'number': 'MOC-100', **fields})
    assert response.status_code == 422, response.get_json()
    assert _state(db) == before


def test_api_an_undeclared_file_is_422(client, db):
    before = _state(db)
    response = _post(client, name='A', number='MOC-100', file=(io.BytesIO(b'x'), 'x.pdf'))
    assert response.status_code == 422, response.get_json()
    assert _state(db) == before


def test_api_a_removed_set_is_404(client, db):
    made = _create(db)
    _undo(db, made['event_id'])
    before = _state(db)
    response = client.patch(f"{URL}/{made['item_id']}", json={'name': 'Dock'})
    assert response.status_code == 404, response.get_json()
    assert _state(db) == before


@pytest.mark.parametrize('item_id', ['999999', 'nothing'])
def test_api_an_unknown_id_is_404(client, item_id):
    response = client.patch(f'{URL}/{item_id}', json={'name': 'Dock'})
    assert response.status_code == 404, response.get_json()


# ---------- command line and MCP ----------

def test_the_command_line_creates_a_set_with_a_copy(db, monkeypatch, capsys):
    path = Path(next(row[2] for row in db.execute('PRAGMA database_list') if row[1] == 'main'))
    monkeypatch.setattr(admin_ops, 'brickwork_path', lambda: path)
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    events = _count(db, 'event')
    assert main(['custom-set', 'add', 'Harbour', '--number', 'MOC-100', '--designer', 'Anna', '--condition', 'used', '--note', 'shelf',
                 '--json']) == 0
    made = json.loads(capsys.readouterr().out)
    row = _custom(db, made['item_id'])
    assert (_name(db, made['item_id']), row['number'], row['designer']) == ('Harbour', 'MOC-100', 'Anna')
    copy = _copy(db, made['copy_id'])
    assert (copy['item_id'], copy['condition'], copy['note']) == (made['item_id'], 'used', 'shelf')
    assert _count(db, 'event') == events + 1


def test_the_command_line_changes_a_set_and_undoes_it(db, monkeypatch, capsys):
    path = Path(next(row[2] for row in db.execute('PRAGMA database_list') if row[1] == 'main'))
    monkeypatch.setattr(admin_ops, 'brickwork_path', lambda: path)
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    made = _create(db)
    assert main(['custom-set', 'change', '\ufeffmoc-100', '--number', 'MOC-200', '--name', 'Dock', '--json']) == 0
    changed = json.loads(capsys.readouterr().out)
    assert (_name(db, made['item_id']), _custom(db, made['item_id'])['number']) == ('Dock', 'MOC-200')
    assert main(['custom-set', 'change', 'MOC-100', '--name', 'Pier']) != 0             # no set has this number any more
    capsys.readouterr()
    assert main(['custom-set', 'undo', str(changed['event_id'])]) == 0
    assert (_name(db, made['item_id']), _custom(db, made['item_id'])['number']) == ('Harbour', 'MOC-100')


@pytest.fixture
def mcp(db, monkeypatch):
    """The MCP adapter on the two custom set views; the identity is the recorded actor, as in `client`. The two other requests the adapter
    makes are stand-ins: what the token may do, and the lookup of a set by its number."""
    app = _app(db, monkeypatch, lambda: admin.origin()[1])

    def lookup():
        found = db.execute('SELECT item_id FROM main.custom_item WHERE number=?', (request.args['key'],)).fetchone()
        return {'data': {'id': found['item_id']}}

    app.add_url_rule('/api/v2/me', 'me', lambda: {'data': {'scopes': ['write']}})
    app.add_url_rule('/api/v2/lookup', 'lookup', lookup)
    return Adapter(InProcessClient(app, 'synthetic'), allow_write=True)


def _changes(db):
    """The events without the replay records: the adapter sends a key with every write."""
    return db.execute("SELECT count(*) FROM main.event WHERE entity_kind<>'bw_api'").fetchone()[0]


def test_mcp_add_custom_set_creates_one_set(mcp, db):
    events = _changes(db)
    result = mcp.call_tool('add_custom_set', {'name': 'Harbour', 'own_design': True, 'designer': 'Anna'})
    assert not result.is_error, result.content[0].text
    made = json.loads(result.content[0].text)['data']
    row = _custom(db, made['item_id'])
    assert (_name(db, made['item_id']), row['number'], row['is_own'], row['designer']) == ('Harbour', 'BW-1', 1, 'Anna')
    assert _copy(db, made['copy_id'])['item_id'] == made['item_id']
    assert _changes(db) == events + 1


def test_mcp_the_same_key_creates_one_set(mcp, db):
    sent = {'name': 'Harbour', 'own_design': True, 'idempotency_key': 'one'}
    first, again = (json.loads(mcp.call_tool('add_custom_set', sent).content[0].text) for _ in range(2))
    assert again['data'] == first['data'] and again['idempotent_replay'] is True
    assert _count(db, 'custom_item') == 1


def test_mcp_update_custom_set_changes_one(mcp, db):
    made = _create(db)
    events = _changes(db)
    result = mcp.call_tool('update_custom_set', {'kind': 'set', 'no': 'MOC-100', 'fields': {'name': 'Dock', 'number': 'MOC-200'}})
    assert not result.is_error, result.content[0].text
    assert (_name(db, made['item_id']), _custom(db, made['item_id'])['number']) == ('Dock', 'MOC-200')
    assert _changes(db) == events + 1
