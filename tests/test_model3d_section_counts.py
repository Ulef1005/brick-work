"""#1463 slice 1: placed piece counts per section."""
from brickwork.core import collection, models3d


def _mock_model(monkeypatch, *, sc, placed, state='ready', model_id=1, item_id=10, item_no='1000-1'):
    def fake_detail(_db, detail_item_id, *, copy_id=None):
        assert detail_item_id == item_id
        return {'item_no': item_no}

    monkeypatch.setattr(collection, 'detail', fake_detail)
    monkeypatch.setattr(
        models3d, 'get',
        lambda _db, mid, **_kw: {'id': mid, 'item_id': item_id, 'state': state, 'flags': []} if mid == model_id else None,
    )
    monkeypatch.setattr(models3d, 'sidecar', lambda _db, mid: sc if mid == model_id else None)
    monkeypatch.setattr(models3d, 'placements', lambda _db, mid: placed if mid == model_id else None)


def _inst(*subs):
    return [[0, 4, 1, sub_idx, 0] for sub_idx in subs]


def test_section_counts_ordered_sections_and_shared_parts(monkeypatch):
    sc = {
        'subs': ['main', 'main > 1000-1 - tower.ldr', 'main > base.ldr'],
        'inst': _inst(1, 0, 2, 1, 1, 0, 2, 0),
    }
    placed = [
        (1001, 4),
        (1001, 4),
        (1001, 4),
        (1003, 2),
        (1003, 2),
        (1002, 1),
        (1004, 15),
        (1001, 4),
    ]
    _mock_model(monkeypatch, sc=sc, placed=placed)
    assert models3d.section_counts(None, 1) == [
        {
            'section': {'sub': 'main', 'name': 'Main model', 'label': 'Main model'},
            'lines': {(1001, 4): 2, (1002, 1): 1},
        },
        {
            'section': {'sub': 1, 'name': 'Tower', 'label': 'Tower'},
            'lines': {(1001, 4): 1, (1003, 2): 2},
        },
        {
            'section': {'sub': 2, 'name': 'Base', 'label': 'Base'},
            'lines': {(1001, 4): 1, (1004, 15): 1},
        },
    ]


def test_untied_placement_not_counted_and_empty_sections_omitted(monkeypatch):
    sc = {
        'subs': ['main', 'main > tower.ldr', 'main > empty.ldr'],
        'inst': _inst(0, 0, 1, 1, 2),
    }
    placed = [(1001, 4), None, (1002, 1), None, None]
    _mock_model(monkeypatch, sc=sc, placed=placed)
    assert models3d.section_counts(None, 1) == [
        {
            'section': {'sub': 'main', 'name': 'Main model', 'label': 'Main model'},
            'lines': {(1001, 4): 1},
        },
        {
            'section': {'sub': 1, 'name': 'Tower', 'label': 'Tower'},
            'lines': {(1002, 1): 1},
        },
    ]

    _mock_model(monkeypatch, sc=sc, placed=[None] * 5)
    assert models3d.section_counts(None, 1) == []


def test_no_sub_models_returns_none(monkeypatch):
    sc = {'subs': ['main'], 'inst': _inst(0, 0)}
    _mock_model(monkeypatch, sc=sc, placed=[(1001, 4), (1002, 1)])
    assert models3d.section_counts(None, 1) is None


def test_not_found_or_not_ready_returns_none(monkeypatch):
    sc = {'subs': ['main', 'main > tower.ldr'], 'inst': _inst(0, 1)}
    placed = [(1001, 4), (1002, 1)]
    _mock_model(monkeypatch, sc=sc, placed=placed, state='ready')
    assert models3d.section_counts(None, 999) is None

    for bad_state in ('none', 'found', 'pending', 'failed'):
        _mock_model(monkeypatch, sc=sc, placed=placed, state=bad_state)
        assert models3d.section_counts(None, 1) is None


def test_missing_sidecar_returns_none(monkeypatch):
    _mock_model(monkeypatch, sc=None, placed=[(1001, 4), (1002, 1)])
    assert models3d.section_counts(None, 1) is None


def test_with_placement_excluded(monkeypatch):
    sc = {
        'subs': ['main', 'main > tower.ldr'],
        'inst': _inst(0, 1, 1),
    }
    placed = [(1005, 1, 'with'), (1001, 2), (1001, 2, 'with')]
    _mock_model(monkeypatch, sc=sc, placed=placed)
    assert models3d.section_counts(None, 1) == [
        {
            'section': {'sub': 1, 'name': 'Tower', 'label': 'Tower'},
            'lines': {(1001, 2): 1},
        },
    ]


def test_figure_components_and_wrong_shaped_entries_are_not_counted(monkeypatch):
    sc = {'subs': ['main', 'main > 1000-1 - tower.ldr'], 'inst': _inst(0, 1, 1, 0)}
    placed = [(1001, 4), (5001, None, 2), [1001], 'x']          # a figure component, a cut cache entry, junk
    _mock_model(monkeypatch, sc=sc, placed=placed)
    result = models3d.section_counts(None, 1)
    assert result == [{'section': {'sub': 'main', 'name': 'Main model', 'label': 'Main model'}, 'lines': {(1001, 4): 1}}]
