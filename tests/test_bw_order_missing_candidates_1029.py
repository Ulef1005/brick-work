"""candidates (#1029): the per-row figures of the copies with gaps, pinned before its helpers are split out.

Two copies of 1000-1 (one with an unfinished part check) and one of 1000-2 flagged 'To sell', on the real store schema."""
from decimal import Decimal

from brickwork.core import order_missing
from brickwork.core.sources.base import now
from tests.app4 import coll, pair, read  # noqa: F401 (fixtures)

SETTINGS = dict(bricklink_region='eu', bricklink_currency='EUR', incomplete_discount_pct='30', repair_shipping='3', repair_fees='0.5',
                repair_min_order='10', repair_use_loose_stock='0')
STAMP = '2026-10-26T12:00:00.000Z'


def test_candidates_carry_copy_number_label_size_and_the_flags_per_row(coll, read):
    for key, value in SETTINGS.items():
        coll.setting(key, value)
    first, second, other = coll.add_copy('1000-1', condition='used'), coll.add_copy('1000-1', condition='used'), coll.add_copy('1000-2', condition='used')
    coll.mark(first, '3001', '4', missing=2)
    coll.mark(second, '3001', '4', missing=1)
    coll.mark(other, '3001', '4', missing=1)
    coll.tag('copy', other, coll.flag('To sell', 'status'))
    coll.sql("INSERT INTO part_check(copy_id,session_id,order_mode,session_json,started_at,updated_at) VALUES(?,'s1','inventory','{}',?,?)", (second, STAMP, STAMP))
    keep = coll.item('sets', '1000-1')
    coll.price(keep, '100', condition='used', source='bricklink', guide='sold', region='eu', currency='EUR', observed=now().isoformat(), minimum='1', maximum='101', sold=10, qty=10)
    coll.price(coll.item('parts', '3001'), '0.1', colour=coll.colour('4'), condition='used', source='bricklink', guide='sold', region='eu', currency='EUR',
               observed=now().isoformat(), minimum='1', maximum='2', sold=10, qty=10)
    with read() as db:
        got = order_missing.candidates(db)
    keys = ('copy_no', 'show_label', 'source_label', 'size', 'parts', 'figures', 'gain', 'to_sell', 'checking')
    assert {r['id'] for r in got[:2]} == {first, second} and got[2]['id'] == other           # set-number order
    assert sorted((tuple(r[k] for k in keys) for r in got), key=lambda t: t[2]) == [
        (1, True, '1000-1 · Set 1', 6, 2, 0, Decimal('16.5'), None, False),
        (2, True, '1000-1 · Set 2', 6, 1, 0, Decimal('16.5'), None, True),
        (1, False, '1000-2', 3, 1, 0, None, 'To sell', False)]
