"""#1662: the Can I build it? box shows for a ready model over the hero triangle cap."""
from contextlib import closing
import html
import re

from bs4 import BeautifulSoup
import pytest

from brickwork.core import build_scout, models3d
from brickwork.core.connect import connect
from brickwork.web import model_views
from tests import model3d_helpers
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.test_model3d_setpage import _photo, _real_buildable, _set_detail, setpage_env  # noqa: F401
from tests.test_model_state import ties_env  # noqa: F401
from tests.web_fixtures import logged_in


@pytest.fixture(autouse=True)
def _clear_scout_cache():
    build_scout._SCOUTS.clear()
    yield
    build_scout._SCOUTS.clear()


@pytest.mark.parametrize('photos', [[], [_photo(1)]], ids=['no_photos', 'with_photo'])
def test_over_cap_shows_static_build_box(setpage_env, monkeypatch, photos):
    db, tmp_path, render = setpage_env
    _real_buildable(monkeypatch, available=517, total=631, lines=13)
    item_id = 101
    detail = _set_detail(item_id, image=5, copy_id=None, photos=photos)
    detail.selected = None
    model3d_helpers.add_model(
        db,
        item_id,
        state='ready',
        tmp_path=tmp_path,
        triangles=model_views.models3d.HERO_MAX_TRIANGLES + 1,
    )

    body = render(detail)
    soup = BeautifulSoup(body, 'html.parser')

    assert 'data-model-url=' not in body
    boxes = soup.select('.bm-build')
    assert len(boxes) == 1
    box = boxes[0]
    assert 'Can I build it?' in box.get_text()
    answer = box.select_one('.bm-build-answer')
    assert answer is not None
    assert not answer.has_attr('hidden')
    assert box.select_one('.bm-build-bar') is not None
    count = box.select_one('.bm-build-count')
    assert count is not None
    assert count.get_text(strip=True) == '517 of 631 parts · 114 missing in 13 lines'
    assert 'data-bm-build-switch' not in body
    assert 'data-bm-build-share' not in body
    box_pos = body.index('bm-build-static')
    assert box_pos > body.index('View in 3D')
    assert box_pos > body.index('class="bm-credit"')


def test_under_cap_keeps_switch_and_hidden_answer(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    _real_buildable(monkeypatch, available=517, total=631, lines=13)
    item_id = 101
    detail = _set_detail(item_id, image=5, copy_id=None, photos=[])
    detail.selected = None
    model3d_helpers.add_model(
        db,
        item_id,
        state='ready',
        tmp_path=tmp_path,
        triangles=42000,
    )

    body = render(detail)

    assert re.search(r'<button[^>]*data-bm-build-switch[^>]*>', body) is not None
    assert 'data-bm-build-note hidden' in body
    assert 'bm-build-static' not in body


def test_over_cap_without_buildable_hides_build_box(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    monkeypatch.setattr(model_views.models3d, 'buildable', lambda db, model_id: None)
    item_id = 101
    detail = _set_detail(item_id, image=5, copy_id=None, photos=[])
    detail.selected = None
    model3d_helpers.add_model(
        db,
        item_id,
        state='ready',
        tmp_path=tmp_path,
        triangles=model_views.models3d.HERO_MAX_TRIANGLES + 1,
    )

    body = render(detail)
    soup = BeautifulSoup(body, 'html.parser')

    assert 'data-model-url=' not in body
    assert soup.select('.bm-build') == []


def test_over_cap_real_app_set_page_shows_static_build_box(ties_env, app4, pair):
    set_id = ties_env['set_id']
    with closing(connect(pair)) as db, db:
        db.execute('UPDATE set_model SET triangles=? WHERE id=?', (models3d.HERO_MAX_TRIANGLES + 1, ties_env['model_id']))

    resp = logged_in(app4).get(f'/collection/item/{set_id}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'data-model-url=' not in body
    assert 'class="bm-build bm-build-static"' in body
    assert 'Can I build it?' in body
    assert 'bm-build-bar' in body
    count = BeautifulSoup(body, 'html.parser').select_one('.bm-build-count')
    assert count is not None
    assert ' parts' in count.get_text()


def test_over_cap_real_app_full_view_keeps_build_switch(ties_env, app4, pair):
    set_id = ties_env['set_id']
    with closing(connect(pair)) as db, db:
        db.execute('UPDATE set_model SET triangles=? WHERE id=?', (models3d.HERO_MAX_TRIANGLES + 1, ties_env['model_id']))

    client = logged_in(app4)
    resp = client.get(f'/collection/item/{set_id}/3d')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    switch = re.search(r'<a[^>]*data-bm-build-switch[^>]*>', body)
    assert switch is not None
    href = re.search(r'href="([^"]+)"', switch.group(0))
    assert href is not None
    assert 'build=stock' in html.unescape(href.group(1))

    resp_on = client.get(f'/collection/item/{set_id}/3d?tab=missing&build=stock')
    body_on = resp_on.get_data(as_text=True)

    assert resp_on.status_code == 200
    switch_on = re.search(r'<a[^>]*data-bm-build-switch[^>]*>', body_on)
    assert switch_on is not None
    assert 'aria-checked="true"' in switch_on.group(0)
    assert 'Only the pieces you still need are marked' in body_on


def test_static_head_has_the_switch_type():
    from pathlib import Path

    css = (Path(__file__).resolve().parents[1] / 'static/web/toni/bw-model3d.css').read_text(encoding='utf-8')
    assert '.bm-build-head {' in css
    block = css.split('.bm-build-head {', 1)[1].split('}', 1)[0]
    assert 'min-height: 44px' in block
    assert 'font-weight: 500' in block
