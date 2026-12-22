'''Rendered-HTML tests for 3D model sections on the full view and set page.'''
from contextlib import closing
import html
import json
import re
from urllib.parse import parse_qs, urlsplit

from brickwork.core import build_scout, models3d
from brickwork.core.connect import connect
from tests import model3d_helpers
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.test_model3d_setpage import _set_detail, setpage_env  # noqa: F401
from tests.test_model_state import ties_env  # noqa: F401
from tests.web_fixtures import logged_in


def _fake_sections(_db, model_id, copy_id=None):
    return {
        'model_id': model_id,
        'copy_id': copy_id,
        'sections': [
            {'sub': 1, 'status': 'complete', 'missing': 0, 'damaged': 0, 'label': 'Castle: complete'},
            {'sub': 2, 'status': 'missing', 'missing': 3, 'damaged': 0, 'label': 'Tower: 3 missing'},
            {'sub': 3, 'status': 'damaged', 'missing': 0, 'damaged': 1, 'label': 'Gate: 1 damaged'},
            {'sub': 4, 'status': 'untied', 'missing': 0, 'damaged': 0, 'label': 'Bridge: not on the set\'s list'},
        ],
        'section_of': [None, 0, 1, 2, 3],
    }


def _section_links(body):
    ul_match = re.search(r'<ul class="bm-section-list"[^>]*>(.*?)</ul>', body, re.DOTALL)
    assert ul_match is not None
    return re.findall(r'<a ([^>]*)>(.*?)</a>', ul_match.group(1), re.DOTALL)


def _link_text(inner):
    return re.sub(r'<[^>]+>', '', html.unescape(inner))


def _href_query(attrs):
    href_match = re.search(r'href="([^"]+)"', attrs)
    assert href_match is not None
    return parse_qs(urlsplit(html.unescape(href_match.group(1))).query)


def test_sections_view_model_tab_list_and_switch(ties_env, app4, monkeypatch):
    set_id, model_id = ties_env['set_id'], ties_env['model_id']
    monkeypatch.setattr(models3d, 'sections', _fake_sections)

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    switch = re.search(r'<button[^>]*data-bm-sections-switch[^>]*>', body)
    assert switch is not None
    assert 'role="switch"' in switch.group(0)
    assert 'aria-checked="false"' in switch.group(0)
    assert 'Colour by section' in body

    links = _section_links(body)
    assert [_link_text(inner) for _, inner in links] == [
        'Whole model',
        'Castle: complete',
        'Tower: 3 missing',
        'Gate: 1 damaged',
        'Bridge: not on the set\'s list',
    ]
    whole_attrs, _ = links[0]
    assert 'class="bm-section on"' in whole_attrs
    assert 'aria-current="true"' in whole_attrs
    whole_qs = _href_query(whole_attrs)
    assert 'sub' not in whole_qs
    assert whole_qs['model'] == [str(model_id)]
    assert 'copy' not in whole_qs

    for (attrs, inner), expected_sub in zip(links[1:], ('1', '2', '3', '4')):
        assert 'class="bm-section"' in attrs
        assert 'aria-current' not in attrs
        assert 'class="bm-section-swatch"' in inner
        qs = _href_query(attrs)
        assert qs['sub'] == [expected_sub]
        assert qs['model'] == [str(model_id)]
        assert 'copy' not in qs


def test_sections_view_sub_selection_and_copy_links(ties_env, app4, pair, monkeypatch):
    set_id, model_id = ties_env['set_id'], ties_env['model_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)
    with closing(connect(pair)) as copy_db:
        copy_id = build_scout.build_set(copy_db, set_id)['copy_id']

    monkeypatch.setattr(models3d, 'sections', _fake_sections)
    monkeypatch.setattr(models3d, 'parse_sub', lambda raw, subs: int(raw) if raw and raw.isdigit() else 'whole')
    monkeypatch.setattr(models3d, 'sub_mask', lambda sc, choice: None)

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?copy={copy_id}&sub=2')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    links = _section_links(body)
    whole_attrs, _ = links[0]
    assert 'class="bm-section"' in whole_attrs
    assert 'aria-current' not in whole_attrs
    whole_qs = _href_query(whole_attrs)
    assert 'sub' not in whole_qs
    assert whole_qs['model'] == [str(model_id)]
    assert whole_qs['copy'] == [copy_id]

    for (attrs, _), expected_sub in zip(links[1:], ('1', '2', '3', '4')):
        if expected_sub == '2':
            assert 'class="bm-section on"' in attrs
            assert 'aria-current="true"' in attrs
        else:
            assert 'class="bm-section"' in attrs
            assert 'aria-current' not in attrs
        qs = _href_query(attrs)
        assert qs['sub'] == [expected_sub]
        assert qs['model'] == [str(model_id)]
        assert qs['copy'] == [copy_id]


def test_sections_view_stage_data_sections_attribute(ties_env, app4, pair, monkeypatch):
    set_id, model_id = ties_env['set_id'], ties_env['model_id']
    monkeypatch.setattr(models3d, 'sections', _fake_sections)
    with closing(connect(pair)) as db:
        inst = models3d.sidecar(db, model_id)['inst']
    sub_section = _fake_sections(None, model_id)['section_of']
    expected_section_of = [
        sub_section[row[3]] if 0 <= row[3] < len(sub_section) else None
        for row in inst
    ]

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    stage = re.search(r'<div class="bm-stage bm-full-stage"[^>]*>', body)
    assert stage is not None
    attr = re.search(r'data-sections="([^"]*)"', stage.group(0))
    assert attr is not None
    assert json.loads(html.unescape(attr.group(1))) == {
        'sections': [
            {'sub': 1, 'status': 'complete', 'label': 'Castle: complete'},
            {'sub': 2, 'status': 'missing', 'label': 'Tower: 3 missing'},
            {'sub': 3, 'status': 'damaged', 'label': 'Gate: 1 damaged'},
            {'sub': 4, 'status': 'untied', 'label': 'Bridge: not on the set\'s list'},
        ],
        'section_of': expected_section_of,
    }


def test_sections_view_no_sections_hides_list_and_switch(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    for value in (None, {'model_id': ties_env['model_id'], 'copy_id': None, 'sections': [], 'section_of': [None]}):
        monkeypatch.setattr(models3d, 'sections', lambda _db, _mid, copy_id=None, val=value: val)
        resp = logged_in(app4).get(f'/collection/item/{set_id}/3d')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert 'This model has no sections.' in body
        assert 'data-bm-sections-switch' not in body
        assert 'bm-section-list' not in body
        assert 'data-sections' not in body


def test_sections_view_set_page_row_with_and_without_sections(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    row = model3d_helpers.add_model(db, 201, state='ready', tmp_path=tmp_path, triangles=42000)
    monkeypatch.setattr(
        models3d,
        'sections',
        lambda _db, model_id, copy_id=None: {
            'model_id': model_id,
            'copy_id': copy_id,
            'sections': [
                {'sub': 1, 'status': 'missing', 'missing': 3, 'damaged': 0, 'label': 'Tower: 3 missing'},
                {'sub': 2, 'status': 'complete', 'missing': 0, 'damaged': 0, 'label': 'Wall: complete'},
            ],
            'section_of': [None, 0, 1],
        },
    )
    with_sections = render(_set_detail(201))
    row_match = re.search(
        rf'<a class="bm-section-row bm-sections-row" href="/collection/item/201/model/{row["id"]}/full">(.*?)</a>',
        with_sections,
        re.DOTALL,
    )
    assert row_match is not None
    assert '<span class="bm-section-row-t">Sections</span>' in row_match.group(1)
    assert '<span class="bm-section-row-s">Tower: 3 missing.</span>' in row_match.group(1)
    assert 'data-icon="chevron-right"' in row_match.group(1)

    model3d_helpers.add_model(db, 202, state='ready', tmp_path=tmp_path, triangles=42000)
    monkeypatch.setattr(models3d, 'sections', lambda _db, model_id, copy_id=None: None)
    without_sections = render(_set_detail(202))
    assert 'bm-section-row' not in without_sections
