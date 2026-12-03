"""What a copy's own live lines are, and which of them are gaps, as every reader sees it (P069, #979).

One copy holds a live part line with a gap, a spare, a retired line and a figure's own part, each with a gap, a damaged-only line and a missing
figure. Every reader keeps the spare, the retired line and the figure's own part out; a copy with no live line has no pieces."""
import pytest

from brickwork.core import order_missing, partout, selling, valuation, workbench as w
from tests.app4 import STAMP, coll, pair, world  # noqa: F401 (fixtures)


def line(db, copy, **where):
    clause = ' AND '.join(f'{k} IS ?' for k in where)
    return db.execute(f'SELECT id FROM copy_part WHERE copy_id=? AND {clause}', (copy, *where.values())).fetchone()[0]


@pytest.fixture
def lines(world, coll):
    """A copy of 1000-1 with one line of each kind, and a copy whose only gaps are the three kinds no reader counts."""
    db = coll.db
    mixed, quiet = coll.add_copy('1000-1', condition='used'), coll.add_copy('1000-1', condition='used')
    brick, plate = world.brick, world.plate
    coll.mark(mixed, '3001', '4', missing=1)                                         # the live line with a gap
    coll.mark(mixed, '3023', '15', damaged=1)                                        # a damaged-only line
    coll.mark_figure(mixed, 'fig-000004', missing=1)                                 # a missing figure
    found = {}
    for copy in (mixed, quiet):
        spare = db.execute('SELECT id FROM copy_part WHERE copy_id=? AND is_spare=1 AND copy_figure_id IS NULL AND retired_at IS NULL', (copy,)).fetchone()
        inner = db.execute('SELECT id FROM copy_part WHERE copy_id=? AND copy_figure_id IS NOT NULL AND retired_at IS NULL', (copy,)).fetchone()
        retired = db.execute('''INSERT INTO copy_part(copy_id,item_id,color_id,is_spare,quantity,missing,retired_at) VALUES(?,?,?,0,2,1,?)''',
                             (copy, brick, world.white, STAMP)).lastrowid
        db.execute('UPDATE copy_part SET missing=1 WHERE id IN (?,?)', (spare[0], inner[0]))
        found[copy] = dict(spare=spare[0], inner=inner[0], retired=retired)
    db.commit()
    return dict(mixed=mixed, quiet=quiet, found=found, live=line(db, mixed, item_id=brick, color_id=world.red, is_spare=0, copy_figure_id=None),
                damaged=line(db, mixed, item_id=plate, color_id=world.white, is_spare=0, copy_figure_id=None))


def test_every_reader_keeps_the_spare_the_retired_line_and_a_figures_own_part_out(world, coll, lines):
    db, mixed, quiet = coll.db, lines['mixed'], lines['quiet']
    # the piece counts: a live set line's quantity and missing, nothing from the spare, the retired line or the figure's parts
    live = db.execute('SELECT sum(quantity), sum(missing) FROM copy_part WHERE copy_id=? AND is_spare=0 AND copy_figure_id IS NULL AND retired_at IS NULL', (mixed,)).fetchone()
    pieces, short, figures, figures_short = selling._count(db, mixed)
    assert (pieces, short) == tuple(live) and short == 1
    assert (figures_short) == 1 and figures >= 1
    assert selling._count(db, quiet)[1] == 0
    # order missing: the size is the live pieces
    rows = {r['id']: r for r in order_missing.candidates(db)}
    assert rows[mixed]['size'] == pieces
    # part-out: the lines are the live set lines and figure lines that are present
    present = db.execute('SELECT count(*) FROM (SELECT 1 FROM copy_part WHERE copy_id=? AND is_spare=0 AND copy_figure_id IS NULL AND retired_at IS NULL GROUP BY item_id,color_id HAVING sum(quantity-missing)>0)', (mixed,)).fetchone()[0]
    present += db.execute('SELECT count(*) FROM copy_figure WHERE copy_id=? AND retired_at IS NULL AND quantity>missing', (mixed,)).fetchone()[0]
    assert partout.values(db, [mixed])[mixed]['lines'] == present
    # valuation: the copy with a live gap, a damaged line or a missing figure has a gap; the one with only the three excluded kinds has none
    assert valuation._gaps(db, [mixed, quiet]) == {mixed}
    # the workbench: the targets are the live gap, the damaged-only line and the figure
    gaps = [g for g in w.gaps(db) if g['copy_id'] in (mixed, quiet) and g['target'] in ('part', 'figure')]
    assert sorted((g['copy_id'], g['target'], g['target_id']) for g in gaps) == sorted(
        [(mixed, 'part', lines['live']), (mixed, 'part', lines['damaged']), (mixed, 'figure', db.execute('SELECT id FROM copy_figure WHERE copy_id=? AND item_id=?', (mixed, world.figure)).fetchone()[0])])
    copies, _ = w.relevant(db, world.brick, world.red, 'part')
    assert mixed in copies and quiet not in copies
    copies, _ = w.relevant(db, world.brick, world.white, 'part')
    assert quiet not in copies and mixed not in copies
    copies, _ = w.relevant(db, world.plate, world.white, 'part')
    assert copies >= {mixed} and quiet not in copies
    # requested_gap: the live and the damaged-only line are gaps for their stock, the other three kinds are not
    source = lambda item, colour: dict(kind='part', item_id=item, color_id=colour)
    assert w.requested_gap(db, source(world.brick, world.red), mixed, 'part', lines['live'])['need'] == 1
    assert w.requested_gap(db, source(world.plate, world.white), mixed, 'part', lines['damaged'])['need'] == 1
    for copy in (mixed, quiet):
        for kind, row in lines['found'][copy].items():
            item, colour = db.execute('SELECT item_id,color_id FROM copy_part WHERE id=?', (row,)).fetchone()
            assert w.requested_gap(db, source(item, colour), copy, 'part', row) is None, kind
    # take_for_gap: the damaged-only line takes from stock, the figure takes from stock, and the red brick's gap is the live line's one piece
    with pytest.raises(ValueError, match='Only 1 are missing'):
        w.take_for_gap(db, mixed, world.brick, world.red, 2)
    with pytest.raises(ValueError, match='Nothing is missing of this part'):
        w.take_for_gap(db, quiet, world.brick, world.red, 1)
    w.take_for_gap(db, mixed, world.plate, world.white, 1)
    assert db.execute('SELECT damaged FROM copy_part WHERE id=?', (lines['damaged'],)).fetchone()[0] == 0
    w.take_for_gap(db, mixed, world.figure, None, 1)
    assert db.execute('SELECT missing FROM copy_figure WHERE copy_id=? AND item_id=?', (mixed, world.figure)).fetchone()[0] == 0


def test_a_copy_with_no_live_line_has_no_pieces(world, coll):
    db = coll.db
    copy = coll.add_copy('1000-1', condition='used')
    coll.mark_figure(copy, 'fig-000004', missing=1)
    db.execute('UPDATE copy_part SET retired_at=? WHERE copy_id=? AND copy_figure_id IS NULL', (STAMP, copy))
    db.commit()
    assert selling._count(db, copy)[:2] == (0, 0)
    assert {r['id']: r for r in order_missing.candidates(db)}[copy]['size'] == 0
