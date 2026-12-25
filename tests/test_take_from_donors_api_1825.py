"""Take from donors (#1825) in the API match reads: a donor row beside the loose stock row, and paging over both.

The part is 3001 red. A borrower lacks some of it, a donor is a parted-out copy that has it. Invented data, no network."""
from urllib.parse import quote

import pytest

from brickwork.core import collection, planning
from tests.api2 import app4, call, coll, pair, v2, validate, write  # noqa: F401  (fixtures)
from tests.app4 import client  # noqa: F401  (fixture)
from tests.test_lent_parts_1821 import BRICK, line_id, make_copy, make_donor
from tests.test_take_from_donors_1825 import loose_bricks, make_borrower

PART, RED = {'kind': 'part', 'key': '3001'}, 5              # the brick as the API names it, with the BrickLink number of red


def answer(v2, path):
    response = call(v2, path)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.json


def part_rows(rows):
    return [r for r in rows if r['target'] == 'part']


def shown(rows):
    return sorted((r['source_kind'], r['source_id'], r['source_copy_id'], r['have'], r['suggested']) for r in part_rows(rows))


def missing_of(coll, line):
    return coll.db.execute('SELECT missing FROM copy_part WHERE id=? AND retired_at IS NULL', (line,)).fetchone()[0]


def stock_quantity(coll, stock):
    return coll.db.execute('SELECT quantity FROM stock WHERE id=?', (stock,)).fetchone()[0]


def lendings(coll):
    return [tuple(r) for r in coll.db.execute('SELECT copy_part_id, to_copy_part_id, quantity FROM copy_lending WHERE ended_at IS NULL ORDER BY id')]


@pytest.mark.parametrize('route', ['/matches', '/copies/{}/matches'])
def test_a_stock_row_and_a_donor_row_together_close_the_gap(v2, coll, route):
    cid, to_line = make_borrower(coll)
    stock = loose_bricks(coll, 4)
    donor, line = make_donor(coll, quantity=10)

    rows = answer(v2, route.format(cid))['data']

    assert shown(rows) == [('copy', str(line), donor, 10, 2), ('stock', str(stock), None, 4, 4)]
    assert (missing_of(coll, to_line), stock_quantity(coll, stock), lendings(coll)) == (6, 4, [])
    by_kind = {r['source_kind']: r for r in part_rows(rows)}
    loose, given = by_kind['stock'], by_kind['copy']

    gave = write(v2, f"/stock/{loose['source_id']}/give", 'post',
                 {'copy_id': loose['copy_id'], 'target': loose['target'], 'target_id': loose['target_id'], 'quantity': loose['suggested']})
    assert gave.status_code == 200, gave.get_data(as_text=True)
    assert (missing_of(coll, to_line), stock_quantity(coll, stock)) == (2, 0)

    lent = write(v2, '/lendings', 'post',
                 {'copy_part_id': int(given['source_id']), 'to_copy_part_id': int(given['target_id']), 'quantity': given['suggested']})
    assert lent.status_code in (200, 201), lent.get_data(as_text=True)
    assert missing_of(coll, to_line) == 0
    assert lendings(coll) == [(line, to_line, 2)]
    assert part_rows(answer(v2, route.format(cid))['data']) == []


@pytest.mark.parametrize('with_donor', [False, True])
def test_loose_stock_that_covers_the_gap_leaves_no_donor_row(v2, coll, with_donor):
    cid, to_line = make_borrower(coll)
    stock = loose_bricks(coll, 6)
    if with_donor:
        make_donor(coll, quantity=10)

    for path in ('/matches', f'/copies/{cid}/matches'):
        assert shown(answer(v2, path)['data']) == [('stock', str(stock), None, 6, 6)]
    assert (missing_of(coll, to_line), stock_quantity(coll, stock), lendings(coll)) == (6, 6, [])


def test_the_item_detail_lists_the_donor_row(v2, coll):
    make_borrower(coll)
    stock = loose_bricks(coll, 4)
    donor, line = make_donor(coll, quantity=10)

    detail = answer(v2, f"/items/{coll.item('parts', BRICK[0])}/detail")['data']

    assert shown(detail['matches']) == [('copy', str(line), donor, 10, 2), ('stock', str(stock), None, 4, 4)]
    assert (stock_quantity(coll, stock), lendings(coll)) == (4, [])


def next_cursor(body):
    """The cursor of the next page, wherever the envelope keeps it; None on the last page."""
    for holder in (body, body.get('page'), body.get('pagination'), body.get('meta')):
        if isinstance(holder, dict) and holder.get('next_cursor'):
            return holder['next_cursor']
    return None


def test_paging_by_one_gives_each_stock_and_donor_row_once(v2, coll):
    first, _ = make_borrower(coll)
    second, _ = make_borrower(coll)
    stock = loose_bricks(coll, 4)
    donor, line = make_donor(coll, quantity=10)

    seen, cursor = [], None
    for _ in range(10):
        body = answer(v2, '/matches?limit=1' + (f'&cursor={quote(cursor, safe="")}' if cursor else ''))
        assert len(body['data']) == 1
        seen += body['data']
        cursor = next_cursor(body)
        if not cursor:
            break

    assert cursor is None
    assert sorted((r['copy_id'], r['source_kind'], r['source_id']) for r in seen) == sorted(
        (cid, kind, str(source)) for cid in (first, second) for kind, source in (('stock', stock), ('copy', line)))
    assert (stock_quantity(coll, stock), lendings(coll)) == (4, [])


# ---------- found with a donor ----------

def found_body(donor, destination, quantity, assignments=None):
    body = {'item': PART, 'color': RED, 'destination': destination, 'quantity': quantity, 'donor_copy_id': donor}
    if assignments is not None:
        body['assignments'] = {str(line): q for line, q in assignments.items()}
    return body


def stored(coll):
    """(lendings, missing pieces, loose pieces, workbench events)."""
    return tuple(coll.db.execute(sql).fetchone()[0] for sql in (
        'SELECT count(*) FROM copy_lending',
        'SELECT COALESCE(SUM(missing), 0) FROM copy_part WHERE retired_at IS NULL',
        'SELECT COALESCE(SUM(quantity), 0) FROM stock WHERE archived_at IS NULL',
        "SELECT count(*) FROM event WHERE entity_kind='workbench'"))


def open_lendings(coll):
    return [tuple(r) for r in coll.db.execute('SELECT copy_part_id, quantity, to_copy_part_id FROM copy_lending WHERE ended_at IS NULL ORDER BY id')]


def undo_found(v2, response):
    undone = write(v2, f"/events/{response.json['event_id']}/undo")
    assert undone.status_code == 200, undone.get_data(as_text=True)


def refused_found(v2, coll, body, status, code):
    before = stored(coll)
    response = write(v2, '/found', body=body)
    assert (response.status_code, response.json['code']) == (status, code), response.get_data(as_text=True)
    assert stored(coll) == before


def test_found_for_two_copies_lends_from_the_donor_and_undo_takes_it_back(v2, coll):
    _, first = make_borrower(coll, missing=2)
    _, second = make_borrower(coll, missing=3)
    donor, line = make_donor(coll, quantity=10)
    before = stored(coll)

    response = write(v2, '/found', body=found_body(donor, 'set', 5, {first: 2, second: 3}))

    assert response.status_code == 200, response.get_data(as_text=True)
    validate(response, 'post_found')
    assert open_lendings(coll) == [(line, 2, first), (line, 3, second)]
    assert (missing_of(coll, first), missing_of(coll, second)) == (0, 0)
    assert stored(coll)[3] == before[3] + 1

    undo_found(v2, response)
    assert open_lendings(coll) == []
    assert (missing_of(coll, first), missing_of(coll, second)) == (2, 3)
    assert stored(coll)[:3] == before[:3]


def test_found_to_loose_stock_lends_from_the_donor_and_undo_takes_it_back(v2, coll):
    donor, line = make_donor(coll, quantity=10)
    before = stored(coll)

    response = write(v2, '/found', body=found_body(donor, 'loose', 4))

    assert response.status_code == 200, response.get_data(as_text=True)
    validate(response, 'post_found')
    assert open_lendings(coll) == [(line, 4, None)]
    assert stored(coll) == (before[0] + 1, before[1], before[2] + 4, before[3] + 1)

    undo_found(v2, response)
    assert open_lendings(coll) == []
    assert stored(coll)[:3] == before[:3]


def test_found_that_is_only_recorded_takes_nothing_from_the_donor(v2, coll):
    donor, _ = make_donor(coll, quantity=10)
    before = stored(coll)

    response = write(v2, '/found', body=found_body(donor, 'list', 4))

    assert response.status_code == 200, response.get_data(as_text=True)
    validate(response, 'post_found')
    assert open_lendings(coll) == []
    assert stored(coll) == (*before[:3], before[3] + 1)


def test_found_of_more_than_the_donor_has_is_stale(v2, coll):
    donor, _ = make_donor(coll, quantity=3)

    refused_found(v2, coll, found_body(donor, 'loose', 4), 409, 'stale_match')


def test_the_record_key_of_a_loose_row_is_the_one_of_before_donors():
    """A page cursor holds this key, so it stays valid over an upgrade. Only a donor row is marked."""
    from brickwork.api2.copies import match_key
    from brickwork.api2.read import key_text
    row = dict(target='part', copy_id='c1', target_id=7, source_id='s9')
    assert match_key(row) == match_key(dict(row, source_kind='stock')) == key_text('part', 'c1', 7, 's9')
    assert match_key(dict(row, source_kind='copy', source_id=9, source_copy_id='d')) != match_key(dict(row, source_id='9'))


def test_a_parted_out_copy_takes_nothing_from_a_donor_by_either_route(v2, coll):
    parted_line = line_id(coll, make_copy(coll, missing=3), BRICK)
    donor, line = make_donor(coll, quantity=10)
    before = stored(coll)

    refused_found(v2, coll, found_body(donor, 'set', 3, {parted_line: 3}), 422, 'validation_failed')
    response = write(v2, '/lendings', body={'copy_part_id': line, 'quantity': 3, 'to_copy_part_id': parted_line})

    assert response.status_code == 422, response.get_data(as_text=True)
    assert 'takes no parts from another donor' in response.get_data(as_text=True)
    assert stored(coll) == before


def test_found_from_a_built_copy_is_stale(v2, coll):
    built = make_copy(coll, missing=0, build_state='built')

    refused_found(v2, coll, found_body(built, 'loose', 1), 409, 'stale_match')


def test_found_from_an_unknown_or_archived_donor_is_not_found(v2, coll):
    donor, _ = make_donor(coll, quantity=10)
    refused_found(v2, coll, found_body('nope', 'loose', 1), 404, 'not_found')

    coll.sql("UPDATE copy SET archived_at='2026-12-01T00:00:00Z' WHERE id=?", (donor,))
    refused_found(v2, coll, found_body(donor, 'loose', 1), 404, 'not_found')


def test_the_same_key_lends_from_the_donor_once(v2, coll):
    donor, line = make_donor(coll, quantity=10)
    before = stored(coll)
    body = found_body(donor, 'loose', 4)

    first = write(v2, '/found', body=body, key='found-donor-once')
    second = write(v2, '/found', body=body, key='found-donor-once')

    assert (first.status_code, second.status_code) == (200, 200), second.get_data(as_text=True)
    assert second.json['idempotent_replay'] is True
    assert (second.json['data'], second.json['event_id']) == (first.json['data'], first.json['event_id'])
    assert open_lendings(coll) == [(line, 4, None)]
    assert stored(coll) == (before[0] + 1, before[1], before[2] + 4, before[3] + 1)


# ---------- in donors on the complete-sets ranking ----------

def ranking_rows(v2):
    return {r['id']: r for r in answer(v2, '/planning/ranking')['data']}


@pytest.mark.parametrize('loose,quantity,expected', [(6, 10, 0), (2, 10, 4), (2, 3, 3)])
def test_the_ranking_counts_what_donors_cover_after_loose_stock(v2, coll, loose, quantity, expected):
    coll.setting('repair_use_loose_stock', '1')
    cid, _ = make_borrower(coll)
    loose_bricks(coll, loose)
    make_donor(coll, quantity=quantity)

    assert ranking_rows(v2)[cid]['in_donors'] == expected


def test_two_copies_do_not_count_one_donor_piece_twice(v2, coll):
    first, _ = make_borrower(coll, missing=4)
    second, _ = make_borrower(coll, missing=4)
    make_donor(coll, quantity=5)

    rows = ranking_rows(v2)

    # Both are the same set, so the copy id decides who is served first.
    assert [rows[cid]['in_donors'] for cid in sorted((first, second))] == [4, 1]


def test_a_parted_out_copy_counts_nothing_in_donors(v2, coll):
    parted = make_copy(coll, missing=2, build_state='parted_out')
    make_donor(coll, quantity=10)

    assert ranking_rows(v2)[parted]['in_donors'] == 0


def test_in_donors_changes_no_other_field_of_the_ranking(v2, coll):
    first, _ = make_borrower(coll, missing=4)
    second, _ = make_borrower(coll, missing=3)
    donor, _ = make_donor(coll, quantity=5)
    with_donor = ranking_rows(v2)

    coll.sql("UPDATE copy SET build_state='built' WHERE id=?", (donor,))
    without = ranking_rows(v2)

    def rest(rows):
        return {cid: {k: v for k, v in rows[cid].items() if k != 'in_donors'} for cid in (first, second)}
    assert sum(with_donor[cid]['in_donors'] for cid in (first, second)) == 5
    assert [without[cid]['in_donors'] for cid in (first, second)] == [0, 0]
    assert rest(with_donor) == rest(without)


def test_the_route_and_the_core_give_the_same_in_donors(v2, coll):
    cid, _ = make_borrower(coll, missing=4)
    make_donor(coll, quantity=10)

    core = {r['id']: r['in_donors'] for r in planning.ranking(coll.db)['rows']}

    assert core[cid] == 4
    assert core == {i: r['in_donors'] for i, r in ranking_rows(v2).items()}


# ---------- in donors on the set page and the item detail ----------

def set_of(coll, copy_id):
    return coll.db.execute('SELECT item_id FROM copy WHERE id=?', (copy_id,)).fetchone()[0]


def page_progress(coll, copy_id):
    return collection.detail(coll.db, set_of(coll, copy_id), copy_id=copy_id)['progress']


def detail_in_donors(v2, item):
    response = call(v2, f'/items/{item}/detail')
    validate(response, 'get_items_by_id_detail')
    return response.json['data']['in_donors']


@pytest.mark.parametrize('loose,expected', [(0, 6), (4, 2)])
def test_the_set_page_counts_what_donors_cover_after_loose_stock(coll, loose, expected):
    cid, _ = make_borrower(coll)
    if loose:
        loose_bricks(coll, loose)
    make_donor(coll, quantity=10)

    assert page_progress(coll, cid)['in_donors'] == expected


def test_the_set_page_has_no_in_donors_without_a_donor(coll):
    cid, _ = make_borrower(coll)
    assert 'in_donors' not in page_progress(coll, cid)

    donor, _ = make_donor(coll, quantity=10)
    coll.sql("UPDATE copy SET build_state='built' WHERE id=?", (donor,))
    assert 'in_donors' not in page_progress(coll, cid)


def test_the_item_detail_counts_what_donors_cover(v2, coll):
    cid, _ = make_borrower(coll)
    item = set_of(coll, cid)
    assert detail_in_donors(v2, item) == []

    make_donor(coll, quantity=10)
    assert detail_in_donors(v2, item) == [{'copy_id': cid, 'count': 6}]


def test_the_item_detail_counts_each_copy_for_itself(v2, coll):
    first, _ = make_borrower(coll)
    second, _ = make_borrower(coll)
    make_donor(coll, quantity=10)

    assert detail_in_donors(v2, set_of(coll, first)) == [{'copy_id': cid, 'count': 6} for cid in sorted((first, second))]


def test_the_item_detail_of_a_part_has_no_in_donors(v2, coll):
    make_borrower(coll)
    make_donor(coll, quantity=10)

    assert detail_in_donors(v2, coll.item('parts', BRICK[0])) == []


def matchmaker_paths(app):
    """The GET routes without arguments that can be the Matchmaker page: the workbench ones and any named for matching."""
    return sorted(rule.rule for rule in app.url_map.iter_rules()
                  if 'GET' in rule.methods and not rule.arguments and not rule.rule.startswith(('/api', '/static'))
                  and (rule.rule.startswith('/workbench') or 'match' in f'{rule.rule} {rule.endpoint}'.lower()))


def no_donor_row(html):
    return not any(words in html.lower() for words in ('in_donors', 'in donors', 'from a donor'))


def workbench_offers(coll, donor):
    """Whether the core would offer this donor when it is asked: the pages below do not ask."""
    from brickwork.core import workbench
    return donor in {m.get('source_copy_id') for m in workbench.matches(coll.db, donors=True)} and workbench.matches(coll.db) == []


MATCHMAKER = ('/workbench/match', '/workbench/matcher')


def test_only_the_matchmaker_page_shows_a_donor_row(client, coll):
    cid, _ = make_borrower(coll)
    donor, _ = make_donor(coll, quantity=10)
    assert workbench_offers(coll, donor)

    response = client.get(f'/collection/item/{set_of(coll, cid)}?copy={cid}')
    assert response.status_code == 200, response.get_data(as_text=True)[:600]
    assert no_donor_row(response.get_data(as_text=True))

    shown = []
    for path in matchmaker_paths(client.application):
        response = client.get(path, follow_redirects=True)
        assert response.status_code < 500, (path, response.get_data(as_text=True)[:600])
        if response.status_code == 200 and response.mimetype == 'text/html':
            html = response.get_data(as_text=True)
            assert no_donor_row(html) == (path not in MATCHMAKER), path      # the Matchmaker shows donors since #1827
            shown.append(html)
    assert any('Matchmaker' in html for html in shown), matchmaker_paths(client.application)
