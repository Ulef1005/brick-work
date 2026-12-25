"""#1463 slice 2: copy checker rows grouped by 3D model section."""
from collections import defaultdict

from brickwork.core import checker, models3d


def _part(token, item_id, color_id, quantity, **extra):
    return {'token': token, 'kind': 'part', 'item_id': item_id, 'color_id': color_id, 'quantity': quantity, **extra}


def _figure(token, item_id, quantity):
    return {'token': token, 'kind': 'figure', 'item_id': item_id, 'color_id': None, 'quantity': quantity}


def _spare(token, item_id, color_id, quantity):
    return {'token': token, 'kind': 'spare', 'item_id': item_id, 'color_id': color_id, 'quantity': quantity}


def _sec(sub, name, lines):
    return {'section': {'sub': sub, 'name': name, 'label': name}, 'lines': lines}


def _mock(monkeypatch, *, rows_list, sections, copy_id='c1', model_id=1, owner_item=77):
    def fake_rows(_db, cid, images=True, **_kw):
        assert cid == copy_id
        assert images is False
        return rows_list

    monkeypatch.setattr(checker, 'rows', fake_rows)
    monkeypatch.setattr(models3d, 'get', lambda _db, mid, **_kw: {'item_id': 77} if mid == model_id else None)
    monkeypatch.setattr(checker, '_copy_item_id', lambda _db, cid: owner_item)
    monkeypatch.setattr(
        models3d, 'section_counts',
        lambda _db, mid: sections if mid == model_id else None,
    )


def test_required_quantities_sum_and_shared_pool(monkeypatch):
    rows_list = [
        _part('p:1', 1001, 4, 3),   # split across two sections: 2 + 1
        _part('p:2', 1002, 1, 5),   # not in model -> Not in the model: 5
        _part('p:3', 1003, 2, 2),   # model count 6 > inventory 2 -> cut at 2
        _part('p:4', 1004, 15, 2),  # shares pool with p:5
        _part('p:5', 1004, 15, 3),  # takes leftover pool across sections + remainder
        _part('p:6', 1005, 0, None),  # zero/None quantity still appears in Not in the model
    ]
    sections = [
        _sec('main', 'Main model', {(1001, 4): 2, (1003, 2): 6, (1004, 15): 3}),
        _sec(1, 'Tower', {(1001, 4): 2, (1004, 15): 1}),
    ]
    _mock(monkeypatch, rows_list=rows_list, sections=sections)

    groups = checker.section_rows(None, 'c1', 1)

    totals = defaultdict(int)
    seen_tokens = set()
    for group in groups:
        for r in group['rows']:
            totals[r['token']] += r['quantity']
            seen_tokens.add(r['token'])

    assert totals == {
        'p:1': 3,
        'p:2': 5,
        'p:3': 2,
        'p:4': 2,
        'p:5': 3,
        'p:6': 0,
    }
    assert seen_tokens == {'p:1', 'p:2', 'p:3', 'p:4', 'p:5', 'p:6'}
    assert [(r['token'], r['quantity']) for r in groups[0]['rows']] == [('p:1', 2), ('p:3', 2), ('p:4', 2), ('p:5', 1)]
    assert [(r['token'], r['quantity']) for r in groups[1]['rows']] == [('p:1', 1), ('p:5', 1)]
    assert [(r['token'], r['quantity']) for r in groups[2]['rows']] == [('p:2', 5), ('p:5', 1), ('p:6', 0)]


def test_group_order_not_in_model_figures_and_spares(monkeypatch):
    rows_list = [
        _figure('f:1', 5001, 2),
        _part('p:1', 1001, 4, 1),
        _spare('p:2', 1001, 4, 3),
        _part('p:3', 1002, 1, 4),
    ]
    sections = [
        _sec('main', 'Main model', {(1001, 4): 1}),
        _sec(1, 'Empty', {(9999, 1): 2}),
    ]
    _mock(monkeypatch, rows_list=rows_list, sections=sections)

    groups = checker.section_rows(None, 'c1', 1)

    assert [(g['section'], g.get('label')) for g in groups] == [
        ({'sub': 'main', 'name': 'Main model', 'label': 'Main model'}, None),
        (None, 'Not in the model'),
        (None, 'Figures'),
        (None, 'Spares'),
    ]
    assert [(r['token'], r['quantity']) for r in groups[0]['rows']] == [('p:1', 1)]
    assert [(r['token'], r['quantity']) for r in groups[1]['rows']] == [('p:3', 4)]
    assert [(r['token'], r['quantity']) for r in groups[2]['rows']] == [('f:1', 2)]
    assert [(r['token'], r['quantity']) for r in groups[3]['rows']] == [('p:2', 3)]


def test_part_split_across_two_sections_keeps_token_and_copies_dict(monkeypatch):
    original = _part('p:10', 1001, 4, 3, name='Brick 2 x 4')
    sections = [
        _sec('main', 'Main model', {(1001, 4): 2}),
        _sec(1, 'Tower', {(1001, 4): 2}),
    ]
    _mock(monkeypatch, rows_list=[original], sections=sections)

    groups = checker.section_rows(None, 'c1', 1)

    assert len(groups) == 2
    first_row = groups[0]['rows'][0]
    second_row = groups[1]['rows'][0]
    assert (first_row['token'], first_row['quantity']) == ('p:10', 2)
    assert (second_row['token'], second_row['quantity']) == ('p:10', 1)
    assert first_row is not original
    assert second_row is not original
    assert first_row is not second_row
    first_row['name'] = 'Changed'
    assert original['name'] == 'Brick 2 x 4'
    assert second_row['name'] == 'Brick 2 x 4'


def test_model_above_inventory_is_cut_without_not_in_model(monkeypatch):
    sections = [_sec('main', 'Main model', {(1001, 4): 5})]
    _mock(monkeypatch, rows_list=[_part('p:7', 1001, 4, 2)], sections=sections)

    groups = checker.section_rows(None, 'c1', 1)

    assert len(groups) == 1
    assert groups[0]['section'] == {'sub': 'main', 'name': 'Main model', 'label': 'Main model'}
    assert [(r['token'], r['quantity']) for r in groups[0]['rows']] == [('p:7', 2)]


def test_returns_none_when_section_counts_returns_none(monkeypatch):
    _mock(monkeypatch, rows_list=[_part('p:1', 1001, 4, 1)], sections=None)
    assert checker.section_rows(None, 'c1', 1) is None


def test_a_model_of_another_set_never_splits_the_copy(monkeypatch):
    _mock(monkeypatch, rows_list=[_part('p:1', 1001, 4, 3)], sections=[_sec('main', 'Main model', {(1001, 4): 3})], owner_item=99)
    assert checker.section_rows(None, 'c1', 1) is None


def test_a_model_with_nothing_tied_gives_no_split(monkeypatch):
    _mock(monkeypatch, rows_list=[_part('p:1', 1001, 4, 3)], sections=[])
    assert checker.section_rows(None, 'c1', 1) is None
