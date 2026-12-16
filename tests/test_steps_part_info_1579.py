"""The Building instructions tab reads its part rows in one batch, not one full item page per part (#1579)."""
from brickwork.core import collection, models3d
from brickwork.web import model_views
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.test_model_state import ties_env  # noqa: F401
from tests.test_model_steps import _copy_with_missing

FIELDS = ('name', 'number_text', 'color_name', 'rgb', 'ink', 'image')


def test_part_info_matches_detail_and_skips_it(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    real_detail = collection.detail
    _copy_with_missing(ties_env, monkeypatch, missing=1)
    steps_result = models3d.steps(db, model_id, copy_id='c1')
    keys = {(p['item_id'], p['color_id']) for s in steps_result['steps'] for p in s['parts']}
    assert keys
    expected = {key: real_detail(db, key[0], colour=key[1]) for key in keys}

    def refuse(*args, **kwargs):
        raise AssertionError('collection.detail must not run per part')

    monkeypatch.setattr(collection, 'detail', refuse)
    info = model_views._steps_part_info_map(db, collection, steps_result)
    assert set(info) == keys
    for key in keys:
        for field in FIELDS:
            assert info[key].get(field) == expected[key].get(field), (key, field)


def test_part_info_without_steps_is_empty(ties_env):
    assert model_views._steps_part_info_map(ties_env['db'], collection, {'steps': []}) == {}
