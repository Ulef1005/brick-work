"""#1486 part A: the set page's `build` data and the buildable state route."""
import json

import pytest
from werkzeug.exceptions import NotFound

from brickwork.core import build_scout, models3d
from brickwork.web.model_views import bw_model_buildable_state, set_page_model
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.test_model_buildable import _alternate_of_boxes, _patch_alternate, _stock_other_lines, pieces_of_model
from tests.test_model_state import ties_env  # noqa: F401


@pytest.fixture(autouse=True)
def _clear_scout_cache():
    build_scout._SCOUTS.clear()
    yield
    build_scout._SCOUTS.clear()


def _detail(item_id, wish=False):
    return {
        'item_id': item_id,
        'item_type': 'S',
        'wish': wish,
        'item_no': '1000-1',
        'name': 'ties set',
        'selected': None,
        'consists': [],
        'progress': None,
        'figure_progress': None,
    }


def _add_copy(db, copy_id, item_id, archived_at=None):
    values = {'id': copy_id, 'item_id': item_id, 'archived_at': archived_at, 'inventory_source': 'none'}
    for _cid, name, kind, notnull, default, _pk in db.execute('PRAGMA main.table_info("copy")').fetchall():
        if name in values or not notnull or default is not None:
            continue
        values[name] = 0 if kind.upper().startswith(('INT', 'REAL', 'NUM')) else 'a'
    names = list(values)
    db.execute(
        f'INSERT INTO main.copy({", ".join(names)}) VALUES({", ".join("?" for _ in names)})',
        tuple(values[n] for n in names),
    )
    db.commit()


def _page(app4, item_id, wish=False):
    with app4.test_request_context():
        return set_page_model(_detail(item_id, wish), {})


def _route(app4, item_id, query):
    with app4.test_request_context(f'/models/buildable/{item_id}{query}'):
        return bw_model_buildable_state.__wrapped__(item_id)


def test_no_copies_gives_build(app4, ties_env):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']
    build = _page(app4, set_id)['build']
    assert set(build) == {
        'complete', 'percent', 'missing_lines', 'parts_available', 'parts_total', 'missing_parts', 'export_url', 'state_url',
        'not_matched', 'not_matched_lines',      # #1619
    }
    assert build['not_matched'] == 0 and build['not_matched_lines'] == []
    assert f'/models/buildable/{set_id}?model={model_id}' in build['state_url']
    real = models3d.buildable(db, model_id)
    assert (build['complete'], build['percent']) == build_scout.build_answer(real) == (False, build['percent'])     # #1846: the one answer
    for key in ('missing_lines', 'parts_available', 'parts_total', 'missing_parts'):     # #1581 slice 3: the count line
        assert build[key] == real[key]


def test_live_copy_gives_no_build(app4, ties_env):
    _add_copy(ties_env['db'], 'live-copy', ties_env['set_id'])
    assert _page(app4, ties_env['set_id'])['build'] is None


def test_archived_copy_still_gives_build(app4, ties_env):
    _add_copy(ties_env['db'], 'old-copy', ties_env['set_id'], archived_at='2020-01-01')
    assert isinstance(_page(app4, ties_env['set_id'])['build'], dict)


def test_nothing_missing(app4, ties_env):
    _stock_other_lines(ties_env)
    build = _page(app4, ties_env['set_id'])['build']
    assert build['export_url'] is None
    assert build['missing_lines'] == 0


def test_route_returns_buildable(app4, ties_env):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']
    response = _route(app4, set_id, f'?model={model_id}')
    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.get_json() == json.loads(json.dumps(models3d.buildable(db, model_id)))
    for item_id, query in ((set_id, '?model=999999'), (set_id, ''), (set_id + 1, f'?model={model_id}')):
        with pytest.raises(NotFound):
            _route(app4, item_id, query)


def test_wish_set_gets_the_hero_and_build(app4, ties_env):
    page = _page(app4, ties_env['set_id'], wish=True)           # #1526: a wish set is a set the user does not own
    assert page['state'] == 'ready'
    assert isinstance(page['build'], dict)


def test_wish_set_that_is_also_owned_gets_no_build(app4, ties_env):
    _add_copy(ties_env['db'], 'live-copy-wish', ties_env['set_id'])
    assert _page(app4, ties_env['set_id'], wish=True)['build'] is None


def test_1619_page_and_state_route_carry_the_pieces_not_matched_without_a_gap(app4, ties_env, monkeypatch):
    """No gap, but unmatched pieces: the page and the state the Missing tab reads both say so."""
    set_id, model_id = ties_env['set_id'], ties_env['model_id']
    _alternate_of_boxes(ties_env, monkeypatch, need=315, have=315, untied=[('99161.dat', 4, 2), ('99162.dat', 4, 1)])
    build = _page(app4, set_id)['build']
    assert (build['complete'], build['percent'], build['missing_parts'], build['not_matched']) == (False, 99, 0, 3)
    assert [line['quantity'] for line in build['not_matched_lines']] == [2, 1]
    state = _route(app4, set_id, f'?model={model_id}').get_json()
    assert state['missing'] == [] and state['complete'] is False
    assert state['not_matched'] == 3
    assert [line['quantity'] for line in state['not_matched_lines']] == [2, 1]


def test_1619_alternate_without_an_answer_gives_no_build(app4, ties_env, monkeypatch):
    set_id, model_id = ties_env['set_id'], ties_env['model_id']
    _patch_alternate(monkeypatch, model_id)
    pieces_of_model(monkeypatch, model_id, untied=[('99161.dat', 4, 3)])
    assert _page(app4, set_id)['build'] is None
    with pytest.raises(NotFound):
        _route(app4, set_id, f'?model={model_id}')
