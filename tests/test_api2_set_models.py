"""API v2: `GET /sets/by-number/{no}/models` (#1101 slice 1)."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from brickwork.api2 import models as models_api
from brickwork.core import collection, models3d
from brickwork.store4 import ldraw
from tests.api2 import call, stored_token, v2, validate, write  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model3d_full_view import _SYNTHETIC_SIDECAR, _seed_item
from tests.test_model3d_part import _mock_detail
from tests.test_model_buildable import pieces_of_model


def data(response):
    validate(response, 'get_sets_by_number_by_no_models')
    return response.json['data']


def test_never_checked_set_returns_empty_and_null_checked(v2, world):
    assert data(call(v2, '/sets/by-number/1000-1/models')) == {
        'models': [],
        'checked': None,
        'no_model': False,
    }


def test_kept_none_row_returns_no_model_and_checked_date(v2, coll, world):
    add_model(coll.db, world.keep, state='none', fetched_at=datetime(2026, 11, 15, 8, 30, tzinfo=timezone.utc))
    coll.db.commit()
    assert data(call(v2, '/sets/by-number/1000-1/models')) == {
        'models': [],
        'checked': '2026-11-15',
        'no_model': True,
    }


def test_models_ordered_by_position_with_expected_fields(v2, coll, world):
    pending = add_model(
        coll.db,
        world.keep,
        state='pending',
        position=2,
        title='Second Model',
        flags=['unofficial'],
        author='Author B',
        licence='CC-BY-4.0',
        omr_url='https://library.ldraw.org/omr/download/second.mpd',
    )
    ready = add_model(
        coll.db,
        world.keep,
        state='ready',
        position=0,
        title='First Model',
        flags=['submodels', 'complete'],
        author='Author A',
        licence='CC-BY-4.0',
        omr_url='https://library.ldraw.org/omr/download/first.mpd',
        triangles=42,
        converted_at=datetime(2026, 12, 1, 10, 20, 30, tzinfo=timezone.utc),
    )
    failed = add_model(
        coll.db,
        world.keep,
        state='failed',
        position=1,
        title='Broken Model',
        flags=[],
        author='Author C',
        licence='CC-BY-4.0',
        omr_url='https://library.ldraw.org/omr/download/broken.mpd',
    )
    found = add_model(
        coll.db,
        world.keep,
        state='found',
        position=3,
        title='Found Model',
        flags=['official'],
        author='Author D',
        licence='CC-BY-4.0',
        omr_url='https://library.ldraw.org/omr/download/found.mpd',
    )
    coll.db.commit()

    body = data(call(v2, '/sets/by-number/1000-1/models'))
    assert body['checked'] is None and body['no_model'] is False
    assert [m['id'] for m in body['models']] == [ready['id'], failed['id'], pending['id'], found['id']]

    expected_keys = {
        'id', 'title', 'flags', 'author', 'licence', 'omr_url', 'origin', 'link',
        'state', 'triangles', 'converted_at', 'display_url', 'still_url',
    }
    for item in body['models']:
        assert set(item) == expected_keys
        assert isinstance(item['flags'], list)

    first = body['models'][0]
    expected_digits = ''.join(ch for ch in ready['converted_at'] if ch.isdigit())
    assert first['state'] == 'ready'
    assert first['flags'] == ['submodels', 'complete']
    assert first['triangles'] == 42
    assert first['converted_at'] == ready['converted_at']
    assert first['display_url'] == f"/models/{ready['id']}.glb?v={expected_digits}"

    for other in body['models'][1:]:
        assert other['display_url'] is None


def test_unknown_set_number_matches_get_set_by_number(v2, world):
    response = call(v2, '/sets/by-number/99999-1/models')
    direct = call(v2, '/sets/by-number/99999-1')
    assert response.status_code == direct.status_code == 404
    assert response.json['code'] == direct.json['code']
    assert {k: v for k, v in response.json.items() if k != 'instance'} == {
        k: v for k, v in direct.json.items() if k != 'instance'
    }


def test_requires_read_token(v2, pair, world):
    assert call(v2, '/sets/by-number/1000-1/models', token=stored_token(pair, ['read'])).status_code == 200
    assert call(v2, '/sets/by-number/1000-1/models', token=None).status_code == 401


def _instance_data(response):
    validate(response, 'get_sets_by_number_by_no_models_by_id_instances_by_n')
    return response.json['data']


def _part_and_color(db, set_id):
    part_row = db.execute("SELECT id FROM catalogue.item WHERE born_namespace='parts' LIMIT 1").fetchone()
    if part_row is None:
        part_row = db.execute('SELECT id FROM catalogue.item WHERE id != ? ORDER BY id DESC LIMIT 1', (set_id,)).fetchone()
    part_id = part_row[0] if part_row is not None else set_id
    color_row = db.execute('SELECT id FROM catalogue.color WHERE id=4').fetchone()
    if color_row is None:
        color_row = db.execute('SELECT id FROM catalogue.color LIMIT 1').fetchone()
    color_id = color_row[0]
    return part_id, color_id


def _detail_for(set_id, part_id, color_id, *, missing=None):
    base = _mock_detail(set_id, part_id, missing=missing)
    if color_id == 4:
        return base

    def _detail(db, req_item_id, copy_id=None, colour=None):
        result = base(db, req_item_id, copy_id=copy_id, colour=colour)
        if req_item_id == set_id:
            result['consists'][0]['color_id'] = color_id
        return result

    return _detail


def _setup_instance_model(coll, world, monkeypatch, *, missing=1, copies=None):
    model = add_model(coll.db, world.keep, state='ready')
    coll.db.commit()
    part_id, color_id = _part_and_color(coll.db, world.keep)
    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(part_id, color_id), None, (part_id, color_id), None])
    monkeypatch.setattr(models3d, 'untied', lambda db, model_id: {1: 'not_on_list', 3: 'no_mapping'})
    monkeypatch.setattr(collection, 'detail', _detail_for(world.keep, part_id, color_id, missing=missing))
    if copies is not None:
        monkeypatch.setattr(collection, 'instance', lambda db, entity, item_id: copies.get(item_id) if entity == 'copy' else None)
    return model, part_id, color_id


def test_instance_tied_without_and_with_copy(v2, coll, world, monkeypatch):
    copies = {'c1': {'id': 'c1', 'item_id': world.keep, 'archived_at': None}}
    model, part_id, color_id = _setup_instance_model(coll, world, monkeypatch, missing=1, copies=copies)

    body = _instance_data(call(v2, f"/sets/by-number/1000-1/models/{model['id']}/instances/0"))
    assert set(body) == {
        'tied', 'item', 'color', 'ldraw_id', 'colour_code',
        'printed', 'cause', 'quantity', 'instances', 'missing', 'have',
    }
    assert body['tied'] is True
    assert body['item']['id'] == part_id
    assert body['color']['id'] == color_id
    assert body['cause'] is None
    assert body['quantity'] == 4
    assert body['instances'] == [0, 2]
    assert body['missing'] is None
    assert body['have'] is None

    copy_body = _instance_data(call(v2, f"/sets/by-number/1000-1/models/{model['id']}/instances/0?copy=c1"))
    assert copy_body['tied'] is True
    assert copy_body['item']['id'] == part_id
    assert copy_body['color']['id'] == color_id
    assert copy_body['quantity'] == 4
    assert copy_body['instances'] == [0, 2]
    assert copy_body['missing'] == 1
    assert copy_body['have'] == 3

    monkeypatch.setattr(collection, 'detail', _detail_for(world.keep, part_id, color_id, missing=None))
    unrecorded = _instance_data(call(v2, f"/sets/by-number/1000-1/models/{model['id']}/instances/0?copy=c1"))
    assert unrecorded['missing'] is None
    assert unrecorded['have'] is None


def test_instance_untied_unresolved_and_resolved(v2, coll, world, monkeypatch):
    model, part_id, color_id = _setup_instance_model(coll, world, monkeypatch)

    unmapped = _instance_data(call(v2, f"/sets/by-number/1000-1/models/{model['id']}/instances/1"))
    assert unmapped['tied'] is False
    assert unmapped['item'] is None
    assert unmapped['color'] is None
    assert unmapped['quantity'] is None
    assert unmapped['instances'] is None
    assert unmapped['cause'] == 'not_on_list'
    assert unmapped['missing'] is None
    assert unmapped['have'] is None

    no_mapping = _instance_data(call(v2, f"/sets/by-number/1000-1/models/{model['id']}/instances/3"))
    assert no_mapping['tied'] is False
    assert no_mapping['item'] is None
    assert no_mapping['color'] is None
    assert no_mapping['quantity'] is None
    assert no_mapping['instances'] is None
    assert no_mapping['cause'] == 'no_mapping'

    class _MappedResolver:
        def __init__(self, db):
            pass

        def resolve(self, ldraw_id, code, within=()):
            return SimpleNamespace(status='matched', item_id=part_id, color_id=color_id, printed=False, reason=None)

    monkeypatch.setattr(ldraw, 'Resolver', _MappedResolver)
    mapped = _instance_data(call(v2, f"/sets/by-number/1000-1/models/{model['id']}/instances/1"))
    assert mapped['tied'] is False
    assert mapped['item']['id'] == part_id
    assert mapped['color'] is None
    assert mapped['quantity'] is None
    assert mapped['instances'] is None
    assert mapped['cause'] == 'not_on_list'
    assert mapped['missing'] is None
    assert mapped['have'] is None


def test_instance_404_cases(v2, coll, world, monkeypatch):
    other_id = _seed_item(coll.db, name='api2-instance-other-set')
    copies = {
        'c2': {'id': 'c2', 'item_id': other_id, 'archived_at': None},
        'c3': {'id': 'c3', 'item_id': world.keep, 'archived_at': '2026-01-01T00:00:00Z'},
    }
    model, _, _ = _setup_instance_model(coll, world, monkeypatch, copies=copies)
    other_model = add_model(coll.db, other_id, state='ready')
    pending_model = add_model(coll.db, world.keep, state='pending')
    coll.db.commit()

    paths = [
        f"/sets/by-number/1000-1/models/{other_model['id']}/instances/0",
        f"/sets/by-number/1000-1/models/{pending_model['id']}/instances/0",
        f"/sets/by-number/1000-1/models/{model['id']}/instances/4",
        f"/sets/by-number/1000-1/models/{model['id']}/instances/x",
        f"/sets/by-number/1000-1/models/{model['id']}/instances/0?copy=c2",
        f"/sets/by-number/1000-1/models/{model['id']}/instances/0?copy=c3",
        f"/sets/by-number/1000-1/models/{model['id']}/instances/0?copy=c999",
    ]
    for path in paths:
        response = call(v2, path)
        assert response.status_code == 404, path
        assert response.json['code'] == 'not_found', path

    bad_filter = call(v2, f"/sets/by-number/1000-1/models/{model['id']}/instances/0?bogus=1")
    assert bad_filter.status_code == 400
    assert bad_filter.json['code'] == 'unknown_filter'


def test_buildable_ready_model_equals_core_state(v2, coll, world):
    model = add_model(coll.db, world.keep, state='ready')
    coll.db.commit()
    state = models3d.buildable(coll.db, model['id'])
    assert state is not None
    response = call(v2, f"/sets/by-number/1000-1/models/{model['id']}/buildable")
    validate(response, 'get_sets_by_number_by_no_models_by_id_buildable')
    assert response.json['data'] == state


def test_1619_buildable_of_the_sets_own_model_has_nothing_not_matched(v2, coll, world):
    model = add_model(coll.db, world.keep, state='ready')
    coll.db.commit()
    body = call(v2, f"/sets/by-number/1000-1/models/{model['id']}/buildable").json['data']
    assert body['not_matched'] == 0
    assert body['not_matched_lines'] == []


def test_1619_buildable_of_an_alternate_names_the_pieces_not_matched(v2, coll, world, monkeypatch):
    model = add_model(coll.db, world.keep, state='ready', flags=['alternate'])
    coll.db.commit()
    line = _part_and_color(coll.db, world.keep)
    pieces_of_model(monkeypatch, model['id'], tied=[(line, 4)], untied=[('99161.dat', 4, 2), ('99162.dat', 4, 1)])
    response = call(v2, f"/sets/by-number/1000-1/models/{model['id']}/buildable")
    validate(response, 'get_sets_by_number_by_no_models_by_id_buildable')
    body = response.json['data']
    assert body['complete'] is False
    assert body['not_matched'] == 3
    assert body['parts_total'] == body['parts_available'] + body['missing_parts'] + 3 == 7
    assert [entry['quantity'] for entry in body['not_matched_lines']] == [2, 1]
    assert set(body['not_matched_lines'][0]) == {
        'item_id', 'color_id', 'name', 'color_name', 'rgb', 'ink', 'image', 'number', 'quantity',
    }


def test_buildable_unknown_model_is_not_found(v2, world):
    response = call(v2, '/sets/by-number/1000-1/models/99999/buildable')
    assert response.status_code == 404
    assert response.json['code'] == 'not_found'


def test_buildable_pending_model_is_not_found(v2, coll, world):
    model = add_model(coll.db, world.keep, state='pending')
    coll.db.commit()
    response = call(v2, f"/sets/by-number/1000-1/models/{model['id']}/buildable")
    assert response.status_code == 404
    assert response.json['code'] == 'not_found'


def test_instance_requires_read_token(v2, coll, pair, world, monkeypatch):
    model, _, _ = _setup_instance_model(coll, world, monkeypatch)
    path = f"/sets/by-number/1000-1/models/{model['id']}/instances/0"
    assert call(v2, path, token=stored_token(pair, ['read'])).status_code == 200
    assert call(v2, path, token=None).status_code == 401


SECRET = 'author-secret-1652'


@pytest.mark.parametrize(
    'case',
    ['models', 'share_card', 'match', 'buildable', 'sections', 'steps', 'places', 'instances', 'parts_list'],
    ids=['models', 'share-card', 'match', 'buildable', 'sections', 'steps', 'places', 'instances', 'parts-list'],
)
def test_1652_model_routes_redact_secrets(v2, coll, world, monkeypatch, case):
    monkeypatch.setenv('BW_TEST_API_TOKEN', SECRET)
    model = add_model(
        coll.db,
        world.keep,
        state='ready',
        position=0,
        title=f'Title {SECRET}',
        flags=['submodels', 'complete'],
        author=SECRET,
        licence='CC-BY-4.0',
        omr_url='https://library.ldraw.org/omr/download/first.mpd',
        triangles=42,
        converted_at=datetime(2026, 12, 1, 10, 20, 30, tzinfo=timezone.utc),
    )
    coll.db.commit()
    base = f"/sets/by-number/1000-1/models/{model['id']}"

    if case == 'models':
        response = call(v2, '/sets/by-number/1000-1/models')
    elif case == 'share_card':
        monkeypatch.setattr(models_api.share_card, 'for_buildable', lambda db, item_id: {'title': SECRET})
        response = call(v2, '/sets/by-number/1000-1/share-card')
    elif case == 'match':
        monkeypatch.setattr(models3d, 'match_report', lambda db, model_id: {'note': SECRET})
        response = call(v2, f'{base}/match')
    elif case == 'buildable':
        monkeypatch.setattr(models3d, 'buildable', lambda db, model_id, **switches: {'note': SECRET})
        response = call(v2, f'{base}/buildable')
    elif case == 'sections':
        monkeypatch.setattr(models3d, 'sections', lambda db, model_id, copy_id=None: {'note': SECRET})
        response = call(v2, f'{base}/sections')
    elif case == 'steps':
        monkeypatch.setattr(models3d, 'steps', lambda db, model_id, copy_id=None, sub=None: {'note': SECRET})
        response = call(v2, f'{base}/steps')
    elif case == 'places':
        part_id, color_id = _part_and_color(coll.db, world.keep)
        part_no = coll.db.execute('SELECT born_key FROM catalogue.item WHERE id=?', (part_id,)).fetchone()[0]
        real_resolve = models_api.items.resolve

        def _resolve(db, provider, kind, number, color=None):
            if kind == 'part':
                return SimpleNamespace(
                    get_json=lambda: {
                        'data': {
                            'id': part_id,
                            'color': {'id': color_id, 'name': 'Red'},
                        }
                    }
                )
            return real_resolve(db, provider, kind, number, color)

        monkeypatch.setattr(models_api.items, 'resolve', _resolve)
        monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
        monkeypatch.setattr(
            models3d,
            'part_places',
            lambda db, model_id, item_id, c_id: {'positions': [[SECRET]], 'first_step': SECRET, 'count': 1},
        )
        response = call(v2, f'{base}/places?part={part_no}&color={color_id}')
    elif case == 'instances':
        monkeypatch.setattr(
            models_api.model_instance,
            'instance',
            lambda db, coll_mod, set_id, model_id, pos, copy_id=None: {
                'tied': False,
                'item_id': None,
                'colour_id': None,
                'ldraw_id': SECRET,
                'colour_code': 4,
                'printed': False,
                'cause': SECRET,
                'quantity': 1,
                'instances': [1],
                'missing': None,
                'have': None,
            },
        )
        response = call(v2, f'{base}/instances/1')
    elif case == 'parts_list':
        monkeypatch.setattr(models_api.model_parts, 'read', lambda db, payload, name: {'note': SECRET})
        response = write(v2, '/models/parts-list?name=x.ldr', data='0 x\n', content_type='text/plain')

    assert response.status_code == 200, response.get_data(as_text=True)
    text = response.get_data(as_text=True)
    assert SECRET not in text
    assert '[set]' in text
