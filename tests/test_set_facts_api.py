"""Facts about a set in API v2 and MCP (#2113). Invented sets, parts and figures on the 4.0 fixtures."""
from contextlib import closing
import io
import json
import sqlite3

import pytest

from brickwork.api2 import items
from brickwork.core import set_facts
from brickwork.core.mcp import Adapter
from brickwork.core.mcp.client import InProcessClient
from tests.api2 import BOOTSTRAP, PREFIX, call, item_body, validate, v2  # noqa: F401
from tests.api2 import app4, coll  # noqa: F401
from tests.app4 import make_pair

# `8801-1` (three part lines) has all five facts. `8811-1` (many) has four: all its parts are its own, so no `only_color`. Each is the
# largest of three sets of its theme and year. 8801 alone has 990001; `8802-1` also has 990002 in white, and 990003 only in black, so
# 8801's only colour is 990003 in red. `8804-1` has no parts list.
MANY = [f'991{n:03d}' for n in range(30)]
DUMP = {
    'themes': [[900, 'Syn Harbour', ''], [901, 'Syn Depot', '']],
    'sets': [['8801-1', 'Syn Quay', 1995, 900, 50, ''], ['8802-1', 'Syn Buoy', 1995, 900, 20, ''], ['8803-1', 'Syn Raft', 1995, 900, 10, ''],
             ['8804-1', 'Syn Unlisted', 1995, 900, 5, ''], ['8811-1', 'Syn Depot Hall', 1995, 901, 60, ''],
             ['8812-1', 'Syn Depot Shed', 1995, 901, 20, ''], ['8813-1', 'Syn Depot Hut', 1995, 901, 10, '']],
    'parts': [[number, 'Syn Plate', '14', 'Plastic'] for number in ('990001', '990002', '990003', *MANY)],
    'minifigs': [['fig-990001', 'Syn Sailor', 3, ''], ['fig-990002', 'Syn Porter', 3, '']],
    'inventories': [[99001, 1, '8801-1'], [99002, 1, '8802-1'], [99003, 1, '8803-1'], [99011, 1, '8811-1'], [99012, 1, '8812-1'],
                    [99013, 1, '8813-1']],
    'inventory_parts': [[99001, '990001', 4, 2, 'False', ''], [99001, '990002', 15, 1, 'False', ''], [99001, '990003', 4, 1, 'False', ''],
                        [99002, '990002', 15, 1, 'False', ''],
                        [99002, '990003', 0, 1, 'False', ''], [99003, '990003', 0, 1, 'False', ''],
                        *[[99011, number, 4, 1, 'False', ''] for number in MANY], [99012, '990003', 0, 1, 'False', ''],
                        [99013, '990003', 0, 1, 'False', '']],
    'inventory_minifigs': [[99001, 'fig-990001', 1], [99011, 'fig-990002', 1]],
}


@pytest.fixture
def change():
    """By parametrize: a function that changes the built catalogue."""
    return None


@pytest.fixture
def pair(tmp_path, change):
    path = make_pair(tmp_path, extra_dump=DUMP)
    if change:
        with closing(sqlite3.connect(tmp_path / 'catalogue.db')) as db:
            change(db)
            db.commit()
    return path


def drop_set_fact(db):
    """The catalogue is one from before `set_fact`."""
    db.execute('DROP TABLE set_fact')


def falsify(db):
    """False rows, as a move file can bring: 8801-1 and 8811-1 name examples that do not exist, and the part 990001 has a fact."""
    # The largest count is 50 for 8801-1 only and 60 for 8811-1 only; the example of 8801's only part is 990001.
    ids = [db.execute("SELECT item_id FROM set_fact WHERE fact='largest_in_theme' AND count=?", (n,)).fetchone()[0] for n in (50, 60)]
    part_id = db.execute("SELECT example_item_id FROM set_fact WHERE item_id=? AND fact='only_part'", (ids[0],)).fetchone()[0]
    db.execute('UPDATE set_fact SET example_item_id=987654321, example_color_id=987654321 WHERE item_id IN (?, ?)', ids)
    db.execute("INSERT INTO set_fact (item_id, fact, count) VALUES (?, 'new_part', 1)", (part_id,))


def older_kinds(db):
    """The catalogue is one from before `only_part`: the table has the list of four kinds."""
    db.execute('ALTER TABLE set_fact RENAME TO newer')
    db.execute('CREATE TABLE set_fact(item_id INTEGER NOT NULL REFERENCES item(id), '
               "fact TEXT NOT NULL CHECK(fact IN ('largest_in_theme','only_figure','only_color','new_part')), "
               'count INTEGER NOT NULL CHECK(count>0), example_item_id INTEGER REFERENCES item(id), '
               'example_color_id INTEGER REFERENCES color(id), PRIMARY KEY(item_id, fact)) STRICT, WITHOUT ROWID')
    db.execute("INSERT INTO set_fact SELECT * FROM newer WHERE fact<>'only_part'")
    db.execute('DROP TABLE newer')


def answer(client, path, operation):
    return validate(call(client, path), operation).json['data']


def item(client, item_id):
    return answer(client, f'/items/{item_id}', 'get_items_by_id')


def detail(client, item_id):
    return answer(client, f'/items/{item_id}/detail', 'get_items_by_id_detail')


def stored(coll, set_id):
    return {row[0] for row in coll.db.execute('SELECT fact FROM catalogue.set_fact WHERE item_id=?', (set_id,))}


def test_a_set_with_all_five_facts_answers_the_first_four(v2, coll):
    set_id = coll.item('sets', '8801-1')
    own, shared, recoloured = (item_body(v2, coll.item('parts', number)) for number in ('990001', '990002', '990003'))
    figure = item_body(v2, coll.item('minifigs', 'fig-990001'))
    red = call(v2, f"/colors/{coll.colour('4')}").json['data']
    about = {'year': 1995, 'theme': 'Syn Harbour', 'source': 'catalogue'}
    expected = [{'kind': 'only_part', 'count': 1, 'item': own, 'color': None, **about},
                {'kind': 'only_color', 'count': 1, 'item': recoloured, 'color': red, **about},
                {'kind': 'only_figure', 'count': 1, 'item': figure, 'color': None, **about},
                {'kind': 'new_part', 'count': 3, 'item': shared, 'color': None, **about}]
    assert stored(coll, set_id) == set(set_facts.KINDS)
    assert item(v2, set_id)['facts'] == expected
    assert detail(v2, set_id)['facts'] == expected


def test_a_set_without_a_colour_fact_answers_the_largest(v2, coll):
    set_id = coll.item('sets', '8811-1')
    for read in (item, detail):
        facts = read(v2, set_id)['facts']
        assert [(f['kind'], f['count']) for f in facts] == [('only_part', 30), ('only_figure', 1), ('new_part', 30), ('largest_in_theme', 60)]


@pytest.mark.parametrize('change', [older_kinds])
def test_a_catalogue_with_the_older_kinds_is_answered(v2, coll, change):
    set_id = coll.item('sets', '8801-1')
    for read in (item, detail):
        assert [f['kind'] for f in read(v2, set_id)['facts']] == ['only_color', 'only_figure', 'new_part', 'largest_in_theme']


def test_nothing_applies_to_a_set_without_a_list_a_part_or_a_figure(v2, coll):
    figure = coll.item('minifigs', 'fig-990001')
    for item_id in (coll.item('sets', '8804-1'), coll.item('parts', '990001'), figure):
        assert item(v2, item_id)['facts'] == []
        assert detail(v2, item_id)['facts'] == []
    assert answer(v2, f'/minifigures/{figure}', 'get_minifigures_by_id')['facts'] == []


@pytest.mark.parametrize('change', [falsify])
def test_false_rows_name_no_example_and_give_a_part_no_fact(v2, coll):
    part_id = coll.item('parts', '990001')
    kinds = {'8801-1': ['only_part', 'only_color', 'only_figure', 'new_part'],
             '8811-1': ['only_part', 'only_figure', 'new_part', 'largest_in_theme']}
    for read in (item, detail):
        for number, expected in kinds.items():
            facts = read(v2, coll.item('sets', number))['facts']
            assert [f['kind'] for f in facts] == expected
            assert all(f['item'] is None and f['color'] is None for f in facts), facts
        assert read(v2, part_id)['facts'] == []


def real_example_for_the_largest(db):
    """A false row whose example does exist: the largest set of a theme names the example of its new parts."""
    db.execute("UPDATE set_fact SET example_item_id=(SELECT n.example_item_id FROM set_fact n WHERE n.item_id=set_fact.item_id AND n.fact='new_part') "
               "WHERE fact='largest_in_theme' AND count=60")


@pytest.mark.parametrize('change', [real_example_for_the_largest])
def test_the_largest_set_never_names_an_item(v2, coll):
    set_id = coll.item('sets', '8811-1')
    for read in (item, detail):
        facts = {f['kind']: f for f in read(v2, set_id)['facts']}
        assert facts['largest_in_theme']['item'] is None
        assert facts['new_part']['item'] is not None


@pytest.mark.parametrize('change', [drop_set_fact])
def test_an_older_catalogue_answers_null(v2, coll):
    set_id = coll.item('sets', '8801-1')
    assert item(v2, set_id)['facts'] is None
    assert detail(v2, set_id)['facts'] is None
    assert set_facts.facts_of(coll.db, set_id) is None


def test_without_a_catalogue_there_are_no_facts():
    with closing(sqlite3.connect(':memory:')) as db:
        assert set_facts.facts_of(db, 1) is None


def test_a_custom_set_has_no_facts_and_changes_none(v2, coll):
    others = [coll.item('sets', number) for number in ('8801-1', '8802-1', '8811-1')]
    before = [item(v2, i)['facts'] for i in others]
    response = v2.post(PREFIX + '/custom-sets', headers={'Authorization': 'Bearer ' + BOOTSTRAP, 'Idempotency-Key': 'facts-custom'},
                       content_type='multipart/form-data',
                       data={'name': 'Syn Copycat', 'number': 'MOC-8801',
                             'parts_file': (io.BytesIO(b'Part,Color,Quantity\n990001,4,2\n990002,15,1\n'), 'parts.csv', 'text/csv')})
    assert response.status_code == 201, response.get_data(as_text=True)
    made = response.json['data']
    assert coll.db.execute('SELECT count(*) FROM main.copy_part WHERE copy_id=?', (made['copy_id'],)).fetchone()[0] == 2
    assert item(v2, made['item_id'])['facts'] == []
    assert detail(v2, made['item_id'])['facts'] == []
    assert [item(v2, i)['facts'] for i in others] == before


def test_mcp_get_item_answers_the_same_data(app4, v2, coll):
    expected = item(v2, coll.item('sets', '8801-1'))
    assert len(expected['facts']) == 4
    result = Adapter(InProcessClient(app4, BOOTSTRAP), allow_write=True).call_tool('get_item', {'kind': 'set', 'no': '8801-1'})
    assert not result.is_error, result.content[0].text
    payload = json.loads(result.content[0].text)
    assert payload.get('data', payload) == expected, result.content[0].text


def test_the_number_of_queries_does_not_grow_with_the_lines(v2, coll, monkeypatch):
    small, big = coll.item('sets', '8801-1'), coll.item('sets', '8811-1')
    assert len(item(v2, small)['facts']) == len(item(v2, big)['facts']) == 4
    seen = []
    real = items.database

    def traced():
        db = real()
        db.set_trace_callback(seen.append)
        return db

    def counted(run):
        seen.clear()
        run()
        return len(seen)

    coll.db.set_trace_callback(seen.append)
    assert counted(lambda: set_facts.facts_of(coll.db, small)) == counted(lambda: set_facts.facts_of(coll.db, big)) > 0
    coll.db.set_trace_callback(None)
    monkeypatch.setattr(items, 'database', traced)
    assert counted(lambda: item(v2, small)) == counted(lambda: item(v2, big)) > 0


def test_the_facts_are_found_by_the_primary_key(coll):
    plan = [row[3] for row in coll.db.execute('EXPLAIN QUERY PLAN ' + set_facts.SQL, (coll.item('sets', '8801-1'),))]
    assert any(step.startswith('SEARCH f USING PRIMARY KEY') for step in plan), plan
    assert not any('SCAN' in step for step in plan), plan
