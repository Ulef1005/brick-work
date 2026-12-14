"""Tests for the tapped 3D instance fragment route (#1109 part 1).

Because the bare `pair` fixture has no seeded LDraw catalogue, loose stock, or
price observation rows, `models3d.sidecar`, `models3d.placements`,
`models3d.untied`, `collection.detail`, `collection.prices`, and `ldraw.Resolver`
are monkeypatched to provide those inputs directly.
"""
from contextlib import closing
from types import SimpleNamespace

from brickwork.core import collection, models3d
from brickwork.core.connect import connect
from brickwork.store4 import ldraw
from tests.app4 import app4, client, pair, world, coll  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model3d_full_view import _SYNTHETIC_SIDECAR, _seed_item
from tests.web_fixtures import logged_in


def _mock_detail(set_id, part_id, *, missing=None):
    def _detail(db, req_item_id, copy_id=None, colour=None):
        if req_item_id == set_id:
            return {
                'item_id': set_id,
                'item_type': 'S',
                'wish': False,
                'item_no': '1000-1',
                'name': 'model3d-part-set',
                'selected': {'entity': 'copy', 'id': copy_id, 'completeness': None} if copy_id else None,
                'consists': [
                    {
                        'item_id': part_id,
                        'color_id': 4,
                        'name': 'Brick 2 x 4',
                        'number_text': '3001',
                        'color_name': 'Red',
                        'rgb': 'C91A09',
                        'ink': '#ffffff',
                        'image': None,
                        'quantity': 4,
                        'missing': missing if copy_id else None,
                    },
                ],
            }
        return {
            'item_id': req_item_id,
            'item_type': 'P',
            'kind': 'part',
            'name': 'Brick 2 x 4',
            'number_text': '3001',
            'color_name': 'Red',
            'rgb': 'C91A09',
            'ink': '#ffffff',
            'image': None,
            'instances': [
                {
                    'entity': 'stock',
                    'color_id': 4,
                    'quantity': 7,
                    'storage_name': 'Red Drawer',
                    'place_name': 'Bin A2',
                },
                {
                    'entity': 'stock',
                    'color_id': 5,
                    'quantity': 3,
                    'storage_name': 'Other Drawer',
                    'place_name': 'Bin Z9',
                },
            ],
        }

    return _detail


def test_model_part_tied_instance(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        set_id = _seed_item(db, name='model3d-part-set')
        model = add_model(db, set_id, state='ready', tmp_path=tmp_path)
    part_id = set_id + 100

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(part_id, 4), None, (part_id, 4), None])
    monkeypatch.setattr(models3d, 'untied', lambda db, model_id: {1: 'not_on_list', 3: 'no_mapping'})
    monkeypatch.setattr(collection, 'detail', _mock_detail(set_id, part_id, missing=1))
    monkeypatch.setattr(
        collection,
        'prices',
        lambda db, pairs=(): {
            (part_id, 4): [
                {
                    'guide': 'sold',
                    'slot': None,
                    'condition': 'used',
                    'source': 'bricklink',
                    'price': '0.42',
                    'currency': 'EUR',
                    'observed_at': '2026-01-01T00:00:00Z',
                    'error': None,
                },
            ],
        },
    )

    auth_client = logged_in(app4)
    resp = auth_client.get(f"/collection/item/{set_id}/3d/part?model={model['id']}&inst=0")
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'Brick 2 x 4' in body
    assert 'Red' in body
    assert '3001' in body
    assert '<dt>In this set</dt><dd>4</dd>' in body
    assert 'data-instances="[0, 2]"' in body   # every piece of this part and colour
    assert 'Red Drawer' in body
    assert 'Bin A2' in body
    assert 'Other Drawer' not in body
    assert '0.42' in body
    assert '€' in body
    assert f'/collection/item/{part_id}' in body
    assert 'This copy' not in body

    copy_resp = auth_client.get(f"/collection/item/{set_id}/3d/part?model={model['id']}&inst=0&copy=c1")
    copy_body = copy_resp.get_data(as_text=True)
    assert copy_resp.status_code == 200
    assert 'has 3 · 1 missing' in copy_body

    monkeypatch.setattr(collection, 'detail', _mock_detail(set_id, part_id, missing=None))
    unrecorded_resp = auth_client.get(f"/collection/item/{set_id}/3d/part?model={model['id']}&inst=0&copy=c1")
    assert unrecorded_resp.status_code == 200
    assert '<dt>This copy</dt><dd>not recorded</dd>' in unrecorded_resp.get_data(as_text=True)


def test_model_part_printed_mark(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        set_id = _seed_item(db, name='model3d-part-printed-set')
        model = add_model(db, set_id, state='ready', tmp_path=tmp_path)
    part_id = set_id + 100

    class _PrintedResolver:
        def __init__(self, db):
            pass

        def resolve(self, ldraw_id, code, within=()):
            return SimpleNamespace(status='matched', item_id=part_id, color_id=4, printed=True, reason=None)

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(part_id, 4), None, (part_id, 4), None])
    monkeypatch.setattr(collection, 'detail', _mock_detail(set_id, part_id))
    monkeypatch.setattr(collection, 'prices', lambda db, pairs=(): {})
    monkeypatch.setattr(ldraw, 'Resolver', _PrintedResolver)

    resp = logged_in(app4).get(f"/collection/item/{set_id}/3d/part?model={model['id']}&inst=0")
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'printed' in body


def test_model_part_untied_instance(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        set_id = _seed_item(db, name='model3d-part-untied-set')
        model = add_model(db, set_id, state='ready', tmp_path=tmp_path)
    part_id = set_id + 100

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(part_id, 4), None, (part_id, 4), None])
    monkeypatch.setattr(models3d, 'untied', lambda db, model_id: {1: 'not_on_list', 3: 'no_mapping'})
    monkeypatch.setattr(collection, 'detail', _mock_detail(set_id, part_id))
    monkeypatch.setattr('brickwork.store4.ldraw.has_rows', lambda db, *args: True)      # a catalogue with LDraw numbers

    auth_client = logged_in(app4)
    unmapped_resp = auth_client.get(f"/collection/item/{set_id}/3d/part?model={model['id']}&inst=1")
    unmapped_body = unmapped_resp.get_data(as_text=True)
    assert unmapped_resp.status_code == 200
    assert "not on this set's list" in unmapped_body
    assert '3002.dat' in unmapped_body
    assert '4' in unmapped_body

    class _MappedResolver:
        def __init__(self, db):
            pass

        def resolve(self, ldraw_id, code, within=()):
            return SimpleNamespace(status='matched', item_id=part_id, color_id=4, printed=False, reason=None)

    monkeypatch.setattr(ldraw, 'Resolver', _MappedResolver)
    mapped_resp = auth_client.get(f"/collection/item/{set_id}/3d/part?model={model['id']}&inst=1")
    mapped_body = mapped_resp.get_data(as_text=True)
    assert mapped_resp.status_code == 200
    assert 'Brick 2 x 4' in mapped_body
    assert "not on this set's list" in mapped_body


def test_model_part_404_cases(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        set_id = _seed_item(db, name='model3d-part-set-a')
        other_id = _seed_item(db, name='model3d-part-set-b')
        model = add_model(db, set_id, state='ready', tmp_path=tmp_path)
        other_model = add_model(db, other_id, state='ready', tmp_path=tmp_path)
        pending_model = add_model(db, set_id, state='pending', tmp_path=tmp_path)

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(set_id + 100, 4), None, (set_id + 100, 4), None])

    auth_client = logged_in(app4)
    for bad_inst in ('4', '99', 'abc', '-1', '+1', '1x'):
        resp = auth_client.get(
            f'/collection/item/{set_id}/3d/part',
            query_string={'model': model['id'], 'inst': bad_inst},
        )
        assert resp.status_code == 404

    assert auth_client.get(f'/collection/item/{set_id}/3d/part', query_string={'model': model['id']}).status_code == 404

    for bad_model in ('abc', '-1', '+1', '0', '9223372036854775808'):
        resp = auth_client.get(
            f'/collection/item/{set_id}/3d/part',
            query_string={'model': bad_model, 'inst': '0'},
        )
        assert resp.status_code == 404

    assert auth_client.get(f'/collection/item/{set_id}/3d/part', query_string={'model': other_model['id'], 'inst': '0'}).status_code == 404
    assert auth_client.get(f'/collection/item/{set_id}/3d/part', query_string={'model': pending_model['id'], 'inst': '0'}).status_code == 404
