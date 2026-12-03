"""`planning.compute` on hand-built copy records: one case per group, the reasons order, the listing flag and the ratio scale (P076 #1039)."""
from datetime import datetime, timezone
from decimal import Decimal

from brickwork.core import planning

NOW = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
SEEN = '2026-12-02T12:00:00+00:00'
CONFIG = dict(bricklink_currency='EUR', bricklink_region='DE', repair_shipping='3', repair_fees='1', repair_min_order='10',
              incomplete_discount_pct=Decimal(20), repair_use_loose_stock=0)
FREE = dict(CONFIG, repair_shipping='0', repair_fees='0', repair_min_order='0')


def quote(price, source='bricklink'):
    return dict(price=price, currency='EUR', region='DE', source=source, observed_at=SEEN)


def line(number, missing, price='4', source='bricklink', type='P', mapped=True, quoted=True):
    return dict(number=number, missing=missing, type=type, mapped=mapped, quote=quote(price, source) if quoted else None)


def copy(id, items, value='100', source='bricklink', **more):
    return dict(dict(id=id, set_num=id, pinned=False, items=items, complete_quote=quote(value, source) if value else None, current_value=None), **more)


def run(copies, config=CONFIG):
    return planning.compute(copies, config, NOW)


def ids(data, group):
    return [c['id'] for c in data[group]]


def test_compute_ranks_by_ratio_pins_first_and_scales_the_bars():
    data = run([
        copy('a', [line('3001', 2, '4', 'bricklink_stock'), line('3002', 0)]),
        copy('c', [line('3003', 5, '3')], value='200', current_value='150', current_value_currency='EUR'),
        copy('d', [line('3001', 2)], pinned=True),
        copy('e', [line('3004', 1, '1')], value='1000'),
        copy('empty', []),
    ])
    assert ids(data, 'ranked') == ['d', 'e', 'c', 'a']
    assert [c['rank'] for c in data['ranked']] == [4, 1, 2, 3]
    a = next(c for c in data['ranked'] if c['id'] == 'a')
    assert (a['missing_count'], a['missing_parts'], a['missing_figures']) == (2, 2, 0)
    assert a['listing'] is True and a['reasons'] == [] and a['unresolved_items'] == 0
    assert a['value_when_complete'] == Decimal(100) and a['current_value'] == Decimal(80)
    assert a['valuation_basis'] == 'default discount estimate'
    assert a['breakdown'] == dict(items=Decimal(8), shipping=Decimal(3), fees=Decimal(1), minimum_order_extra=Decimal(2))
    assert (a['repair_cost'], a['gross_gain'], a['net_gain']) == (Decimal(14), Decimal(20), Decimal(6))
    assert a['ratio'] == Decimal(20) / Decimal(14)
    c = next(c for c in data['ranked'] if c['id'] == 'c')
    assert c['valuation_basis'] == 'copy override' and c['current_value'] == Decimal(150) and c['listing'] is False
    assert c['breakdown']['minimum_order_extra'] == Decimal(0) and c['repair_cost'] == Decimal(19)
    assert (c['gross_gain'], c['net_gain'], c['ratio']) == (Decimal(50), Decimal(31), Decimal(50) / Decimal(19))
    scale = data['ratio_scale']
    assert scale == Decimal(11)
    for row in data['ranked']:
        assert row['ratio_width'] == float(min(row['ratio'] / scale, Decimal(1)) * 100)
        assert row['ratio_overflow'] is (row['ratio'] > scale)
    e = next(c for c in data['ranked'] if c['id'] == 'e')
    assert e['ratio_overflow'] is True and e['ratio_width'] == 100.0
    assert data['settings'] is CONFIG


def test_compute_orders_ranked_by_ratio_then_pin():
    data = run([copy('a', [line('3001', 2)]), copy('c', [line('3003', 5, '3')], value='200'), copy('d', [line('3001', 2)], pinned=True)])
    assert ids(data, 'ranked') == ['d', 'c', 'a']
    assert {c['id']: c['rank'] for c in data['ranked']} == {'c': 1, 'a': 2, 'd': 3}


def test_compute_outside_and_free_repairs():
    outside = run([copy('o', [line('3001', 1, '2')], value='60')])
    o = outside['outside'][0]
    assert ids(outside, 'ranked') == [] and o['repair_cost'] == Decimal(14) and o['net_gain'] == Decimal(-2) and o['ratio'] == Decimal(12) / Decimal(14)
    free = run([copy('f', [line('3001', 3, '0')])], FREE)
    f = free['free_repairs'][0]
    assert f['repair_cost'] == Decimal(0) and f['ratio'] is None and f['net_gain'] == Decimal(20)
    assert free['ratio_scale'] == Decimal(5) and ids(free, 'ranked') == []


def test_compute_needs_evidence_keeps_the_reasons_in_order():
    data = run([
        copy('m', [line('3001', 1, quoted=False)]),
        copy('u', [line('fig1', 1, type='M', mapped=False), line('3002', 1, '4', 'bricklink_stock')]),
        copy('x', [line('3003', 1), line('3004', 2, quoted=False)], value=None, current_value='5', current_value_currency='USD'),
        copy('s', [line('3001', 1)]),
    ])
    assert ids(data, 'ranked') == ['s'] and ids(data, 'needs_evidence') == ['m', 'u', 'x']
    m, u, x = data['needs_evidence']
    assert m['reasons'] == ['no cached price · 3001'] and m['unresolved_items'] == 1 and m['listing'] is False
    assert u['reasons'] == ['unmapped figure · fig1'] and u['listing'] is True and (u['missing_parts'], u['missing_figures']) == (1, 1)
    assert x['reasons'] == ['no complete value', 'Currency mismatch · current-value override', 'no cached price · 3004']
    assert x['unresolved_items'] == 3 and x['current_value'] is None and x['rank'] is None and 'repair_cost' not in x


def test_compute_stale_complete_value_and_foreign_override_reasons():
    stale = copy('t', [line('3001', 1)])
    stale['complete_quote']['observed_at'] = '2026-11-01T12:00:00+00:00'
    foreign = copy('g', [line('3001', 1)], current_value='5', current_value_currency='USD')
    data = run([stale, foreign])
    g, t = data['needs_evidence']
    assert g['reasons'] == ['Currency mismatch · current-value override'] and g['current_value'] is None
    assert t['reasons'] == ['stale quote · complete value']


def test_compute_complete_value_from_a_stock_listing_sets_listing_and_every_field_of_outside_and_free():
    listed = run([copy('k', [line('3001', 2)], source='bricklink_stock')])['ranked'][0]
    assert listed['listing'] is True                               # only the complete value is a BrickLink stock listing
    o = run([copy('o', [line('3001', 1, '2'), line('fig1', 0, type='M')], value='60')])['outside'][0]
    assert (o['missing_count'], o['missing_parts'], o['missing_figures']) == (1, 1, 0)
    assert o['listing'] is False and o['reasons'] == [] and o['unresolved_items'] == 0 and o['rank'] is None
    assert o['valuation_basis'] == 'default discount estimate'
    assert (o['value_when_complete'], o['current_value'], o['gross_gain']) == (Decimal(60), Decimal(48), Decimal(12))
    assert o['breakdown'] == dict(items=Decimal(2), shipping=Decimal(3), fees=Decimal(1), minimum_order_extra=Decimal(8))
    f = run([copy('f', [line('3001', 3, '0'), line('fig2', 1, '0', type='M')])], FREE)['free_repairs'][0]
    assert (f['missing_count'], f['missing_parts'], f['missing_figures']) == (4, 3, 1)
    assert f['listing'] is False and f['reasons'] == [] and f['unresolved_items'] == 0 and f['rank'] is None
    assert f['valuation_basis'] == 'default discount estimate'
    assert (f['value_when_complete'], f['current_value'], f['gross_gain']) == (Decimal(100), Decimal(80), Decimal(20))
    assert f['breakdown'] == dict(items=Decimal(0), shipping=Decimal(0), fees=Decimal(0), minimum_order_extra=Decimal(0))
