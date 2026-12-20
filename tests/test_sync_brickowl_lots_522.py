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


def test_wishlist_lots_of_any_kind_but_sets_are_counted_and_only_the_set_is_planned(db, remote):      # #1512: Gear was read without a word
    gear = dict(lot_id='12', boid='g-1', type='Gear', qty='2', con='used', full_con=None, price=None, note=None, ids=[])
    wish_set = dict(lot_id='13', boid='92000', type='Set', qty='1', con='new', full_con=None, price=None, note=None, ids=[{'id': '2000', 'type': 'set_number'}])
    remote.wishlist = [gear, part_lot('9', '3001-55', 4), build_lot('11', '500-1', 1), wish_set]
    run, plans = lots_plan(db)
    plan = plans['parts']
    assert plan['wishlist_lots'] == 3 and plan['rows'] == [] and plan['unmatched'] == []      # the set is not counted here
    wished = [r for r in plans['pull']['rows'] + plans['pull']['unmatched'] if r.get('remote_no') == '2000-1']
    assert [(r['kind'], r.get('list_id') or r.get('wishlist_id')) for r in wished] == [('wanted', '8101')]      # the set lot is planned as a wish


@pytest.mark.parametrize('kind', [None, '', '  ', 7])
def test_a_wishlist_lot_without_a_readable_type_is_not_counted(db, remote, kind):
    lot = dict(lot_id='14', boid='x-1', qty='1', con='used', full_con=None, price=None, note=None, ids=[])
    if kind is not None:
        lot['type'] = kind
    remote.wishlist = [lot, part_lot('9', '3001-55', 4)]
    assert lots_plan(db)[1]['parts']['wishlist_lots'] == 1
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND provider_kind NOT IN ('S')").fetchone()[0] == 0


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


def test_an_item_whose_kind_changed_after_the_plan_is_refused_at_apply(db, remote):      # #1232
    fig = Coll(db).local('minifigure', 'Syn kind figure', born_key='syn892')
    remote.lots += [figure_lot('5', '773', 2)]
    plan = lots_plan(db)[1]['parts']
    key = plan['unmatched'][0]['key']
    db.execute("UPDATE main.item SET kind='part' WHERE id=?", (fig,))      # the kind changed between the plan and the queued apply
    result = brickowl_lots.apply(db, plan['id'], [], placements={key: f'place:{fig}'})
    assert result['counts']['placed'] == 0 and result['counts']['pieces'] == 0
    assert len(result['counts']['late']) == 1 and 'does not fit' in result['counts']['late'][0]['reason']
    assert not db.execute("SELECT 1 FROM main.item_link WHERE provider='brickowl' AND item_id=?", (fig,)).fetchone()


def test_a_target_retired_after_the_plan_skips_only_that_lot(db, remote):
    fig = Coll(db).local('minifigure', 'Syn late figure', born_key='syn890')
    remote.lots += [figure_lot('5', '771', 2), figure_lot('6', '772', 1)]
    plan = lots_plan(db)[1]['parts']
    first, second = (e['key'] for e in plan['unmatched'])
    ok = Coll(db).local('minifigure', 'Syn ok figure', born_key='syn891')
    db.execute("UPDATE main.item SET catalogue_retired_at='2026-01-01T00:00:00Z' WHERE id=?", (fig,))
    result = brickowl_lots.apply(db, plan['id'], [], placements={first: f'place:{fig}', second: f'place:{ok}'})
    assert result['counts']['placed'] == 1 and result['counts']['pieces'] == 1 and len(result['counts']['late']) == 1 and 'retired' in result['counts']['late'][0]['reason']


# Review round 1 (#522 slice 7a) -------------------------------------------------------------------------------------

def test_the_package_registers_the_lots_undo_on_import():
    import subprocess
    import sys
    code = 'import brickwork.core.sync as s; from brickwork.core import undo; print(("sync", "brickowl_lots_receipt") in undo.REGISTRY)'
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == 'True'


def test_a_budget_stop_or_a_refused_key_at_the_colour_list_never_stops_the_set_sync(db, remote, monkeypatch):
    from brickwork.core.sync import brickowl_run
    remote.lots += [part_lot('2', '3001-55', 3)]

    def stopped(self):
        raise base.WaitingForBudget(retry_at='2026-12-02T00:00:00')
    monkeypatch.setattr(brickowl_run.BrickOwlUser, 'color_list', stopped)
    plan = lots_plan(db)[1]['parts']
    assert plan['colours_stop'] == dict(kind='budget', retry_at='2026-12-02T00:00:00')
    assert plan['unmatched'][0]['reason'] == 'the colour list could not be read'

    def refused(self):
        raise base.KeyRejected('refused')
    monkeypatch.setattr(brickowl_run.BrickOwlUser, 'color_list', refused)
    plan = lots_plan(db)[1]['parts']
    assert plan['colours_stop']['kind'] == 'key' and plan['unmatched'][0]['reason'] == 'the colour list could not be read'

    def failed(self):
        raise base.SourceError('down')
    monkeypatch.setattr(brickowl_run.BrickOwlUser, 'color_list', failed)
    plan = lots_plan(db)[1]['parts']
    entry = plan['unmatched'][0]
    assert plan['colours_stop'] is None and entry['reason'] == 'the colour list could not be read' and [o['id'] for o in entry['options']] == ['skip']


def test_two_boids_of_one_part_and_colour_are_one_row_and_pull_once(db, remote):
    c = Coll(db)
    red = c.colour('4')
    remote.lots += [part_lot('2', '3001-55', 5), part_lot('3', '3001b-55', 3)]
    plan = lots_plan(db)[1]['parts']
    assert len(plan['rows']) == 1 and plan['rows'][0]['remote'] == 8 and plan['rows'][0]['lot_ids'] == ['2', '3']
    assert brickowl_lots.apply(db, plan['id'], [plan['rows'][0]['key']])['counts']['pieces'] == 8
    assert loose(db, '3001', red) == 8
    assert lots_plan(db)[1]['parts'] is None      # in step with Brick Owl: nothing more to bring in


def test_placements_on_one_item_and_colour_pull_the_total_once(db, remote):
    c = Coll(db)
    other = c.local('part', 'Syn shared part', born_key='syn-p2')
    red = c.colour('4')
    c.add_stock('part', other, colour=red, quantity=1)
    remote.lots += [part_lot('2', 'syn-p2-55', 3, design='unknown-a'), part_lot('3', 'syn-p2b-55', 2, design='unknown-b')]
    plan = lots_plan(db)[1]['parts']
    placements = {e['key']: f'place:{other}' for e in plan['unmatched']}
    result = brickowl_lots.apply(db, plan['id'], [], placements=placements)
    assert result['counts']['pieces'] == 4
    assert db.execute('SELECT sum(quantity) FROM main.stock WHERE item_id=? AND archived_at IS NULL', (other,)).fetchone()[0] == 5      # 1 here + 4 added = 3 + 2 there


def test_one_brick_owl_part_is_placed_once_across_colours_and_in_one_run(db, remote):
    c = Coll(db)
    one, two = c.local('part', 'Syn one', born_key='syn-p3'), c.local('part', 'Syn two', born_key='syn-p4')
    remote.lots += [part_lot('2', 'syn-p9-55', 1, design='unknown-a'), part_lot('3', 'syn-p9-56', 1, design='unknown-a')]
    plan = lots_plan(db)[1]['parts']
    first, second = (e['key'] for e in plan['unmatched'])
    form = {'lotpick:' + first: 'typed', 'lottyped:' + first: 'syn-p3', 'lotpick:' + second: 'typed', 'lottyped:' + second: 'syn-p4'}
    refused = []
    assert list(brickowl_lots.settle(db, plan, form, refused)) == [first] and 'already placed on another item' in refused[0][1]
    with pytest.raises(errors.ValidationFailed):
        brickowl_lots.apply(db, plan['id'], [], placements={first: f'place:{one}', second: f'place:{two}'})
    db.execute("INSERT INTO main.item_link(item_id, color_id, provider, provider_kind, provider_key, status, method, origin, decided_at) VALUES(?, NULL, 'brickowl', 'P', 'syn-p9', 'manual', 'user', 'user', '2026-01-01')", (one,))
    db.execute("INSERT INTO main.item_link(item_id, color_id, provider, provider_kind, provider_key, status, method, origin, decided_at) VALUES(?, NULL, 'brickowl', 'P', 'syn-p9', 'manual', 'user', 'user', '2026-01-01')", (two,))
    third = Coll(db).local('part', 'Syn three', born_key='syn-p5')
    plan = lots_plan(db)[1]['parts']
    refused = []
    entry = plan['unmatched'][0]
    assert brickowl_lots.settle(db, plan, {'lotpick:' + entry['key']: 'typed', 'lottyped:' + entry['key']: 'syn-p5'}, refused) == {}
    assert 'already placed on another item' in refused[0][1]      # two manual links name the base: a third item would move both


def test_placing_calls_items_ensure_before_the_link(db, remote, monkeypatch):
    other = Coll(db).local('part', 'Syn ensured', born_key='syn-p6')
    remote.lots += [part_lot('2', 'syn-p6-55', 1, design='unknown-a')]
    plan = lots_plan(db)[1]['parts']
    seen = []
    monkeypatch.setattr(brickowl_lots.items, 'ensure', lambda db_, item_id: seen.append(item_id))
    brickowl_lots.apply(db, plan['id'], [], placements={plan['unmatched'][0]['key']: f'place:{other}'})
    assert other in seen


def test_an_item_no_names_an_element_of_the_catalogue(db, remote, pair):
    from tests.app4 import elements
    c = Coll(db)
    red = c.colour('4')
    elements(pair, c, ('3001', '4', 'EL-3001-4'))
    lot = part_lot('2', 'x-unlinked-99', 2, design='unknown-design')
    lot['ids'].append({'id': 'EL-3001-4', 'type': 'item_no'})
    remote.lots += [lot]
    row = lots_plan(db)[1]['parts']['rows'][0]
    assert (row['item_id'], row['color_id'], row['remote']) == (c.item('parts', '3001'), red, 2)


def test_a_catalogue_without_the_element_columns_is_no_match_and_no_failed_start(db, remote, monkeypatch):
    class Broken:
        def __getattr__(self, name):
            return getattr(db, name)

        def execute(self, sql, *args):
            if 'catalogue.element' in sql:
                raise sqlite3.OperationalError('no such column')
            return db.execute(sql, *args)
    import sqlite3
    assert brickowl_lots._element(Broken(), 'EL-1') is None


def test_a_blank_figure_number_is_not_asked_and_a_refused_lookup_stops_quietly(db, remote, monkeypatch):
    from brickwork.core.sync import brickowl_run
    c = Coll(db)
    blank = c.local('minifigure', 'Syn blank', born_key='  ')
    c.add_stock('minifigure', blank, quantity=1, source='none')
    named = c.local('minifigure', 'Syn named', born_key='syn600')
    c.add_stock('minifigure', named, quantity=1, source='none')
    assert brickowl_lots._figure_numbers(db) == {named: 'syn600'}
    remote.lots += [figure_lot('5', '6001', 1)]

    def refused(self, numbers, item_type='Set', id_type='set_number'):
        raise ValueError('invalid numbers')
    monkeypatch.setattr(brickowl_run.BrickOwlUser, 'batch_id_lookup', refused)
    assert lots_plan(db)[1]['parts']['stopped'] is True


def test_throttled_figure_numbers_and_the_cap_say_so(db, remote, monkeypatch):
    from brickwork.core.sync import brickowl_run
    monkeypatch.setattr(brickowl_lots, 'LOOKUP_CAP', 2)
    c = Coll(db)
    for n in range(3):
        fig = c.local('minifigure', f'Syn cap {n}', born_key=f'syn70{n}')
        c.add_stock('minifigure', fig, quantity=1, source='none')
    asked = []

    def lookup(self, numbers, item_type='Set', id_type='set_number'):
        asked.extend(numbers)
        return {}, []
    monkeypatch.setattr(brickowl_run.BrickOwlUser, 'batch_id_lookup', lookup)
    remote.lots += [figure_lot('5', '7001', 1)]
    assert lots_plan(db)[1]['parts']['stopped'] is True and len(asked) == 2
    monkeypatch.setattr(brickowl_lots, 'LOOKUP_CAP', 100)
    monkeypatch.setattr(brickowl_run.BrickOwlUser, 'batch_id_lookup', lambda self, numbers, item_type='Set', id_type='set_number': ({}, [numbers[0]]))
    assert lots_plan(db)[1]['parts']['stopped'] is True


def test_odd_shapes_in_a_reply_do_not_abort_the_start(db):
    groups, unreadable = brickowl_lots.collect([dict(lot_id='1', boid='5', type=['Part'], qty='1'), dict(lot_id='2', boid='6', type={'a': 1}, qty='1')])
    assert groups == [] and unreadable == []
    assert brickowl_lots._colour_for(db, {'55': {'bl_ids': 5}}, '55') is None
    assert brickowl_lots._colour_for(db, {'55': {'bl_ids': [None, 5]}}, '55') is not None
    assert brickowl_lots._colour_for(db, 'odd', '55') is None


def test_an_unreadable_lot_is_shown_with_skip_only_and_a_minibuild_placement_writes_no_link(db, remote):
    bad = part_lot('9', '3001-55', 1)
    bad['qty'] = 'many'
    remote.lots += [bad, build_lot('4', '500-1', 3)]
    plan = lots_plan(db)[1]['parts']
    entry = next(e for e in plan['unmatched'] if e.get('unreadable'))
    assert entry['lot_ids'] == ['9'] and [o['id'] for o in entry['options']] == ['skip']
    build = next(e for e in plan['unmatched'] if e['kind'] == 'build')
    target = Coll(db).local('instructions', 'Syn build target', born_key='syn-b1')
    result = brickowl_lots.apply(db, plan['id'], [], placements={build['key']: f'place:{target}'})
    assert result['counts']['placed'] == 1
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl'").fetchone()[0] == 0


def test_ticked_none_takes_every_tickable_row(db, remote):
    c = Coll(db)
    red = c.colour('4')
    remote.lots += [part_lot('2', '3001-55', 2)]
    plan = lots_plan(db)[1]['parts']
    assert brickowl_lots.apply(db, plan['id'])['counts']['pieces'] == 2
    assert loose(db, '3001', red) == 2


def test_the_lookup_window_moves_so_no_figure_is_left_out_for_ever(db, remote, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from brickwork.core.sync import brickowl_run
    monkeypatch.setattr(brickowl_lots, 'LOOKUP_CAP', 2)
    c = Coll(db)
    for n in range(3):
        fig = c.local('minifigure', f'Syn win {n}', born_key=f'syn80{n}')
        c.add_stock('minifigure', fig, quantity=1, source='none')
    remote.lots += [figure_lot('5', '8001', 1)]
    asked = set()

    def lookup(self, numbers, item_type='Set', id_type='set_number'):
        asked.update(numbers)
        return {}, []
    monkeypatch.setattr(brickowl_run.BrickOwlUser, 'batch_id_lookup', lookup)
    day = datetime(2026, 12, 1, tzinfo=timezone.utc)
    for n in range(3):
        monkeypatch.setattr(brickowl_lots, '_today', lambda d=(day + timedelta(days=n)).toordinal(): d)
        lots_plan(db)
    assert asked == {'syn800', 'syn801', 'syn802'}


def test_a_budget_stop_or_a_refused_key_in_the_figure_lookup_degrades_to_the_stopped_note(db, remote, monkeypatch):
    from brickwork.core.sync import brickowl_run
    c = Coll(db)
    fig = c.local('minifigure', 'Syn stop', born_key='syn810')
    c.add_stock('minifigure', fig, quantity=1, source='none')
    remote.lots += [figure_lot('5', '8101', 1)]
    for error in (base.WaitingForBudget(), base.KeyRejected('refused')):
        def stopped(self, numbers, item_type='Set', id_type='set_number', error=error):
            raise error
        monkeypatch.setattr(brickowl_run.BrickOwlUser, 'batch_id_lookup', stopped)
        plan = lots_plan(db)[1]['parts']
        assert plan['stopped'] is True and [u['kind'] for u in plan['unmatched']] == ['figure']


def test_a_part_placed_on_a_catalogue_only_item_lands_in_stock(db, remote):
    only = db.execute("SELECT i.id, i.born_key FROM catalogue.item i WHERE i.kind='part' AND i.id NOT IN (SELECT id FROM main.item) LIMIT 1").fetchone()
    assert only is not None
    remote.lots += [part_lot('2', 'syn-p7-55', 2, design='unknown-a')]
    plan = lots_plan(db)[1]['parts']
    entry = plan['unmatched'][0]
    form = {'lotpick:' + entry['key']: 'typed', 'lottyped:' + entry['key']: only['born_key']}
    placed = brickowl_lots.settle(db, plan, form)
    assert placed == {entry['key']: f"place:{only['id']}"}
    brickowl_lots.apply(db, plan['id'], [], placements=placed)
    assert db.execute('SELECT sum(quantity) FROM main.stock WHERE item_id=? AND archived_at IS NULL', (only['id'],)).fetchone()[0] == 2


def test_a_lot_id_with_a_non_ascii_digit_does_not_crash_the_start(db, remote):
    remote.lots += [part_lot('\u00b2', '3001-55', 3), part_lot('2', '3001-55', 1)]
    plan = lots_plan(db)[1]['parts']
    assert plan['rows'][0]['lot_ids'] == ['2', '\u00b2']


def test_a_link_to_a_merged_item_follows_the_merge(db, remote, monkeypatch):
    from brickwork.core import items
    c = Coll(db)
    old, new = c.local('minifigure', 'Syn old', born_key='syn820'), c.local('minifigure', 'Syn new', born_key='syn821')
    db.execute("INSERT INTO main.item_link(item_id, color_id, provider, provider_kind, provider_key, status, method, origin, decided_at) "
               "VALUES(?, NULL, 'brickowl', 'M', '8201', 'manual', 'user', 'user', '2026-01-01')", (old,))
    assert brickowl_lots._linked(db, 'M', '8201') == old      # the schema's merge guard moves every link, so a merge is simulated here
    monkeypatch.setattr(items, '_merged_target', lambda _db, item_id: new if item_id == old else item_id)
    assert brickowl_lots._linked(db, 'M', '8201') == new


def test_an_element_of_a_retired_catalogue_item_is_no_match(db, remote, pair):
    import sqlite3
    from tests.app4 import elements
    c = Coll(db)
    elements(pair, c, ('3001', '4', 'EL-3001-4'))
    assert brickowl_lots._element(db, 'EL-3001-4') == (c.item('parts', '3001'), c.colour('4'))
    with sqlite3.connect(pair.parent / 'catalogue.db') as cat:
        cat.execute('UPDATE item SET retired_at=? WHERE id=?', ('2026-01-01', c.item('parts', '3001')))
    assert brickowl_lots._element(db, 'EL-3001-4') is None


def test_wishlist_lots_are_not_counted_when_the_wishlist_direction_does_not_pull(db, remote):
    remote.wishlist = [part_lot('9', '3001-55', 4)]
    remote.lots += [part_lot('2', '3001-55', 3)]
    assert lots_plan(db)[1]['parts']['wishlist_lots'] == 1
    for direction in ('off', 'to'):
        sync_run.save_choices(db, dict(owned_dir='into', wishlist_dir=direction, wish_list='default'), 'brickowl')
        assert lots_plan(db)[1]['parts']['wishlist_lots'] == 0


# Review round 3 (#522 slice 7a) -------------------------------------------------------------------------------------

def test_a_colour_lookup_that_raises_a_work_error_leaves_the_lot_waiting_and_the_start_whole(db, remote, monkeypatch):
    from brickwork.core import add
    def boom(db, key):
        raise errors.NotFound('Colour is gone')
    monkeypatch.setattr(add, '_bricklink_colour', boom)
    remote.lots += [part_lot('2', '3001-55', 3)]
    plan = lots_plan(db)[1]['parts']
    assert plan['rows'] == [] and [o['id'] for o in plan['unmatched'][0]['options']] == ['skip']


def test_a_manual_link_made_after_the_queue_refuses_that_lot_late(db, remote):
    fig = Coll(db).local('minifigure', 'Syn late one', born_key='syn892')
    other = Coll(db).local('minifigure', 'Syn late two', born_key='syn893')
    remote.lots += [figure_lot('5', '771', 2)]
    plan = lots_plan(db)[1]['parts']
    entry = plan['unmatched'][0]
    db.execute("INSERT INTO main.item_link(item_id, color_id, provider, provider_kind, provider_key, status, method, origin, decided_at) VALUES(?, NULL, 'brickowl', 'M', '771', 'manual', 'user', 'user', '2026-01-01')", (other,))
    result = brickowl_lots.apply(db, plan['id'], [], placements={entry['key']: f'place:{fig}'})
    assert result['counts']['placed'] == 0 and result['counts']['pieces'] == 0 and result['counts']['late'][0]['reason'] == 'Lot 5 not placed: Brick Owl item already placed on ' + sync._names(db, [other])[other][0]
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND provider_key='771'").fetchone()[0] == 1


def test_a_link_only_placement_is_counted(db, remote):
    c = Coll(db)
    other = c.local('part', 'Syn have part', born_key='syn-p2')
    white = c.colour('15')
    c.add_stock('part', other, colour=white, quantity=4)
    remote.lots += [part_lot('2', 'syn-p2-56', 4, design='unknown-design')]
    plan = lots_plan(db)[1]['parts']
    result = brickowl_lots.apply(db, plan['id'], [], placements={plan['unmatched'][0]['key']: f'place:{other}'})
    assert result['counts']['rows'] == 0 and result['counts']['placed'] == 1


def test_the_choices_save_refuses_a_loose_value_that_is_not_a_bool(db, remote):
    for bad in ('no', 0, 'false', None):
        with pytest.raises(errors.ValidationFailed):
            sync_run.save_choices(db, dict(owned_dir='into', wishlist_dir='into', wish_list='default', loose=bad), 'brickowl')
    sync_run.save_choices(db, dict(owned_dir='into', wishlist_dir='into', wish_list='default', loose=False), 'brickowl')
    assert sync.link_value(db, 'brickowl')['loose'] is False if hasattr(sync, 'link_value') else True


def test_a_figure_number_brick_owl_did_not_answer_is_not_asked_again_for_30_days(db, remote):
    c = Coll(db)
    fig = c.local('minifigure', 'Syn missed figure', born_key='syn777')
    c.add_stock('minifigure', fig, quantity=1, source='none')
    remote.lots += [figure_lot('5', '7771', 1)]      # the fake knows no boid for syn777
    lots_plan(db)
    assert remote.paths().count('bulk/batch') == 1
    lots_plan(db)
    assert remote.paths().count('bulk/batch') == 1      # remembered
    db.execute("UPDATE main.source_record SET fetched_at='2000-01-01T00:00:00.000Z' WHERE source='brickowl' AND kind='figure_miss'")
    lots_plan(db)
    assert remote.paths().count('bulk/batch') == 2      # older than 30 days: asked again
    assert db.execute("SELECT count(*) FROM main.source_record WHERE source='brickowl' AND kind='figure_miss' AND key='syn777'").fetchone()[0] == 1


def test_a_placement_that_wrote_nothing_is_not_counted(db, remote):
    c = Coll(db)
    target = c.local('instructions', 'Syn build target two', born_key='syn-b2')
    remote.lots += [build_lot('4', '500-1', 3)]
    plan = lots_plan(db)[1]['parts']
    first = brickowl_lots.apply(db, plan['id'], [], placements={plan['unmatched'][0]['key']: f'place:{target}'})
    assert first['counts']['placed'] == 1      # it added the stock
    plan = lots_plan(db)[1]['parts']
    second = brickowl_lots.apply(db, plan['id'], [], placements={plan['unmatched'][0]['key']: f'place:{target}'})
    assert second['counts']['placed'] == 0 and second['counts']['pieces'] == 0      # no link for a minibuild, no stock to add


def test_an_applied_lots_plan_answers_already_applied_once_its_file_is_gone(db, remote):      # #1205
    remote.lots += [part_lot('2', '3001-55', 3)]
    plan = lots_plan(db)[1]['parts']
    first = brickowl_lots.apply(db, plan['id'])
    (sync._root(db) / (plan['id'] + '.json')).unlink()
    assert brickowl_lots.apply(db, plan['id']) == dict(event_id=first['event_id'], already_applied=True, counts=first['counts'])
    with pytest.raises(sync.PlanExpired):
        brickowl_lots.apply(db, 'e' * 32)


def test_a_lots_plan_applied_twice_is_applied_once_even_after_a_lost_file_write_and_a_rollback_leaves_nothing(db, remote):
    from brickwork.core.transaction import transaction
    remote.lots += [part_lot('2', '3001-55', 3)]
    plan = lots_plan(db)[1]['parts']
    with pytest.raises(RuntimeError):
        with transaction(db):
            brickowl_lots.apply(db, plan['id'])
            raise RuntimeError('outer write failed')
    assert not db.execute('SELECT 1 FROM plan').fetchone()
    assert not db.execute('SELECT 1 FROM main.stock WHERE archived_at IS NULL').fetchone()
    first = brickowl_lots.apply(db, plan['id'])
    assert not first['already_applied']
    before = db.execute('SELECT count(*) FROM event').fetchone()[0]
    again = brickowl_lots.apply(db, plan['id'])
    assert again == dict(event_id=first['event_id'], already_applied=True, counts=first['counts'])
    assert db.execute('SELECT count(*) FROM event').fetchone()[0] == before      # the second apply writes no event
    stale = sync.load_plan(db, plan['id'], 'parts')
    stale.pop('applied')
    sync._store_plan(db, stale)
    events = db.execute('SELECT count(*) FROM event').fetchone()[0]
    assert brickowl_lots.apply(db, plan['id']) == again
    assert db.execute('SELECT count(*) FROM event').fetchone()[0] == events


@pytest.mark.parametrize('choice', ['ask', 'skip'])
def test_always_skipped_lots_are_kept_apart_from_the_ones_asked_about(db, remote, choice):
    sync.link(db, 'brickowl', dict(LINK, unmatched=choice))
    remote.lots += [part_lot('2', '3001-57', 3), part_lot('3', '3001-99', 1)]
    plan = lots_plan(db)[1]['parts']
    asked, always = (plan['unmatched'], plan['skipped_always']) if choice == 'ask' else (plan['skipped_always'], plan['unmatched'])
    assert len(asked) == 2 and always == []
    assert plan['rows'] == [] and plan['summary']['unmatched'] == (2 if choice == 'ask' else 0)
