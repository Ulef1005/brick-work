"""The set page names the stand-ins in the parts list (#1560 slice 4)."""
from brickwork.core import workbench
from tests.app4 import app4, client, pair, world, coll  # noqa: F401
from tests.web_fixtures import logged_in


def _brick_line(coll, world, *, missing=None):
    line_id = coll.db.execute(
        'SELECT id FROM main.copy_part WHERE copy_id=? AND item_id=? AND color_id=? '
        'AND copy_figure_id IS NULL AND is_spare=0 AND retired_at IS NULL',
        (world.copy_a, world.brick, world.red),
    ).fetchone()[0]
    if missing is not None:
        coll.sql('UPDATE main.copy_part SET missing=? WHERE id=?', (missing, line_id))
    return line_id


def test_set_page_names_stand_ins_beside_the_missing_count(app4, pair, coll, world):
    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    workbench.take_substitute(coll.db, world.copy_a, line_id, white_stock, 1)
    coll.db.commit()

    resp = logged_in(app4).get(f'/collection/item/{world.keep}?copy={world.copy_a}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert '2 missing, 1 of them a stand-in' in body

    workbench.take_substitute(coll.db, world.copy_a, line_id, white_stock, 1)
    coll.db.commit()
    body = logged_in(app4).get(f'/collection/item/{world.keep}?copy={world.copy_a}').get_data(as_text=True)
    assert '2 missing, 2 of them stand-ins' in body


def test_set_page_prints_missing_as_before_without_stand_ins(app4, pair, coll, world):
    _brick_line(coll, world, missing=2)
    coll.db.commit()

    resp = logged_in(app4).get(f'/collection/item/{world.keep}?copy={world.copy_a}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert '2 missing' in body
    assert 'of them' not in body
