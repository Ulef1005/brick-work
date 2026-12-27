"""#1875: over the API, the open lines of custom sets are listed, matched and refused."""
import io

import pytest

from tests.api2 import (app4, call, coll, events, pair, row, rows, stored_token, v2, validate,  # noqa: F401
                        wire, world, write)

LIST = '/custom-sets/open-lines'
MATCH = 'post_custom_sets_lines_by_line_id_match'
REFUSE = 'post_custom_sets_lines_by_line_id_refuse'
# one line that is found, two that nobody knows
PARTS = b'Part,Color,Quantity\n3001,4,2\nnothing-1,4,3\nnothing-2,4,1\n'
SCRIPTED = 'Zebra <script>alert(1)</script>'


# ---------- helpers ----------

def _create(client, pair, name='Harbour', number='MOC-100'):  # noqa: F811
    """A custom set: `dict(item, copy, event, lines)`, `lines` the ids of its two open lines by position."""
    data = {'name': name, 'number': number, 'parts_file': (io.BytesIO(PARTS), 'parts.csv')}
    response = call(client, '/custom-sets', 'post', data=data, content_type='multipart/form-data')
    assert response.status_code == 201, response.get_data(as_text=True)
    found = response.json['data']
    lines = rows(pair, """SELECT l.id FROM main.custom_item_line l JOIN main.custom_item_version v ON v.id=l.version_id
                          WHERE v.item_id=? AND v.is_latest=1 AND l.state<>'matched' ORDER BY l.position""", (found['item_id'],))
    assert len(lines) == 2
    return dict(item=found['item_id'], copy=found['copy_id'], event=response.json['event_id'], lines=[r['id'] for r in lines])


def _infer(coll, line_id, world):  # noqa: F811
    coll.sql("UPDATE custom_item_line SET state='inferred', item_id=?, color_id=? WHERE id=?", (world.brick, world.red, line_id))


@pytest.fixture
def made(v2, pair, world):  # noqa: F811
    return _create(v2, pair)


def _by_id(world):  # noqa: F811
    return {'item': {'id': world.brick}, 'color': world.red}


def _numbered(number, colour):
    return {'item': {'provider': 'bricklink', 'kind': 'part', 'key': number}, 'color': colour}


def _path(line_id, action='match'):
    return f'/custom-sets/lines/{line_id}/{action}'


def _ok(response, status=200):
    assert response.status_code == status, response.get_data(as_text=True)[:500]
    return response


def _line(pair, line_id):  # noqa: F811
    return row(pair, 'SELECT item_id, color_id, state FROM main.custom_item_line WHERE id=?', (line_id,))


def _pieces(pair, world, copy_id):  # noqa: F811
    found = row(pair, '''SELECT coalesce(sum(quantity), 0) AS n FROM main.copy_part
                         WHERE copy_id=? AND item_id=? AND color_id=? AND retired_at IS NULL''', (copy_id, world.brick, world.red))
    return found['n']


def _written(pair):  # noqa: F811
    """Everything a match or refuse may write, the replay records left out."""
    return (events(pair, "entity_kind<>'bw_api'"), rows(pair, 'SELECT * FROM main.custom_item_line ORDER BY id'),
            rows(pair, 'SELECT * FROM main.copy_part ORDER BY id'))


def _listed(client, token=None):
    response = call(client, LIST, **({} if token is None else {'token': token}))
    validate(response, 'get_custom_sets_open_lines')
    return response.json['data']


def _undo(client, response):
    url = response.json['undo_url']
    return _ok(write(client, url.removeprefix('/api/v2')))


# ---------- the list ----------

def test_the_list_is_ordered_by_set_name_then_position_for_a_read_token(v2, coll, world, pair):  # noqa: F811
    zebra = _create(v2, pair, SCRIPTED, 'MOC-100')
    anchor = _create(v2, pair, 'Anchor', 'MOC-200')                     # made later: higher line ids, listed first
    _infer(coll, zebra['lines'][1], world)
    found = _listed(v2, stored_token(pair, ['read']))
    assert [x['id'] for x in found] == anchor['lines'] + zebra['lines']
    assert [x['set']['id'] for x in found] == [anchor['item']] * 2 + [zebra['item']] * 2
    assert [(x['raw_number'], x['quantity'], x['is_spare']) for x in found] == [('nothing-1', 3, False), ('nothing-2', 1, False)] * 2
    assert [x['state'] for x in found] == ['unmatched', 'unmatched', 'unmatched', 'inferred']
    assert [x['suggested'] for x in found[:3]] == [None] * 3
    assert (found[3]['suggested']['item']['id'], found[3]['suggested']['color']['id']) == (world.brick, world.red)
    assert found[2]['set']['name'] == SCRIPTED


def test_paging_visits_every_line_once_in_order(v2, world, pair):  # noqa: F811
    zebra = _create(v2, pair, 'Zebra', 'MOC-100')
    anchor = _create(v2, pair, 'Anchor', 'MOC-200')
    seen, cursor = [], None
    for _ in range(5):
        response = call(v2, LIST + '?limit=1' + (f'&cursor={cursor}' if cursor else ''))
        validate(response, 'get_custom_sets_open_lines')
        assert len(response.json['data']) == 1 and response.json['page']['total'] == 4
        seen.append(response.json['data'][0]['id'])
        cursor = response.json['page']['next_cursor']
        if not cursor:
            break
    assert seen == anchor['lines'] + zebra['lines'] and not cursor


def test_a_removed_set_has_no_line_in_the_list(v2, world, pair, made):  # noqa: F811
    gone = _create(v2, pair, 'Anchor', 'MOC-200')
    _ok(write(v2, f"/events/{gone['event']}/undo"))
    assert [x['id'] for x in _listed(v2)] == made['lines']


# ---------- match ----------

@pytest.mark.parametrize('how', ['id', 'number', 'confirm'])
def test_a_match_reaches_the_copy_and_its_undo_opens_the_line_again(v2, coll, world, pair, made, how):  # noqa: F811
    line_id = made['lines'][0]
    if how == 'confirm':
        _infer(coll, line_id, world)
    body = {'id': _by_id(world), 'number': _numbered('3001', 5), 'confirm': None}[how]
    open_before, had = _line(pair, line_id), _pieces(pair, world, made['copy'])
    response = write(v2, _path(line_id), body=body)
    validate(response, MATCH)
    assert response.json['data'] == {'line_id': line_id, 'item_id': made['item'], 'state': 'matched', 'copies': 1}
    assert _line(pair, line_id) == {'item_id': world.brick, 'color_id': world.red, 'state': 'matched'}
    assert _pieces(pair, world, made['copy']) == had + 3
    assert line_id not in [x['id'] for x in _listed(v2)]
    _undo(v2, response)
    assert _line(pair, line_id) == open_before
    assert _pieces(pair, world, made['copy']) == had
    assert line_id in [x['id'] for x in _listed(v2)]


def test_a_second_match_is_409_and_the_same_key_replays(v2, world, pair, made):  # noqa: F811
    path, body = _path(made['lines'][0]), _by_id(world)
    first = _ok(write(v2, path, body=body, key='k-match-once'))
    after = _written(pair)
    again = _ok(write(v2, path, body=body, key='k-match-once'))
    assert again.json == {**first.json, 'idempotent_replay': True}
    assert _written(pair) == after
    assert write(v2, path, body=body).status_code == 409
    assert _written(pair) == after


# ---------- refuse ----------

def test_refuse_and_its_undo(v2, coll, world, pair, made):  # noqa: F811
    line_id = made['lines'][0]
    _infer(coll, line_id, world)
    had = _pieces(pair, world, made['copy'])
    response = write(v2, _path(line_id, 'refuse'))
    validate(response, REFUSE)
    assert response.json['data'] == {'line_id': line_id, 'item_id': made['item'], 'state': 'unmatched', 'copies': 0}
    assert _line(pair, line_id) == {'item_id': None, 'color_id': None, 'state': 'unmatched'}
    assert _pieces(pair, world, made['copy']) == had
    _undo(v2, response)
    assert _line(pair, line_id) == {'item_id': world.brick, 'color_id': world.red, 'state': 'inferred'}


def test_refuse_of_an_unmatched_line_is_409(v2, world, pair, made):  # noqa: F811
    before = _written(pair)
    assert write(v2, _path(made['lines'][0], 'refuse')).status_code == 409
    assert _written(pair) == before


# ---------- what is refused ----------

@pytest.mark.parametrize('action', ['match', 'refuse'])
@pytest.mark.parametrize('line_id, words', [('999999999', 'This line is no longer open'), ('abc', 'No such open line')])
def test_an_unknown_line_is_404(v2, world, pair, made, action, line_id, words):  # noqa: F811
    before = _written(pair)
    response = write(v2, _path(line_id, action))
    assert response.status_code == 404, response.get_data(as_text=True)
    assert words in response.get_data(as_text=True)
    assert _written(pair) == before


@pytest.mark.parametrize('what', ['a set', 'an unknown number', 'color alone'])
def test_a_wrong_answer_is_422_and_writes_nothing(v2, coll, world, pair, made, what):  # noqa: F811
    line_id = made['lines'][0]
    _infer(coll, line_id, world)                       # without its rule, `color` alone would confirm this line
    color = _by_id(world)['color']
    body = {'a set': lambda: {'item': {'id': world.keep}, 'color': color},
            'an unknown number': lambda: _numbered('nothing-9', 5),
            'color alone': lambda: {'color': color}}[what]()
    before = _written(pair)
    response = write(v2, _path(line_id), body=body)
    assert response.status_code == 422, response.get_data(as_text=True)
    assert _written(pair) == before


# ---------- scopes ----------

@pytest.mark.parametrize('action', ['match', 'refuse'])
def test_match_and_refuse_need_the_write_scope(v2, coll, world, pair, made, action):  # noqa: F811
    line_id = made['lines'][0]
    _infer(coll, line_id, world)
    # making a token records an event of its own, so both are made before the state is taken
    reader = stored_token(pair, ['read'], 'synthetic-read')
    writer = stored_token(pair, ['write'], 'synthetic-write')
    before = _written(pair)
    assert write(v2, _path(line_id, action), token=reader).status_code == 403
    assert _written(pair) == before
    _ok(write(v2, _path(line_id, action), token=writer))
