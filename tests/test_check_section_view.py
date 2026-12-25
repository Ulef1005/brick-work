"""#1463 slice 4: the checker view tells the client about "By section" (backend only)."""
import json

import pytest

from brickwork.core import checker, models3d
from tests.app4 import app4, client, coll, csrf, pair, read  # noqa: F401 (fixtures)
from tests.test_bw_checker import mutate


@pytest.fixture
def copy(coll):
    return coll.add_copy('1000-1', condition='used', completeness='incomplete', completeness_source='derived')


@pytest.fixture
def lines(coll, copy, monkeypatch):
    db = coll.db
    rows = checker.rows(db, copy, images=False)
    a = next(r for r in rows if r['kind'] == 'part' and r['quantity'] == 4)
    b = next(r for r in rows if r['kind'] == 'part' and r['quantity'] == 2)
    sections = [
        {'section': {'sub': 'main', 'name': 'Main model', 'label': 'Main model'}, 'lines': {(a['item_id'], a['color_id']): 2, (b['item_id'], b['color_id']): 2}},
        {'section': {'sub': 1, 'name': 'Tower', 'label': 'Tower'}, 'lines': {(a['item_id'], a['color_id']): 2}},
    ]
    item_id = checker._copy_item_id(db, copy)
    monkeypatch.setattr(models3d, 'get', lambda _db, mid, **_kw: {'item_id': item_id} if mid == 1 else None)
    monkeypatch.setattr(models3d, 'section_counts', lambda _db, mid: sections if mid == 1 else None)
    monkeypatch.setattr(models3d, 'main', lambda _db, _item: {'id': 1, 'state': 'ready', 'item_id': item_id})
    return dict(a=a, b=b)


def test_section_model_is_offered_for_a_ready_model_with_sections(coll, copy, lines):
    assert checker.view(coll.db, copy)['section_model'] == {'id': 1}


def test_section_model_is_none_without_sections_or_model(coll, copy, lines, monkeypatch):
    db = coll.db
    monkeypatch.setattr(models3d, 'section_counts', lambda _db, mid: None)
    assert checker.view(db, copy)['section_model'] is None
    monkeypatch.setattr(models3d, 'main', lambda _db, _item: None)
    assert checker.view(db, copy)['section_model'] is None


def test_section_model_is_none_when_the_model_is_not_ready(coll, copy, lines, monkeypatch):
    monkeypatch.setattr(models3d, 'main', lambda _db, _item: {'id': 1, 'state': 'pending', 'item_id': 1})
    assert checker.view(coll.db, copy)['section_model'] is None


def test_section_labels_are_in_the_view_only(coll, copy, lines):
    db = coll.db
    a = lines['a']['token']
    mutate(db, copy, 'start', order='section', model=1)
    labels = checker.view(db, copy)['session']['section_labels']
    assert labels[a + '@main'] == 'Main model' and labels[a + '@1'] == 'Tower'
    for token, name in labels.items():
        if token.endswith('@n'):
            assert name == 'Not in the model'
    assert 'section_labels' not in checker.session(db, copy)
    stored = db.execute('SELECT session_json FROM main.part_check WHERE copy_id=? AND copy_figure_id IS NULL', (copy,)).fetchone()[0]
    assert 'section_labels' not in json.loads(stored)


def test_a_plain_session_has_no_labels(coll, copy, lines):
    db = coll.db
    mutate(db, copy, 'start', order='inventory')
    assert 'section_labels' not in checker.view(db, copy)['session']


def test_a_saved_reply_of_a_section_session_carries_the_labels(coll, copy, lines):
    db = coll.db
    a = lines['a']['token']
    mutate(db, copy, 'start', order='section', model=1)
    labels = checker.saved_view(db, copy, tokens=[a])['session']['section_labels']
    assert labels[a + '@1'] == 'Tower'


def test_an_empty_section_list_does_not_offer_by_section(coll, copy, lines, monkeypatch):
    monkeypatch.setattr(models3d, 'section_counts', lambda _db, mid: [])
    assert checker.view(coll.db, copy)['section_model'] is None
