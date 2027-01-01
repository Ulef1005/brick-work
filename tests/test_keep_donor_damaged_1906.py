"""Damaged pieces in the "Keep as donor" question and in `checked_damaged_pieces` (#1906). Invented data, no network."""
from pathlib import Path
import re

import pytest

from brickwork.core import collection, lending
from tests.app4 import coll, pair  # noqa: F401  (fixtures)
from tests.jinja_env import environment
from tests.test_keep_available_1824 import item_of
from tests.test_lend_and_return_1823 import add_line, local_item, make_whole
from tests.test_lent_parts_1821 import PLATE

TEMPLATE = Path(__file__).resolve().parents[1] / 'templates/web/toni/brickwork/collection_modules.html'


def copy_with_unchecked_line(coll, quantity, damaged):
    """A built copy whose own lines are checked, and one more line that is not, with `damaged` of its pieces damaged."""
    cid = make_whole(coll)
    coll.sql('UPDATE copy_part SET checked=1 WHERE copy_id=? AND retired_at IS NULL', (cid,))
    add_line(coll, cid, local_item(coll, 'part', 'P', 'syn-unchecked'), coll.colour(PLATE[1]), quantity, damaged=damaged, checked=0)
    return cid


def detail(coll, cid):
    return collection.detail(coll.db, item_of(coll, cid), copy_id=cid)


def check_all(coll, cid):
    coll.sql('UPDATE copy_part SET checked=1 WHERE copy_id=? AND retired_at IS NULL', (cid,))


def sentences(row):
    """The Keep and the Dissolve sentence of `part_out_sheet`; the macro uses nothing else of its template."""
    macro = re.search(r'{% macro part_out_sheet\(.*?{% endmacro %}', TEMPLATE.read_text(encoding='utf-8'), re.S).group(0)
    html = str(environment(autoescape=False).from_string(macro).module.part_out_sheet(row['selected'], row))
    return tuple(re.search(f'<b>{title}</b><small>(.*?)</small>', html, re.S).group(1) for title in ('Keep as donor', 'Dissolve copy'))


def insert(coll, table, **values):
    """Insert a row, filling every other column that must have a value and has no default (a time stamp, for one)."""
    for column in coll.db.execute(f'PRAGMA table_info({table})').fetchall():
        if column['notnull'] and column['dflt_value'] is None and not column['pk']:
            values.setdefault(column['name'], 0 if 'INT' in column['type'].upper() else '2026-01-01T00:00:00+00:00')
    coll.sql(f"INSERT INTO {table}({','.join(values)}) VALUES({','.join('?' * len(values))})", tuple(values.values()))


def switch_checked_on(coll, cid):
    query = "SELECT id FROM flag WHERE kind='status' AND name='Set is checked' AND archived_at IS NULL"
    if coll.db.execute(query).fetchone() is None:
        insert(coll, 'flag', id=9001, name='Set is checked', kind='status')
    insert(coll, 'copy_flag', copy_id=cid, flag_id=coll.db.execute(query).fetchone()[0])


def pulled(coll, cid):
    coll.sql("UPDATE copy SET checked_by='rebrickable' WHERE id=?", (cid,))


@pytest.mark.parametrize('check_copy', [switch_checked_on, pulled])
def test_a_copy_checked_as_a_whole_counts_the_damaged_of_every_required_line(coll, check_copy):
    cid = copy_with_unchecked_line(coll, 10, 2)
    assert detail(coll, cid)['progress']['checked_damaged_pieces'] == 0

    check_copy(coll, cid)
    row = detail(coll, cid)

    assert row['progress']['counts_checked']
    assert row['progress']['checked_damaged_pieces'] == 2
    assert row['unchecked_damaged'] == 0


def test_keep_sentence_leaves_the_damaged_out_of_what_counts_once_checked(coll):
    cid = copy_with_unchecked_line(coll, 184, 2)
    row = detail(coll, cid)
    assert row['progress']['to_check'] == 184
    assert row['unchecked_damaged'] == 2

    keep, _ = sentences(row)

    assert '182 more were never checked and count once you check them.' in keep
    check_all(coll, cid)
    assert row['available'] + 182 == lending.available(coll.db, cid)


def test_keep_sentence_with_only_damaged_pieces_unchecked(coll):
    cid = copy_with_unchecked_line(coll, 3, 3)
    row = detail(coll, cid)

    keep, dissolve = sentences(row)

    assert 'never checked' not in keep
    become = '1 part becomes' if row['available'] == 1 else f"{row['available']} parts become"
    assert f'{become} available for other builds; the 3 damaged ones do not.' in keep
    assert '3 of them were never checked.' in dissolve
    check_all(coll, cid)
    assert row['available'] == lending.available(coll.db, cid)


def test_a_line_stored_above_the_limit_names_only_the_pieces_that_are_there(coll):
    cid = make_whole(coll)
    coll.sql('UPDATE copy_part SET checked=1 WHERE copy_id=? AND retired_at IS NULL', (cid,))
    add_line(coll, cid, local_item(coll, 'part', 'P', 'syn-over'), coll.colour(PLATE[1]), 10, missing=2, damaged=10, checked=0)
    add_line(coll, cid, local_item(coll, 'part', 'P', 'syn-fine'), coll.colour(PLATE[1]), 5, checked=0)
    row = detail(coll, cid)
    assert row['progress']['to_check'] == 13
    assert row['unchecked_damaged'] == 8
    assert '5 more were never checked' in sentences(row)[0]
    check_all(coll, cid)
    after = detail(coll, cid)
    assert after['available'] == row['available'] + 5
    assert after['progress']['checked_damaged_pieces'] == 8


@pytest.mark.parametrize('damaged, lent, here', [(8, 4, 6), (8, 0, 8), (3, 4, 3)])
def test_damaged_here_leaves_out_the_missing_and_the_lent(damaged, lent, here):
    part = dict(quantity=12, missing=2, damaged=damaged, lent=lent, deficit=min(12, 2 + damaged))
    assert collection._damaged_here(part) == here
