"""#1873: over the API the photo and the PDF of a custom set are only for a token with the admin scope."""
import hashlib
import importlib.util
import io
import itertools
import json
from pathlib import Path
import re
from urllib.parse import urlencode
import zipfile

import pytest

from brickwork import limits
from brickwork.core.mcp import Adapter
from brickwork.core.mcp.client import InProcessClient
from tests.api2 import app4, call, coll, pair, png, row, rows, stored_token, upload, v2, world, wire, write, CONTRACT, PREFIX, BOOTSTRAP, events  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
PDF = b'%PDF-1.4 invented booklet of a custom set'
PDF_2 = b'%PDF-1.4 another invented booklet'
PDF_ORDINARY = b'%PDF-1.4 invented booklet of an ordinary set'
PARTS = b'Part,Color,Quantity\n3001,4,2\n'
NUMBER = 'MOC-100'
NEW_OPERATIONS = {'post_custom_sets_by_id_photo', 'delete_custom_sets_by_id_photo', 'post_custom_sets_by_id_instructions',
                  'delete_custom_sets_by_id_instructions'}
# kind -> (table, content, a second content, file name, media type)
KINDS = {'photo': ('photo', png(), png((32, 32)), 'p.png', 'image/png'),
         'instructions': ('instruction_file', PDF, PDF_2, 'b.pdf', 'application/pdf')}


# ---------- fixtures and helpers ----------

def _create(client, number=NUMBER, name='Harbour', files=True):
    """A custom set by one multipart request: `dict(item, copy, number, event)`."""
    data = {'name': name, 'number': number, 'parts_file': (io.BytesIO(PARTS), 'parts.csv')}
    if files:
        data['photo'] = (io.BytesIO(png()), 'p.png', 'image/png')
        data['instructions'] = (io.BytesIO(PDF), 'b.pdf', 'application/pdf')
    response = call(client, '/custom-sets', 'post', data=data, content_type='multipart/form-data')
    assert response.status_code == 201, response.get_data(as_text=True)
    found = response.json['data']
    return dict(item=found['item_id'], copy=found['copy_id'], number=number, event=response.json['event_id'])


@pytest.fixture
def made(v2, world):  # noqa: F811
    return _create(v2)


@pytest.fixture
def tokens(pair):  # noqa: F811
    return {scope: stored_token(pair, [scope], 'synthetic-' + scope) for scope in ('read', 'write', 'admin')}


def _media(pair):  # noqa: F811
    return Path(pair).parent


def _photos(pair, item):  # noqa: F811
    return rows(pair, 'SELECT * FROM main.photo WHERE item_id=? AND copy_id IS NULL AND stock_id IS NULL ORDER BY created_at, id', (item,))


def _pdfs(pair, item):  # noqa: F811
    return rows(pair, 'SELECT * FROM main.instruction_file WHERE item_id=? ORDER BY id', (item,))


def _live(found):
    [one] = [r for r in found if r['archived_at'] is None]
    return one


def _job_ids(pair, item):  # noqa: F811
    return [r['id'] for r in rows(pair, "SELECT id FROM main.job WHERE kind='instruction_thumbnail' AND item_id=? ORDER BY id", (item,))]


def _changes(pair, since=0):  # noqa: F811
    """The events after `since` without the replay records."""
    return events(pair, "entity_kind<>'bw_api' AND id>?", (since,))


def _last(pair):  # noqa: F811
    return row(pair, 'SELECT max(id) AS id FROM main.event')['id']


def _send(client, item, kind, content=None, token=BOOTSTRAP):
    _, default, _, name, mimetype = KINDS[kind]
    return upload(client, f'/custom-sets/{item}/{kind}', default if content is None else content, name=name, mimetype=mimetype, token=token)


def _ok(response, status=200):
    assert response.status_code == status, response.get_data(as_text=True)[:500]
    return response


# ---------- a: the one request ----------

def test_one_request_writes_one_event_and_one_undo_with_a_write_token_takes_it_back(v2, world, pair, tokens):  # noqa: F811
    before = _last(pair)
    made = _create(v2)
    [event] = _changes(pair, before)
    assert (event['id'], event['entity_kind']) == (made['event'], 'custom_set')
    _ok(write(v2, f"/events/{made['event']}/undo", token=tokens['write']))
    for table in ('copy', 'custom_item', 'photo', 'instruction_file'):
        found = rows(pair, f'SELECT archived_at FROM main.{table} WHERE item_id=?', (made['item'],))
        assert len(found) == 1 and found[0]['archived_at'] is not None, table


# ---------- b: every GET of the contract ----------

def _resolved(parameter):
    while '$ref' in parameter:
        parameter = CONTRACT['components']['parameters'][parameter['$ref'].rsplit('/', 1)[1]]
    return parameter


def _traces(client, pair, made, admin):  # noqa: F811
    """More events, rows and jobs about the set's files."""
    item = made['item']
    _ok(_send(client, item, 'photo', png((32, 32)), token=admin))
    _ok(_send(client, item, 'instructions', PDF_2, token=admin))
    file_id = _live(_pdfs(pair, item))['id']
    _ok(write(client, f'/instruction-files/{file_id}', 'patch', {'label': 'Secret booklet'}, token=admin))
    _ok(write(client, f'/instruction-files/{file_id}', 'delete', token=admin))
    _ok(write(client, f'/instruction-files/{file_id}/restore', token=admin))


def _samples(client, admin, pair, made, world):  # noqa: F811
    """(first path segment, parameter name) -> sample values."""
    item = made['item']
    photos = [r['id'] for r in _photos(pair, item)]
    files = [r['id'] for r in _pdfs(pair, item)]
    jobs = _job_ids(pair, item)
    view = _ok(write(client, '/views', body={'name': 'Walked'}, token=admin), 201).get_json()['data']['id']    # before `happened`: its event is walked too
    happened = [e['id'] for e in _changes(pair, made['event'] - 1)]
    copies = [made['copy'], world.copy_a]
    numbers = [made['number'], '1000-1']
    return {
        ('items', 'id'): [item, world.keep, world.brick, world.figure],
        ('images', 'id'): [*photos, '1'],
        ('instruction-files', 'id'): [*files, 999],
        ('jobs', 'id'): [*jobs, 999], ('jobs', 'batch_id'): ['absent'], ('jobs', 'batch'): ['absent'],
        ('events', 'id'): [*happened, 1],
        ('views', 'id'): [view],
        ('copies', 'id'): copies, ('copies', 'part_id'): [1],
        ('sets', 'no'): numbers, ('sets', 'id'): [1], ('sets', 'n'): [0],
        ('parts', 'no'): ['3001'], ('minifigures', 'no'): ['fig-000004'], ('minifigures', 'id'): [world.figure, item],
        ('colors', 'color_id'): [world.red], ('stock', 'id'): [world.stock_brick, world.stock_figure],
        ('lots', 'id'): [world.bag], ('lots', 'stock_id'): [world.stock_brick], ('lots', 'set_id'): [item, world.keep],
        ('storages', 'id'): [world.shelf], ('places', 'id'): [world.shop], ('flags', 'id'): [world.tag],
        ('wishes', 'id'): [world.wish_part], ('wishlists', 'id'): ['default'],
        ('catalogue', 'id'): [item, world.keep], ('custom-sets', 'id'): [item],
        ('tokens', 'id'): ['absent'], ('imports', 'id'): ['absent'], ('orders', 'id'): ['absent'], ('lendings', 'id'): ['absent'],
        ('identifications', 'id'): ['absent'], ('batches', 'id'): ['absent'], ('exchange-rates', 'code'): ['EUR'],
        ('sources', 'source'): ['bricklink', 'rebrickable'], ('sync', 'source'): ['rebrickable'], ('sync', 'id'): ['absent'],
        ('sync', 'run_id'): ['absent'],
    }


def _query_samples(made, world):
    """Required query parameters: (first path segment, name), else name, -> sample values."""
    return {
        'color': [world.red, 4], 'copy_id': [made['copy'], world.copy_a], 'kind': ['set'], 'provider': ['bricklink', 'rebrickable'],
        'key': [made['number'], '1000-1'], 'no': [made['number']], 'number': [made['number']], 'part': ['3001'], 'model': [1],
        'q': ['Harbour'], ('export', 'ids'): [made['copy']], ('storages', 'ids'): [world.shelf],
    }


def _urls(template, operation, path_item, paths, queries):
    """The concrete requests of one GET operation; a parameter no table knows fails the test."""
    segment = template.split('/')[1]
    names = re.findall(r'\{([^}]+)\}', template)
    for name in names:
        if (segment, name) not in paths:
            pytest.fail(f'{template}: add sample values for ({segment!r}, {name!r}) to the path table')
    declared = [_resolved(p) for p in [*path_item.get('parameters', []), *operation.get('parameters', [])]]
    required, fixed = [], {}
    for parameter in declared:
        if parameter['in'] != 'query':
            continue
        name = parameter['name']
        if name == 'limit':
            fixed['limit'] = min(200, parameter.get('schema', {}).get('maximum', 200))
        elif parameter.get('required'):
            values = queries.get((segment, name), queries.get(name))
            if values is None:
                pytest.fail(f'{template}: add sample values for the required query parameter {name!r}')
            required.append((name, values))
    for chosen in itertools.product(*[paths[segment, name] for name in names]):
        path = template
        for name, value in zip(names, chosen):
            path = path.replace('{' + name + '}', str(value))
        for asked in itertools.product(*[values for _, values in required]):
            yield path, dict(fixed, **{name: value for (name, _), value in zip(required, asked)})


def _text(data):
    """The bytes to search: a zip's member names and contents, else the body."""
    if data[:2] == b'PK' and zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return b'\n'.join(name.encode() + b'\n' + archive.read(name) for name in archive.namelist())
    return data


def _searched(response):
    """What an answer says of its own. A problem names the request's path as its `instance`: that is the caller's own words, so it is
    left out, after a check that it is nothing else."""
    if response.status_code >= 400 and response.is_json and isinstance(response.json, dict) and 'instance' in response.json:
        problem = dict(response.json)
        assert problem.pop('instance') == response.request.path
        return json.dumps(problem).encode()
    return _text(response.data)


def _walk(client, token, paths, queries, *, admin=False):
    """Every GET of the contract: `[(path, response)]`, lists paged to their end. Admin operations are only asked for their 403."""
    answers = []
    for template, path_item in CONTRACT['paths'].items():
        operation = path_item.get('get')
        if operation is None or template == '/openapi.yaml':                    # a static file, it holds no data
            continue
        if operation['operationId'] == 'get_storages_labels_pdf' and importlib.util.find_spec('segno') is None:
            continue
        security = operation.get('security')
        admin_only = bool(security) and security[0]['bearerAuth'][0] == 'admin'
        for path, query in _urls(template, operation, path_item, paths, queries):
            url = path + ('?' + urlencode(query) if query else '')
            response = call(client, url, token=token)
            if admin_only and not admin:
                assert response.status_code == 403, (url, response.status_code)
            answers.append((path, response))
            while response.status_code == 200 and response.is_json and isinstance(response.json.get('page'), dict) \
                    and response.json['page'].get('next_cursor'):
                response = call(client, path + '?' + urlencode(dict(query, cursor=response.json['page']['next_cursor'])), token=token)
                answers.append((path, response))
    return answers


@pytest.mark.parametrize('scope', ['read', 'write'])
def test_no_read_gives_a_file_of_a_custom_set_to_a_token_without_admin(v2, world, pair, made, tokens, wire, scope):  # noqa: F811
    _traces(v2, pair, made, tokens['admin'])
    item = made['item']
    photos, pdfs = _photos(pair, item), _pdfs(pair, item)
    stored = [(_media(pair) / r['local_path']).read_bytes() for r in photos] + [(_media(pair) / r['path']).read_bytes() for r in pdfs]
    needles = [r['id'] for r in photos] + ['Secret booklet']
    for found in pdfs:
        needles += [found['path'], hashlib.sha256((_media(pair) / found['path']).read_bytes()).hexdigest(),
                    f"/instruction-files/{found['id']}/content"]
    answers = _walk(v2, tokens[scope], _samples(v2, tokens['admin'], pair, made, world), _query_samples(made, world))
    assert answers
    for path, response in answers:
        assert response.data not in stored, path
        searched = _searched(response)
        for needle in needles:
            assert needle.encode() not in searched, (path, needle)


def test_the_same_walk_with_an_admin_token_finds_the_files(v2, world, pair, made, tokens, wire):  # noqa: F811
    _traces(v2, pair, made, tokens['admin'])
    item = made['item']
    photo, pdf = _live(_photos(pair, item)), _live(_pdfs(pair, item))
    job = _job_ids(pair, item)[-1]
    answers = {}
    for path, response in _walk(v2, tokens['admin'], _samples(v2, tokens['admin'], pair, made, world), _query_samples(made, world), admin=True):
        answers.setdefault(path, response)
    assert photo['id'].encode() in _ok(answers[f'/items/{item}/images']).data
    assert _ok(answers[f"/images/{photo['id']}/content"]).data == (_media(pair) / photo['local_path']).read_bytes()
    assert _ok(answers[f"/instruction-files/{pdf['id']}/content"]).data == PDF_2
    assert pdf['id'] in [r['id'] for r in _ok(answers['/instruction-files']).json['data']]
    assert _ok(answers[f'/jobs/{job}']).json['data']['id'] == job
    assert job in [r['id'] for r in _ok(answers['/jobs']).json['data']]
    for event in _changes(pair, made['event'] - 1):
        _ok(answers[f"/events/{event['id']}"])


# ---------- c: the named checks ----------

@pytest.mark.parametrize('scope', ['read', 'write'])
def test_the_files_do_not_exist_for_a_token_without_admin(v2, pair, made, tokens, scope):  # noqa: F811
    token, admin, item = tokens[scope], tokens['admin'], made['item']
    before = _last(pair)
    file_event = _ok(_send(v2, item, 'photo', png((32, 32)), token=admin)).json['event_id']
    photo, pdf = _live(_photos(pair, item)), _live(_pdfs(pair, item))
    [job] = _job_ids(pair, item)

    def get(path, who=token):
        return call(v2, path, token=who)

    listed = get('/instruction-files?limit=200').json['data']
    everything = get('/instruction-files?limit=200', admin).json['data']
    assert len(listed) == len(everything) - 1 and pdf['id'] not in [r['id'] for r in listed]
    for path in (f"/instruction-files/{pdf['id']}", f"/instruction-files/{pdf['id']}/content", f"/images/{photo['id']}/content",
                 f'/jobs/{job}', f'/events/{file_event}'):
        assert get(path).status_code == 404, path
        _ok(get(path, admin))
    assert _ok(get(f'/items/{item}/images')).json['data'] == []
    assert [r['id'] for r in get(f'/items/{item}/images', admin).json['data']] == [photo['id']]
    assert job not in [r['id'] for r in _ok(get('/jobs?limit=200')).json['data']]
    assert job in [r['id'] for r in get('/jobs?limit=200', admin).json['data']]
    shown = [r['id'] for r in _ok(get('/events?limit=200')).json['data']]
    assert file_event > before and file_event not in shown and made['event'] in shown
    assert file_event in [r['id'] for r in get('/events?limit=200', admin).json['data']]
    creation = _ok(get(f"/events/{made['event']}")).json['data']
    assert not {'photo', 'instruction_file'} & {entry['table'] for entry in creation['new_value']}
    assert get(f"/instruction-files/{pdf['id']}/content", admin).data == PDF


def test_a_write_token_cannot_change_the_files(v2, pair, made, tokens):  # noqa: F811
    token, item = tokens['write'], made['item']
    file_event = _ok(_send(v2, item, 'photo', png((32, 32)), token=tokens['admin'])).json['event_id']
    pdf = _live(_pdfs(pair, item))
    [job] = _job_ids(pair, item)
    before = (_photos(pair, item), _pdfs(pair, item), _changes(pair))
    for path, method, body in ((f"/instruction-files/{pdf['id']}", 'patch', {'label': 'Other'}),
                               (f"/instruction-files/{pdf['id']}", 'delete', None),
                               (f"/instruction-files/{pdf['id']}/restore", 'post', None),
                               (f'/jobs/{job}/retry', 'post', {}),
                               (f'/jobs/{job}/retry', 'post', {'step': 'bogus'}),
                               (f'/jobs/{job}/resume', 'post', None),
                               (f'/events/{file_event}/undo', 'post', None)):
        response = write(v2, path, method, body, token=token)
        assert response.status_code == 404, (path, method, response.get_data(as_text=True))
    for kind in KINDS:
        assert _send(v2, item, kind, token=token).status_code == 403, kind
        assert write(v2, f'/custom-sets/{item}/{kind}', 'delete', token=token).status_code == 403, kind
    assert (_photos(pair, item), _pdfs(pair, item), _changes(pair)) == before


@pytest.mark.parametrize('scope', ['write', 'admin'])
def test_drain_runs_the_custom_sets_thumbnail_job_but_hides_it_without_admin(v2, world, pair, made, tokens, wire, scope):  # noqa: F811
    _ok(upload(v2, '/instruction-files', PDF_ORDINARY, name='o.pdf', mimetype='application/pdf', token=tokens['write'],
               extra={'item': json.dumps({'id': world.keep}), 'label': 'Ordinary'}), 201)
    [custom_job] = _job_ids(pair, made['item'])
    [ordinary_job] = _job_ids(pair, world.keep)
    assert row(pair, 'SELECT state FROM main.job WHERE id=?', (custom_job,))['state'] == 'queued'
    assert row(pair, 'SELECT state FROM main.job WHERE id=?', (ordinary_job,))['state'] == 'queued'
    seen = [j['id'] for j in _ok(write(v2, '/jobs/drain', token=tokens[scope])).json['data']['jobs']]
    assert ordinary_job in seen
    assert (custom_job in seen) == (scope == 'admin')
    assert row(pair, 'SELECT state FROM main.job WHERE id=?', (custom_job,))['state'] != 'queued'


# ---------- d: MCP ----------

def test_no_mcp_tool_takes_a_photo_or_a_pdf_of_a_custom_set(app4, v2):  # noqa: F811
    operations = [op for methods in CONTRACT['paths'].values() for op in methods.values() if isinstance(op, dict)]
    new = [op for op in operations if op['operationId'] in NEW_OPERATIONS]
    assert len(new) == 4 and not [op for op in new if 'x-mcp-tool' in op]
    tools = {tool.name: tool for tool in Adapter(InProcessClient(app4, BOOTSTRAP), allow_write=True).list_tools()}
    named = [tool for name, tool in tools.items() if 'custom_set' in name]
    assert tools['add_custom_set'] in named and len(named) >= 2
    for tool in named:
        assert not {'photo', 'instructions'} & set(tool.input_schema['properties']), tool.name


# ---------- v1 ----------

@pytest.mark.parametrize('scope', ['read', 'write', 'admin'])
def test_v1_is_retired_and_gives_no_file_of_a_custom_set(v2, pair, made, tokens, scope):  # noqa: F811
    item = made['item']
    photo, pdf = _live(_photos(pair, item)), _live(_pdfs(pair, item))
    [job] = _job_ids(pair, item)
    stored = [(_media(pair) / photo['local_path']).read_bytes(), (_media(pair) / pdf['path']).read_bytes()]
    for path in (f'/items/{item}/images', f"/images/{photo['id']}/content", '/instruction-files',
                 f"/instruction-files/{pdf['id']}/content", f"/events/{made['event']}", f'/jobs/{job}'):
        response = v2.get('/api/v1' + path, headers={'Authorization': 'Bearer ' + tokens[scope]})
        assert response.status_code == 410, (path, response.status_code)
        assert photo['id'].encode() not in _searched(response), path
        for content in stored:
            assert content not in response.data, path


# ---------- e: everything else is as before ----------

def test_the_files_of_ordinary_sets_and_of_copies_are_served_as_before(v2, world, pair, made, tokens):  # noqa: F811
    reader, writer = tokens['read'], tokens['write']
    before = _last(pair)
    attached = _ok(upload(v2, '/instruction-files', PDF_ORDINARY, name='o.pdf', mimetype='application/pdf', token=writer,
                          extra={'item': json.dumps({'id': world.keep}), 'label': 'Ordinary'}), 201).json['data']['id']
    for copy in (world.copy_a, made['copy']):
        response = upload(v2, f'/copies/{copy}/photos', png((20, 20)), token=writer)
        assert response.status_code in (200, 201), response.get_data(as_text=True)
    assert attached in [r['id'] for r in call(v2, '/instruction-files?limit=200', token=reader).json['data']]
    assert _ok(call(v2, f'/instruction-files/{attached}/content', token=reader)).data == PDF_ORDINARY
    for item, copy in ((world.keep, world.copy_a), (made['item'], made['copy'])):
        photo = row(pair, 'SELECT id, local_path FROM main.photo WHERE copy_id=?', (copy,))
        assert photo['id'] in [r['id'] for r in call(v2, f'/items/{item}/images', token=reader).json['data']]
        assert _ok(call(v2, f"/images/{photo['id']}/content", token=reader)).data == (_media(pair) / photo['local_path']).read_bytes()
    [job] = _job_ids(pair, world.keep)
    _ok(call(v2, f'/jobs/{job}', token=reader))
    assert job in [r['id'] for r in call(v2, '/jobs?limit=200', token=reader).json['data']]
    listed = [r['id'] for r in call(v2, '/events?limit=200', token=reader).json['data']]
    happened = [e['id'] for e in _changes(pair, before)]
    assert happened and set(happened) <= set(listed)
    for event in happened:
        _ok(call(v2, f'/events/{event}', token=reader))


# ---------- f: the ordinary PDF route refuses a custom set ----------

@pytest.mark.parametrize('scope', ['write', 'admin'])
def test_the_ordinary_pdf_route_refuses_a_custom_set(v2, pair, made, tokens, scope):  # noqa: F811
    def state():
        folder = _media(pair) / 'data/instructions'
        return (_pdfs(pair, made['item']), _changes(pair), rows(pair, 'SELECT id FROM main.job'), sorted(p.name for p in folder.iterdir()))

    before = state()
    response = upload(v2, '/instruction-files', PDF_2, name='b.pdf', mimetype='application/pdf', token=tokens[scope],
                      extra={'item': json.dumps({'id': made['item']}), 'label': 'Booklet'})
    assert response.status_code == 409, response.get_data(as_text=True)
    assert state() == before


# ---------- g: the four routes ----------

@pytest.mark.parametrize('kind', KINDS)
def test_add_replace_and_remove_are_one_event_each_and_undo(v2, world, pair, tokens, kind):  # noqa: F811
    admin, table = tokens['admin'], KINDS[kind][0]
    item = _create(v2, files=False)['item']

    def live():
        own = ' AND copy_id IS NULL AND stock_id IS NULL' if table == 'photo' else ''
        return [r['id'] for r in rows(pair, f'SELECT id FROM main.{table} WHERE item_id=?{own} AND archived_at IS NULL', (item,))]

    states, done = [live()], []
    for step in (lambda: _send(v2, item, kind, token=admin), lambda: _send(v2, item, kind, KINDS[kind][2], token=admin),
                 lambda: write(v2, f'/custom-sets/{item}/{kind}', 'delete', token=admin)):
        before = _last(pair)
        response = _ok(step())
        [event] = _changes(pair, before)
        assert response.json['event_id'] == event['id'] and response.json['data']['item_id'] == item
        done.append(event['id'])
        states.append(live())
    assert [len(state) for state in states] == [0, 1, 1, 0] and states[1] != states[2]
    for event_id, state in zip(reversed(done), reversed(states[:-1])):
        _ok(write(v2, f'/events/{event_id}/undo', token=admin))
        assert live() == state


@pytest.mark.parametrize('kind', KINDS)
def test_another_set_is_404_whatever_is_sent(v2, world, pair, tokens, kind):  # noqa: F811
    admin = tokens['admin']
    removed = _create(v2)
    _ok(write(v2, f"/events/{removed['event']}/undo", token=admin))
    before = _changes(pair)
    for item in (world.keep, 999999999, removed['item']):
        for content in (None, b'neither an image nor a PDF'):
            response = _send(v2, item, kind, content, token=admin)
            assert response.status_code == 404, (item, content, response.get_data(as_text=True))
        assert write(v2, f'/custom-sets/{item}/{kind}', 'delete', token=admin).status_code == 404, item
    assert _changes(pair) == before


@pytest.mark.parametrize('kind', KINDS)
def test_removing_a_file_that_is_not_there_is_404(v2, world, pair, tokens, kind):  # noqa: F811
    item = _create(v2, files=False)['item']
    before = _changes(pair)
    assert write(v2, f'/custom-sets/{item}/{kind}', 'delete', token=tokens['admin']).status_code == 404
    assert _changes(pair) == before


def test_a_wrong_file_is_refused(v2, pair, made, tokens):  # noqa: F811
    admin, item = tokens['admin'], made['item']
    before = (_photos(pair, item), _pdfs(pair, item), _changes(pair))
    text = upload(v2, f'/custom-sets/{item}/photo', b'text', name='x.txt', mimetype='text/plain', token=admin)
    assert text.status_code == 415, text.get_data(as_text=True)
    assert _send(v2, item, 'instructions', b'just some text', token=admin).status_code == 422
    assert (_photos(pair, item), _pdfs(pair, item), _changes(pair)) == before


@pytest.mark.parametrize('kind, megabytes', [('photo', 15), ('instructions', 20)])
def test_the_size_caps_of_the_two_uploads(app4, v2, kind, megabytes):  # noqa: F811
    cap = megabytes * limits.MB + limits.FRAMING
    for path in (f'{PREFIX}/custom-sets/1/{kind}', f'{PREFIX}/custom-sets/1/{kind}/'):
        with app4.test_request_context(path, method='POST', content_type='multipart/form-data; boundary=x'):
            assert limits.body_limit() == cap
    response = call(v2, f'/custom-sets/1/{kind}', 'post', data=b'x', content_type='multipart/form-data; boundary=x',
                    environ_overrides={'CONTENT_LENGTH': str(cap + 1)})
    assert response.status_code == 413, response.get_data(as_text=True)


# ---------- h: the share picture ----------

def test_the_share_picture_does_not_use_the_photo(v2, pair, made, tokens):  # noqa: F811
    admin, item = tokens['admin'], made['item']
    photo = _live(_photos(pair, item))
    with_photo = _ok(call(v2, f"/copies/{made['copy']}/share-card", token=admin)).data
    thumbs = _media(pair) / 'data/thumbs'
    assert not [p for p in thumbs.rglob('*') if photo['id'] in p.name]
    _ok(write(v2, f'/custom-sets/{item}/photo', 'delete', token=admin))
    assert _ok(call(v2, f"/copies/{made['copy']}/share-card", token=admin)).data == with_photo


# ---------- i: the export and the demo ----------

def test_the_own_export_holds_no_file_of_a_custom_set(v2, pair, made, tokens):  # noqa: F811
    item = made['item']
    exported = _text(_ok(call(v2, '/export/brickwork.zip', token=tokens['admin'])).data)
    for photo in _photos(pair, item):
        assert photo['id'].encode() not in exported
    for pdf in _pdfs(pair, item):
        assert pdf['path'].encode() not in exported


def test_the_demo_builder_gives_no_custom_set_a_file():
    sources = sorted((ROOT / 'brickwork/demo').rglob('*.py'))
    assert sources
    for source in sources:
        text = source.read_text()
        assert 'custom_item' not in text and 'custom_set' not in text and 'custom-set' not in text, source        # it makes no custom set at all
