"""#1879 (core part): custom sets take part in Build Scout, Build it and the pull list. Invented data only, no network."""
from contextlib import closing
import shutil

import pytest

from brickwork.core import build_scout as B
from brickwork.core import custom_match, custom_version, errors, models3d, pull_list as P, set_scoring
from brickwork.core.connect import connect
from brickwork.core.transaction import transaction
from brickwork.store4 import copies, identity
from brickwork.store4 import custom_items as store
from tests.app4 import Coll, make_pair
from tests.model3d_helpers import add_model
from tests.store4_mint_fixtures import item_id
from tests.test_custom_items_import import (AS, NO_COLOUR, _all_lines, _copy, _create, _item, _line, _part, _parts, _undo,  # noqa: F401
                                            db)
from tests.test_custom_items_match import _brick, _line_id, _open, _plate
from tests.test_model_parts import world  # noqa: F401
from tests.test_set_scoring import SYN

STAMP = '2026-01-01T00:00:00Z'
OPEN_KEYS = ('not_matched', 'not_matched_lines_count')
OWN_KEYS = ('rank', 'set_item_id', 'year', 'theme', 'theme_id', *OPEN_KEYS)


@pytest.fixture
def coll(db):  # noqa: F811
    """Writers on the collection, with no loose stock to begin with."""
    with transaction(db):
        db.execute('UPDATE main.stock SET archived_at=? WHERE archived_at IS NULL', (STAMP,))
    return Coll(db)


@pytest.fixture
def syn(tmp_path):
    """Writers on Build Scout's synthetic catalogue: unlike the model one it has a set with both parts and figures (9103-1)."""
    with closing(connect(make_pair(tmp_path, extra_dump=SYN))) as database:
        yield Coll(database)


# ---------- helpers ----------

def _project(db, items, colours):
    with transaction(db):
        for item in items:
            identity.project(db, item)
        for colour in colours:
            identity.project_color(db, colour)


def _stock(coll, found, quantity, **fields):
    item, colour = found
    _project(coll.db, [item], [colour])
    return coll.add_stock('part', item, colour=colour, quantity=quantity, **fields)


def _figure(coll, figure, quantity=1, **fields):
    parts = coll.db.execute('''SELECT p.item_id, p.color_id FROM catalogue.inventory i JOIN catalogue.inventory_part p ON p.inventory_id=i.id
                               WHERE i.item_id=? AND i.is_latest=1''', (figure,)).fetchall()
    _project(coll.db, [figure, *(p['item_id'] for p in parts)], [p['color_id'] for p in parts])
    return coll.add_stock('minifigure', figure, quantity=quantity, **fields)


def _set(db, number, *lines):
    return _create(db, name=f'Design {number}', number=number, parts=_parts(*lines))


def _index_lines(index, item):
    position = index.position[item]
    return [(set_scoring.unkey(k), n) for k, n in zip(index.set_keys[position], index.set_needs[position])]


def _twin(db, chosen):
    """A custom set with exactly the lines of the catalogue set `chosen`, which has parts and figures."""
    scout = B.scout_for(db)
    needs = _index_lines(scout.parts, chosen)
    needs += [((figure, NO_COLOUR), n) for (figure, _), n in _index_lines(scout.figures, chosen)]
    return _set(db, 'MOC-900', *(_line(i, found, n) for i, (found, n) in enumerate(needs)))['item_id']


def _twin_stock(coll, chosen, lot):
    """Every other line in full, the rest short, one line in another colour, one figure and a price."""
    db = coll.db
    scout = B.scout_for(db)
    lines = _index_lines(scout.parts, chosen)
    for i, ((item, colour), need) in enumerate(lines):
        if i % 2:
            coll.add_stock('part', item, colour=colour, quantity=need, lot=lot)
    (item, colour), need = lines[0]
    other = next(c for c in (coll.colour('15'), coll.colour('14')) if c != colour)
    coll.add_stock('part', item, colour=other, quantity=need, lot=lot)
    [((figure, _), _)] = _index_lines(scout.figures, chosen)
    coll.add_stock('minifigure', figure, quantity=1, lot=lot)
    coll.price(item, '0.10', colour=colour)


def _bare(row):
    """A row without what names the set."""
    return {k: v for k, v in row.items() if k not in OWN_KEYS}


def _rows(answer):
    return {r['set_item_id']: r for r in answer['results']}


def _everything(db, **more):
    return B.scout(db, min_percent=0, limit=100, **more)


def _copy_in(db, number, state, *lines):
    """A custom set whose own copy is in `state` with every line there and checked."""
    made = _set(db, number, *lines)
    with transaction(db):
        db.execute('UPDATE main.copy SET build_state=? WHERE id=?', (state, made['copy_id']))
        db.execute('UPDATE main.copy_part SET checked=1, missing=0, damaged=0 WHERE copy_id=?', (made['copy_id'],))
    return made


def _version(db, item, *lines):
    custom_version.import_version(db, item, dict(_parts(*lines), digest='invented-second'),
                                  base_version_id=store.latest_version(db, item)['id'], **AS)


def _quantities(db):
    return {r[0]: r[1] for r in db.execute('SELECT id, quantity FROM main.stock WHERE archived_at IS NULL')}


# ---------- the same numbers as a catalogue set ----------

def test_the_same_lines_give_the_same_answers_as_a_catalogue_set(syn):
    db = syn.db
    chosen = item_id(db, 'sets', '9103-1')
    mine = _twin(db, chosen)
    bag = syn.lot('Bag')
    _twin_stock(syn, chosen, bag)

    assert _bare(B.set_detail(db, mine)) == _bare(B.set_detail(db, chosen))
    rows = _rows(_everything(db, detail=50))
    assert _bare(rows[mine]) == _bare(rows[chosen])
    assert B.set_gaps(db, mine) == B.set_gaps(db, chosen)
    assert B.missing_export(db, mine) == B.missing_export(db, chosen)
    stock = B.stock_rows(db)
    takes, totals = B.plan_takes(db, mine, stock)
    other_takes, other_totals = B.plan_takes(db, chosen, stock)
    assert (sorted(takes), totals) == (sorted(other_takes), other_totals) and takes
    assert B.build_split(db, mine) == B.build_split(db, chosen)
    pulled, catalogue = P.state(db, bag, mine), P.state(db, bag, chosen)
    assert sorted(pulled['lines'], key=lambda x: x['key']) == sorted(catalogue['lines'], key=lambda x: x['key'])
    assert (pulled['totals'], pulled['refusal']) == (catalogue['totals'], catalogue['refusal'])


def test_the_needs_are_those_of_a_new_copy(db, coll):  # noqa: F811
    plate, brick, figure = _plate(db), _brick(db), (_item(db, 'fig-000001'), NO_COLOUR)
    made = _set(db, 'MOC-1', _line(0, plate, 2), _line(1, plate, 3), _line(2, plate, 1, spare=True), _line(3, brick, 4, spare=True),
                _line(4, figure, 1), _line(5, figure, 2, spare=True))
    item = made['item_id']
    chosen = B.holders_for(db).of(item)
    target = copies.build_target(db, item, None)
    expected = {set_scoring.key_of(i, c): n for (fig, i, c, spare), n in target.lines().items() if fig is None and not spare}
    expected.update({set_scoring.key_of(f.item_id, None): f.quantity for f in target.figures})
    assert dict(B._needs(chosen, item, chosen.parts.position.get(item))) == expected
    assert sorted(expected.values()) == [3, 5]


# ---------- the cache ----------

def test_a_changed_custom_set_counts_at_once_and_the_catalogue_index_is_kept(db, coll, monkeypatch):  # noqa: F811
    plate, brick = _plate(db), _brick(db)
    made = _set(db, 'MOC-1', _line(0, plate, 2), _open(1, 4))
    item = made['item_id']
    B.scout_for(db)
    built, loaded = [], []
    real = B.CustomScout.__init__
    monkeypatch.setattr(B.CustomScout, '__init__', lambda self, *a: (built.append(1), real(self, *a))[1])
    monkeypatch.setattr(B.Scout, '__init__', lambda self, database: loaded.append('scout'))
    monkeypatch.setattr(set_scoring, 'load_rows', lambda database: loaded.append('rows'))

    def total():
        return B.set_detail(db, item)['parts_total']

    assert (total(), total(), len(built)) == (2, 2, 1)
    done = custom_match.match(db, _line_id(db, made, 1), *brick, **AS)
    assert (total(), len(built)) == (6, 2)
    _undo(db, done['event_id'])
    assert (total(), len(built)) == (2, 3)
    _version(db, item, _line(0, plate, 7))
    assert (total(), len(built)) == (7, 4)
    with transaction(db):
        store.archive(db, item, STAMP)
    with pytest.raises(ValueError, match=B.NO_PART_LIST_TO_COMPARE):
        total()
    with transaction(db):
        store.revive(db, item, STAMP)
    assert total() == 7 and loaded == []


def test_without_a_live_custom_set_no_custom_index_is_made(db, coll, monkeypatch):  # noqa: F811
    monkeypatch.setattr(B, 'CustomScout', lambda *args: pytest.fail('no custom set, no custom index'))
    assert B.holders_for(db).custom is None
    _everything(db)
    made = _set(db, 'MOC-1', _line(0, _plate(db), 2))
    with transaction(db):
        store.archive(db, made['item_id'], STAMP)
    assert B.holders_for(db).custom is None


def test_catalogue_answers_are_the_same_with_custom_sets(db, coll):  # noqa: F811
    scout = B.scout_for(db)
    chosen = sorted(scout.parts.position)[0]
    found = _index_lines(scout.parts, chosen)[0][0]
    _stock(coll, found, 2)
    before, detail = _everything(db, detail=5), B.set_detail(db, chosen)

    made = _set(db, 'MOC-1', _line(0, found, 2), _open(1, 1))

    after = _everything(db, detail=5)
    strip = lambda rows: [{k: v for k, v in r.items() if k != 'rank'} for r in rows if r['set_item_id'] != made['item_id']]  # noqa: E731
    assert strip(after['results']) == strip(before['results'])
    assert after['catalogue'] == before['catalogue'] and after['total'] == before['total'] + 1
    assert B.set_detail(db, chosen) == detail
    assert not any(k in row for k in OPEN_KEYS for row in [detail, *strip(after['results'])])


# ---------- open lines ----------

def test_open_lines_are_named_and_the_answer_is_never_complete(db, coll):  # noqa: F811
    plate, brick = _plate(db), _brick(db)
    made = _set(db, 'MOC-1', _line(0, plate, 2), _line(1, brick, 4, state='inferred'), _open(2, 5), _open(3, 3, spare=True))
    item, bag = made['item_id'], coll.lot('Bag')
    _stock(coll, plate, 2, lot=bag)

    detail = B.set_detail(db, item)
    row = _rows(_everything(db))[item]
    pulled = P.state(db, bag, item)

    for answer in (detail, row, pulled):
        assert (answer['not_matched'], answer['not_matched_lines_count']) == (9, 2) and 'not_matched_lines' not in answer
    assert (detail['missing_parts'], detail['percent']) == (0, 100.0)
    assert B.build_answer(detail) == (False, 99) and B.build_answer(row) == (False, 99)
    closed = _set(db, 'MOC-2', _line(0, plate, 2))['item_id']
    assert [B.set_detail(db, closed)[k] for k in OPEN_KEYS] == [0, 0]


# ---------- sets that are or are not candidates ----------

def test_a_set_of_figures_only_works(db, coll):  # noqa: F811
    figure = _item(db, 'fig-000002')
    item = _set(db, 'MOC-1', _line(0, (figure, NO_COLOUR), 2))['item_id']
    _figure(coll, figure)

    row = _rows(_everything(db))[item]
    assert (row['parts_total'], row['percent'], row['figures_available'], row['figures_required']) == (0, 50.0, 1, 2)
    assert item not in _rows(_everything(db, size_from=1))
    assert [g['need'] for g in B.set_detail(db, item)['figure_gaps']] == [2]
    made = B.build_set(db, item)
    assert (made['pieces'], made['figures'], made['missing_figures']) == (0, 1, 1)


@pytest.mark.parametrize('kind', ['no list', 'only open lines', 'archived'])
def test_a_set_with_nothing_to_compare_is_no_candidate(db, coll, kind):  # noqa: F811
    plate, bag = _plate(db), coll.lot('Bag')
    _stock(coll, plate, 2, lot=bag)
    if kind == 'no list':
        item = _create(db)['item_id']
    else:
        item = _set(db, 'MOC-1', _open(0, 2) if kind == 'only open lines' else _line(0, plate, 2))['item_id']
    if kind == 'archived':
        with transaction(db):
            store.archive(db, item, STAMP)

    assert item not in _rows(_everything(db))
    with pytest.raises(ValueError, match=B.NO_PART_LIST_TO_COMPARE):
        B.set_detail(db, item)
    with pytest.raises(errors.NotFound if kind == 'archived' else ValueError):
        P.state(db, bag, item)


# ---------- the ranking ----------

def test_custom_and_catalogue_sets_are_ranked_and_paged_together(db, coll):  # noqa: F811
    scout = B.scout_for(db)
    chosen = sorted(scout.parts.position)[0]
    found = _index_lines(scout.parts, chosen)[0][0]
    _stock(coll, found, 1)
    before = _everything(db)
    mine = [_set(db, 'MOC-1', _line(0, found, 1))['item_id'], _set(db, 'MOC-2', _line(0, found, 4))['item_id']]
    options = dict(min_percent=0, detail=3, cost=True, split=True, donors=True)

    whole = B.scout(db, limit=100, **options)

    assert (whole['total'], whole['sharing']) == (before['total'] + 2, before['sharing'] + 2)
    order = [(-(r['parts_available'] / r['parts_total'] if r['parts_total'] else r['figures_available'] / r['figures_required']),
              r['missing_parts'], r['set_item_id']) for r in whole['results']]
    assert order == sorted(order) and set(mine) <= set(_rows(whole))
    pages = [B.scout(db, limit=1, offset=n, **options)['results'] for n in range(whole['total'])]
    assert [row for page in pages for row in page] == whole['results']


def test_year_and_theme_filters_leave_custom_sets_out_and_size_filters_keep_them(db, coll):  # noqa: F811
    plate = _plate(db)
    item = _set(db, 'MOC-1', _line(0, plate, 2))['item_id']
    _stock(coll, plate, 2)
    theme = str(next(iter(B.scout_for(db).themes)))

    for filters in (dict(year_from=0), dict(year_to=9999), dict(theme=theme)):
        assert item not in _rows(_everything(db, **filters))
    assert item in _rows(_everything(db, size_from=2, size_to=2, max_missing=0))
    assert item not in _rows(_everything(db, size_from=3))


# ---------- donors, Build it ----------

def test_donors_and_disassembled_copies_count_for_a_custom_set(db, coll):  # noqa: F811
    plate, brick = _plate(db), _brick(db)
    item = _set(db, 'MOC-1', _line(0, plate, 2), _line(1, brick, 4))['item_id']
    donor = _copy_in(db, 'MOC-2', 'parted_out', _line(0, plate, 2))
    apart = _copy_in(db, 'MOC-3', 'disassembled', _line(0, brick, 4))

    assert B.set_detail(db, item)['parts_available'] == 0
    assert B.set_detail(db, item, donors=True)['parts_available'] == 2
    assert B.set_detail(db, item, disassembled=True)['parts_available'] == 4
    split = B.build_split(db, item, donors=True, disassembled=True)
    assert (split['loose'], split['donors'], split['disassembled']) == (0, 2, 4)
    assert [c['copy_id'] for c in split['copies']] == [donor['copy_id'], apart['copy_id']]
    made = B.build_set(db, item, donors=True)
    assert (made['pieces'], made['lent'], made['missing_parts']) == (0, 2, 4)


def test_build_it_gives_a_copy_of_the_latest_version_and_one_undo_takes_it_back(db, coll):  # noqa: F811
    plate, brick, figure = _plate(db), _brick(db), _item(db, 'fig-000002')
    made = _set(db, 'MOC-1', _line(0, plate, 2), _line(1, brick, 4), _line(2, (figure, NO_COLOUR), 1))
    item = made['item_id']
    _copy_in(db, 'MOC-2', 'parted_out', _line(0, brick, 3))
    _stock(coll, plate, 2)
    _stock(coll, brick, 1)
    _figure(coll, figure)
    before = _quantities(db)

    built = B.build_set(db, item, donors=True)

    assert (built['pieces'], built['figures'], built['lent'], built['missing_parts'], built['missing_figures']) == (3, 1, 3, 0, 0)
    assert _copy(db, built['copy_id'])['custom_version_id'] == store.latest_version(db, item)['id']
    assert _all_lines(db, built['copy_id']) == _all_lines(db, made['copy_id'])
    _undo(db, built['event_id'])
    assert _quantities(db) == before
    assert db.execute('SELECT count(*) FROM main.copy_lending').fetchone()[0] == 0
    assert _copy(db, built['copy_id'])['archived_at'] is not None


@pytest.mark.parametrize('change', ['match', 'version'])
def test_a_change_just_before_the_write_gives_takes_and_copy_from_the_newest_list(db, coll, monkeypatch, change):  # noqa: F811
    plate, brick = _plate(db), _brick(db)
    made = _set(db, 'MOC-1', _line(0, plate, 2), _open(1, 4))
    item = made['item_id']
    _stock(coll, plate, 5)
    _stock(coll, brick, 5)
    real, done = B.transaction, []

    def late(database):
        if not done:
            done.append(True)
            if change == 'match':
                custom_match.match(database, _line_id(database, made, 1), *brick, **AS)
            else:
                _version(database, item, _line(0, plate, 3))
        return real(database)

    monkeypatch.setattr(B, 'transaction', late)

    built = B.build_set(db, item)

    assert done and (built['pieces'], built['missing_parts']) == ((6, 0) if change == 'match' else (3, 0))
    assert _copy(db, built['copy_id'])['custom_version_id'] == store.latest_version(db, item)['id']


# ---------- the pull list, the wishlist ----------

def test_the_pull_list_of_a_custom_set(db, coll):  # noqa: F811
    plate, brick = _plate(db), _brick(db)
    item = _set(db, 'MOC-1', _line(0, plate, 2), _line(1, brick, 4))['item_id']
    bag = coll.lot('Bag')
    _stock(coll, plate, 1, lot=bag)
    assert P.set_found(db, bag, item, *brick, 4)['found'] == 4
    assert P.set_found(db, bag, item, *plate, 2)['found'] == 2
    assert P.state(db, bag, item)['totals']['found'] == 6

    _version(db, item, _line(0, plate, 2))                # the brick line is dropped, its tick stays saved

    info = P.state(db, bag, item)
    assert [(x['item_id'], x['found']) for x in info['lines']] == [(plate[0], 2)] and info['set']['name'] == 'Design MOC-1'
    made = P.make_copy(db, bag, item)
    assert (made['pieces'], made['missing_parts']) == (2, 0)
    assert _copy(db, made['copy_id'])['custom_version_id'] == store.latest_version(db, item)['id']
    _undo(db, made['event_id'])
    assert _copy(db, made['copy_id'])['archived_at'] is not None
    after = P.state(db, bag, item)
    assert (after['totals']['found'], after['ticked_total']) == (2, 0)


def test_a_custom_set_can_be_wished_once(db, coll):  # noqa: F811
    item = _set(db, 'MOC-1', _line(0, _part(db, '3023'), 2))['item_id']
    first = B.wish_set(db, item)
    assert first['already'] is False and first['wish_id']
    assert B.wish_set(db, item)['already'] is True


# ---------- the catalogue's moulds and weights ----------

def test_a_custom_set_lists_an_alternate_mould(syn):
    db, red = syn.db, syn.colour('4')
    wanted, twin = syn.item('parts', 'syn-m1'), syn.item('parts', 'syn-m2')
    item = _set(db, 'MOC-1', _line(0, (wanted, red), 2))['item_id']
    _stock(syn, (twin, red), 2)

    moulds = [s for s in B.set_detail(db, item)['swaps']['items'] if s['kind'] == 'mould']

    assert [(s['wanted']['item_id'], s['have']['item_id']) for s in moulds] == [(wanted, twin)]


def test_the_swaps_of_a_custom_set_are_ordered_by_the_catalogue_weights(syn):
    db, red, white = syn.db, syn.colour('4'), syn.colour('15')
    by_key = sorted([(syn.item('parts', n), red) for n in ('syn-r1', 'syn-r2')], key=lambda f: set_scoring.key_of(*f))
    quantity = dict(zip(by_key, (1, 10)))                    # the later key gets so many that its weight puts it first
    item = _set(db, 'MOC-1', *(_line(i, found, quantity[found]) for i, found in enumerate(by_key)))['item_id']
    for part, _ in by_key:
        _stock(syn, (part, white), 10)
    weight = B.scout_for(db).parts.weight
    expected = sorted(by_key, key=lambda f: -quantity[f] * weight[set_scoring.key_of(*f)])
    assert expected != by_key

    swaps = B.set_detail(db, item)['swaps']['items']

    assert [(s['wanted']['item_id'], s['wanted']['color_id']) for s in swaps] == expected


# ---------- the cache, per catalogue holder and collection ----------

def test_a_new_catalogue_holder_makes_the_custom_index_again(db, coll, monkeypatch):  # noqa: F811
    _set(db, 'MOC-1', _line(0, _plate(db), 2))
    old = B.holders_for(db).custom
    other = B.Scout(db)
    monkeypatch.setattr(B, 'scout_for', lambda database: other)

    new = B.holders_for(db).custom

    assert new is not old and new.catalogue is other


def test_each_collection_file_keeps_its_own_custom_index(tmp_path):
    path = make_pair(tmp_path, extra_dump=SYN)
    second = path.with_name('second.db')
    shutil.copy(path, second)                               # beside the same catalogue file, so only the collection file differs
    with closing(connect(path)) as one, closing(connect(second)) as two:
        for database, quantity in ((one, 2), (two, 3)):
            writer = Coll(database)
            _set(database, 'MOC-1', _line(0, (writer.item('parts', '3001'), writer.colour('4')), quantity))
        assert B.scout_for(one) is B.scout_for(two)
        first = B.holders_for(one).custom
        assert B.holders_for(two).custom is not first
        assert B.holders_for(one).custom is first


# ---------- the latest version, prices, the split ----------

def test_only_the_open_lines_of_the_latest_version_are_named(db, coll):  # noqa: F811
    plate = _plate(db)
    item = _set(db, 'MOC-1', _line(0, plate, 2), _open(1, 4))['item_id']
    _version(db, item, _line(0, plate, 2), _open(1, 7))

    detail = B.set_detail(db, item)

    assert [detail[k] for k in OPEN_KEYS] == [7, 1]


def _unlisted(db):
    """(item, colour) of the brick in a colour that no catalogue set has."""
    brick, posting = _brick(db)[0], B.scout_for(db).parts.posting
    colours = db.execute('SELECT id FROM catalogue.color WHERE id>? ORDER BY id', (NO_COLOUR,)).fetchall()
    return brick, next(r[0] for r in colours if set_scoring.key_of(brick, r[0]) not in posting)


def test_the_ranking_prices_the_missing_lines_of_a_custom_set(db, coll):  # noqa: F811
    plate, odd = _plate(db), _unlisted(db)
    item = _set(db, 'MOC-1', _line(0, plate, 1), _line(1, odd, 3))['item_id']
    _stock(coll, plate, 1)
    coll.price(odd[0], '0.10', colour=odd[1])

    row = _rows(_everything(db, cost=True))[item]

    assert row['cost'] == dict(amount='0.30', currency='EUR', priced_lines=1, unpriced_lines=0)


def test_the_ranking_splits_what_copies_give_a_custom_set(db, coll):  # noqa: F811
    odd = _unlisted(db)
    item = _set(db, 'MOC-1', _line(0, odd, 5))['item_id']
    _copy_in(db, 'MOC-2', 'parted_out', _line(0, odd, 2))
    _copy_in(db, 'MOC-3', 'disassembled', _line(0, odd, 4))

    row = _rows(_everything(db, split=True, donors=True, disassembled=True))[item]

    assert (row['from_donors'], row['in_disassembled']) == (2, 3)


@pytest.mark.parametrize('change', ['match', 'version'])
def test_a_change_just_before_make_copy_writes_gives_the_newest_list(db, coll, monkeypatch, change):  # noqa: F811
    plate, brick = _plate(db), _brick(db)
    made = _set(db, 'MOC-1', _line(0, plate, 2), _open(1, 4))
    item, bag = made['item_id'], coll.lot('Bag')
    _stock(coll, plate, 5, lot=bag)
    _stock(coll, brick, 5, lot=bag)
    real, done = P.transaction, []

    def late(database):
        if not done:
            done.append(True)
            if change == 'match':
                custom_match.match(database, _line_id(database, made, 1), *brick, **AS)
            else:
                _version(database, item, _line(0, plate, 3))
        return real(database)

    monkeypatch.setattr(P, 'transaction', late)

    built = P.make_copy(db, bag, item)

    assert done and (built['pieces'], built['missing_parts']) == ((6, 0) if change == 'match' else (3, 0))
    assert _copy(db, built['copy_id'])['custom_version_id'] == store.latest_version(db, item)['id']
    lines = [(0, *plate, 0, 2), (0, *brick, 0, 4)] if change == 'match' else [(0, *plate, 0, 3)]
    assert _all_lines(db, built['copy_id']) == sorted(lines)


# ---------- figures, a model of its own ----------

def test_two_lines_of_a_figure_are_one_need(db, coll):  # noqa: F811
    figure = (_item(db, 'fig-000002'), NO_COLOUR)
    item = _set(db, 'MOC-1', _line(0, figure, 1), _line(1, figure, 2, spare=True))['item_id']

    detail = B.set_detail(db, item)

    assert detail['figures_required'] == 3 and [g['need'] for g in detail['figure_gaps']] == [3]


def test_a_model_of_a_custom_set_with_open_lines_is_not_complete(db, coll):  # noqa: F811
    plate = _plate(db)
    item = _set(db, 'MOC-1', _line(0, plate, 2), _open(1, 4))['item_id']
    _stock(coll, plate, 2)
    with transaction(db):
        model = add_model(db, item, state='ready', fixture='model3d_ties')

    found = models3d.buildable(db, model['id'])

    assert found['complete'] is False and found['not_matched'] == 4 and found['percent'] < 100
