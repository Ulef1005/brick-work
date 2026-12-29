"""#2017: the browser routes of the saved views and the views the Sets page is given."""
from contextlib import closing
import csv
import io
import uuid

# The app fixtures come before any `brickwork.web` import, so the web package is loaded the way the other page tests load it.
from tests.app4 import STAMP, app4, client, coll, csrf, pair, world  # noqa: F401 (fixtures)

from brickwork.core import collection, export_page, list_exports, saved_views
from brickwork.core.connect import connect

TAKEN = 'You already have a view with this name.'


def post(client, token, action, **body):
    return client.post(f'/collection/views/{action}', json=dict(csrf_token=token, **body))


def create(client, token, name='Synthetic view', **fields):
    response = post(client, token, 'create', name=name, **fields)
    assert response.status_code == 200, response.text[-1500:]
    return response.json


def views_of(pair, identifier=None):
    from brickwork.web import saved_view_views
    with closing(connect(pair)) as db:
        return saved_view_views.page_views(db, collection.listing(db, 'S'), identifier)


def test_create_and_the_sets_page_has_the_view(world, coll, client, pair):
    made = create(client, csrf(client), sort='name', direction='desc')
    assert made['message'] == 'Saved' and made['event_id']
    assert made['url'] == f"/collection/sets?view={made['view_id']}"
    assert client.get('/collection/sets').status_code == 200
    views, opened = views_of(pair)
    assert opened is None and [v['id'] for v in views] == [made['view_id']]
    view = views[0]
    assert view['name'] == 'Synthetic view' and view['sort'] == 'name' and view['direction'] == 'desc' and view['filters'] == {}
    assert view['count'] >= 1 and view['gone'] == {} and view['has_gone'] is False and view['updated_at']


def test_an_opened_view(world, coll, client, pair):
    identifier = create(client, csrf(client))['view_id']
    assert client.get(f'/collection/sets?view={identifier}').status_code == 200
    assert views_of(pair, identifier)[1]['id'] == identifier
    assert views_of(pair, '0' * 32)[1] is None
    assert client.get('/collection/sets?view=' + '0' * 32).status_code == 200


def test_rename_and_change_keep_what_is_not_sent(world, coll, client, pair):
    token = csrf(client)
    identifier = create(client, token, query='first', sort='name')['view_id']
    renamed = post(client, token, 'rename', id=identifier, name='Renamed')
    assert renamed.status_code == 200 and renamed.json['message'] == 'Saved' and renamed.json['event_id']
    changed = post(client, token, 'change', id=identifier, direction='desc')
    assert changed.status_code == 200 and changed.json['event_id']
    view = views_of(pair, identifier)[1]
    assert view['name'] == 'Renamed' and view['query'] == 'first' and view['sort'] == 'name' and view['direction'] == 'desc'
    same = post(client, token, 'change', id=identifier, direction='desc')
    assert same.status_code == 200 and same.json['event_id'] is None


def test_a_name_in_use_is_refused(world, coll, client):
    token = csrf(client)
    create(client, token)
    other = create(client, token, 'Other')['view_id']
    for response in (post(client, token, 'create', name='synthetic VIEW'),
                     post(client, token, 'rename', id=other, name='Synthetic view')):
        assert response.status_code == 400 and response.json['message'] == TAKEN


def test_delete_restore_and_undo(world, coll, client, pair):
    token = csrf(client)
    identifier = create(client, token)['view_id']
    deleted = post(client, token, 'delete', id=identifier)
    assert deleted.status_code == 200 and deleted.json['message'] == 'Deleted'
    assert views_of(pair)[0] == []
    assert client.get(f'/collection/views/{identifier}/export.csv').status_code == 404
    undone = post(client, token, 'undo', event_id=deleted.json['event_id'])
    assert undone.status_code == 200 and undone.json['message'] == 'Undone'
    assert [v['id'] for v in views_of(pair)[0]] == [identifier]
    again = post(client, token, 'undo', event_id=deleted.json['event_id'])     # pressed again after a lost reply
    assert again.status_code == 200 and again.json['message'] == 'Undone'
    assert post(client, token, 'delete', id=identifier).status_code == 200
    restored = post(client, token, 'restore', id=identifier)
    assert restored.status_code == 200 and restored.json['message'] == 'Restored' and restored.json['event_id']
    assert [v['id'] for v in views_of(pair)[0]] == [identifier]


def test_an_unknown_action_and_missing_values(world, coll, client):
    token = csrf(client)
    assert post(client, token, 'nothing').status_code == 404
    assert post(client, token, 'create').status_code == 400
    assert post(client, token, 'delete', id='0' * 32).status_code == 400


def test_the_csv_has_the_header_and_a_line_per_set(world, coll, client, pair):
    identifier = create(client, csrf(client))['view_id']
    count = views_of(pair)[0][0]['count']
    assert count >= 1
    response = client.get(f'/collection/views/{identifier}/export.csv')
    assert response.status_code == 200 and response.mimetype == 'text/csv'
    assert response.headers['Content-Disposition'] == 'attachment; filename=view.csv'
    assert response.headers['Cache-Control'] == 'no-store'
    lines = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
    assert lines[0] == list(list_exports.VIEW) and len(lines) - 1 == count
    assert client.get('/collection/views/' + '0' * 32 + '/export.csv').status_code == 404


def test_a_read_only_instance_refuses_the_write(world, coll, client, pair, app4):
    token = csrf(client)
    calls = (
        ('create', dict(name='Read only')),
        ('rename', dict(id='0' * 32, name='Read only')),
        ('change', dict(id='0' * 32, sort='name')),
        ('delete', dict(id='0' * 32)),
        ('restore', dict(id='0' * 32)),
        ('undo', dict(event_id=1)),
    )
    app4.config['BW_READ_ONLY'] = True
    try:
        for action, fields in calls:
            response = post(client, token, action, **fields)
            assert response.status_code == 403, f'{action}: {response.status_code} {response.text[-500:]}'
    finally:
        app4.config['BW_READ_ONLY'] = False
    assert views_of(pair)[0] == []


def _add_custom_copy(coll, name, *, year=2024):
    item_id = coll.local('set', name, year=year)
    cols = {r[1] for r in coll.db.execute('PRAGMA main.table_xinfo("copy")') if r[6] == 0}
    values = dict(
        id=uuid.uuid4().hex,
        item_id=item_id,
        inventory_source='none',
        inventory_version=None,
        inventory_digest='none',
        condition='used',
        completeness='complete',
        storage_id=None,
        place_id=None,
        created_at=coll.tick(),
        updated_at=STAMP,
        archived_at=None,
    )
    values = {k: v for k, v in values.items() if k in cols}
    placeholders = ','.join('?' for _ in values)
    coll.sql(f'INSERT INTO main.copy({",".join(values)}) VALUES({placeholders})', tuple(values.values()))
    return item_id, values['id']


def test_page_views_counts_once_and_matches_sets(coll, monkeypatch):
    from brickwork.web import saved_view_views

    status_id = coll.flag('Rare', 'status')
    tag_id = coll.flag('Rare', 'tag')
    single = coll.add_copy('1000-1', condition='used', completeness='complete')
    coll.tag('copy', single, status_id)
    coll.add_copy('2070-1', condition='used', completeness='complete')
    _, custom_copy = _add_custom_copy(coll, 'Custom Castle', year=2024)
    coll.tag('copy', custom_copy, status_id)
    coll.tag('copy', custom_copy, tag_id)

    v_all = saved_views.create(coll.db, 'All')['id']
    v_two = saved_views.create(coll.db, 'Both rare', filters={'flag': status_id, 'tag': tag_id})['id']
    v_custom = saved_views.create(coll.db, 'Custom', query='Custom Castle')['id']

    rows = collection.listing(coll.db, 'S')
    expected_live = {vid: saved_views.sets(coll.db, vid, rows=rows)['count'] for vid in (v_all, v_two, v_custom)}
    assert expected_live == {v_all: 3, v_two: 1, v_custom: 1}

    listing_calls = 0
    filter_calls = 0
    real_listing = collection.listing
    real_filter = export_page.filter_collection

    def counting_listing(*args, **kwargs):
        nonlocal listing_calls
        listing_calls += 1
        return real_listing(*args, **kwargs)

    def counting_filter(*args, **kwargs):
        nonlocal filter_calls
        filter_calls += 1
        return real_filter(*args, **kwargs)

    monkeypatch.setattr(collection, 'listing', counting_listing)
    monkeypatch.setattr(export_page, 'filter_collection', counting_filter)

    views, opened = saved_view_views.page_views(coll.db, rows, v_two)
    assert listing_calls == 0
    assert filter_calls == len(views) == 3
    assert opened is not None and opened['id'] == v_two
    assert {v['id']: v['count'] for v in views} == expected_live

    shelf = coll.storage('Gone shelf')
    v_gone = saved_views.create(coll.db, 'Gone', filters={'storage': shelf})['id']
    coll.sql('UPDATE main.storage SET archived_at=? WHERE id=?', (STAMP, shelf))

    filter_calls = 0
    views, opened = saved_view_views.page_views(coll.db, rows, v_gone)
    assert listing_calls == 0
    assert filter_calls == 3
    assert opened is not None and opened['id'] == v_gone and opened['count'] == 0
    expected_all = {**expected_live, v_gone: saved_views.sets(coll.db, v_gone, rows=rows)['count']}
    assert expected_all[v_gone] == 0
    assert {v['id']: v['count'] for v in views} == expected_all


def test_page_views_carries_flag_names_and_api_body_omits_them(coll):
    from brickwork.api2 import views as api_views
    from brickwork.web import saved_view_views

    status_id = coll.flag('Alpha', 'status')
    tag_id = coll.flag('Beta', 'tag')
    vid = saved_views.create(coll.db, 'Flagged', filters={'flag': status_id, 'tag': tag_id})['id']
    rows = collection.listing(coll.db, 'S')
    _, opened = saved_view_views.page_views(coll.db, rows, vid)
    assert opened['flag_names'] == {'flag': 'Alpha', 'tag': 'Beta'}
    body = api_views.view_body(opened)
    assert 'flag_names' not in body
    assert 'flag_ids' not in body
    assert 'gone_names' not in body
