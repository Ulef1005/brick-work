"""#1786, #1792: Add or Undo pressed again after a lost reply: the same answer, and nothing is added or undone twice.

The core already keeps these promises (a saved row returns its receipt; an undone batch has nothing left to undo), so these tests guard them."""
import io

from bs4 import BeautifulSoup
import pytest

from brickwork.web import views
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401  (fixtures)

NUMBER = '99999-9'                                  # not in the catalogue: added as unidentified, so no catalogue content is needed
XML = f'<INVENTORY><ITEM><ITEMTYPE>S</ITEMTYPE><ITEMID>{NUMBER}</ITEMID><QTY>2</QTY><CONDITION>U</CONDITION></ITEM></INVENTORY>'


@pytest.fixture(autouse=True)
def no_worker(monkeypatch):
    """The queued jobs stay queued: no background work changes the counts."""
    monkeypatch.setattr(views, 'bw_start_worker', lambda *args, **kwargs: None)


@pytest.fixture
def csrf(world, client):  # noqa: F811
    response = client.get('/manage/add')
    assert response.status_code == 200
    return BeautifulSoup(response.data, 'html.parser').select_one('#bw-add')['data-csrf']


def rows(client):  # noqa: F811
    """How many copies, stock rows, wishes and events the collection holds."""
    with client.application.app_context(), views._add_database(read_only=True) as db:
        return {table: db.execute(f'SELECT count(*) FROM main.{table}').fetchone()[0] for table in ('copy', 'stock', 'wish', 'event')}


def answer(response):
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def review_text(client, csrf):  # noqa: F811
    return answer(client.post('/manage/add/review', json=dict(type='set', where='owned', mode='paste', text=f'{NUMBER} x2', csrf_token=csrf)))


def review_upload(client, csrf, mode, content, name):  # noqa: F811
    return answer(client.post('/manage/add/review', content_type='multipart/form-data', data=dict(
        type='set', where='owned', mode=mode, csrf_token=csrf, file=(io.BytesIO(content), name))))


def confirm(client, csrf, proposal, decision, candidate=None):  # noqa: F811
    items = proposal['items'] if candidate is None else [proposal['items'][candidate]]
    return client.post('/manage/add/confirm', json=dict(
        token=proposal['token'], items=[dict(row, decision=decision) for row in items], candidate=candidate, csrf_token=csrf))


def confirm_twice(client, csrf, proposal, decision, copies, candidate=None):  # noqa: F811
    """Press Add twice with one review; the first press adds `copies` copies, the second returns the same receipts and writes nothing."""
    before = rows(client)
    first = answer(confirm(client, csrf, proposal, decision, candidate))
    once = rows(client)
    assert len(first['receipts']) == 1 and len(first['receipts'][0]['copies']) == copies
    assert once['copy'] == before['copy'] + copies
    second = answer(confirm(client, csrf, proposal, decision, candidate))
    assert second == first                          # the same batch, event ids and copy ids
    assert rows(client) == once
    return first


def test_add_pressed_again_returns_the_saved_receipts(client, csrf):  # noqa: F811
    confirm_twice(client, csrf, review_text(client, csrf), 'unidentified', 2)


def test_add_pressed_again_after_a_file_review(client, csrf):  # noqa: F811
    confirm_twice(client, csrf, review_upload(client, csrf, 'file', XML.encode(), 'list.xml'), 'unidentified', 2)


def test_add_pressed_again_after_a_photo_review(client, csrf, monkeypatch):  # noqa: F811
    """The recognition service is a stand-in that names the item added first."""
    from brickwork.core import identify
    from brickwork.core.sources import brickognize
    item = answer(confirm(client, csrf, review_text(client, csrf), 'unidentified'))['receipts'][0]['item_id']
    monkeypatch.setattr(brickognize, 'photo_bytes', lambda raw: raw)
    monkeypatch.setattr(identify, 'recognise', lambda *args, **kwargs: ([dict(item_id=item, score=.9)], []))
    proposal = review_upload(client, csrf, 'photo', b'synthetic photo', 'photo.jpg')
    assert proposal['candidates'] is True
    confirm_twice(client, csrf, proposal, 'another', 1, candidate=0)


def test_undo_pressed_again_says_undone(client, csrf):  # noqa: F811
    batch = answer(confirm(client, csrf, review_text(client, csrf), 'unidentified'))['batch']
    added = rows(client)
    first = answer(client.post('/manage/add/undo', json=dict(batch=batch, csrf_token=csrf)))
    undone = rows(client)
    assert first == {'message': 'Undone'}
    assert undone['event'] > added['event']
    second = answer(client.post('/manage/add/undo', json=dict(batch=batch, csrf_token=csrf)))
    assert second == first
    assert rows(client) == undone                   # no second undo row, nor any other event
