"""#1472 slice 2 (of #1346): the set page lists the set's other official 3D models (`set_page_model` and the real templates)."""
from contextlib import contextmanager
import html as htmllib
import re

from flask import render_template, request
import pytest

from brickwork.core import models3d
from brickwork.web import model_views
from tests.api2 import app4, call, coll, pair, v2, world  # noqa: F401 (fixtures `ties_env` builds on)
from tests.test_api2_reads import full  # noqa: F401
from tests.test_model3d_setpage import _make_render_app, _set_detail  # noqa: F401
from tests.test_other_models import BOX4, _alternate, _copy, _line, _mark, ties_env  # noqa: F401

HEADING = 'Other models of this set'


@pytest.fixture()
def page_env(ties_env, monkeypatch):
    db = ties_env['db']

    @contextmanager
    def _open_db():
        yield db

    def fake_url(item_id, model_id, copy, **extra):
        return f'/collection/item/{item_id}/model/{model_id}' + (f'?copy={copy}' if copy else '')

    monkeypatch.setattr(model_views, '_db', _open_db)
    monkeypatch.setattr(model_views, '_full_view_url', fake_url)
    monkeypatch.setattr('brickwork.store4.ldraw.has_rows', lambda db, *args: True)
    monkeypatch.setattr(model_views.models3d, 'buildable', lambda db, model_id: None)
    app = _make_render_app()

    def render(detail, query=''):
        with app.test_request_context(f'/collection/item/{detail.item_id}{query}'):
            model3d = model_views.set_page_model(detail, request.args)
            return render_template(
                'web/toni/web/bw_collection_detail.html',
                detail=detail,
                model3d=model3d,
                csrf_token='csrf',
                can_edit=True,
                title='Sets',
            )

    def page(copy_id=None):
        detail = _set_detail(item_id=ties_env['set_id'], copy_id=copy_id)
        return render(detail, f'?copy={copy_id}' if copy_id else '')

    ties_env['render'] = render
    ties_env['page'] = page
    return ties_env


def _alternates(env, count, *, first=1):
    ids = []
    for n in range(first, first + count):
        model_id = _alternate(env, [BOX4] * 4, position=n)
        env['db'].execute(
            'UPDATE set_model SET title=?, author=?, licence=?, omr_url=? WHERE id=?',
            (f'Alt title {n}', f'Author {n}', 'CC BY 4.0', 'https://library.ldraw.org/omr/download/x.mpd', model_id),
        )
        ids.append(model_id)
    env['db'].commit()
    return ids


def _section(html):
    match = re.search(r'<section class="bm-others[^"]*".*?</section>', html, re.DOTALL)
    assert match is not None
    return match.group(0)


def test_heading_only_with_an_entry(page_env):
    assert HEADING not in page_env['page']()
    _alternates(page_env, 1)
    html = page_env['page']()
    assert html.count(HEADING) == 1
    assert 'aria-labelledby="bm-others-title"' in html


def test_two_shown_the_rest_in_details(page_env):
    _alternates(page_env, 3)
    section = _section(page_env['page']())
    details = re.search(r'<details class="bm-others-more">.*?</details>', section, re.DOTALL).group(0)
    outside = section.replace(details, '')
    assert 'Alt title 1' in outside and 'Alt title 2' in outside
    assert 'Alt title 3' not in outside and 'Alt title 3' in details
    assert '<summary>+ 1 more model</summary>' in details


def test_more_models_plural_and_no_details_for_two(page_env):
    _alternates(page_env, 2)
    assert 'bm-others-more' not in page_env['page']()
    _alternates(page_env, 2, first=3)
    section = _section(page_env['page']())
    assert '<summary>+ 2 more models</summary>' in section


def test_entry_link_keeps_copy_and_model(page_env):
    ids = _alternates(page_env, 1)
    copy_id = _copy(page_env)
    html = page_env['page'](copy_id)
    assert f'<a class="bm-section-row" href="/collection/item/{page_env["set_id"]}/model/{ids[0]}?copy={copy_id}">' in html


def test_credit_has_author_licence_and_source(page_env):
    _alternates(page_env, 2)
    section = _section(page_env['page']())
    for n in (1, 2):
        assert f'Model: Author {n}' in section
    assert section.count('>CC BY 4.0</a>') == 2
    assert section.count('LDraw Official Model Repository') == 2
    assert 'href="https://library.ldraw.org/omr/set/6085-1"' in section


def test_result_line_and_notes_equal_the_core_text(page_env):
    _line(page_env, 10)
    _alternates(page_env, 2)
    copy_id = _copy(page_env)
    _mark(page_env, copy_id, missing=7, damaged=3)
    entries = models3d.other_models(page_env['db'], page_env['set_id'], copy_id=copy_id, shown=page_env['model_id'])
    assert len(entries) == 2
    section = htmllib.unescape(_section(page_env['page'](copy_id)))
    expected = 0
    for entry in entries:
        line, notes = models3d.other_model_text(entry)
        assert line is not None
        for text in [line, *notes]:
            assert f'<span class="bm-section-row-s">{text}</span>' in section
            expected += 1
    assert section.count('bm-section-row-s') == expected


def test_notes_are_rendered_for_an_unchecked_copy(page_env):
    _line(page_env, 10)
    _alternates(page_env, 1)
    copy_id = _copy(page_env, checked=False)
    entries = models3d.other_models(page_env['db'], page_env['set_id'], copy_id=copy_id, shown=page_env['model_id'])
    line_text, notes = models3d.other_model_text(entries[0])
    section = htmllib.unescape(_section(page_env['page'](copy_id)))
    for text in [line_text, *notes]:
        if text:
            assert text in section


def test_without_a_copy_no_result_line(page_env):
    ids = _alternates(page_env, 1)
    section = _section(page_env['page']())
    assert 'bm-section-row-s' not in section
    assert f'href="/collection/item/{page_env["set_id"]}/model/{ids[0]}"' in section
    assert 'Alt title 1' in section


def test_set_without_alternates_has_no_new_markup(page_env):
    for copy_id in (None, _copy(page_env)):
        html = page_env['page'](copy_id)
        assert HEADING not in html
        assert 'bm-others' not in html


def test_list_stands_after_the_3d_block_with_a_viewer(page_env):
    _alternates(page_env, 1)
    html = page_env['page']()
    if 'data-model-url=' not in html:
        pytest.skip('the fixture model has no ready viewer URL')
    assert html.index('data-bm-block="3d"') < html.index(HEADING)
    block = re.search(r'<section class="bm-block[^"]*" data-bm-block="3d".*?</section>', html, re.DOTALL).group(0)
    assert HEADING not in block
    assert html.count(HEADING) == 1


def test_no_link_sits_inside_another_link(page_env):
    """The credit links stand beside the row link, never inside it: nested anchors split the row in a browser (review of #1472)."""
    from html.parser import HTMLParser

    _alternates(page_env, 3)
    html = page_env['page']()
    depth, nested = 0, 0

    class Probe(HTMLParser):
        def handle_starttag(self, tag, attrs):
            nonlocal depth, nested
            if tag == 'a':
                nested += depth
                depth += 1

        def handle_endtag(self, tag):
            nonlocal depth
            if tag == 'a' and depth:
                depth -= 1

    Probe().feed(html[html.index(HEADING):])
    assert nested == 0


def test_the_main_model_is_not_listed_when_an_alternate_is_shown(page_env):
    ids = _alternates(page_env, 2)
    detail = _set_detail(item_id=page_env['set_id'], copy_id=None)
    html = page_env['render'](detail, f'?model={ids[0]}')
    section = html[html.index(HEADING):] if HEADING in html else ''
    assert section.count('bm-section-row"') + section.count('bm-section-row ') >= 1
    offered = re.findall(r'<div class="bm-other"><a class="bm-section-row" href="([^"]*)"', section)
    assert offered and not any(f'model/{ids[0]}' in href for href in offered)   # the model in the picture is not offered again
    # (from 1024 px the page's Open 3D view, which links the model in the picture, can follow the heading: #1607)


def test_1652_full_view_links_follow_the_full_view_route(page_env, monkeypatch):
    _alternates(page_env, 1)
    prefix = f'/collection/item/{page_env["set_id"]}/model/'
    wish_detail = _set_detail(item_id=page_env['set_id'], copy_id=None, wish=True)
    html = page_env['render'](wish_detail)
    assert 'Alt title 1' in _section(html) and prefix in _section(html)
    monkeypatch.setattr(model_views, '_full_view_detail', lambda db, item_id, copy: None)
    html = page_env['render'](wish_detail)
    section = _section(html)
    assert HEADING in section and 'Alt title 1' in section
    assert prefix not in html
