"""API v2: saved views of the Sets list (#2016)."""
from contextlib import closing
import csv
import io

from brickwork.core.connect import connect
from tests.api2 import app4, call, coll, events, pair, stored_token, v2, validate, world, write  # noqa: F401 — the fixtures
from tests.app4 import STAMP, Coll

TAKEN = 'You already have a view with this name.'


def create(v2, name='Synthetic view', **fields):
    response = write(v2, '/views', body={'name': name, **fields})
    validate(response, 'post_views', '201')
    return response.json


def read(v2, identifier):
    response = call(v2, f'/views/{identifier}')
    validate(response, 'get_views_by_id')
    return response.json['data']


def listed(v2, query=''):
    response = call(v2, '/views' + query)
    validate(response, 'get_views')
    return response.json['data']


def test_create_list_and_read(v2, world, pair):
    body = create(v2, sort='name', direction='desc')
    view = body['data']
    assert view['name'] == 'Synthetic view' and view['sort'] == 'name' and view['direction'] == 'desc' and view['filters'] == {}
    assert body['undo_url'].endswith(f"/events/{body['event_id']}/undo")
    assert [v['id'] for v in listed(v2)] == [view['id']]
    assert read(v2, view['id'])['name'] == 'Synthetic view'
    assert len(events(pair, "entity_kind='saved_view'")) == 1
    assert call(v2, '/views/' + '0' * 32).status_code == 404


def test_rename_and_change_keep_what_is_not_sent(v2, world):
    identifier = create(v2, query='first', sort='name')['data']['id']
    renamed = write(v2, f'/views/{identifier}', 'patch', body={'name': 'Renamed'})
    validate(renamed, 'patch_views_by_id')
    assert renamed.json['data']['name'] == 'Renamed' and renamed.json['data']['query'] == 'first'
    changed = write(v2, f'/views/{identifier}', 'patch', body={'direction': 'desc'})
    validate(changed, 'patch_views_by_id')
    data = changed.json['data']
    assert data['name'] == 'Renamed' and data['query'] == 'first' and data['sort'] == 'name' and data['direction'] == 'desc'
    same = write(v2, f'/views/{identifier}', 'patch', body={'direction': 'desc'})
    assert same.status_code == 200 and same.json['event_id'] is None


def test_undo_of_a_change_brings_the_old_settings_back(v2, world):
    identifier = create(v2)['data']['id']
    changed = write(v2, f'/views/{identifier}', 'patch', body={'query': 'later'})
    assert write(v2, f"/events/{changed.json['event_id']}/undo").status_code == 200
    assert read(v2, identifier)['query'] == ''


def test_delete_and_restore(v2, world):
    identifier = create(v2)['data']['id']
    deleted = write(v2, f'/views/{identifier}', 'delete')
    validate(deleted, 'delete_views_by_id')
    assert deleted.json['data']['archived_at']
    assert call(v2, f'/views/{identifier}').status_code == 404
    assert call(v2, f'/views/{identifier}/sets').status_code == 404
    assert write(v2, f'/views/{identifier}', 'delete').status_code == 404
    assert write(v2, f'/views/{identifier}', 'patch', body={'name': 'Gone'}).status_code == 404
    assert listed(v2) == [] and [v['id'] for v in listed(v2, '?archived=true')] == [identifier]
    restored = write(v2, f'/views/{identifier}/restore')
    validate(restored, 'post_views_by_id_restore')
    assert restored.json['data']['archived_at'] is None and [v['id'] for v in listed(v2)] == [identifier]


def test_the_sets_their_total_and_the_csv_lines_are_the_count(v2, world):
    identifier = create(v2)['data']['id']
    count = listed(v2)[0]['count']
    assert count >= 1
    response = call(v2, f'/views/{identifier}/sets')
    validate(response, 'get_views_by_id_sets')
    assert response.json['page']['total'] == count and len(response.json['data']) == count
    exported = call(v2, f'/views/{identifier}/export.csv')
    validate(exported, 'get_views_by_id_export_csv')
    lines = list(csv.reader(io.StringIO(exported.get_data(as_text=True))))
    assert lines[0][:2] == ['Number', 'Name'] and len(lines) - 1 == count


def test_a_name_in_use_is_refused(v2, world):
    create(v2)
    other = create(v2, 'Other')['data']['id']
    for response in (write(v2, '/views', body={'name': 'synthetic VIEW'}),
                     write(v2, f'/views/{other}', 'patch', body={'name': 'Synthetic view'})):
        assert response.status_code == 409 and TAKEN in response.get_data(as_text=True)


def test_restore_and_undo_refuse_a_taken_name(v2, world):
    identifier = create(v2)['data']['id']
    deleted = write(v2, f'/views/{identifier}', 'delete')
    create(v2, 'synthetic VIEW')
    restored = write(v2, f'/views/{identifier}/restore')
    assert restored.status_code == 409 and TAKEN in restored.get_data(as_text=True)
    undone = write(v2, f"/events/{deleted.json['event_id']}/undo")
    assert undone.status_code >= 400 and TAKEN in undone.get_data(as_text=True)
    assert call(v2, f'/views/{identifier}').status_code == 404


def test_patch_keeps_a_filter_whose_target_is_gone(v2, world, pair):
    with closing(connect(pair)) as db:
        shelf = Coll(db).storage('Gone shelf')
    identifier = create(v2, filters={'storage': shelf})['data']['id']
    with closing(connect(pair)) as db:
        Coll(db).sql('UPDATE main.storage SET archived_at=? WHERE id=?', (STAMP, shelf))
    changed = write(v2, f'/views/{identifier}', 'patch', body={'direction': 'desc'})
    validate(changed, 'patch_views_by_id')
    assert changed.json['data']['direction'] == 'desc' and changed.json['data']['filters'] == {'storage': shelf}
    refused = write(v2, f'/views/{identifier}', 'patch', body={'filters': {'storage': 'does-not-exist'}})
    assert refused.status_code >= 400 and 'Unknown storage' in refused.get_data(as_text=True)


def test_the_csv_never_carries_a_stored_source_key(v2, world, pair, monkeypatch):
    secret = 'synthetic-stored-source-key-2016'
    identifier = create(v2)['data']['id']
    with closing(connect(pair)) as db:
        c = Coll(db)
        c.sql('UPDATE main.copy SET storage_id=? WHERE archived_at IS NULL', (c.storage(secret),))
    # `known_secrets` is what reads the stored source keys; it stands in for one here.
    monkeypatch.setattr('brickwork.api2.views.known_secrets', lambda db: [secret], raising=False)
    exported = call(v2, f'/views/{identifier}/export.csv')
    assert exported.status_code == 409
    assert secret not in exported.get_data(as_text=True)


def test_a_read_only_token_cannot_write(v2, world, pair):
    identifier = create(v2)['data']['id']
    token = stored_token(pair, ['read'])
    assert call(v2, f'/views/{identifier}', token=token).status_code == 200
    assert write(v2, '/views', body={'name': 'Refused'}, token=token).status_code == 403
    assert write(v2, f'/views/{identifier}', 'patch', body={'name': 'Refused'}, token=token).status_code == 403
    assert write(v2, f'/views/{identifier}', 'delete', token=token).status_code == 403
    assert write(v2, f'/views/{identifier}/restore', token=token).status_code == 403
    assert [v['name'] for v in listed(v2)] == ['Synthetic view']
