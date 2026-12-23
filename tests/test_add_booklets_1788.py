"""Issue #1788: instruction booklets are added with Add's own Paste.

One test for each numbered condition of the approved words and one for each line that must stay unresolved. The lookups run on a small
in-memory store with only the tables they read, so no catalogue build and no network is needed."""
import sqlite3

import pytest

from brickwork.core import add, currency, workbench
from brickwork.core.sources import bricklink

SCHEMA = """
CREATE TABLE main.item(id INTEGER PRIMARY KEY, kind TEXT, name TEXT, born_provider TEXT, born_namespace TEXT, born_key TEXT, merged_into INTEGER);
CREATE TABLE main.item_link(item_id INTEGER, provider TEXT, provider_kind TEXT, provider_key TEXT, status TEXT);
CREATE TABLE main.wishlist(id TEXT, name TEXT, bricklink_id TEXT, sort INTEGER, archived_at TEXT);
CREATE TABLE catalogue.item(id INTEGER PRIMARY KEY, kind TEXT, name TEXT, born_key TEXT, retired_at TEXT);
CREATE TABLE catalogue.bricklink_item(item_type TEXT, item_no TEXT, name TEXT);
"""


@pytest.fixture
def db(monkeypatch):
    connection = sqlite3.connect(':memory:')
    connection.row_factory = sqlite3.Row
    connection.execute("ATTACH ':memory:' AS catalogue")
    connection.executescript(SCHEMA)
    monkeypatch.setattr(add, 'require_catalogue', lambda db: None)
    monkeypatch.setattr(workbench, 'has_catalogue', lambda db: True)
    monkeypatch.setattr(currency, 'configured_currency', lambda db: 'EUR')
    monkeypatch.setattr(add.items, 'find', lambda db, kind, number, limit=20: [])      # no set and no item has these numbers
    yield connection
    connection.close()


@pytest.fixture
def no_website(monkeypatch):
    """The list of BrickLink requests made; each one is answered as BrickLink answers a number it knows."""
    asked = []

    def item_name(self, letter, number):
        asked.append((letter, number))
        return 'Name from the website'
    monkeypatch.setattr(bricklink.BrickLink, 'item_name', item_name)
    return asked


def listed(db, *numbers):
    db.executemany("INSERT INTO catalogue.bricklink_item VALUES('I', ?, ?)", [(n, 'Booklet ' + n) for n in numbers])


def review(db, text):
    return add.resolve(db, add.paste(text, 'instructions'), 'loose')


def edits(proposal):
    return [dict(quantity=row['quantity']) for row in proposal['items']]


# ---------- the four conditions ----------

def test_condition_1_a_comma_and_a_number_is_a_quantity():
    expected = [dict(kind='instructions', number='6081-1', quantity=2)]
    assert add.paste('6081-1, 2', 'instructions') == expected
    assert add.paste('6081-1 x2', 'instructions') == expected
    assert add.paste('6081-1,2', 'instructions') == expected
    assert add.paste('6081-1, 99', 'set') == [dict(kind='set', number='6081-1', quantity=99)]      # every kind reads it


def test_condition_2_a_booklet_only_the_item_list_names_is_found(db, no_website):
    listed(db, '6081-1')
    result = review(db, '6081-1, 2')
    assert result['unresolved'] == []
    (row,) = result['items']
    assert not row.get('unknown') and 'offers' not in row
    assert (row['item_id'], row['booklet'], row['name'], row['quantity']) == (None, '6081-1', 'Booklet 6081-1', 2)
    assert any('is created when you add it' in note for note in row['import_notes'])
    assert db.execute('SELECT count(*) FROM main.item').fetchone()[0] == 0                          # the review writes nothing


def test_condition_3_a_bare_number_finds_its_one_booklet(db, no_website):
    listed(db, '6081-1', '60812-1')
    result = review(db, '6081')
    assert result['unresolved'] == []
    assert [row['booklet'] for row in result['items']] == ['6081-1']


def test_condition_3_several_booklets_are_asked_never_guessed(db, no_website):
    listed(db, '4819-1', '4819-2')
    result = review(db, '4819')
    assert result['items'] == []
    (line,) = result['unresolved']
    assert line['number'] == '4819'
    assert '4819-1' in line['reason'] and '4819-2' in line['reason']


def test_condition_4_the_item_list_is_asked_before_the_website(db, no_website):
    listed(db, '6081-1')
    assert len(review(db, '6081-1')['items']) == 1
    assert add._bricklink_box(db, 'instructions', '6081-1') == ('known', 'Booklet 6081-1')
    assert no_website == []


# ---------- lines that stay unresolved, kept whole ----------

def assert_unresolved(db, line):
    for kind in ('instructions', 'set', 'part'):
        (row,) = add.paste(line, kind)
        assert row['unresolved'] == line
    result = review(db, line)
    assert result['items'] == []
    assert [r['number'] for r in result['unresolved']] == [line]


def test_unresolved_two_full_numbers(db):
    assert_unresolved(db, '6081-1, 6082-1')


def test_unresolved_two_bare_numbers(db):
    assert_unresolved(db, '6081, 6082')


def test_unresolved_quantity_zero(db):
    assert_unresolved(db, '6081-1, 0')


def test_unresolved_quantity_above_99(db):
    assert_unresolved(db, '6081-1, 100')


def test_unresolved_two_commas(db):
    assert_unresolved(db, '6081-1, 2, 3')


def test_unresolved_comma_and_x(db):
    assert_unresolved(db, '6081-1, x2')


# ---------- one booklet, one item ----------

def test_confirm_looks_the_number_up_again_and_creates_one_item(db, monkeypatch):
    listed(db, '6081-1')
    calls = []

    def create_local_item(db, **values):
        calls.append(values)
        return db.execute('INSERT INTO main.item(kind, name, born_provider, born_namespace, born_key) VALUES(?, ?, ?, ?, ?)',
                          tuple(values[k] for k in ('kind', 'name', 'born_provider', 'born_namespace', 'born_key'))).lastrowid
    links = []
    monkeypatch.setattr(workbench.fetched, 'create_local_item', create_local_item)
    monkeypatch.setattr(workbench.fetched, 'add_item_link', lambda db, item, **values: links.append(values))
    first, created = add._listed_booklet_item(db, '6081-1', 'app', None)
    assert created
    assert add._listed_booklet_item(db, '6081-1', 'app', None) == (first, False)
    assert len(calls) == len(links) == 1
    assert (calls[0]['born_key'], calls[0]['name']) == ('6081-1', 'Booklet 6081-1')
    assert (links[0]['status'], links[0]['method'], links[0]['origin']) == ('matched', 'bricklink_list', 'bricklink_list')


def test_confirm_refuses_a_number_the_list_no_longer_names(db):
    with pytest.raises(ValueError, match='review again'):
        add._listed_booklet_item(db, '6081-1', 'app', None)


def test_a_second_line_of_a_booklet_adds_to_the_first(db, no_website):
    listed(db, '6081-1')
    proposal = review(db, '6081-1\n6081, 2')
    rows = add.validate_edits(db, proposal['items'], edits(proposal))
    assert [row['booklet'] for row in rows] == ['6081-1', '6081-1']
    assert [row['decision'] for row in rows] == ['', 'another']


def test_the_booklet_never_comes_from_the_client(db, no_website):
    listed(db, '6081-1')
    result = add.resolve(db, [dict(kind='instructions', number='9999-1', booklet=['6081-1', 'x'], quantity=1)], 'loose')
    assert result['items'][0]['unknown'] and not result['items'][0].get('booklet')
    proposal = review(db, '6081-1')
    (row,) = add.validate_edits(db, proposal['items'], [dict(quantity=1, booklet='9999-1')])
    assert row['booklet'] == '6081-1'
