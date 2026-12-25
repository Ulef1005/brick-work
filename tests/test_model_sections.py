"""#1107 slice 1: the status per section."""
import json

import pytest

from brickwork.core import collection, models3d, stand_ins
from tests.api2 import call, stored_token, v2, validate  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401
from tests.model3d_helpers import FIXTURE_DIR, add_model
from tests.test_model3d_full_view import _seed_item

FIXTURE_PLACED = [
    (1001, 4),
    (1001, 4),
    (1001, 2),
    (1001, 2),
    (1002, 1),
    (1002, 1),
    (1001, 4),
    (1003, 1),
]


@pytest.fixture(autouse=True)
def _no_stand_ins(monkeypatch):
    monkeypatch.setattr(stand_ins, 'for_copy', lambda _db, _copy_id: {})


def _load_fixture():
    return json.loads((FIXTURE_DIR / 'fixture.bw.json').read_text(encoding='utf-8'))


def _consists(*, missing_c2=0, damaged_c2=0, missing_c4=0, damaged_c4=0):
    return [
        {'item_id': 1001, 'color_id': 4, 'quantity': 3, 'missing': missing_c4, 'damaged': damaged_c4, 'spare': False},
        {'item_id': 1001, 'color_id': 2, 'quantity': 2, 'missing': missing_c2, 'damaged': damaged_c2, 'spare': False},
        {'item_id': 1002, 'color_id': 1, 'quantity': 2, 'missing': 0, 'damaged': 0, 'spare': False},
        {'item_id': 1003, 'color_id': 1, 'quantity': 1, 'missing': 0, 'damaged': 0, 'spare': False},
    ]


def _mock_model(monkeypatch, *, sc=None, placed=None, consists=None, copy_id='c1', model_id=1, item_id=10, item_no='1000-1'):
    if sc is None:
        sc = _load_fixture()
    if placed is None:
        placed = list(FIXTURE_PLACED)
    if consists is None:
        consists = _consists()

    def fake_instance(_db, kind, obj_id):
        if kind == 'copy' and obj_id == copy_id:
            return {'id': copy_id, 'item_id': item_id, 'archived_at': None}
        return None

    def fake_detail(_db, detail_item_id, *, copy_id=None):
        assert detail_item_id == item_id
        return {'item_no': item_no, 'consists': consists}

    monkeypatch.setattr(collection, 'instance', fake_instance)
    monkeypatch.setattr(collection, 'detail', fake_detail)
    monkeypatch.setattr(
        models3d, 'get',
        lambda _db, mid, **_kw: {'id': mid, 'item_id': item_id, 'state': 'ready', 'flags': []} if mid == model_id else None,
    )
    monkeypatch.setattr(models3d, 'sidecar', lambda _db, mid: sc if mid == model_id else None)
    monkeypatch.setattr(models3d, 'placements', lambda _db, mid: placed if mid == model_id else None)


def test_rule_01_no_copy_lists_main_then_tower(monkeypatch):
    _mock_model(monkeypatch)
    res = models3d.sections(None, 1)
    assert res['model_id'] == 1
    assert res['copy_id'] is None
    assert res['sections'] == [
        {'sub': 'main', 'name': 'Main model', 'instances': 6, 'tied': 6, 'status': 'complete', 'label': 'Main model'},
        {'sub': 1, 'name': 'Tower', 'instances': 2, 'tied': 2, 'status': 'complete', 'label': 'Tower'},
    ]
    for sec in res['sections']:
        assert 'missing' not in sec and 'damaged' not in sec


def test_rule_02_copy_missing_colour_2_in_tower(monkeypatch):
    _mock_model(monkeypatch, consists=_consists(missing_c2=1))
    res = models3d.sections(None, 1, copy_id='c1')
    main_sec, tower_sec = res['sections']
    assert main_sec['status'] == 'complete'
    assert main_sec['label'] == 'Main model: complete'
    assert main_sec['missing'] == 0
    assert tower_sec['missing'] == 1
    assert tower_sec['status'] == 'missing'
    assert tower_sec['label'] == 'Tower: 1 missing'


def test_rule_03_copy_missing_colour_4_last_in_main(monkeypatch):
    _mock_model(monkeypatch, consists=_consists(missing_c4=1))
    state = models3d.copy_state(None, 'c1', 1)
    assert state['missing'] == [6]
    res = models3d.sections(None, 1, copy_id='c1')
    main_sec, tower_sec = res['sections']
    assert main_sec['missing'] == 1
    assert main_sec['status'] == 'missing'
    assert main_sec['label'] == 'Main model: 1 missing'
    assert tower_sec['status'] == 'complete'
    assert tower_sec['label'] == 'Tower: complete'


def test_rule_04_copy_damaged_colour_2_in_tower(monkeypatch):
    _mock_model(monkeypatch, consists=_consists(damaged_c2=1))
    res = models3d.sections(None, 1, copy_id='c1')
    main_sec, tower_sec = res['sections']
    assert main_sec['status'] == 'complete'
    assert tower_sec['missing'] == 0
    assert tower_sec['damaged'] == 1
    assert tower_sec['status'] == 'damaged'
    assert tower_sec['label'] == 'Tower: 1 damaged'


def test_rule_05_all_untied(monkeypatch):
    _mock_model(monkeypatch, placed=[None] * 8)
    with_copy = models3d.sections(None, 1, copy_id='c1')
    assert [s['status'] for s in with_copy['sections']] == ['untied', 'untied']
    assert [s['tied'] for s in with_copy['sections']] == [0, 0]
    assert with_copy['sections'][0]['label'] == "Main model: not on the set's list"
    assert with_copy['sections'][1]['label'] == "Tower: not on the set's list"

    without_copy = models3d.sections(None, 1)
    assert [s['status'] for s in without_copy['sections']] == ['untied', 'untied']
    assert [s['label'] for s in without_copy['sections']] == ['Main model', 'Tower']


def test_rule_06_no_sub_models(monkeypatch):
    sc = _load_fixture()
    sc['subs'] = ['main']
    sc['inst'] = [[row[0], row[1], row[2], 0, row[4]] for row in sc['inst']]
    _mock_model(monkeypatch, sc=sc)
    res = models3d.sections(None, 1)
    assert res['sections'] == []
    assert res['section_of'] == [None]

    sc_deep = _load_fixture()
    sc_deep['subs'] = ['main', 'main > a.ldr > b.ldr']
    sc_deep['inst'] = [[row[0], row[1], row[2], 0, row[4]] for row in sc_deep['inst']]
    _mock_model(monkeypatch, sc=sc_deep)
    res_deep = models3d.sections(None, 1)
    assert res_deep['sections'] == []
    assert res_deep['section_of'] == [None, None]


def test_rule_07_section_sums_match_copy_state(monkeypatch):
    _mock_model(monkeypatch, consists=_consists(missing_c2=1, missing_c4=1))
    state = models3d.copy_state(None, 'c1', 1)
    res = models3d.sections(None, 1, copy_id='c1')
    assert sum(s['missing'] for s in res['sections']) == state['missing_placed'] == 2
    assert sum(s['damaged'] for s in res['sections']) == state['damaged_placed'] == 0

    _mock_model(monkeypatch, consists=_consists(damaged_c2=1, damaged_c4=1))
    state_dmg = models3d.copy_state(None, 'c1', 1)
    res_dmg = models3d.sections(None, 1, copy_id='c1')
    assert sum(s['missing'] for s in res_dmg['sections']) == state_dmg['missing_placed'] == 0
    assert sum(s['damaged'] for s in res_dmg['sections']) == state_dmg['damaged_placed'] == 2


def test_rule_08_section_of_positions(monkeypatch):
    _mock_model(monkeypatch)
    res = models3d.sections(None, 1)
    assert res['section_of'] == [0, 1]
    for sub_idx, sec_pos in enumerate(res['section_of']):
        expected_sub = 'main' if sub_idx == 0 else sub_idx
        assert res['sections'][sec_pos]['sub'] == expected_sub

    sc = _load_fixture()
    sc['subs'] = ['main', 'main > empty.ldr', 'main > tower.ldr', 'main > tower.ldr > spire.ldr']
    sc['inst'][2][3] = 2
    sc['inst'][3][3] = 3
    _mock_model(monkeypatch, sc=sc)
    nested = models3d.sections(None, 1)
    assert [s['sub'] for s in nested['sections']] == ['main', 2]
    assert nested['sections'][1]['instances'] == 2
    assert nested['section_of'] == [0, None, 1, 1]


def test_split_pair_with_piece_not_counted(monkeypatch):
    placed = list(FIXTURE_PLACED)
    placed[2] = (1001, 2)
    placed[3] = (1001, 2, 'with')
    _mock_model(monkeypatch, placed=placed, consists=_consists(missing_c2=1))

    no_copy = models3d.sections(None, 1)
    assert no_copy['sections'][1]['instances'] == 1
    assert no_copy['sections'][1]['tied'] == 1

    with_copy = models3d.sections(None, 1, copy_id='c1')
    tower = with_copy['sections'][1]
    assert tower['instances'] == 1
    assert tower['tied'] == 1
    assert tower['missing'] == 1
    assert tower['status'] == 'missing'
    assert tower['label'] == 'Tower: 1 missing'


def test_unusable_returns_none(monkeypatch):
    _mock_model(monkeypatch)
    assert models3d.sections(None, 999) is None
    assert models3d.sections(None, 1, copy_id='missing-copy') is None

    _mock_model(monkeypatch, placed=FIXTURE_PLACED[:-1])
    assert models3d.sections(None, 1) is None

    _mock_model(monkeypatch)

    def gone(_db, _item_id, **_kwargs):
        raise ValueError('Item is unavailable')

    monkeypatch.setattr(collection, 'detail', gone)
    assert models3d.sections(None, 1) is None


def test_api_sections_equals_function(v2, coll, world, monkeypatch):
    """Rule 9: the API read answers the same as models3d.sections (no copy; the `?copy=` cases follow)."""
    model = add_model(coll.db, world.keep, state='ready')
    coll.db.commit()
    model_id = model['id']
    _mock_model(monkeypatch, model_id=model_id, item_id=world.keep)
    expected = models3d.sections(coll.db, model_id)
    assert expected is not None
    response = call(v2, f"/sets/by-number/1000-1/models/{model_id}/sections")
    assert response.status_code == 200
    assert response.json['data'] == json.loads(json.dumps(expected))


def test_api_sections_not_found(v2, coll, world):
    """Rule 9: a model of another set and a model not ready answer 404."""
    other_id = _seed_item(coll.db, name='sections-other-set')
    other_model = add_model(coll.db, other_id, state='ready')
    pending_model = add_model(coll.db, world.keep, state='pending')
    coll.db.commit()

    paths = [
        f"/sets/by-number/1000-1/models/{other_model['id']}/sections",
        f"/sets/by-number/1000-1/models/{pending_model['id']}/sections",
    ]
    for path in paths:
        response = call(v2, path)
        assert response.status_code == 404, path
        assert response.json['code'] == 'not_found', path


def test_api_sections_copy_argument(v2, coll, world, monkeypatch):
    """Rule 9: ?copy= reaches sections(); a copy of another set, an archived copy and an unknown copy answer 404."""
    from brickwork.core import collection
    model = add_model(coll.db, world.keep, state='ready')
    coll.db.commit()
    model_id = model['id']
    other_id = _seed_item(coll.db, name='sections-copy-other-set')
    copies = {
        'c1': {'id': 'c1', 'item_id': world.keep, 'archived_at': None},
        'c2': {'id': 'c2', 'item_id': other_id, 'archived_at': None},
        'c3': {'id': 'c3', 'item_id': world.keep, 'archived_at': '2026-12-01'},
    }
    monkeypatch.setattr(collection, 'instance', lambda db, entity, item_id: copies.get(item_id) if entity == 'copy' else None)
    seen = []

    def fake_sections(db, mid, copy_id=None):
        seen.append(copy_id)
        return {'model_id': mid, 'copy_id': copy_id, 'sections': [], 'section_of': []}

    monkeypatch.setattr(models3d, 'sections', fake_sections)
    ok = call(v2, f"/sets/by-number/1000-1/models/{model_id}/sections?copy=c1")
    assert ok.status_code == 200
    assert seen == ['c1']
    for copy in ('c2', 'c3', 'c999'):
        response = call(v2, f"/sets/by-number/1000-1/models/{model_id}/sections?copy={copy}")
        assert response.status_code == 404, copy
        assert response.json['code'] == 'not_found', copy
