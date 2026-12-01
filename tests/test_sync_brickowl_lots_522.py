"""#522 slice 7a: Brick Owl part, minifigure and minibuild lots into loose stock, pulled only (synthetic values only)."""
from contextlib import closing
import json
from urllib.parse import parse_qs, urlparse

import pytest

from brickwork.core import errors, sync
from brickwork.core.connect import connect
from brickwork.core.sources import base
from brickwork.core.sync import adapters, brickowl_lots
from brickwork.core.sync import run as sync_run
from tests.api2 import app4, call, coll, v2, validate, wire, world, write  # noqa: F401
from tests.app4 import Coll, make_pair
from tests.sources4 import keyed, unkeyed
from tests.test_bw_sync import EXTRA

LINK = {'wishlist_id': '8101'}


def part_lot(lot_id, boid, qty, *, design='3001', con='new'):
    return dict(lot_id=lot_id, boid=boid, type='Part', qty=str(qty), con=con, full_con=None, price=None, note=None,
                ids=[{'id': design, 'type': 'design_id'}])


def figure_lot(lot_id, boid, qty):
    return dict(lot_id=lot_id, boid=boid, type='Minifigure', qty=str(qty), con='used', full_con=None, price=None, note=None, ids=[])


def build_lot(lot_id, boid, qty):
    return dict(lot_id=lot_id, boid=boid, type='Minibuild', qty=str(qty), con='used', full_con=None, price=None, note=None, ids=[])


class BrickOwl:
    def __init__(self):
        self.lots = [dict(lot_id='1', boid='91000', type='Set', qty='2', con='used', full_con=None, price=None, note=None,
                          ids=[{'id': '1000', 'type': 'set_number'}])]
        self.calls = []
        self.colours = {'55': {'name': 'Red', 'bl_ids': [5]}, '56': {'name': 'White', 'bl_ids': [1]}, '57': {'name': 'Odd', 'bl_ids': []}}
        self.figures = {}
        self.wishlist = []      # wishlist lots of any type

    def __call__(self, request):
        url = urlparse(request.full_url)
        path = url.path.removeprefix('/v1/')
        form = {k: v[0] for k, v in parse_qs(request.data.decode() if request.data else url.query).items()}
        self.calls.append((path, form))
        if path == 'user/details':
            return {'username': 'synthetic'}
        if path == 'wishlist/lists':
            return [{'wishlist_id': '8101', 'name': 'Winter shelf', 'lot_count': '0'}]
        if path == 'wishlist/lots':
            return list(self.wishlist)
        if path == 'collection/lots':
            return list(self.lots)
        if path == 'catalog/color_list':
            return self.colours
        if path == 'catalog/id_lookup':
            return {'boids': [self.figures[form['id']]] if form['id'] in self.figures else []}
        if path == 'bulk/batch':
            numbers = [r['params'][0]['id'] for r in json.loads(form['requests'])['requests']]
            return [dict(req_num=i, code=200, body={'boids': [self.figures[n]] if n in self.figures else []}) for i, n in enumerate(numbers, 1)]
        raise AssertionError('unexpected call ' + path)

    def paths(self):
        return [p for p, _ in self.calls]


@pytest.fixture
def pair(tmp_path):  # noqa: F811
    return make_pair(tmp_path, rich=True, extra_dump=EXTRA)


@pytest.fixture
def remote(pair, monkeypatch):
    unkeyed(monkeypatch)
    keyed(monkeypatch, 'brickowl')
    monkeypatch.setattr(base, 'transport', lambda r: (_ for _ in ()).throw(AssertionError('network')))
    monkeypatch.setattr(base.time, 'sleep', lambda _: None)
    fake = BrickOwl()
    monkeypatch.setattr(adapters, 'transport', fake)
    return fake


@pytest.fixture
def db(pair, remote):
    with closing(connect(pair)) as connection:
        sync.link(connection, 'brickowl', LINK)
        yield connection


def start(db, **directions):
    return sync_run.start(db, source='brickowl')


def lots_plan(db):
    run, plans = sync_run.load(db, start(db)['id'])
    return run, plans


def loose(db, number, colour=None):
    c = Coll(db)
    item = c.item('parts', number) if colour is not None else None
    return db.execute('SELECT coalesce(sum(quantity), 0) FROM main.stock WHERE archived_at IS NULL AND item_id=? AND (? IS NULL OR color_id=?)',
                      (item, colour, colour)).fetchone()[0]


def test_new_and_used_lots_add_up_and_land_in_one_lot_without_storage_or_condition(db, remote):
    red = Coll(db).colour('4')
    remote.lots += [part_lot('2', '3001-55', 3, con='new'), part_lot('3', '3001-55', 2, con='used')]
    run, plans = lots_plan(db)
    plan = plans['parts']
    assert plan['source'] == 'brickowl' and plan['direction'] == 'parts' and len(plan['rows']) == 1
    row = plan['rows'][0]
    assert (row['remote'], row['here'], row['count'], row['state'], row['color_id']) == (5, 0, 5, 'add', red)
    assert remote.paths().count('collection/lots') == 1      # the lots share the sets' read
    result = brickowl_lots.apply(db, plan['id'], [row['key']])
    assert result['counts']['pieces'] == 5
    stock = db.execute('SELECT s.quantity, s.condition, s.storage_id, l.name FROM main.stock s JOIN main.lot l ON l.id=s.lot_id WHERE s.archived_at IS NULL').fetchall()
    assert [tuple(r) for r in stock] == [(5, None, None, 'Brick Owl collection')]
    assert loose(db, '3001', red) == 5


def test_only_loose_stock_counts_as_here_and_stock_is_never_lowered(db, remote):
    c = Coll(db)
    red = c.colour('4')
    item = c.item('parts', '3001')
    c.add_stock('part', item, colour=red, quantity=2)
    inside = c.add_copy('1000-1')      # a set copy: its parts are not loose stock
    assert inside
    remote.lots += [part_lot('2', '3001-55', 5)]
    plan = lots_plan(db)[1]['parts']
    assert (plan['rows'][0]['here'], plan['rows'][0]['count']) == (2, 3)
    remote.lots[-1]['qty'] = '1'      # fewer there: nothing to take, nothing lowered
    plan = lots_plan(db)[1]['parts']
    row = plan['rows'][0]
    assert row['state'] == 'differs' and not row['tickable']
    brickowl_lots.apply(db, plan['id'], [])
    assert loose(db, '3001', red) == 2


def test_a_minibuild_is_always_cannot_place_skip_by_default(db, remote):
    remote.lots += [build_lot('4', '500-1', 1)]
    plan = lots_plan(db)[1]['parts']
    entry = plan['unmatched'][0]
    assert entry['kind'] == 'build' and entry['default'] == 'skip' and entry['item_id'] is None
    assert [o['id'] for o in entry['options']] == ['skip', 'typed']
    brickowl_lots.apply(db, plan['id'], [], placements={})
    assert db.execute('SELECT count(*) FROM main.stock WHERE archived_at IS NULL').fetchone()[0] == 0


def test_an_unknown_figure_is_cannot_place_with_the_typed_number(db, remote):
    fig = Coll(db).local('minifigure', 'Syn typed figure', born_key='syn777')
    remote.lots += [figure_lot('5', '771', 2)]
    run, plans = lots_plan(db)
    entry = plans['parts']['unmatched'][0]
    assert entry['kind'] == 'figure' and 'typed' in [o['id'] for o in entry['options']]
    form = {'lotpick:' + entry['key']: 'typed', 'lottyped:' + entry['key']: 'syn777'}
    placed = brickowl_lots.settle(db, plans['parts'], form)
    assert placed == {entry['key']: f'place:{fig}'}
    result = brickowl_lots.apply(db, plans['parts']['id'], [], placements=placed)
    assert result['counts']['pieces'] == 2 and result['counts']['placed'] == 1
    link = db.execute("SELECT item_id, provider_kind, provider_key, status FROM main.item_link WHERE provider='brickowl' AND provider_kind='M'").fetchone()
    assert tuple(link) == (fig, 'M', '771', 'manual')


def test_a_typed_number_that_names_nothing_refuses_only_that_row(db, remote):
    remote.lots += [figure_lot('5', '771', 2), figure_lot('6', '772', 1)]
    plan = lots_plan(db)[1]['parts']
    first, second = plan['unmatched'][0]['key'], plan['unmatched'][1]['key']
    refused = []
    out = brickowl_lots.settle(db, plan, {'lotpick:' + first: 'typed', 'lottyped:' + first: 'no-such-9', 'lotpick:' + second: 'skip'}, refused)
    assert out == {} and refused[0][0] == first
    with pytest.raises(errors.ValidationFailed):
        brickowl_lots.settle(db, plan, {'lotpick:' + first: 'typed', 'lottyped:' + first: 'no-such-9'})


def test_a_part_with_an_unknown_colour_offers_skip_only(db, remote):
    remote.lots += [part_lot('2', '3001-57', 3), part_lot('3', '3001-99', 1)]      # colour 57 has no BrickLink id, 99 is not in the list
    plan = lots_plan(db)[1]['parts']
    assert plan['rows'] == [] and len(plan['unmatched']) == 2
    assert all([o['id'] for o in e['options']] == ['skip'] for e in plan['unmatched'])


def test_a_part_with_no_single_base_boid_is_asked_again_every_run_and_nothing_is_stored(db, remote):
    remote.lots += [part_lot('2', '3001-55', 1, design='no-such-part')]
    for _ in range(2):
        plan = lots_plan(db)[1]['parts']
        assert len(plan['unmatched']) == 1 and plan['unmatched'][0]['default'] == 'skip'
        brickowl_lots.apply(db, plan['id'], [], placements={})
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND provider_kind='P'").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM main.sync_state WHERE source='brickowl' AND baseline_json LIKE '%no-such-part%'").fetchone()[0] == 0


def test_placing_a_part_lot_takes_the_lots_colour(db, remote):
    c = Coll(db)
    other = c.local('part', 'Syn other part', born_key='syn-p1')
    white = c.colour('15')
    remote.lots += [part_lot('2', 'syn-p1-56', 4, design='unknown-design')]
    plan = lots_plan(db)[1]['parts']
    entry = plan['unmatched'][0]
    assert entry['color_id'] == white
    result = brickowl_lots.apply(db, plan['id'], [], placements={entry['key']: f'place:{other}'})
    assert result['counts']['pieces'] == 4
    assert db.execute('SELECT color_id, quantity FROM main.stock WHERE item_id=? AND archived_at IS NULL', (other,)).fetchone()['color_id'] == white
    link = db.execute("SELECT provider_key, color_id FROM main.item_link WHERE provider='brickowl' AND provider_kind='P'").fetchone()
    assert tuple(link) == ('syn-p1', None)      # the colour-less base boid


def test_the_switch_off_leaves_the_run_exactly_as_slice_6(db, remote):
    remote.lots += [part_lot('2', '3001-55', 3), figure_lot('5', '771', 1)]
    sync.link(db, 'brickowl', {'loose': False})
    run, plans = lots_plan(db)
    assert plans['parts'] is None and run['parts'] is None
    assert 'catalog/color_list' not in remote.paths()
    sync.link(db, 'brickowl', {'loose': True})
    assert lots_plan(db)[1]['parts'] is not None
    with pytest.raises(errors.ValidationFailed):
        sync.link(db, 'brickowl', {'loose': 'yes'})


def test_undo_takes_back_everything_the_run_added(db, remote):
    c = Coll(db)
    red = c.colour('4')
    fig = c.local('minifigure', 'Syn undo figure', born_key='syn888')
    remote.lots += [part_lot('2', '3001-55', 3), figure_lot('5', '881', 2)]
    plan = lots_plan(db)[1]['parts']
    entry = plan['unmatched'][0]
    result = brickowl_lots.apply(db, plan['id'], [plan['rows'][0]['key']], placements={entry['key']: f'place:{fig}'})
    assert db.execute('SELECT count(*) FROM main.stock WHERE archived_at IS NULL').fetchone()[0] == 2
    assert db.execute("SELECT count(*) FROM main.stock_flag").fetchone()[0] == 2
    sync.undo(db, result['event_id'])
    assert db.execute('SELECT count(*) FROM main.stock WHERE archived_at IS NULL').fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM main.stock_flag").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND provider_kind IN ('M', 'P')").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM main.lot WHERE name='Brick Owl collection' AND archived_at IS NULL").fetchone()[0] == 0
    assert loose(db, '3001', red) == 0


def test_a_brick_owl_lots_plan_is_refused_by_the_rebrickable_apply(db, remote):
    from brickwork.core.sync import part_lists
    remote.lots += [part_lot('2', '3001-55', 3)]
    plan = lots_plan(db)[1]['parts']
    with pytest.raises(errors.ValidationFailed):
        part_lists.apply(db, plan['id'], None)


def test_a_known_figure_here_is_found_by_one_batched_lookup_and_linked(db, remote):
    c = Coll(db)
    fig = c.local('minifigure', 'Syn here figure', born_key='syn555')
    c.add_stock('minifigure', fig, quantity=1, source='none')
    remote.figures['syn555'] = '5551'
    remote.lots += [figure_lot('5', '5551', 3)]
    plan = lots_plan(db)[1]['parts']
    row = plan['rows'][0]
    assert (row['kind'], row['item_id'], row['here'], row['count']) == ('figure', fig, 1, 2)
    assert remote.paths().count('bulk/batch') == 1
    assert db.execute("SELECT provider_key FROM main.item_link WHERE provider='brickowl' AND provider_kind='M' AND item_id=?", (fig,)).fetchone()[0] == '5551'
    lots_plan(db)      # second run: the link is stored, no new lookup
    assert remote.paths().count('bulk/batch') == 1


def test_wishlist_lots_of_parts_and_figures_are_counted_never_placed_or_written(db, remote):
    remote.wishlist = [part_lot('9', '3001-55', 4), figure_lot('10', '771', 1), build_lot('11', '500-1', 1)]
    run, plans = lots_plan(db)
    plan = plans['parts']
    assert plan['wishlist_lots'] == 3 and plan['rows'] == [] and plan['unmatched'] == []
    result = brickowl_lots.apply(db, plan['id'], [], placements={})
    assert result['counts']['pieces'] == 0
    assert db.execute('SELECT count(*) FROM main.stock').fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND provider_kind IN ('P', 'M')").fetchone()[0] == 0


def test_wishlist_lots_do_not_disturb_the_collection_rows(db, remote):
    remote.wishlist = [part_lot('9', '3001-55', 4)]
    remote.lots += [part_lot('2', '3001-55', 3)]
    plan = lots_plan(db)[1]['parts']
    assert plan['wishlist_lots'] == 1 and [r['remote'] for r in plan['rows']] == [3]


def test_slice_6_rules_a_manual_link_wins_a_typed_number_without_version_and_a_second_placement_is_refused(db, remote):
    fig = Coll(db).local('minifigure', 'Syn rule figure', born_key='syn888')
    other = Coll(db).local('minifigure', 'Syn other figure', born_key='syn889')
    db.execute("INSERT INTO main.item_link(item_id, color_id, provider, provider_kind, provider_key, status, method, origin, decided_at) VALUES(?, NULL, 'brickowl', 'M', '771', 'matched', 'rule', 'rule', '2026-01-01')", (other,))
    db.execute("INSERT INTO main.item_link(item_id, color_id, provider, provider_kind, provider_key, status, method, origin, decided_at) VALUES(?, NULL, 'brickowl', 'M', '771', 'manual', 'user', 'user', '2026-01-01')", (fig,))
    assert brickowl_lots._linked(db, 'M', '771') == fig      # placed by hand beats an automatic match
    remote.lots += [figure_lot('5', '772', 1)]
    entry = lots_plan(db)[1]['parts']['unmatched'][0]
    version = Coll(db).local('set', 'Syn versioned', born_key='syn900-1')
    form = {'lotpick:' + entry['key']: 'typed', 'lottyped:' + entry['key']: 'syn900'}
    refused = []
    assert brickowl_lots.settle(db, dict(unmatched=[entry]), form, refused) == {} and 'does not fit' in refused[0][1]      # found with -1, a set does not fit a figure lot
    db.execute("INSERT INTO main.item_link(item_id, color_id, provider, provider_kind, provider_key, status, method, origin, decided_at) VALUES(?, NULL, 'brickowl', 'M', '772', 'manual', 'user', 'user', '2026-01-01')", (fig,))
    refused = []
    form = {'lotpick:' + entry['key']: 'typed', 'lottyped:' + entry['key']: 'syn889'}
    assert brickowl_lots.settle(db, dict(unmatched=[entry]), form, refused) == {} and 'already placed on another item' in refused[0][1]
    assert version


def test_a_target_retired_after_the_plan_skips_only_that_lot(db, remote):
    fig = Coll(db).local('minifigure', 'Syn late figure', born_key='syn890')
    remote.lots += [figure_lot('5', '771', 2), figure_lot('6', '772', 1)]
    plan = lots_plan(db)[1]['parts']
    first, second = (e['key'] for e in plan['unmatched'])
    ok = Coll(db).local('minifigure', 'Syn ok figure', born_key='syn891')
    db.execute("UPDATE main.item SET catalogue_retired_at='2026-01-01T00:00:00Z' WHERE id=?", (fig,))
    result = brickowl_lots.apply(db, plan['id'], [], placements={first: f'place:{fig}', second: f'place:{ok}'})
    assert result['counts']['placed'] == 1 and result['counts']['pieces'] == 1 and len(result['counts']['late']) == 1 and 'retired' in result['counts']['late'][0]['reason']
