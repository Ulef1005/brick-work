"""#1384: Matcher rows with the same amount are ordered by what the reader sees, not by ids that change with every build of the data."""
from brickwork.core import workbench

PARTS = [('Plate 1 x 2', '3023', 'White'), ('Brick 2 x 4', '3001', 'Red'), ('Brick 2 x 4', '3001', 'Blue'), ('Tile 1 x 1', '3070b', 'Black')]


def order(monkeypatch, ids):
    gaps = [dict(target='part', target_id=i, copy_id=f'copy-{i}', need=1, item_id=n, color_id=n, name=name, item_no=no, color_name=colour,
                 copy=dict(set_no='1000-1')) for n, (i, (name, no, colour)) in enumerate(zip(ids, PARTS))]
    stock = {workbench.identity(g): [(dict(id=g['target_id'], note=None, storage_id=None), 3)] for g in gaps}
    monkeypatch.setattr(workbench, '_usable_stock', lambda db, wanted: stock)
    monkeypatch.setattr(workbench, 'completion_context', lambda db, all_gaps: ({f'copy-{i}': {1: 2} for i in ids}, set()))
    return [(r['name'], r['color_name']) for r in workbench.matches(None, all_gaps=gaps)]


def test_the_same_data_with_other_ids_gives_the_same_order(monkeypatch):
    first = order(monkeypatch, [1, 2, 3, 4])
    assert first == order(monkeypatch, [4, 3, 2, 1]) == order(monkeypatch, [3, 1, 4, 2])
    assert first == [('Brick 2 x 4', 'Blue'), ('Brick 2 x 4', 'Red'), ('Plate 1 x 2', 'White'), ('Tile 1 x 1', 'Black')]
