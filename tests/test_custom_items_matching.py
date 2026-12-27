"""#1880: custom sets in the scoring engine, Lot Detective, the set scores and Found in. Invented data only, no network."""
from contextlib import closing
import math
import re
import shutil
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
import pytest

from brickwork.core import build_scout as B
from brickwork.core import candidate_sets as C
from brickwork.core import custom_match, set_scoring as S, stickers, supersets
from brickwork.core.connect import connect
from brickwork.core.transaction import transaction
from brickwork.store4 import custom_items as store
from tests.api2 import app4, call, coll, pair, v2, validate, world  # noqa: F401
from tests.app4 import Coll, client, make_pair  # noqa: F401
from tests.stickers_world import DUMP, World
from tests.test_candidate_sets import DET, RED, Lot
from tests.test_custom_items_import import AS, NO_COLOUR, _line, _undo
from tests.test_custom_items_match import _line_id, _open
from tests.test_custom_items_scout import STAMP, _index_lines, _set, _stock, _twin, _version, syn  # noqa: F401
from tests.test_custom_items_scout_page import ELSEWHERE, MATCHED, ONE_OPEN, OPEN, OPEN_KEYS, TWO_OPEN, _pull, _soup
from tests.test_custom_items_scout_page import _set as _page_set
from tests.test_custom_set_add_page import env  # noqa: F401
from tests.test_own_model_view import web  # noqa: F401


@pytest.fixture
def det(tmp_path):
    """Writers on the invented sets of Lot Detective (tests/test_candidate_sets.py)."""
    with closing(connect(make_pair(tmp_path, extra_dump=DET))) as database:
        yield Coll(database)


@pytest.fixture
def stk(tmp_path):
    """Writers on the invented sticker sets (tests/stickers_world.py)."""
    with closing(connect(make_pair(tmp_path, extra_dump=DUMP))) as database:
        yield Coll(database)


# ---------- helpers ----------

def _red(det, name):
    return det.item('parts', 'det-' + name), det.colour(RED)


def _lone(det):
    """A line no catalogue set holds: a4 in white."""
    return det.item('parts', 'det-a4'), det.colour('15')


def _mine(det, number, *lines):
    """A custom set of `(found, quantity)` lines; returns its item id."""
    return _set(det.db, number, *(_line(i, found, n) for i, (found, n) in enumerate(lines)))['item_id']


def _nobody(db, made):
    """The set's own copy is archived: a custom set nobody owns."""
    with transaction(db):
        db.execute('UPDATE main.copy SET archived_at=? WHERE id=?', (STAMP, made['copy_id']))


def _archive(db, made):
    _nobody(db, made)
    with transaction(db):
        store.archive(db, made['item_id'], STAMP)


def _score(db, lot, **more):
    parts, flags = S.from_lot(db, lot)
    return S.score(db, parts, flags, **{'limit': 100, **more})


def _candidates(db, lot, **more):
    return C.candidates(db, lot, **{'limit': 100, **more})


def _by_id(answer):
    return {r['set_item_id']: r for r in answer['results']}


def _ids(answer):
    return [r['set_item_id'] for r in answer['results']]


def _without(answer, *keys):
    return {k: v for k, v in answer.items() if k not in keys}


def _others(answer, mine):
    """The whole result of every other set, but its rank."""
    return {r['set_item_id']: _without(r, 'rank') for r in answer['results'] if r['set_item_id'] != mine}


def _traced(db, call_):
    seen = []
    db.set_trace_callback(seen.append)
    try:
        call_()
    finally:
        db.set_trace_callback(None)
    return sum('custom_item' in s for s in seen), sum('database_list' in s for s in seen)


def _file_of(db):
    return next(r[2] for r in db.execute('PRAGMA database_list') if r[1] == 'main')


# ---------- 1: nothing changes without a live custom set ----------

def test_without_a_live_custom_set_the_answers_are_as_before_and_cost_one_statement(det, monkeypatch):
    db = det.db
    lot, a2 = Lot(det, {'a1': 1, 'a2': 1, 'c': 5}), _red(det, 'a2')
    parts, flags = S.from_lot(db, lot.id)
    calls = (lambda: _without(S.score(db, parts, flags, limit=100), 'cached', 'index_built'),
             lambda: _candidates(db, lot.id),
             lambda: supersets.found_in(db, *a2, limit=100))
    before = [ask() for ask in calls]
    made = _set(db, 'MOC-1', _line(0, a2, 1))
    assert [ask()['total'] for ask in calls] == [before[0]['total'] + 1, before[1]['total'] + 1, before[2]['total'] + 1]
    _archive(db, made)

    assert [ask() for ask in calls] == before
    traced = [_traced(db, ask) for ask in calls]
    with monkeypatch.context() as patched:
        patched.setattr(S, 'custom_sets', lambda database: None)
        plain = [_traced(db, ask) for ask in calls]
    assert [t[0] for t in traced] == [1, 1, 1]
    assert [t[1] for t in traced] == [p[1] for p in plain]


# ---------- 2: the catalogue's sets keep their numbers ----------

def test_every_catalogue_set_keeps_its_whole_result_when_a_custom_set_joins(det):
    db = det.db
    lot, lone = Lot(det, {'a1': 1, 'a2': 1, 'a3': 1, 'a5pr0001': 1, 'b1': 1, 'b2': 1, 'b3': 1, 'c': 5}), _lone(det)
    _stock(det, lone, 1, lot=lot.id)
    scored, ranked = _score(db, lot.id), _candidates(db, lot.id)

    mine = _mine(det, 'MOC-1', (_red(det, 'a2'), 1), (_red(det, 'c'), 1), (lone, 1))

    after_scored, after_ranked = _score(db, lot.id), _candidates(db, lot.id)
    assert after_ranked['results'][0]['set_item_id'] == lot.set('9201-1')          # so the relative scores stay
    assert mine in _ids(after_scored) and mine in _ids(after_ranked)
    assert _others(after_scored, mine) == _others(scored, mine)
    assert _others(after_ranked, mine) == _others(ranked, mine)
    first = _by_id(after_ranked)[lot.set('9201-1')]
    assert (first['distinctive_found'], first['distinctive_total']) == (4, 5)
    assert next(p for p in first['distinctive_found_parts'] if p['item_id'] == lot.part('a2'))['only_in_set'] is True


# ---------- 3: the same lines, the same numbers ----------

def test_a_twin_of_a_catalogue_set_has_the_same_numbers(syn):  # noqa: F811
    db = syn.db
    chosen = syn.item('sets', '9103-1')
    mine = _twin(db, chosen)
    index, _ = S.index_for(db)
    lines = _index_lines(index, chosen)
    pile = {found: n for i, (found, n) in enumerate(lines) if i % 2 == 0}
    (item, colour), need = next(x for x in lines[1::2] if x[0][1] is not None)
    other = next(c for c in (syn.colour('15'), syn.colour('14')) if c != colour)
    pile[(item, other)] = pile.get((item, other), 0) + need
    flags = {next(iter(pile)): {'Other'}}

    found = _by_id(S.score(db, pile, flags, limit=100))

    theirs, ours = found[chosen], found[mine]
    for key in ('covered_quantity', 'covered_lines', 'set_lines', 'set_quantity', 'complete_lines', 'distinctive_found', 'distinctive_total', 'swaps'):
        assert ours[key] == theirs[key], key
    for key in ('evidence', 'coverage'):
        assert ours[key] == pytest.approx(theirs[key], abs=1e-4), key
    assert set(ours['flags']) == set(theirs['flags']) == {'Other'}
    assert ours['flags']['Other'] == pytest.approx(theirs['flags']['Other'], abs=1e-4)
    assert theirs['swaps']['lines'] >= 1 and 0 < theirs['coverage'] < 1


def test_a_custom_set_lists_a_swap_by_an_alternate_mould(syn):  # noqa: F811
    db, red = syn.db, syn.colour('4')
    wanted, twin, brick = (syn.item('parts', n) for n in ('syn-m2', 'syn-m1', '3001'))
    mine = _mine(syn, 'MOC-1', ((wanted, red), 2), ((brick, red), 1))

    plain = _by_id(S.score(db, {(brick, red): 1}, limit=100))[mine]
    found = _by_id(S.score(db, {(brick, red): 1, (twin, red): 2}, limit=100))[mine]

    moulds = [s for s in found['swaps']['items'] if s['kind'] == 'mould']
    assert [(s['wanted']['item_id'], s['have']['item_id'], s['quantity']) for s in moulds] == [(wanted, twin, 2)]
    assert found['evidence'] == plain['evidence']


def test_equal_evidence_and_coverage_are_ordered_by_set_item_id_across_both_kinds(det):
    db = det.db
    lot = Lot(det, {'c': 5})
    noise = sorted(det.item('sets', f'92{n}-1') for n in range(10, 42))
    mine = _mine(det, 'MOC-1', (_red(det, 'c'), 1))
    assert mine > noise[-1]

    assert _ids(_score(db, lot.id))[:33] == noise + [mine]
    assert _ids(_candidates(db, lot.id))[:33] == noise + [mine]


# ---------- 4: the weights and the distinctive lines of a custom set ----------

def test_a_custom_set_weighs_its_lines_by_the_catalogue_even_when_two_hold_them(det):
    db = det.db
    lone, a2, c = _lone(det), _red(det, 'a2'), _red(det, 'c')
    lot = Lot(det, {'a2': 1, 'c': 1})
    _stock(det, lone, 1, lot=lot.id)
    sets = [_mine(det, number, (lone, 1), (a2, 1), (c, 1)) for number in ('MOC-1', 'MOC-2')]
    n = S.index_for(db)[0].total

    scored, ranked = _by_id(_score(db, lot.id)), _by_id(_candidates(db, lot.id))

    for mine in sets:
        weights = {(x['item_id'], x['color_id']): x['weight'] for x in scored[mine]['matched']}
        assert weights == {lone: round(math.log(n), 4), a2: round(math.log(n), 4), c: round(math.log(n / 35), 4)}
        assert (scored[mine]['distinctive_found'], scored[mine]['distinctive_total']) == (2, 2)
        only = {(p['item_id'], p['color_id']): p['only_in_set'] for p in ranked[mine]['distinctive_found_parts']}
        assert only == {lone: True, a2: False}
        assert (ranked[mine]['distinctive_found'], ranked[mine]['distinctive_total']) == (2, 2)
    theirs = ranked[lot.set('9201-1')]['distinctive_found_parts']
    assert [((p['item_id'], p['color_id']), p['only_in_set']) for p in theirs] == [(a2, True)]


# ---------- 5: only the matched lines of the latest version ----------

def test_only_matched_lines_of_the_latest_version_count(det):
    db = det.db
    lot = Lot(det, {'a1': 9, 'a2': 9, 'a3': 9, 'b1': 9})
    a1, a2, a3, b1 = (_red(det, x) for x in ('a1', 'a2', 'a3', 'b1'))
    made = _set(db, 'MOC-1', _line(0, a2, 2), _line(1, a3, 1, state='inferred'), _open(2, 5), _line(3, b1, 1, spare=True))
    item = made['item_id']

    def seen():
        scored, ranked = _by_id(_score(db, lot.id))[item], _by_id(_candidates(db, lot.id))[item]
        assert (ranked['set_lines'], ranked['covered_lines']) == (scored['set_lines'], scored['covered_lines'])
        return scored['set_lines'], scored['set_quantity'], sorted(x['item_id'] for x in scored['matched'])

    assert seen() == (1, 2, [a2[0]])
    # the first line has a source number of its own: under the old one the new version keeps the old line's part
    other = dict(_line(0, a1, 3), raw_no='no-new', raw_name='Line new')
    _version(db, item, other, _line(1, a3, 4, state='inferred'), _open(2, 5), _line(3, b1, 1, spare=True))
    assert seen() == (1, 3, [a1[0]])
    done = custom_match.match(db, _line_id(db, made, 1), **AS)
    assert seen() == (2, 7, sorted([a1[0], a3[0]]))
    _undo(db, done['event_id'])
    assert seen() == (1, 3, [a1[0]])


# ---------- 6: one ranking ----------

def test_both_kinds_are_ranked_scored_and_paged_together(det):
    db = det.db
    lot = Lot(det, {'a1': 1, 'a2': 1, 'a3': 1, 'a5pr0001': 1, 'b1': 1, 'b2': 1, 'b3': 1, 'c': 5})
    before = _candidates(db, lot.id)
    big = _mine(det, 'MOC-1', *((_red(det, x), 1) for x in ('a1', 'a2', 'a3', 'a5pr0001', 'b1', 'b2', 'b3')))
    small = _mine(det, 'MOC-2', (_red(det, 'c'), 1))

    whole = _candidates(db, lot.id)

    assert whole['total'] == before['total'] + 2 == len(set(_ids(whole))) and small in _ids(whole)
    first, rows = whole['results'][0], _by_id(whole)
    assert (first['set_item_id'], first['score']) == (big, 100)
    for number in ('9201-1', '9202-1', '9203-1'):
        row = rows[lot.set(number)]
        assert row['score'] == round(100 * row['evidence'] / first['evidence']) < 100
    pages = [C.candidates(db, lot.id, limit=1, offset=n) for n in range(whole['total'])]
    assert [p['total'] for p in pages] == [whole['total']] * whole['total']
    assert [row for p in pages for row in p['results']] == whole['results']
    scored = _score(db, lot.id)
    assert scored['total'] == whole['total'] and _ids(scored)[0] == big
    assert [row for n in range(scored['total']) for row in _score(db, lot.id, limit=1, offset=n)['results']] == scored['results']


# ---------- 7: the set filters ----------

def test_theme_and_year_leave_custom_sets_out_and_size_counts_their_matched_pieces(det):
    db = det.db
    lot, a2 = Lot(det, {'a2': 1}), _red(det, 'a2')
    theirs = lot.set('9201-1')                                                  # 120 parts
    figure = (det.item('minifigs', 'fig-000004'), NO_COLOUR)
    mine = _set(db, 'MOC-1', _line(0, a2, 3), _line(1, figure, 2), _open(2, 5))['item_id']

    def listed(**filters):
        return set(_ids(_candidates(db, lot.id, **filters)))

    assert listed() == {theirs, mine}
    assert _by_id(_score(db, lot.id))[mine]['set_quantity'] > 5                # a figure's parts are no pieces of the size filter
    assert listed(theme='Pirates') == listed(year_from=0) == listed(year_to=9999) == {theirs}
    assert listed(parts_min=5, parts_max=5) == {mine}
    assert listed(parts_min=6) == {theirs}
    assert listed(parts_max=4) == set()


def test_an_unknown_theme_is_refused_when_only_a_custom_set_is_a_candidate(det):
    db, lone = det.db, _lone(det)
    lot = det.lot('Lone lot')
    _stock(det, lone, 1, lot=lot)
    mine = _mine(det, 'MOC-1', (lone, 1))

    assert _ids(_candidates(db, lot)) == [mine]
    with pytest.raises(ValueError, match='No such theme'):
        _candidates(db, lot, theme='Nonexistent')


# ---------- 8: common parts ----------

def test_common_parts_are_those_of_the_catalogue(det, monkeypatch):
    db = det.db
    monkeypatch.setattr(C, 'COMMON_MAX_LOWEST', 1)                             # the smallest allowed setting is the distinctive limit
    det.setting(C.SETTING_KEY, '1')
    lone, a1, a2, c = _lone(det), _red(det, 'a1'), _red(det, 'a2'), _red(det, 'c')
    lot = Lot(det, {'a1': 1, 'a2': 1, 'c': 1})
    _stock(det, lone, 1, lot=lot.id)
    one = _mine(det, 'MOC-1', (lone, 1), (a1, 1), (a2, 1), (c, 1))
    two = _mine(det, 'MOC-2', (lone, 1))
    assert C.common_max(db) == 1

    dropped, kept = _candidates(db, lot.id), _candidates(db, lot.id, ignore_common=False)

    assert (dropped['input']['ignored_common_lines'], dropped['input']['lines']) == (2, 2)        # a1 (two sets) and c
    rows = _by_id(dropped)
    assert set(rows) == {one, two, lot.set('9201-1')}
    assert [(rows[i]['covered_lines'], rows[i]['set_lines']) for i in (one, two)] == [(2, 4), (1, 1)]
    assert (kept['input']['ignored_common_lines'], _by_id(kept)[one]['covered_lines']) == (0, 4)


# ---------- 9: the unmatched lines ----------

def test_a_line_is_unmatched_only_when_neither_kind_holds_it(det):
    db = det.db
    lone, nowhere = _lone(det), (det.item('parts', 'det-a4'), det.colour('0'))
    lot = Lot(det, {'a2': 1})
    _stock(det, lone, 1, lot=lot.id)
    _stock(det, nowhere, 2, lot=lot.id)
    scored, ranked = _score(db, lot.id), _candidates(db, lot.id)
    assert (scored['input']['matched_lines'], scored['input']['unmatched_lines'], ranked['input']['unmatched_lines']) == (1, 2, 2)

    _mine(det, 'MOC-1', (lone, 1))

    after, candidates = _score(db, lot.id), _candidates(db, lot.id)
    assert (after['input']['matched_lines'], after['input']['unmatched_lines'], candidates['input']['unmatched_lines']) == (2, 1, 1)
    assert after['input']['unmatched'] == [dict(item_id=nowhere[0], color_id=nowhere[1], quantity=2)]
    assert after['catalogue'] == scored['catalogue'] and candidates['catalogue'] == ranked['catalogue']


# ---------- 10: the open lines ----------

def test_the_open_lines_are_named_on_custom_sets_only(det):
    db = det.db
    lot, a2 = Lot(det, {'a2': 1}), _red(det, 'a2')
    opened = _set(db, 'MOC-1', _line(0, a2, 1), _line(1, _red(det, 'a3'), 5, state='inferred'), _open(2, 2), _open(3, 3, spare=True))['item_id']
    closed = _mine(det, 'MOC-2', (a2, 1))

    for answer in (_score(db, lot.id), _candidates(db, lot.id)):
        rows = _by_id(answer)
        assert [rows[opened][k] for k in OPEN_KEYS] == [7, 2]
        assert [rows[closed][k] for k in OPEN_KEYS] == [0, 0]
        assert not [k for k in OPEN_KEYS if k in rows[lot.set('9201-1')]]


# ---------- 11: stickers ----------

def test_custom_sets_are_not_offered_for_a_sticker_and_get_the_evidence_of_a_catalogue_set(stk):
    db = stk.db
    world_ = World(stk, flag=False, rare=False)
    theirs = world_.set('9401-1')
    lines = _index_lines(S.index_for(db)[0], theirs)

    def evidence():
        rows = _by_id(_candidates(db, world_.lot, min_score=0, ignore_common=False))
        return rows[theirs]['evidence'], rows[mine]['evidence']

    offered = stickers.candidates(db, world_.lot, world_.line, limit=100)
    mine = _set(db, 'MOC-1', *(_line(i, found, n) for i, (found, n) in enumerate(lines)))['item_id']
    assert stickers.candidates(db, world_.lot, world_.line, limit=100) == offered
    plain = evidence()

    world_.flag()

    hinted = evidence()
    assert plain[1] == pytest.approx(plain[0], abs=1e-4) and hinted[1] == pytest.approx(hinted[0], abs=1e-4)
    assert hinted[1] - plain[1] == pytest.approx(plain[1] * (S.HINT_FACTOR - 1), abs=2e-4) and hinted[1] > plain[1]


# ---------- 12: Found in ----------

def test_found_in_lists_and_counts_a_custom_set_nobody_owns(det):
    db = det.db
    a2, white = _red(det, 'a2'), det.colour('15')
    before = supersets.found_in(db, *a2, limit=100)
    made = _set(db, 'MOC-1', _line(0, a2, 1), _line(1, a2, 2))
    _nobody(db, made)
    item = made['item_id']

    found = supersets.found_in(db, *a2, limit=100)

    [row] = [r for r in found['results'] if r['item_id'] == item]
    assert (row['quantity'], row['number_text'], row['name'], row['number_source'], row['owned']) == (3, 'MOC-1', 'Design MOC-1', 'custom', False)
    assert (found['counts']['sets'], found['total']) == (before['counts']['sets'] + 1, before['total'] + 1) == (2, 2)
    index, _ = S.index_for(db)
    assert supersets.counts(index, *a2)['sets'] == 1
    assert supersets.counts(index, *a2, S.custom_index(db, index))['sets'] == 2
    assert item not in [r['item_id'] for r in supersets.found_in(db, a2[0], white, limit=100)['results']]


def test_found_in_lists_an_owned_custom_set_as_owned_and_leaves_out_what_does_not_count(det):
    db = det.db
    a2, other = _red(det, 'a2'), _red(det, 'a3')
    owned = _set(db, 'MOC-1', _line(0, a2, 2))['item_id']
    gone = _set(db, 'MOC-2', _line(0, a2, 2))
    _archive(db, gone)
    for number, lines in (('MOC-3', (_line(0, a2, 1, state='inferred'), _line(1, other, 1))),
                          ('MOC-4', (_open(0, 1), _line(1, other, 1))),
                          ('MOC-5', (_line(0, a2, 1, spare=True), _line(1, other, 1)))):
        _nobody(db, _set(db, number, *lines))

    found = supersets.found_in(db, *a2, limit=100)

    assert [(r['item_id'], r['owned']) for r in found['results']] == [(owned, True), (det.item('sets', '9201-1'), False)]
    assert found['counts']['sets'] == 2
    index, _ = S.index_for(db)
    assert supersets.counts(index, *a2, S.custom_index(db, index))['sets'] == 2


def test_a_custom_set_holding_an_unknown_colour_makes_a_colour_unmatched(det):
    db = det.db
    part, white = det.item('parts', 'det-a2'), det.colour('15')
    assert supersets.found_in(db, part, white)['colour_unmatched'] is False

    _nobody(db, _set(db, 'MOC-1', _line(0, (part, NO_COLOUR), 1)))

    found = supersets.found_in(db, part, white)
    assert (found['colour_unmatched'], found['total']) == (True, 0)


def test_the_found_in_links_of_a_figures_parts_count_a_custom_set(client, coll, world):  # noqa: F811
    def links():
        soup = BeautifulSoup(client.get(f'/collection/item/{world.figure}').data, 'html.parser')
        return {x.parent['href']: int(re.search(r'\d+', x.get_text()).group()) for x in soup.select('.bc-found-link')}

    before = links()
    href = sorted(before)[0]
    address = urlsplit(href)
    found = int(address.path.rsplit('/', 1)[1]), int(parse_qs(address.query)['colour'][0])

    _nobody(coll.db, _set(coll.db, 'MOC-1', _line(0, found, 1)))

    assert links() == {**before, href: before[href] + 1}


# ---------- 13: one cache ----------

def test_the_engine_and_build_scout_share_one_cache_of_the_custom_sets(det, monkeypatch):
    db, a2 = det.db, _red(det, 'a2')
    item = _mine(det, 'MOC-1', (a2, 1))
    index, _ = S.index_for(db)
    B.scout_for(db)
    S._CUSTOM.clear()
    built, scouts, loaded = [], [], []
    real_index, real_scout = S.build_index, B.CustomScout.__init__

    def counted(rows, base=None):
        if base is not None:
            built.append(1)
        return real_index(rows, base=base)

    monkeypatch.setattr(S, 'build_index', counted)
    monkeypatch.setattr(B.CustomScout, '__init__', lambda self, *a: (scouts.append(1), real_scout(self, *a))[1])
    monkeypatch.setattr(S, 'load_rows', lambda database: loaded.append(1))

    for _ in range(2):
        holder, engine = B.holders_for(db).custom, S.custom_index(db, index)

    assert (len(built), len(scouts)) == (1, 1) and list(S._CUSTOM) == [_file_of(db)]
    held = S._CUSTOM[_file_of(db)]
    assert held.scout is holder and held.index is engine
    _version(db, item, _line(0, a2, 4))
    holder, engine = B.holders_for(db).custom, S.custom_index(db, index)
    held = S._CUSTOM[_file_of(db)]
    assert held.scout is holder and held.index is engine and list(S._CUSTOM) == [_file_of(db)]
    assert (len(built), len(scouts), loaded) == (2, 2, [])


def test_a_new_catalogue_index_makes_the_custom_index_again(det, monkeypatch):
    db = det.db
    _mine(det, 'MOC-1', (_red(det, 'a2'), 1))
    base = S.index_for(db)[0]
    old = S.custom_index(db, base)
    monkeypatch.setattr(S, '_INDEXES', {})
    other = S.index_for(db)[0]

    new = S.custom_index(db, other)

    assert other is not base and new is not old and new.base is other
    assert S.custom_index(db, other) is new


def test_each_collection_file_has_its_own_entry(tmp_path):
    path = make_pair(tmp_path, extra_dump=DET)
    second = path.with_name('second.db')
    shutil.copy(path, second)
    S._CUSTOM.clear()
    with closing(connect(path)) as one, closing(connect(second)) as two:
        for database, quantity in ((one, 2), (two, 3)):
            _mine(Coll(database), 'MOC-1', (_red(Coll(database), 'a2'), quantity))
        index, _ = S.index_for(one)
        first = S.custom_index(one, index)
        other = S.custom_index(two, index)
        assert first is not other and sorted(S._CUSTOM) == sorted([_file_of(one), _file_of(two)])
        assert S.custom_index(one, index) is first
        assert [list(x.set_quantity) for x in (first, other)] == [[2], [3]]


# ---------- 14: the API ----------

def _api_set(coll, world):  # noqa: F811
    return _set(coll.db, 'MOC-200', _line(0, (world.brick, world.red), 2), _open(1, 5), _open(2, 1))


@pytest.mark.parametrize('path, operation', [('/planning/set-scores?lot={}&limit=100', 'get_planning_set_scores'),
                                             ('/lots/{}/candidate-sets?limit=100', 'get_lots_by_id_candidate_sets')])
def test_the_api_names_a_custom_set_by_its_own_number(v2, coll, world, path, operation):  # noqa: F811
    item = _api_set(coll, world)['item_id']

    response = validate(call(v2, path.format(world.bag)), operation)

    rows = {r['item']['id']: r for r in response.json['data']['results']}
    mine = rows[item]
    assert (mine['item']['custom']['number'], mine['item']['name'], mine['item']['rebrickable']) == ('MOC-200', 'Design MOC-200', None)
    assert mine['item']['bricklink'] == []                                     # the list is always there, with no number in it
    assert [mine[k] for k in OPEN_KEYS] == [6, 2]
    assert world.keep in rows and not [k for i, r in rows.items() if i != item for k in OPEN_KEYS if k in r]


def _nodes(node, item):
    """The objects of a JSON answer that name the item."""
    if isinstance(node, dict):
        if item in (node.get('id'), node.get('item_id')):
            yield node
        for child in node.values():
            yield from _nodes(child, item)
    elif isinstance(node, list):
        for child in node:
            yield from _nodes(child, item)


def test_the_api_supersets_of_a_part_list_a_custom_set(v2, coll, world):  # noqa: F811
    made = _api_set(coll, world)
    _nobody(coll.db, made)

    response = validate(call(v2, f'/items/{world.brick}/supersets?color={world.red}&limit=100'), 'get_items_by_id_supersets')

    [found] = list(_nodes(response.json, made['item_id']))
    assert found['name'] == 'Design MOC-200' and 'MOC-200' in response.get_data(as_text=True)


# ---------- 15: the pages ----------

def _card(env, lot, item):  # noqa: F811
    return _soup(env, f'/collection/lots/{lot}?min_score=0&show=100').select_one(f'#set-detection .bd-cand[data-candidate="{item}"]')


@pytest.mark.parametrize('open_count, sentence', [(1, ONE_OPEN), (2, TWO_OPEN), (0, None)])
def test_the_lot_page_shows_a_custom_set_with_its_tag_and_open_lines(env, world, open_count, sentence):  # noqa: F811
    item = _page_set(env, *MATCHED, *OPEN[:open_count])

    card = _card(env, world.bag, item)

    name = card.select_one('.bd-name')
    assert name.select_one('.bd-number').get_text() == 'MOC-200' and name.select_one('.lb-set').get_text() == 'Dock'
    assert [s for s in name.stripped_strings if s == 'MOC'] == ['MOC']
    if sentence:
        assert [x.get_text() for x in card.select('.bd-reasons')][1:] == [sentence]
    else:
        assert 'not matched' not in card.get_text()
    link = card.select_one('.bd-actions a')
    assert (link.get_text(), link['href']) == ('Pull list', _pull(world.bag, item))
    assert env['client'].get(link['href']).status_code == 200
    assert not [a for a in card.select('a[href]') if any(site in a['href'] for site in ELSEWHERE)]
    assert not re.search(rf'\b{item}\b', card.get_text(' '))


def test_a_catalogue_set_on_the_lot_page_has_no_tag_and_no_sentence(env, world):  # noqa: F811
    _page_set(env, *MATCHED, *OPEN)

    card = _card(env, world.bag, world.keep)

    assert 'MOC' not in list(card.select_one('.bd-name').stripped_strings)
    assert 'not matched' not in card.get_text()


def test_the_found_in_results_of_a_part_show_a_custom_set_nobody_owns(env, coll, world):  # noqa: F811
    item = _page_set(env, *MATCHED)
    coll.sql('UPDATE main.copy SET archived_at=? WHERE item_id=?', (STAMP, item))
    module = _soup(env, f'/collection/item/{world.brick}?colour={world.red}').select_one('[data-found-in]')

    [row] = _soup(env, module['data-url'] + '&q=MOC-200').select('.bc-found-row')

    identity = row.select_one('.bc-found-identity')
    assert identity.select_one('.bc-found-number').get_text() == 'MOC-200' and identity.select_one('a').get_text() == 'Dock'
    assert [s for s in identity.stripped_strings if s == 'MOC'] == ['MOC']
    assert 'Owned' not in identity.get_text()
