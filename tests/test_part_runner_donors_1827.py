"""The Part Runner and a donor copy (#1827): the picker data, the Found save and the page's markup on a real test database. Invented data, no network."""
import json
import re
import sqlite3

from bs4 import BeautifulSoup

from brickwork.core import collection, ledger, workbench
from tests.app4 import app4, client, coll, csrf, pair  # noqa: F401  (fixtures)
from tests.test_lend_and_return_1823 import events, lend, make_borrower, missing_of, set_name, state
from tests.test_lending_guards_1822 import plate_row
from tests.test_matchmaker_donors_1827 import donor

CHANGED = 'Nothing was saved · stock or missing count may have changed. Review and try again.'


def part_of(coll, line):
    return tuple(coll.db.execute('SELECT item_id,color_id FROM copy_part WHERE id=?', (line,)).fetchone())


def rows_of(coll, borrower):
    rows = workbench.picker(coll.db, [borrower], donors=True)
    workbench.place_picker_rows(coll.db, rows)
    return rows


def row_of(coll, borrower, line):
    return next(r for r in rows_of(coll, borrower) if (r['item_id'], r['color_id']) == part_of(coll, line))


def store_loose(coll, line, name):
    plate_row(coll, 1)
    storage_id, _ = ledger.storage_save(coll.db, None, name)
    coll.sql('UPDATE stock SET storage_id=? WHERE item_id=? AND color_id=?', (storage_id, *part_of(coll, line)))


def open_lendings(coll):
    return [tuple(r) for r in coll.db.execute('SELECT quantity,to_copy_part_id FROM copy_lending WHERE ended_at IS NULL ORDER BY id')]


def loose_pieces(coll, line):
    return coll.db.execute('SELECT COALESCE(SUM(quantity),0) FROM stock WHERE item_id=? AND color_id=? AND archived_at IS NULL',
                           part_of(coll, line)).fetchone()[0]


def post(coll, client, token, line, quantity, destination='set', to_line=None, **extra):
    item_id, color_id = part_of(coll, line)
    body = dict(item_id=item_id, color_id=color_id, destination=destination, quantity=quantity, csrf_token=token, **extra)
    if to_line is not None:
        body['assignments'] = {str(to_line): quantity}
    return client.post('/workbench/save/found', json=body)


def setup(coll, client, missing=0):
    """A donor with `12 - missing` plates and a borrower that needs 3."""
    source, line = donor(coll, missing=missing)
    borrower, to_line = make_borrower(coll)
    return source, line, borrower, to_line, csrf(client)


def undo(client, token, response):
    undone = client.post('/workbench/save/undo', json=dict(csrf_token=token, event_id=response.json['event_id']))
    assert undone.status_code == 200, undone.json


def part_name(coll, line):
    item_id, color_id = part_of(coll, line)
    return collection.decorate(coll.db, [dict(item_id=item_id, color_id=color_id)])[0]['name'].replace(' x ', ' × ')


def card_of(coll, client, borrower, line):
    """The run's card of the part on `line`."""
    response = client.get(f'/workbench/part-picker?copy={borrower}&pick=1')
    assert response.status_code == 200
    item_id, color_id = part_of(coll, line)
    for card in BeautifulSoup(response.text, 'html.parser').select('[data-pick] [data-row]'):
        if json.loads(card.select_one('form[data-action=found]')['data-identity']) == dict(item_id=item_id, color_id=color_id):
            return card
    raise AssertionError('no card for the part')


def words(node):
    return ' '.join(node.get_text().replace('\xa0', ' ').split())


def next_line(card):
    """The line under the part's name in the next-parts list, read from the card's template (parsed on its own)."""
    inner = re.search(r'<template[^>]*data-nx-item[^>]*>(.*?)</template>', str(card), re.S).group(1)
    return words(BeautifulSoup(inner, 'html.parser').select_one('.run-nx-sub'))


def sources(card):
    return [(n['value'], n.has_attr('checked')) for n in card.select('input[type=radio][name=source]')]


def test_the_card_and_the_form_name_the_donor_when_nothing_is_loose(coll, client):
    small, _ = donor(coll, missing=10)
    large, _ = donor(coll, storage='Syn Shelf A2')
    borrower, to_line = make_borrower(coll)
    title = workbench.copy_title(coll.db, large)

    card = card_of(coll, client, borrower, to_line)

    assert [words(p) for p in card.select('.run-take p')] == [f'Take from {title}', 'donor, 12 available · Syn Shelf A2']
    assert next_line(card).endswith(f' · from {title}, donor')
    assert sources(card) == [(large, True), (small, False), ('', False)]
    labels = [words(n) for n in card.select('.bw-sources label.bw-source')]
    assert labels[0] == f'{title}Donor, 12 available · Syn Shelf A2' and labels[-1] == 'Not from a donor'
    assert [words(n) for n in card.select('form[data-action=found] legend')] == ['Taken from', 'Goes to']
    assert card.select_one('[data-lend-note]') and card.select_one('[data-source-limit]') is not None
    assert card.select_one('[data-assignment]')['data-lend-name'].startswith(f'{set_name(coll, borrower)} · ')


def test_a_parted_out_copy_that_needs_the_part_is_marked_for_the_script(coll, client):
    giver, _ = donor(coll)
    parted, _ = donor(coll, missing=2)
    borrower, to_line = make_borrower(coll)

    card = card_of(coll, client, f'{borrower}&copy={parted}', to_line)

    marked = {n['data-lend-name'].startswith(f'{set_name(coll, borrower)} · ') and n['data-assignment'] == str(to_line): n.has_attr('data-no-lending')
              for n in card.select('[data-assignment]')}
    assert marked == {True: False, False: True}
    assert giver in [value for value, _ in sources(card)]


def test_the_card_names_loose_stock_and_no_donor_is_chosen(coll, client):
    source, _ = donor(coll)
    borrower, to_line = make_borrower(coll)
    store_loose(coll, to_line, 'Syn Drawer')

    card = card_of(coll, client, borrower, to_line)

    assert [words(p) for p in card.select('.run-take p')] == ['Take from loose stock', '1 loose · Syn Drawer']
    assert 'donor' not in next_line(card)
    assert sources(card) == [(source, False), ('', True)]


def test_without_a_donor_the_page_has_nothing_of_it(coll, client):
    borrower, to_line = make_borrower(coll)
    store_loose(coll, to_line, 'Syn Drawer')

    card = card_of(coll, client, borrower, to_line)

    assert not card.select('.run-take, .bw-sources, [data-lend-note], [data-source-limit], [data-lend-name]')
    assert [words(n) for n in card.select('form[data-action=found] legend')] == ['Add to']


def test_a_set_name_with_a_bracket_is_escaped_on_the_page(coll, client):
    donor(coll)
    borrower, to_line = make_borrower(coll)
    coll.sql('UPDATE item SET name=? WHERE id=(SELECT item_id FROM copy WHERE id=?)', ('Syn <Cutter>', borrower))

    card = card_of(coll, client, borrower, to_line)

    assert not card.find('cutter')
    assert 'Syn <Cutter> · ' in card.select_one('.run-take b').get_text()
    assert card.select_one('input[name=source]')['data-title'].startswith('Syn <Cutter> · ')
    assert '<Cutter>' not in client.get(f'/workbench/part-picker?copy={borrower}&pick=1').text


def test_loose_stock_is_named_first_when_it_has_the_part(coll):
    source, _ = donor(coll, storage='Syn Shelf A2')
    borrower, to_line = make_borrower(coll)
    store_loose(coll, to_line, 'Syn Drawer')

    row = row_of(coll, borrower, to_line)

    assert [p['leaf'] for p in row['places']] == ['Syn Drawer']
    assert 'from_donor' not in row
    assert (row['loose'], row['donor_selected'], [d['copy_id'] for d in row['donors']]) == (1, None, [source])


def test_a_donor_is_named_without_loose_stock_and_the_larger_one_first(coll):
    small, _ = donor(coll, missing=10)
    large, _ = donor(coll, storage='Syn Shelf A2')
    borrower, to_line = make_borrower(coll)

    row = row_of(coll, borrower, to_line)

    assert [(d['copy_id'], d['have']) for d in row['donors']] == [(large, 12), (small, 2)]
    assert row['donor_selected'] == large
    assert row['from_donor'] == row['donors'][0]
    assert re.fullmatch(re.escape(set_name(coll, borrower)) + r' · Copy \d+', row['from_donor']['title'])
    assert row['from_donor']['storage'] == 'Syn Shelf A2'
    assert [p['leaf'] for p in row['places']] == ['Syn Shelf A2']


def test_without_a_donor_the_rows_are_as_before(coll):
    borrower, to_line = make_borrower(coll)
    store_loose(coll, to_line, 'Syn Drawer')

    rows = rows_of(coll, borrower)
    before = workbench.picker(coll.db, [borrower])
    places = workbench.picker_places(coll.db, before)
    for row in before:
        row['places'] = places.get((row['item_id'], row['color_id']), [])

    assert rows == before


def test_a_set_name_with_a_bracket_is_not_escaped_in_the_data(coll, client):
    donor(coll)
    borrower, to_line = make_borrower(coll)
    coll.sql('UPDATE item SET name=? WHERE id=(SELECT item_id FROM copy WHERE id=?)', ('Syn <Cutter>', borrower))

    row = row_of(coll, borrower, to_line)

    assert row['donors'][0]['name'] == 'Syn <Cutter>'
    assert row['donors'][0]['title'].startswith('Syn <Cutter> · ')
    response = client.get(f'/workbench/part-picker?copy={borrower}')
    assert response.status_code == 200 and '<Cutter>' not in response.text


def test_confirm_with_a_donor_lends_to_the_set_and_undo_restores(coll, client):
    source, line, borrower, to_line, token = setup(coll, client)
    before = state(coll)

    response = post(coll, client, token, line, 3, to_line=to_line, donor_copy_id=source, donor_have=12)

    assert response.status_code == 200, response.json
    title = workbench.copy_title(coll.db, source)
    assert response.json['message'] == f'3 × {part_name(coll, line)} added to {set_name(coll, borrower)}. Lent by {title}.'
    assert open_lendings(coll) == [(3, to_line)]
    assert missing_of(coll, to_line) == 0
    undo(client, token, response)
    assert state(coll) == before


def test_confirm_with_a_donor_lends_to_loose_stock_and_undo_takes_it_back(coll, client):
    source, line, _, to_line, token = setup(coll, client)
    before = loose_pieces(coll, line), missing_of(coll, to_line)

    response = post(coll, client, token, line, 4, 'loose', donor_copy_id=source, donor_have=12)

    assert response.status_code == 200, response.json
    assert ' added to loose stock. Lent by ' in response.json['message']
    assert open_lendings(coll) == [(4, None)]
    assert loose_pieces(coll, line) == before[0] + 4
    undo(client, token, response)
    assert open_lendings(coll) == []
    assert (loose_pieces(coll, line), missing_of(coll, to_line)) == before


def test_a_saved_find_is_told_as_saved_when_its_sentence_cannot_be_read(coll, client, monkeypatch):
    source, line, _, to_line, token = setup(coll, client)

    def gone(*_):
        raise sqlite3.OperationalError('disk I/O error')

    monkeypatch.setattr(workbench, 'found_sentence', gone)
    response = post(coll, client, token, line, 3, to_line=to_line, donor_copy_id=source, donor_have=12)

    assert response.status_code == 200 and response.json['message'] == 'Saved' and response.json['event_id']
    assert open_lendings(coll) == [(3, to_line)]


def test_pick_list_only_writes_no_lending(coll, client):
    source, line, _, to_line, token = setup(coll, client)

    response = post(coll, client, token, line, 3, 'list', donor_copy_id=source, donor_have=12)

    assert response.status_code == 200, response.json
    assert response.json['message'] == 'Saved'
    assert open_lendings(coll) == [] and missing_of(coll, to_line) == 3


def test_without_a_donor_the_save_is_as_before(coll, client):
    _, line, _, to_line, token = setup(coll, client)

    response = post(coll, client, token, line, 3, to_line=to_line)

    assert response.status_code == 200, response.json
    assert response.json['message'] == 'Saved'
    assert open_lendings(coll) == [] and missing_of(coll, to_line) == 0


def test_more_than_the_donor_has_is_refused(coll, client):
    source, line, _, _, token = setup(coll, client, missing=9)
    before, count = state(coll), events(coll)

    response = post(coll, client, token, line, 4, 'loose', donor_copy_id=source, donor_have=3)

    assert response.status_code == 400, response.json
    assert response.json['message'] == f'{workbench.copy_title(coll.db, source)} has only 3 of these parts.'
    assert (state(coll), events(coll)) == (before, count)


def test_a_stale_donor_says_how_many_are_left_and_writes_nothing(coll, client):
    source, line, _, to_line, token = setup(coll, client)
    title = workbench.copy_title(coll.db, source)
    for lent, left, sentence in ((10, 2, f'Not lent: only 2 of these parts are left in {title}.'),
                                 (2, 0, f'Not lent: these parts are no longer in {title}.')):
        lend(coll, line, lent, to_loose=True)
        before, count = state(coll), events(coll)

        response = post(coll, client, token, line, 3, to_line=to_line, donor_copy_id=source, donor_have=12)

        assert response.status_code == 409, response.json
        assert (response.json['left'], response.json['message']) == (left, sentence)
        assert (state(coll), events(coll)) == (before, count)


def test_a_changed_missing_count_keeps_its_sentence(coll, client):
    source, line, _, to_line, token = setup(coll, client)
    coll.sql('UPDATE copy_part SET missing=1 WHERE id=?', (to_line,))
    before, count = state(coll), events(coll)

    response = post(coll, client, token, line, 3, to_line=to_line, donor_copy_id=source, donor_have=12)

    assert response.status_code == 400, response.json
    assert response.json['message'] == CHANGED
    assert (state(coll), events(coll)) == (before, count)
