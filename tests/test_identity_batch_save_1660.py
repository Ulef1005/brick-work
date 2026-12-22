"""The pending-save flow of the Unresolved items page: one batch save and one Undo of it (issue #1660). Invented fixture data only."""
import json
from pathlib import Path
import re

from bs4 import BeautifulSoup
import pytest

from brickwork.core import identity_admin
from tests.app4 import STAMP, app4, client, coll, csrf, pair, table_digest, world  # noqa: F401  (the fixtures)
from tests.test_bw_admin_identity import tie
from tests.test_identity_colour import _part_colours

CSS = Path(__file__).resolve().parents[1] / 'static' / 'web' / 'toni' / 'bw-identity.css'


def save(client, changes, token=None):
    """Post one `save_batch`; a list of changes is sent as JSON, a string as it is."""
    return client.post('/manage/unresolved', data={'csrf_token': token or csrf(client), 'action': 'save_batch',
                                                   'changes': changes if isinstance(changes, str) else json.dumps(changes)},
                       headers={'Accept': 'application/json'})


def saved_batch(client, changes):
    """Save `changes` and return the answer of a batch that was saved whole."""
    response = save(client, changes)
    assert response.status_code == 200
    answer = response.get_json()
    assert answer['refused'] == []
    assert [s['index'] for s in answer['saved']] == list(range(len(changes)))
    assert all(s['event_id'] for s in answer['saved'])
    assert answer['event_id'] == answer['saved'][0]['event_id']
    return answer


def colour_row(coll, item):
    """A stock row of `item` in a colour it is not known in: `(stock id, held colour, known colour)`."""
    known, unknown = _part_colours(coll.db, item)
    return coll.add_stock('part', item, colour=unknown, quantity=2, condition='used'), unknown, known


def recolour(item, stock, colour):
    return {'action': 'change_colour', 'item': str(item), 'stock': stock, 'colour': str(colour)}


def colour_of(db, stock):
    return db.execute('SELECT color_id FROM main.stock WHERE id=?', (stock,)).fetchone()[0]


def events(db):
    return db.execute('SELECT count(*) FROM main.event').fetchone()[0]


def merged_into(db, item):
    return db.execute('SELECT merged_into FROM main.item WHERE id=?', (item,)).fetchone()[0]


def test_batch_saves_a_merge(coll, client, world):
    local = tie(coll, world)
    saved_batch(client, [{'action': 'merge', 'item': str(local), 'target': str(world.brick)}])
    assert merged_into(coll.db, local) == world.brick


def test_batch_saves_a_guess(coll, client, world):
    """`reject_all` removes the guess of the item."""
    coll.link(world.brick, '3001x', kind='P', status='to_check')
    saved_batch(client, [{'action': 'reject_all', 'item': str(world.brick)}])
    assert coll.db.execute("SELECT 1 FROM main.item_link WHERE provider_key='3001x'").fetchone() is None


def test_batch_saves_a_colour_change(coll, client, world):
    stock, _, known = colour_row(coll, world.brick)
    saved_batch(client, [recolour(world.brick, stock, known)])
    assert colour_of(coll.db, stock) == known


def test_batch_saves_settle_move_link(coll, client, world):
    db = coll.db
    coll.sql("INSERT INTO item_provider_status(item_id,provider,status,reason,evidence_json,checked_at) VALUES(?,'bricklink','to_check','no_candidate',NULL,?)",
             (world.figure, STAMP))
    moving = coll.local('gear', 'A thing to move')
    coll.add_stock('gear', moving, quantity=1, condition='used')
    saved_batch(client, [{'action': 'settle', 'item': str(world.figure), 'provider': 'bricklink', 'reason': 'no_candidate'},
                         {'action': 'move_kind', 'item': str(moving), 'kind': 'book'},
                         {'action': 'link', 'item': str(world.mystery), 'number': '4711'}])
    assert db.execute('SELECT status FROM main.item_provider_status WHERE item_id=?', (world.figure,)).fetchone()[0] == 'unmatched'
    assert db.execute('SELECT kind FROM main.item WHERE id=?', (moving,)).fetchone()[0] == 'book'
    assert tuple(db.execute('SELECT provider_key, status FROM main.item_link WHERE item_id=?', (world.mystery,)).fetchone()) == ('4711', 'manual')


def test_refused_change_leaves_the_others_saved(coll, client, world):
    db = coll.db
    stock, _, known = colour_row(coll, world.brick)
    before = events(db)
    response = save(client, [recolour(world.brick, stock, known), recolour(world.brick, 'no-such-row', known)])
    assert response.status_code == 200
    answer = response.get_json()
    assert [s['index'] for s in answer['saved']] == [0]
    assert [r['index'] for r in answer['refused']] == [1]
    assert answer['refused'][0]['reason']
    assert answer['event_id'] == answer['saved'][0]['event_id']
    assert colour_of(db, stock) == known
    assert events(db) == before + 1


def test_one_undo_reverts_the_whole_save(coll, client, world):
    db = coll.db
    local = tie(coll, world)
    stock, held, known = colour_row(coll, world.plate)
    before = table_digest(db)
    answer = saved_batch(client, [recolour(world.plate, stock, known), {'action': 'merge', 'item': str(local), 'target': str(world.brick)}])
    assert colour_of(db, stock) == known and merged_into(db, local) == world.brick
    response = client.post('/manage/unresolved', data={'csrf_token': csrf(client), 'action': 'undo', 'event': str(answer['event_id'])})
    assert response.status_code == 302
    assert colour_of(db, stock) == held and merged_into(db, local) is None
    assert table_digest(db) == before


def test_undo_save_without_batch_delegates(coll, world):
    db = coll.db
    first, held, known = colour_row(coll, world.brick)
    second, _, plate_known = colour_row(coll, world.plate)
    step = identity_admin.change_stock_colour(db, first, known)
    identity_admin.change_stock_colour(db, second, plate_known)
    assert db.execute('SELECT operation_key FROM main.event WHERE id=?', (step['event_id'],)).fetchone()[0] is None
    identity_admin.undo_save(db, step['event_id'], via='app', actor=None)
    assert colour_of(db, first) == held
    assert colour_of(db, second) == plate_known


@pytest.mark.parametrize('token', [None, 'wrong'])
def test_save_batch_needs_csrf(coll, client, world, token):
    db = coll.db
    stock, held, known = colour_row(coll, world.brick)
    csrf(client)
    before = events(db)
    data = {'action': 'save_batch', 'changes': json.dumps([recolour(world.brick, stock, known)])}
    if token is not None:
        data['csrf_token'] = token
    assert client.post('/manage/unresolved', data=data, headers={'Accept': 'application/json'}).status_code == 400
    assert colour_of(db, stock) == held and events(db) == before


def test_save_batch_closed_when_not_editable(coll, client, world, monkeypatch):
    db = coll.db
    stock, held, known = colour_row(coll, world.brick)
    token = csrf(client)
    before = events(db)
    monkeypatch.setattr('brickwork.api.read_only', lambda: True)
    assert save(client, [recolour(world.brick, stock, known)], token=token).status_code == 403
    assert colour_of(db, stock) == held and events(db) == before


@pytest.mark.parametrize('changes', ['[]', 'not json'])
def test_empty_or_bad_batch_is_refused(coll, client, world, changes):
    db = coll.db
    before, count = table_digest(db), events(db)
    response = save(client, changes)
    assert response.status_code == 400
    assert response.get_json()['error']
    assert table_digest(db) == before and events(db) == count


def test_colour_select_starts_with_no_choice(coll, client, world):
    """The held colour is not preselected."""
    colour_row(coll, world.brick)
    response = client.get('/manage/unresolved')
    assert response.status_code == 200
    selects = BeautifulSoup(response.data, 'html.parser').select('select[name=colour]')
    assert selects, 'the page has no select named colour'
    for select in selects:
        options = select.select('option')
        assert len(options) > 1
        assert (options[0].get('value'), options[0].get_text().strip()) == ('', 'Pick a colour')
        assert not any(option.has_attr('selected') for option in options[1:])


def test_css_lets_chips_wrap():
    """A text check of the style sheet, weaker than a measured layout check."""
    css = re.sub(r'/\*.*?\*/', '', CSS.read_text(encoding='utf-8'), flags=re.S)
    rules = [([s.strip() for s in selectors.split(',')], body) for selectors, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css)]

    def body_of(selector):
        return ';'.join(body for selectors, body in rules if selector in selectors)

    chip = body_of('.bu-colours .bc-colour')
    assert 'white-space:normal' in chip and 'overflow-wrap:anywhere' in chip
    tags = body_of('.bu-cand-tags')
    assert 'flex-wrap:wrap' in tags and 'min-width:0' in tags
    cand_tag = body_of('.bu-guess .bi-tag')
    assert cand_tag.strip()
    assert 'max-width:100%' in cand_tag and 'white-space:normal' in cand_tag and 'overflow-wrap:anywhere' in cand_tag
