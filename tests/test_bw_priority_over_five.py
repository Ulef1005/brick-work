"""A priority above five is kept and shown as its own checked segment (#732)."""
from bs4 import BeautifulSoup

from tests.app4 import app4, client, coll, csrf, pair, post, read, world  # noqa: F401 (fixtures)


def sheet(client, url):
    return BeautifulSoup(client.get(url).text, 'html.parser').select_one('dialog#bc-edit')


def wish_url(w):
    return f'/collection/wishes/{w.wish_part}'


def priority(read, wish):
    with read() as db:
        return db.execute('SELECT priority FROM wish WHERE id=?', (wish,)).fetchone()[0]


def test_a_priority_above_five_is_shown_as_its_own_checked_segment_and_kept(world, read, client):
    token = csrf(client)
    w = world
    r = post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': '40'})
    assert r.status_code == 200, r.json
    assert priority(read, w.wish_part) == 40
    radios = sheet(client, wish_url(w)).select('fieldset.bc-priority input[name=priority]')
    assert [i['value'] for i in radios] == ['1', '2', '3', '4', '5', '40', '']
    assert [i['value'] for i in radios if i.has_attr('checked')] == ['40']
