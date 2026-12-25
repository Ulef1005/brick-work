"""#1846: the set page, the share picture and the API give one answer to "Can I build it?": a missing minifigure is a gap, and all loose stock counts."""
from html import unescape
import re

import pytest

from brickwork.core import build_scout, models3d, share_card
from tests.app4 import app4, client, coll, pair  # noqa: F401
from tests.test_model3d_alternate_steps import EXTRA_WEDGES, alt_env  # noqa: F401
from tests.test_model3d_buildable_page import _page
from tests.test_model_buildable import (  # noqa: F401
    _alternate_of_boxes,
    _clear_scout_cache,
    _ensure_main_colours,
    _stock_other_lines,
    pieces_of_model,
)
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
    (dict(missing_parts=0, missing_figures=0, percent=100.0, not_matched=0), (True, 100)),
    (dict(missing_parts=0, missing_figures=0, percent=99.0, not_matched=3), (False, 99)),       # #1619: never complete
    (dict(missing_parts=0, missing_figures=0, percent=100.0, not_matched=1), (False, 99)),
    (dict(missing_parts=37, missing_figures=0, percent=87.9, not_matched=3), (False, 87)),      # and rounded down
    (dict(missing_parts=37, missing_figures=0, percent=87.9, not_matched=0), (False, 88)),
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
        at_least = 'at least ' if state['not_matched'] else ''                 # #1619: pieces that were not matched
        assert picture['line'] == f'I can build {at_least}{whole} % of this from my loose parts' and whole < 100
        assert [line['missing'] for line in picture['lines']] == [EXTRA_WEDGES]
        for other in (None, alt_env['model_id'], 10 ** 9):                     # the main model or an unknown one: the set's answer
            assert share_card.for_buildable(db, set_id, other)['line'] == ALL


def _page_and_picture(app4, env):
    """The page's sentence, the page's text without tags and the share picture, for the alternate model of `ties_env`."""
    build = _page(app4, env['set_id'])['build']
    with app4.test_request_context():
        macro = app4.jinja_env.get_template('web/toni/brickwork/model_hero.html').module.build_answer
        html = str(macro(build))
        picture = share_card.for_buildable(env['db'], env['set_id'], env['model_id'])
    sentence = re.sub(r'<[^>]+>', '', re.search(r'<p class="bm-build-note">(.*?)</p>', html, re.S)[1])
    text = ' '.join(unescape(re.sub(r'<[^>]+>', '', html)).split())
    return ' '.join(unescape(sentence).split()), text, picture


def test_1619_page_and_picture_say_the_same_with_pieces_not_matched(app4, ties_env, monkeypatch):
    _alternate_of_boxes(ties_env, monkeypatch, need=315, have=315, untied=[('99161.dat', 4, 2), ('99162.dat', 4, 1)])
    sentence, text, picture = _page_and_picture(app4, ties_env)
    assert sentence == picture['line'] == 'I can build at least 99 % of this from my loose parts'
    assert picture['count_line'] == '315 of 318 parts · 3 not matched'
    assert picture['count_line'] in text
    assert picture['lines'] == [] and picture['not_matched'] == 3
    assert [line['quantity'] for line in picture['not_matched_lines']] == [2, 1]


def test_1619_page_and_picture_say_the_same_with_gaps_too(app4, ties_env, monkeypatch):
    _alternate_of_boxes(ties_env, monkeypatch, need=315, have=278, untied=[('99161.dat', 4, 3)])
    sentence, text, picture = _page_and_picture(app4, ties_env)
    assert sentence == picture['line'] == 'I can build at least 87 % of this from my loose parts'
    assert picture['count_line'] == '278 of 318 parts · 37 missing in 1 line · 3 not matched'
    assert picture['count_line'] in text


def test_1619_the_credit_is_that_of_the_model_shown(app4, alt_env):
    db, set_id, alt_id = alt_env['db'], alt_env['set_id'], alt_env['alt_id']
    for model_id, author in ((alt_env['model_id'], 'Main Author'), (alt_id, 'Alternate Author')):
        db.execute('UPDATE set_model SET author=? WHERE id=?', (author, model_id))
    db.commit()
    with app4.test_request_context():
        assert share_card.for_buildable(db, set_id, alt_id)['credit']['author'] == 'Alternate Author'
        assert share_card.for_buildable(db, set_id)['credit']['author'] == 'Main Author'


def test_1619_no_picture_for_an_alternate_whose_file_lacks_parts(app4, alt_env, monkeypatch):
    db, set_id, alt_id = alt_env['db'], alt_env['set_id'], alt_env['alt_id']
    real_get = models3d.get

    def lacking(db, model_id, **kwargs):
        row = real_get(db, model_id, **kwargs)
        return {**row, 'flags': ['alternate', 'missing_parts']} if row is not None and model_id == alt_id else row

    monkeypatch.setattr(models3d, 'get', lacking)
    with app4.test_request_context():
        assert share_card.for_buildable(db, set_id, alt_id) is None
        assert share_card.for_buildable(db, set_id) is not None


def test_1619_no_picture_by_the_address_when_nothing_is_matched(client, alt_env, monkeypatch):
    pieces_of_model(monkeypatch, alt_env['alt_id'], untied=[('99161.dat', 4, 3)])
    assert client.get('/models/sets/1000-1/share-card').status_code == 200
    assert client.get(f"/models/sets/1000-1/share-card?model={alt_env['alt_id']}").status_code == 404
