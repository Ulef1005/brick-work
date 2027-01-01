"""The facts about sets that the catalogue build works out (`set_fact`, #2112). Invented sets only."""
from contextlib import closing
import sqlite3

import pytest

from brickwork.core import move, take_in
from brickwork.store4.builder import build
from brickwork.store4.connect import connect
from brickwork.store4.set_facts import write_set_facts
from tests.store4_dump import COLORS, write_dump, write_mappings
from tests.test_auto_backup import back_up, finished, folder_of
from tests.test_move import edited, members, refused, zipped
from tests.test_store4_bricklink import load
from tests.test_store4_builder import STAMP, activated, local_item, rows, shuffled
from tests.test_take_in import install, offer

A, B, C, D = '9001-1', '9002-1', '9003-1', '9004-1'
FIG, FIG2 = 'fig-000001', 'fig-000002'
STICKERS = {'1', '700'}
PRINTED = {'100pr01': 'P', '3001pr01': 'P', '200t': 'T'}


def S(*versions, year=2000, theme=186, num=10, first=1):
    """A set: its part lists, oldest first. A line is (part, colour[, 'spare']), a figure number or '@' and the number of a set."""
    return dict(versions=versions, year=year, theme=theme, num=num, first=first)


def tables(sets, figs=None):
    figs = figs or {}
    inventories, parts, figures, inner, used = [], [], [], [], {'3001'}
    owners = [(number, s['first'], s['versions']) for number, s in sets.items()] + [(fig, 1, v) for fig, v in figs.items()]
    for owner, first, versions in owners:
        for version, lines in enumerate(versions, first):
            inv = len(inventories) + 1
            inventories.append((inv, version, owner))
            for line in lines:
                if isinstance(line, tuple):
                    used.add(line[0])
                    parts.append((inv, line[0], line[1], 1, str(line[2:] == ('spare',)), ''))
                elif line.startswith('@'):
                    inner.append((inv, line[1:], 1))
                else:
                    figures.append((inv, line, 1))
    return dict(
        colors=list(COLORS), themes=[('186', 'Castle', ''), ('187', 'Space', ''), ('188', 'Castle Child', '186')],
        part_categories=[('5', 'Bricks'), ('58', 'Stickers')],
        sets=[(n, 'Invented Set', str(s['year']), str(s['theme']), str(s['num']), '') for n, s in sets.items()],
        parts=[(p, 'Invented Part', '58' if p in STICKERS else '5', 'Plastic') for p in sorted(used)],
        minifigs=[(f, 'Invented Figure', '1', '') for f in figs],
        inventories=inventories, inventory_parts=parts, inventory_minifigs=figures, inventory_sets=inner, elements=[],
        part_relationships=[(PRINTED[p], p, '3001') for p in sorted(used) if p in PRINTED])


def built(tmp_path, data, name='d', target=None, collection=None):
    target = target or tmp_path / 'catalogue.db'
    build(write_dump(tmp_path / name, **data), target, collection=collection, app_version='t', now=STAMP,
          mappings_dir=write_mappings(tmp_path / 'maps'))
    return target


def facts(path):
    """{(set number, fact): (count, example number, example colour's born_key)}"""
    found = rows(path, """SELECT s.born_key AS number, f.fact, f.count AS n, e.born_key AS example, c.born_key AS colour
                          FROM set_fact f JOIN item s ON s.id=f.item_id LEFT JOIN item e ON e.id=f.example_item_id
                          LEFT JOIN color c ON c.id=f.example_color_id""")
    return {(r['number'], r['fact']): (r['n'], r['example'], r['colour']) for r in found}


def made(tmp_path, sets, figs=None, name='d'):
    return facts(built(tmp_path, tables(sets, figs), name, tmp_path / f'{name}.db'))


def of(found, number):
    return {fact: value for (n, fact), value in found.items() if n == number}


def again(path, *statements):
    """Change the built file and work the facts out again."""
    with closing(sqlite3.connect(path)) as db:
        for statement, *args in statements:
            db.execute(statement, args)
        db.execute('DELETE FROM set_fact')
        assert write_set_facts(db) is None and db.in_transaction                    # it never commits
        assert db.execute("SELECT name FROM sqlite_temp_master WHERE name LIKE 'tmp%'").fetchall() == []
        db.commit()
    return facts(path)


# ---------- the five facts ----------

def test_only_figure_only_color_and_new_part(tmp_path):
    own = S([('3001', 15), ('3001', 4), ('3023', 0), FIG2, FIG])
    figs = {FIG: [[('3005', 0)]], FIG2: []}
    assert made(tmp_path, {A: own}, figs) == {(A, 'only_figure'): (2, FIG, None), (A, 'only_part'): (2, '3001', '4'),
                                              (A, 'new_part'): (2, '3001', '4')}
    found = made(tmp_path, {A: own, B: S([('3001', 0), ('3023', 4)])}, figs, 'e')
    assert of(found, A) == {'only_figure': (2, FIG, None), 'only_color': (3, '3001', '4'), 'new_part': (2, '3001', '4')}


@pytest.mark.parametrize('lines, count', [([('3001', 4)], 1), ([('3001', 4), ('3001', 15), ('3023', 0)], 2)],
                         ids=('one colour', 'several colours'))
def test_a_part_no_other_set_holds_is_only_part(tmp_path, lines, count):
    assert of(made(tmp_path, {A: S(lines)}), A) == {'only_part': (count, '3001', '4'), 'new_part': (count, '3001', '4')}


@pytest.mark.parametrize('colour', (9999, -1), ids=('no colour', 'unknown colour'))
def test_a_holder_without_a_real_colour_leaves_neither_fact(tmp_path, colour):
    found = of(made(tmp_path, {A: S([('3001', 4)]), B: S([('3001', colour)])}), A)
    assert found == {'new_part': (1, '3001', '4')}
    real = of(made(tmp_path, {A: S([('3001', 4)]), B: S([('3001', 15)])}, name='e'), A)      # the same with a real colour
    alone = of(made(tmp_path, {A: S([('3001', 4)]), B: S([('3023', colour)])}, name='f'), A)      # and without the other holder
    assert set(real) == {'only_color', 'new_part'} and set(alone) == {'only_part', 'new_part'}


def test_an_own_line_in_the_unknown_colour_gives_only_part(tmp_path):
    assert of(made(tmp_path, {A: S([('3001', -1)])}), A) == {'only_part': (1, '3001', '-1'), 'new_part': (1, '3001', '-1')}


def test_the_example_of_new_part_is_one_that_another_set_has_too(tmp_path):
    found = of(made(tmp_path, {A: S([('3001', 4), ('3023', 0)]), B: S([('3023', 15)])}), A)
    assert found == {'only_part': (1, '3001', '4'), 'only_color': (1, '3023', '0'), 'new_part': (2, '3023', '0')}


def test_largest_in_theme(tmp_path):
    found = made(tmp_path, {A: S([('3001', 4)], num=30), B: S([('3001', 4)], num=20), C: S([('3001', 4)], num=10)})
    assert {k: v for k, v in found.items() if k[1] == 'largest_in_theme'} == {(A, 'largest_in_theme'): (30, None, None)}


# ---------- who else has it ----------

HOLDS = {'older version': lambda c: (S([('3001', c)], [('3023', 0)]), {}),
         'spare': lambda c: (S([('3001', c, 'spare'), ('3023', 0)]), {}),
         'in a figure': lambda c: (S([FIG]), {FIG: [[('3001', c)], [('3005', 0)]]})}


@pytest.mark.parametrize('how', HOLDS)
def test_another_set_with_the_pair_removes_only_color(tmp_path, how):
    for colour, kept in ((4, False), (15, True)):
        other, figs = HOLDS[how](colour)
        found = made(tmp_path, {A: S([('3001', 4)]), B: other}, figs, f'd{colour}')
        assert ('only_color' in of(found, A)) is kept
        assert 'only_part' not in of(found, A)


@pytest.mark.parametrize('how', HOLDS)
def test_another_set_of_an_earlier_year_removes_new_part(tmp_path, how):
    for year, kept in ((1999, False), (2000, True), (2001, True)):
        other, figs = HOLDS[how](15)
        found = made(tmp_path, {A: S([('3001', 4)]), B: dict(other, year=year)}, figs, f'd{year}')
        assert ('new_part' in of(found, A)) is kept


def test_an_older_version_with_the_figure_removes_only_figure(tmp_path):
    figs = {FIG: []}
    assert of(made(tmp_path, {A: S([FIG]), B: S([('3023', 0)])}, figs), A) == {'only_figure': (1, FIG, None)}
    assert of(made(tmp_path, {A: S([FIG]), B: S([FIG], [('3023', 0)])}, figs, 'e'), A) == {}


@pytest.mark.parametrize('own, figs', [
    (S([('3001', 4, 'spare'), ('3023', 0)]), {}),
    (S([('3001', 4)], [('3023', 0)]), {}),
    (S([('3023', 0), FIG]), {FIG: [[('3001', 4)]]}),
], ids=('spare', 'older version', 'inside its figure'))
def test_the_own_side_is_read_narrowly(tmp_path, own, figs):
    found = of(made(tmp_path, {A: own}, figs), A)
    assert found['only_part'] == found['new_part'] == (1, '3023', '0') and 'only_color' not in found
    found = of(made(tmp_path, {A: own, B: S([('3001', 15), ('3023', 15)])}, figs, 'e'), A)
    assert found['only_color'] == (1, '3023', '0') and 'only_part' not in found


@pytest.mark.parametrize('own', [S([('3001', 4)], [('3001', 4)]), S([('3001', 4), FIG])], ids=('older version', 'own figure'))
def test_the_own_other_places_do_not_remove_the_fact(tmp_path, own):
    figs = {FIG: [[('3001', 4)]]}
    found = of(made(tmp_path, {A: own}, figs), A)
    assert found['only_part'] == found['new_part'] == (1, '3001', '4')
    found = of(made(tmp_path, {A: own, B: S([('3001', 15)])}, figs, 'e'), A)
    assert found['only_color'] == found['new_part'] == (1, '3001', '4')


def test_a_figure_that_no_set_holds_is_no_holder(tmp_path):
    figs = {FIG: [[('3001', 4)]]}
    found = of(made(tmp_path, {A: S([('3001', 4)])}, figs), A)
    assert set(found) == {'only_part', 'new_part'}
    assert of(made(tmp_path, {A: S([('3001', 4)]), B: S([FIG], year=1999)}, figs, 'e'), A) == {}


def test_a_reissue_removes_only_from_both(tmp_path):
    one = S([('3001', 4), FIG])
    assert set(of(made(tmp_path, {A: one}, {FIG: []}), A)) == {'only_figure', 'only_part', 'new_part'}
    found = made(tmp_path, {A: one, '9001-2': one}, {FIG: []}, 'e')
    assert set(found) == {(A, 'new_part'), ('9001-2', 'new_part')}
    other = S([('3001', 15)])
    assert 'only_color' in of(made(tmp_path, {A: one, C: other}, {FIG: []}, 'f'), A)
    assert 'only_color' not in of(made(tmp_path, {A: one, '9001-2': one, C: other}, {FIG: []}, 'g'), A)


# ---------- no list, bundles ----------

def test_a_set_without_a_list_has_no_facts_but_competes(tmp_path):
    others = {B: S([('3001', 4)], num=30), C: S([('3023', 4)], num=10)}
    assert 'largest_in_theme' not in of(made(tmp_path, others), B)
    found = made(tmp_path, {A: S(num=15), **others}, name='e')
    assert of(found, A) == {} and of(found, B)['largest_in_theme'] == (30, None, None)
    found = made(tmp_path, {A: S(num=40), **others}, name='f')
    assert of(found, A) == {} and 'largest_in_theme' not in of(found, B)


def test_a_pure_bundle_has_and_passes_on_nothing(tmp_path):
    sets = {A: S(['@' + B], num=99), B: S([('3001', 4)]), C: S([('3023', 4)], num=20), D: S([('3005', 4)], num=5)}
    found = made(tmp_path, sets)
    assert of(found, A) == {}
    assert set(of(found, B)) == {'only_part', 'new_part'}
    assert of(found, C)['largest_in_theme'] == (20, None, None)


def test_a_bundle_with_own_parts_is_not_the_largest(tmp_path):
    sets = {A: S(['@' + B, ('3023', 0)], num=99), B: S([('3001', 4)]), C: S([('3005', 4)], num=20), D: S([('3006', 4)], num=5)}
    found = made(tmp_path, sets)
    assert of(found, A) == {'only_part': (1, '3023', '0'), 'new_part': (1, '3023', '0')}
    assert of(found, C)['largest_in_theme'] == (20, None, None)


# ---------- stickers, colours, prints, years ----------

def test_what_stickers_no_colour_and_unknown_colour_count_for(tmp_path):
    own = S([('700', 4), ('3001', 9999), ('3023', -1), ('3005', 0)])
    found = of(made(tmp_path, {A: own}), A)
    assert found['only_part'] == found['new_part'] == (2, '3005', '0') and 'only_color' not in found
    found = of(made(tmp_path, {A: own, B: S([('700', 15), ('3001', 4), ('3023', 4), ('3005', 4)])}, name='e'), A)
    assert found == {'only_color': (1, '3005', '0'), 'new_part': (2, '3005', '0')}


def test_only_a_sticker_sheet_and_no_colour_give_no_fact(tmp_path):
    assert of(made(tmp_path, {A: S([('700', 4), ('3001', 9999)])}), A) == {}


def test_an_earlier_holder_in_no_colour_removes_new_part(tmp_path):
    found = of(made(tmp_path, {A: S([('3001', 4)]), B: S([('3001', 9999)], year=1999)}), A)
    assert found == {}
    found = of(made(tmp_path, {A: S([('3001', 4)]), B: S([('3001', 9999)], year=2001)}, name='e'), A)
    assert set(found) == {'new_part'}


def test_a_print_is_its_own_part(tmp_path):
    found = made(tmp_path, {A: S([('3001pr01', 4)]), B: S([('3001', 4)])})
    assert of(found, A)['only_part'] == (1, '3001pr01', '4') and of(found, B)['only_part'] == (1, '3001', '4')
    assert not [key for key in found if key[1] == 'only_color']


@pytest.mark.parametrize('year', (None, 0))
def test_an_unknown_year(tmp_path, year):
    sets = {A: S([('3001', 4)], num=30), B: S([('3001', 0), ('3023', 0)], num=20), C: S([('3005', 0)], num=10),
            D: S([('3006', 0)], num=5)}
    path = built(tmp_path, tables(sets))
    before = facts(path)
    assert {'new_part', 'largest_in_theme'} <= set(of(before, A)) and of(before, B)['new_part'][0] == 2
    after = again(path, ('UPDATE item SET year=? WHERE born_key=?', year, A))
    assert set(of(after, A)) == {'only_color'}
    assert of(after, B)['new_part'] == (1, '3023', '0') and of(after, B)['largest_in_theme'] == (20, None, None)


# ---------- the largest set ----------

@pytest.mark.parametrize('change, winner', [
    ({}, A), ({D: dict(num=99, year=2001)}, A), ({D: dict(num=99, theme=187)}, A), ({D: dict(num=99, theme=188)}, A),
    ({C: None}, None), ({B: dict(num=30)}, None), ({C: dict(year=2001)}, None), ({C: dict(theme=187)}, None),
    ({C: dict(theme=188)}, None), ({C: dict(num=0)}, None),
], ids=('three', 'bigger other year', 'bigger other theme', 'bigger child theme', 'two', 'tie', 'other year', 'other theme',
        'child theme', 'no piece count'))
def test_who_is_the_largest(tmp_path, change, winner):
    sets = {A: S([('3001', 4)], num=30), B: S([('3001', 4)], num=20), C: S([('3001', 4)], num=10)}
    for number, fields in change.items():
        if fields is None:
            del sets[number]
        else:
            sets[number] = dict(sets.get(number) or S([('3001', 4)]), **fields)
    assert [n for n, fact in made(tmp_path, sets) if fact == 'largest_in_theme'] == ([winner] if winner else [])


# ---------- the example ----------

@pytest.mark.parametrize('lines, example', [
    ([('100pr01', 4), ('3001', 4)], ('3001', '4')),
    ([('200t', 4), ('3001', 4)], ('3001', '4')),
    ([('10', 4), ('9', 4)], ('9', '4')),
    ([('a1', 4), ('9', 4)], ('9', '4')),
    ([('1', 4), ('100pr01', 4)], ('100pr01', '4')),
    ([('3001', 9999), ('3001', 15)], ('3001', '15')),
    ([('3001', 15), ('3001', 4)], ('3001', '4')),
], ids=('print', 'other print', 'by number', 'letter number', 'sticker', 'real colour', 'lowest colour'))
def test_the_example_part(tmp_path, lines, example):
    found = of(made(tmp_path, {A: S(lines)}), A)
    assert found['new_part'][1:] == found['only_part'][1:] == example


# ---------- adopted and retired ----------

def test_an_adopted_set_has_facts_and_is_a_holder(tmp_path):
    other = S([('3001', 4)])
    cat = built(tmp_path, tables({B: other}))
    assert 'only_part' in of(facts(cat), B)
    col = activated(tmp_path, cat, ref_keys=(B, '3001'))
    with closing(connect(col, cat)) as db:
        local_item(db, 1_000_000_003, A)
        db.commit()
    built(tmp_path, tables({A: S([('3001', 4), ('3023', 0)]), B: other}), 'e', collection=col)
    assert rows(cat, 'SELECT id FROM item WHERE born_key=?', A) == [{'id': 1_000_000_003}]
    found = facts(cat)
    assert of(found, A) == {'only_part': (1, '3023', '0'), 'new_part': (2, '3001', '4')}
    assert not {'only_part', 'only_color'} & set(of(found, B))


@pytest.mark.parametrize('before, after', [
    (S([('3001', 4)], year=1999), None),
    (S([('3001', 4)], [('3023', 0)]), S([('3023', 0)], first=2)),
], ids=('retired set', 'retired version'))
def test_what_is_retired_does_not_count(tmp_path, before, after):
    own = S([('3001', 4)])
    cat = built(tmp_path, tables({A: own, B: before}))
    assert not {'only_part', 'only_color'} & set(of(facts(cat), A))
    built(tmp_path, tables({A: own, **({B: after} if after else {})}), 'e')
    assert rows(cat, 'SELECT count(*) AS n FROM inventory WHERE retired_at IS NOT NULL')[0]['n'] == 1
    found = facts(cat)
    assert of(found, A) == {'only_part': (1, '3001', '4'), 'new_part': (1, '3001', '4')}
    assert after or of(found, B) == {}


# ---------- the file ----------

SOME = {A: S([('3001', 4), ('3023', 0), ('3005', 15), FIG, FIG2], num=30), B: S([('3006', 4)], [('3007', 0), ('3008', 0)], num=20),
        C: S([('3009', 4)], num=10)}
SOME_FIGS = {FIG: [[('3002', 0)]], FIG2: []}


def fact_rows(path):
    return rows(path, 'SELECT * FROM set_fact ORDER BY item_id, fact')


def test_builds_of_one_dump_give_equal_rows(tmp_path):
    data = tables(SOME, SOME_FIGS)
    first = built(tmp_path, data)
    second = built(tmp_path, shuffled(data), 'e', tmp_path / 'other.db')
    want = fact_rows(first)
    assert want and fact_rows(second) == want
    built(tmp_path, shuffled(data, 11), 'f')
    assert fact_rows(first) == want


def test_no_temp_table_is_left_and_nothing_is_committed(tmp_path):
    path = built(tmp_path, tables(SOME, SOME_FIGS))
    want = facts(path)
    assert want and again(path) == want


def test_loading_a_bricklink_list_keeps_the_facts(tmp_path):
    cat = built(tmp_path, tables(SOME, SOME_FIGS))
    want = fact_rows(cat)
    load(tmp_path, cat)
    assert rows(cat, 'SELECT count(*) AS n FROM bricklink_item')[0]['n'] and want and fact_rows(cat) == want


def without_set_fact(path):
    with closing(sqlite3.connect(path.parent / 'catalogue.db')) as db:
        db.execute('DROP TABLE set_fact')
        db.commit()


def test_an_older_catalogue_without_set_fact_passes(tmp_path):
    source, target = install(tmp_path / 'source', 'new'), install(tmp_path / 'target', 'old')
    without_set_fact(source)
    (tmp_path / 'work').mkdir()
    (tmp_path / 'plain').mkdir()
    assert not move.check(move.export(source, tmp_path / 'plain'), tmp_path / 'work').needs_catalogue
    offer(source, target.parent, tmp_path)
    assert take_in.take_in(target)['status'] == 'taken_in'
    back_up(source)
    assert len(finished(folder_of(source))) == 1


@pytest.mark.parametrize('statements', [
    ('ALTER TABLE set_fact ADD COLUMN extra TEXT',),
    ('DROP TABLE set_fact',
     'CREATE TABLE set_fact(item_id INTEGER NOT NULL REFERENCES item(id), fact TEXT NOT NULL, count INTEGER NOT NULL CHECK(count>0), '
     'example_item_id INTEGER REFERENCES item(id), example_color_id INTEGER REFERENCES color(id), PRIMARY KEY(item_id, fact)) '
     'STRICT, WITHOUT ROWID'),
    ('DROP TABLE set_fact',
     'CREATE TABLE set_fact(item_id INTEGER NOT NULL REFERENCES item(id), '
     "fact TEXT NOT NULL CHECK(fact IN ('largest_in_theme','only_figure','only_color','new_part')), count INTEGER NOT NULL CHECK(count>0), "
     'example_item_id INTEGER REFERENCES item(id), example_color_id INTEGER REFERENCES color(id), PRIMARY KEY(item_id, fact)) '
     'STRICT, WITHOUT ROWID'),
], ids=('extra column', 'no check', 'older kinds'))
def test_an_altered_set_fact_is_refused(tmp_path, statements):
    both = members(install(tmp_path / 'source', 'new'), tmp_path)
    both['catalogue.db'] = edited(both['catalogue.db'], tmp_path, *statements)
    refused(zipped(tmp_path / 'changed.zip', both.items()), tmp_path, 'differs in: table set_fact')
