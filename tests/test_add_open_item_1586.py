"""Opening a set on the Add page and appending it to a kept review (#1586 slice 3, #1981). Invented data only, no network."""
import json
import time

from bs4 import BeautifulSoup
import pytest

from brickwork.core import add
from brickwork.web import add_kept, views
from tests.app4 import app4, client, coll, csrf, pair  # noqa: F401 (fixtures)
from tests.test_model_on_tap_1586 import _count, keep, source, workers  # noqa: F401 (fixtures)

TABLES = ('wish', 'copy', 'job', 'event')


def _counts(coll):
    return {table: _count(coll, table) for table in TABLES}


def _get(client, address):
    answer = client.get(address)
    assert answer.status_code == 200
    return BeautifulSoup(answer.data, 'html.parser'), answer.text


def _review_set(client, token, item_id, where='owned', kept=None, mode='search'):
    body = dict(csrf_token=token, type='set', mode=mode, where=where,
                items=[dict(item_id=item_id, quantity=1, color_id=None)])
    if kept is not None:
        body['kept'] = kept
    return client.post('/manage/add/review', json=body)


def _sign(app4, body):
    with app4.app_context():
        return views.bw_add_signer().dumps(body)


def _kept_body(owner, **changes):
    body = dict(items=[], unresolved=[], batch='kept-batch', owner=owner, mode='search', photo=None)
    body.update(changes)
    return body


# --- 1. GET /manage/add with a valid open item -----------------------------------------------------

@pytest.mark.parametrize('where', ['wishlist', 'owned'])
def test_get_open_item_sets_attributes_radios_and_writes_nothing(source, client, coll, keep, where):
    before = _counts(coll)
    soup, _ = _get(client, f'/manage/add?item={keep}&where={where}&type=part&mode=paste')
    root = soup.select_one('#bw-add')
    assert root['data-open-item'] == str(keep)
    assert root['data-open-where'] == where
    assert [i['value'] for i in soup.select('input[name=where][checked]')] == [where]
    assert [i['value'] for i in soup.select('input[name=type][checked]')] == ['set']
    assert [i['value'] for i in soup.select('input[name=mode][checked]')] == ['search']
    assert _counts(coll) == before


# --- 2. GET /manage/add with invalid open-item parameters ------------------------------------------

def test_get_open_item_ignores_invalid_values(source, client, coll, keep):
    part = coll.item('parts', '3001')
    queries = [
        'item=999999999&where=wishlist',
        f'item={part}&where=owned',
        'item=abc&where=wishlist',
        'item=-1&where=owned',
        'item=5%27&where=wishlist',
        'item=0&where=owned',
        f"item={'1' * 25}&where=wishlist",
        f'item={keep}&where=photo',
        f'item={keep}&where=loose',
        f'item={keep}',
    ]
    for query in queries:
        soup, _ = _get(client, f'/manage/add?{query}')
        root = soup.select_one('#bw-add')
        assert not root.has_attr('data-open-item'), query
        assert not root.has_attr('data-open-where'), query


# --- 3. ?back=search -------------------------------------------------------------------------------

def test_get_back_search_flag_only_for_exact_value(source, client):
    soup, _ = _get(client, '/manage/add?back=search')
    assert soup.select_one('#bw-add').has_attr('data-back-search')

    bad_soup, bad_html = _get(client, '/manage/add?back=https://evil.example/')
    assert not bad_soup.select_one('#bw-add').has_attr('data-back-search')
    assert 'evil.example' not in bad_html


# --- 4. Appending to a kept review and confirming both once ----------------------------------------

def test_review_with_kept_merges_and_confirms_both_once(source, client, coll, keep):
    set_a = keep
    set_b = coll.item('sets', '2070-1')
    token = csrf(client)

    first = _review_set(client, token, set_a, where='owned')
    assert first.status_code == 200
    first_json = first.get_json()
    assert 'merged' not in first_json

    second = _review_set(client, token, set_b, where='wishlist', kept=first_json['token'])
    assert second.status_code == 200
    second_json = second.get_json()
    assert second_json['merged'] is True
    assert second_json['candidates'] is False
    assert second_json['batch'] == first_json['batch']
    assert [row['item_id'] for row in second_json['items']] == [set_b]
    assert second_json['unresolved'] == []

    rows = json.loads(json.dumps(first_json['items'] + second_json['items']))
    before = {table: _count(coll, table) for table in ('wish', 'copy')}
    confirmed = client.post('/manage/add/confirm', json=dict(
        csrf_token=token, token=second_json['token'], items=rows,
    ))
    assert confirmed.status_code == 200, confirmed.get_json()
    receipts = confirmed.get_json()['receipts']
    assert [r['item_id'] for r in receipts] == [set_a, set_b]
    assert {table: _count(coll, table) for table in ('wish', 'copy')} == dict(
        wish=before['wish'] + 1, copy=before['copy'] + 1,
    )

    again = client.post('/manage/add/confirm', json=dict(
        csrf_token=token, token=second_json['token'], items=rows,
    ))
    assert again.status_code == 200, again.get_json()
    assert again.get_json()['receipts'] == receipts
    assert {table: _count(coll, table) for table in ('wish', 'copy')} == dict(
        wish=before['wish'] + 1, copy=before['copy'] + 1,
    )


# --- 5. A kept paste review keeps its unresolved lines ---------------------------------------------

def test_review_with_kept_paste_keeps_unresolved_lines(source, client, coll, keep):
    part_a = coll.item('parts', '3001')
    part_b = coll.item('parts', '3023')
    for part in (part_a, part_b):
        if coll.db.execute('SELECT 1 FROM main.item WHERE id=?', (part,)).fetchone() is None:
            coll.project(part)
    coll.link(part_a, 'dup-key', kind='P')
    coll.link(part_b, 'dup-key', kind='P')

    token = csrf(client)
    first = client.post('/manage/add/review', json=dict(
        csrf_token=token, type='part', mode='paste', where='loose', text='3001 x1\ndup-key',
    ))
    assert first.status_code == 200
    first_json = first.get_json()
    assert len(first_json['unresolved']) == 1 and 'matches 2 items' in first_json['unresolved'][0]['reason']

    second = _review_set(client, token, keep, where='owned', kept=first_json['token'])
    assert second.status_code == 200
    second_json = second.get_json()
    assert second_json['merged'] is True
    assert second_json['batch'] == first_json['batch']
    assert [row['item_id'] for row in second_json['items']] == [keep]
    assert second_json['unresolved'] == first_json['unresolved']


# --- 6. Refused kept tokens ------------------------------------------------------------------------

def test_review_with_kept_refuses_bad_tokens_and_writes_nothing(source, app4, client, coll, keep, monkeypatch):
    token = csrf(client)
    now = time.time()
    with monkeypatch.context() as mp:
        mp.setattr(time, 'time', lambda: now - 3601)
        old_token = _sign(app4, _kept_body(token))

    cases = [
        ('broken', 'not-a-valid-token', 'search', True),
        ('non-string', 123, 'search', True),
        ('missing keys', _sign(app4, dict(owner=token)), 'search', True),
        ('other owner', _sign(app4, _kept_body('other-owner')), 'search', True),
        ('old token', old_token, 'search', True),
        ('photo mode', _sign(app4, _kept_body(token, mode='photo')), 'search', True),
        ('photo data', _sign(app4, _kept_body(token, photo='YWJj')), 'search', True),
        ('origin', _sign(app4, _kept_body(token, origin='bricklink')), 'search', True),
        ('wrong mode', _sign(app4, _kept_body(token)), 'paste', True),
        ('over 500 rows', _sign(app4, _kept_body(token, items=[dict(item_id=keep, quantity=1, color_id=None)] * 500)), 'search', False),
    ]

    before = _counts(coll)
    real_resolve = add.resolve
    for label, kept, mode, block_resolve in cases:
        with monkeypatch.context() as mp:
            if block_resolve:
                mp.setattr(add, 'resolve', lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError(f'resolve ran for {label}')))
            else:
                mp.setattr(add, 'resolve', real_resolve)
            answer = _review_set(client, token, keep, where='owned', kept=kept, mode=mode)
        assert answer.status_code == 400, label
        assert answer.get_json()['error'] == add_kept.REFUSED, label
        assert _counts(coll) == before, label


# --- 7. Without kept there is no merged key --------------------------------------------------------

def test_review_without_kept_has_no_merged_key(source, client, coll, keep):
    token = csrf(client)
    answer = _review_set(client, token, keep, where='owned')
    assert answer.status_code == 200
    assert 'merged' not in answer.get_json()
