"""Trivia on a set's page (#2114). Invented sets, parts and figures on the 4.0 fixtures."""
from contextlib import closing
import sqlite3

from bs4 import BeautifulSoup
import pytest

from brickwork.core import collection, set_facts
from brickwork.web import set_trivia
from tests.app4 import app4, client, coll, make_pair, read  # noqa: F401 (fixtures)
from tests.test_set_facts_api import DUMP

CATALOGUE = 'According to the catalogue.'


@pytest.fixture
def pair(tmp_path):
    return make_pair(tmp_path, extra_dump=DUMP)


def page(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    return BeautifulSoup(response.data, 'html.parser')


def set_page(client, item_id):
    return page(client, f'/collection/item/{item_id}')


def shown(soup):
    """`[(kind, title, note)]` of the Trivia box."""
    return [(li['data-fact'], li.strong.get_text(), li.select_one('.secondary').get_text()) for li in soup.select('[data-module=trivia] li')]


def fact(kind, count=1, item=None, colour=None, year=1995, theme='Syn Harbour'):
    return {'kind': kind, 'count': count, 'example_item_id': item, 'example_color_id': colour, 'year': year, 'theme': theme, 'source': 'catalogue'}


def fake(monkeypatch, *facts):
    monkeypatch.setattr(set_facts, 'facts_of', lambda db, item_id: list(facts))


def no_trivia(soup):
    assert not soup.select('[data-module=trivia]')
    assert 'Trivia' not in [h.get_text(strip=True) for h in soup.select('h2')]
    assert not soup.select('link[href*="bw-set-trivia"]')


@pytest.mark.parametrize('owned', [False, True])
def test_a_set_page_shows_its_facts_in_the_order_of_facts_of(client, coll, owned):
    set_id, red = coll.item('sets', '8801-1'), coll.colour('4')
    if owned:
        coll.add_copy('8801-1')
    colour = collection.colour_words(coll.db, [red])[red][0]
    soup = set_page(client, set_id)
    assert soup.select_one('[data-module=trivia] h2').get_text() == 'Trivia'
    assert soup.select('link[href*="bw-set-trivia"]')
    assert [row[0] for row in shown(soup)] == [f['kind'] for f in set_facts.facts_of(coll.db, set_id)]
    assert shown(soup) == [
        ('only_part', '1 part is in no other set', f'Syn Plate. {CATALOGUE}'),
        ('only_color', '1 part has a colour no other set has', f'Syn Plate, in {colour}. {CATALOGUE}'),
        ('only_figure', '1 minifigure is in no other set', f'Syn Sailor. {CATALOGUE}'),
        ('new_part', '3 parts were new in 1995', f'For example Syn Plate. {CATALOGUE}'),
    ]


def test_many_parts_read_in_the_plural(client, coll, pair):
    set_id = coll.item('sets', '8811-1')
    counts = {f['kind']: f['count'] for f in set_facts.facts_of(coll.db, set_id)}
    assert counts['only_part'] > 1 and counts['new_part'] > 1 and 'only_color' not in counts
    lines = {kind: (title, note) for kind, title, note in shown(set_page(client, set_id))}
    assert lines['only_part'][0] == f"{counts['only_part']} parts are in no other set"
    assert lines['new_part'][0] == f"{counts['new_part']} parts were new in 1995"
    assert lines['only_figure'] == ('1 minifigure is in no other set', f'Syn Porter. {CATALOGUE}')
    assert lines['largest_in_theme'] == ('Largest Syn Depot set of 1995', f'It has 60 parts. {CATALOGUE}')
    # 8811-1 has no `only_color`: give the one of 8801-1 a count above one.
    set_id, red = coll.item('sets', '8801-1'), coll.colour('4')
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as db:
        db.execute("UPDATE set_fact SET count=3 WHERE item_id=? AND fact='only_color'", (set_id,))
        db.commit()
    colour = collection.colour_words(coll.db, [red])[red][0]
    lines = {kind: (title, note) for kind, title, note in shown(set_page(client, set_id))}
    assert lines['only_color'] == ('3 parts have a colour no other set has', f'For example Syn Plate, in {colour}. {CATALOGUE}')


def test_the_order_is_kept_and_four_are_shown(client, coll, monkeypatch):
    part = coll.item('parts', '990001')
    fake(monkeypatch, fact('only_part', 1, part), fact('new_part', 2, part), fact('only_part', 3, part), fact('largest_in_theme', 50),
         fact('only_figure', 1))
    assert shown(set_page(client, coll.item('sets', '8801-1'))) == [
        ('only_part', '1 part is in no other set', f'Syn Plate. {CATALOGUE}'),
        ('new_part', '2 parts were new in 1995', f'For example Syn Plate. {CATALOGUE}'),
        ('only_part', '3 parts are in no other set', f'For example Syn Plate. {CATALOGUE}'),
        ('largest_in_theme', 'Largest Syn Harbour set of 1995', f'It has 50 parts. {CATALOGUE}'),
    ]


@pytest.mark.parametrize('answer', [[], None])
def test_a_set_without_facts_has_no_trivia(client, coll, monkeypatch, answer):
    monkeypatch.setattr(set_facts, 'facts_of', lambda db, item_id: answer)
    no_trivia(set_page(client, coll.item('sets', '8801-1')))


def test_a_catalogue_without_the_table_has_no_trivia(client, coll, pair):
    set_id = coll.item('sets', '8801-1')
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as db:
        db.execute('DROP TABLE set_fact')
        db.commit()
    no_trivia(set_page(client, set_id))


def test_parts_figures_and_wishes_have_no_trivia(client, coll):
    no_trivia(set_page(client, coll.item('minifigs', 'fig-990001')))
    wish = coll.add_wish(coll.item('sets', '8801-1'), condition='used')
    no_trivia(page(client, f'/collection/wishes/{wish}'))
    part = client.get(f"/collection/item/{coll.item('parts', '990001')}", follow_redirects=True)     # one colour: a redirect to it
    assert part.status_code == 200
    no_trivia(BeautifulSoup(part.data, 'html.parser'))


def test_a_fact_without_a_sentence_is_left_out(client, coll, monkeypatch):
    fake(monkeypatch, fact('new_part', 2, year=None), fact('syn_unknown'), fact('largest_in_theme', 50, theme=None))
    no_trivia(set_page(client, coll.item('sets', '8801-1')))


def test_an_example_that_does_not_exist_is_not_named(client, coll, monkeypatch):
    fake(monkeypatch, fact('only_color', 2, item=987654321, colour=987654321))
    assert shown(set_page(client, coll.item('sets', '8801-1'))) == [('only_color', '2 parts have a colour no other set has', CATALOGUE)]


def test_a_name_is_escaped(client, coll, monkeypatch):
    name = 'Syn <b>bold</b> & co'
    fake(monkeypatch, fact('only_part', 1, coll.local('part', name)))
    soup = set_page(client, coll.item('sets', '8801-1'))
    assert shown(soup)[0][2] == f'{name}. {CATALOGUE}'
    assert not soup.select('[data-module=trivia] b')


def test_the_number_of_queries_does_not_grow_with_the_lines(coll, monkeypatch):
    set_id, part, red = coll.item('sets', '8801-1'), coll.item('parts', '990001'), coll.colour('4')
    one = [fact('only_color', 1, part, red)]
    four = [*one, fact('only_part', 1, coll.item('parts', '990002')), fact('new_part', 2, coll.item('parts', '990003')),
            fact('only_figure', 1, coll.item('minifigs', 'fig-990001'))]
    seen = []

    def counted(facts):
        fake(monkeypatch, *facts)
        seen.clear()
        assert len(set_trivia.lines(coll.db, set_id)) == len(facts)
        return len(seen)

    coll.db.set_trace_callback(seen.append)
    try:
        counted(one)                                    # a first run, so that nothing is read once only
        assert counted(one) == counted(four) > 0
    finally:
        coll.db.set_trace_callback(None)
