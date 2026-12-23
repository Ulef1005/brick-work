"""Repeat presses (#1786): a press sent again after a lost reply gets a plain answer and writes nothing twice. Build Scout's wishlist and Undo.
Flask test client on the rich fixture catalogue; no browser."""
from tests.app4 import app4, client, coll, csrf, pair, read, world  # noqa: F401 (fixtures)

PATH = '/workbench/build-scout'


def send(client, path, token, **data):
    return client.post(path, json=dict(csrf_token=token, **data))


def events(coll):
    return [tuple(row) for row in coll.db.execute('SELECT * FROM event ORDER BY id')]


def test_build_scout_wishlist_posted_twice_makes_one_wish(client, coll, world):
    token = csrf(client)
    first = send(client, f'{PATH}/{world.keep}/wishlist', token)
    assert first.status_code == 200 and first.get_json()['already'] is False
    written = events(coll)
    second = send(client, f'{PATH}/{world.keep}/wishlist', token)
    assert second.status_code == 200
    assert second.get_json() == {'message': 'Already on the wishlist', 'event_id': None, 'already': True}
    assert coll.db.execute('SELECT count(*) FROM wish WHERE item_id=? AND archived_at IS NULL', (world.keep,)).fetchone()[0] == 1
    assert events(coll) == written                                      # the second press wrote nothing


def test_build_scout_undo_posted_twice_undoes_once(client, coll, world):
    token = csrf(client)
    built = send(client, f'{PATH}/{world.keep}/build', token, lots=[], storages=[], loose=False, damaged=False)
    assert built.status_code == 200, built.get_data(as_text=True)
    event_id = built.get_json()['event_id']
    before = events(coll)
    first = send(client, f'{PATH}/undo', token, event_id=event_id)
    assert first.status_code == 200 and first.get_json()['message'] == 'Undone'
    undone = events(coll)
    assert undone != before
    second = send(client, f'{PATH}/undo', token, event_id=event_id)
    assert second.status_code == 200 and second.get_json() == {'message': 'Undone'}
    assert events(coll) == undone                                       # one undo: the second press wrote nothing
    assert coll.db.execute('SELECT quantity FROM stock WHERE id=?', (world.stock_figure,)).fetchone()[0] == 1
