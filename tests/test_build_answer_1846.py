"""#1846: the set page, the share picture and the API give one answer to "Can I build it?": a missing minifigure is a gap, and all loose stock counts."""
import re

import pytest

from brickwork.core import build_scout, models3d, share_card
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.test_model3d_alternate_steps import EXTRA_WEDGES, alt_env  # noqa: F401
from tests.test_model3d_buildable_page import _page
from tests.test_model_buildable import _clear_scout_cache, _ensure_main_colours, _stock_other_lines  # noqa: F401
from tests.test_model_state import ties_env  # noqa: F401

ALL = 'I can build all of this from my loose parts'


def _sentences(app4, env):
    """The sentence of the page and of the share picture, and the API's answer."""
    build = _page(app4, env['set_id'])['build']
    with app4.test_request_context():
        macro = app4.jinja_env.get_template('web/toni/brickwork/model_hero.html').module.build_answer
        html = str(macro(build))
        picture = share_card.for_buildable(env['db'], env['set_id'])
    page = re.sub(r'<[^>]+>', '', re.search(r'<p class="bm-build-note">(.*?)</p>', html)[1])
    api = models3d.buildable(env['db'], env['model_id'])
    return page, picture, api, html


def test_a_missing_minifigure_is_never_all(app4, ties_env):
    _stock_other_lines(ties_env, skip={ties_env['fig_id']})
    page, picture, api, html = _sentences(app4, ties_env)
    assert api['missing_parts'] == 0 and api['missing_figures'] > 0
    assert page == picture['line'] == 'I can build 99 % of this from my loose parts'
    assert api['complete'] is False and api['percent'] < 100
    assert 'bm-build-rest' in html and 'width:100' not in html                # the bar is not full either
    assert len(picture['lines']) == 1                                         # the picture names the figure
    assert api['export_url']                                                  # and it can go to a wanted list


def test_with_the_minifigure_too_it_is_all(app4, ties_env):
    _stock_other_lines(ties_env)
    page, picture, api, html = _sentences(app4, ties_env)
    assert page == picture['line'] == ALL
    assert api['complete'] is True and api['percent'] == 100
    assert 'bm-build-rest' not in html and picture['lines'] == []


def test_stock_in_a_lot_and_in_a_storage_counts_everywhere(app4, ties_env):
    env, coll_obj = ties_env, ties_env['coll']
    _ensure_main_colours(env['db'], env['c4'], (env['c1'], env['c2']))
    shelf = coll_obj.storage('Shelf', type='Shelf')
    lot = coll_obj.lot('Lot', storage_id=shelf)
    lines = [line for line in env['base_lines'] if not line[2]]
    assert len(lines) >= 2
    coll_obj.add_stock('part', lines[0][0], colour=lines[0][1], quantity=lines[0][3], lot=lot, storage=shelf)
    coll_obj.add_stock('part', lines[1][0], colour=lines[1][1], quantity=lines[1][3], storage=shelf)
    page, picture, api, _ = _sentences(app4, env)
    assert api['parts_available'] == lines[0][3] + lines[1][3]
    _, whole = build_scout.build_answer(api)
    assert 0 < whole < 100
    assert page == picture['line'] == f'I can build {whole} % of this from my loose parts'


@pytest.mark.parametrize('numbers, answer', [
    (dict(missing_parts=0, missing_figures=0, percent=100.0), (True, 100)),
    (dict(missing_parts=0, percent=100.0), (True, 100)),
    (dict(missing_parts=0, missing_figures=1, percent=100.0), (False, 99)),
    (dict(missing_parts=1, missing_figures=0, percent=99.9), (False, 99)),
    (dict(missing_parts=1, missing_figures=0, percent=42.5), (False, 43)),
    (dict(missing_parts=5, missing_figures=0, percent=0.0), (False, 0)),
])
def test_the_one_answer(numbers, answer):
    assert build_scout.build_answer(numbers) == answer


def test_the_share_picture_answers_for_the_alternate_the_page_shows(app4, alt_env):
    _stock_other_lines(alt_env)                                               # all of the set, but not the alternate's extra wedges
    db, set_id, alt_id = alt_env['db'], alt_env['set_id'], alt_env['alt_id']
    state = models3d.buildable(db, alt_id)
    _, whole = build_scout.build_answer(state)
    with app4.test_request_context():
        picture = share_card.for_buildable(db, set_id, alt_id)
        assert picture['line'] == f'I can build {whole} % of this from my loose parts' and whole < 100
        assert [line['missing'] for line in picture['lines']] == [EXTRA_WEDGES]
        for other in (None, alt_env['model_id'], 10 ** 9):                     # the main model or an unknown one: the set's answer
            assert share_card.for_buildable(db, set_id, other)['line'] == ALL
