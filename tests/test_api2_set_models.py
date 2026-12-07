"""API v2: `GET /sets/by-number/{no}/models` (#1101 slice 1)."""
from datetime import datetime, timezone

from tests.api2 import call, stored_token, v2, validate  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401
from tests.model3d_helpers import add_model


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
        'id', 'title', 'flags', 'author', 'licence', 'omr_url',
        'state', 'triangles', 'converted_at', 'display_url',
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
