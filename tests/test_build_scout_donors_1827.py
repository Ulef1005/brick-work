"""Donor and disassembled copies on the Build Scout page (#1827): the switches, the numbers, the panel, Build it and Undo.

Real pages on a real test database (the rich fixture catalogue). The set is 1000-1 (six parts, two figures). Invented data, no network."""
import sqlite3

from bs4 import BeautifulSoup
import pytest

from brickwork.core import build_scout as B
from brickwork.core import workbench
from tests.app4 import app4, client, coll, csrf, pair, read, world  # noqa: F401 (fixtures)

PATH = '/workbench/build-scout'
ON = 'scan=1&min_percent=0&donors=1&disassembled=1'
GONE = '2026-11-01T00:00:00Z'


@pytest.fixture(autouse=True)
def _clear_scout_cache():
    B._SCOUTS.clear()
    yield
    B._SCOUTS.clear()


# ---------- helpers ----------

def soup(client, path):
    response = client.get(path)
    assert response.status_code == 200, response.get_data(as_text=True)[:300]
    return BeautifulSoup(response.get_data(as_text=True), 'html.parser')


def text(node):
    return ' '.join(node.get_text(' ', strip=True).split())


def lines_of(coll, cid):
    """The ids of the copy's own part lines (no spare, no figure part)."""
    return [r[0] for r in coll.db.execute('''SELECT id FROM copy_part WHERE copy_id=? AND is_spare=0 AND copy_figure_id IS NULL
                                             AND color_id IS NOT NULL AND retired_at IS NULL ORDER BY id''', (cid,))]


def copy_of(coll, state='parted_out', lines=None):
    """A copy of 1000-1 with the first `lines` of its own part lines checked and whole (None: all of them)."""
    cid = coll.add_copy('1000-1', build_state=state)
    coll.sql('UPDATE copy_part SET checked=0, missing=0, damaged=0 WHERE copy_id=?', (cid,))
    for line in lines_of(coll, cid)[:lines]:
        coll.sql('UPDATE copy_part SET checked=1 WHERE id=?', (line,))
    return cid


def one_line(coll, state, quantity):
    """A copy whose only checked line holds `quantity` pieces."""
    cid = copy_of(coll, state, lines=1)
    coll.sql('UPDATE copy_part SET quantity=? WHERE id=?', (quantity, lines_of(coll, cid)[0]))
    return cid


def one_loose_plate(coll, world):
    """Of the loose parts only one plate is left; the loose figure stays."""
    coll.sql("UPDATE stock SET archived_at=? WHERE kind='part'", (GONE,))
    coll.sql('UPDATE stock SET archived_at=NULL, quantity=1 WHERE id=?', (world.stock_plate,))


def amounts(panel):
    return [int(b.get_text()) for b in panel.select('.bs-where li b')]


def set_page(client, world, query=ON):
    return soup(client, f'{PATH}/{world.keep}?{query}').select_one('[data-bs-panel]')


def build(client, world, **data):
    token = csrf(client)
    body = dict(csrf_token=token, lots=[], storages=[], loose=False, damaged=False, **data)
    return client.post(f'{PATH}/{world.keep}/build', json=body), token


# ---------- switches off ----------

def test_without_a_switch_the_page_is_as_before_also_with_donors(client, coll, world):
    def parts(page):
        return (str(page.select_one('.bs-rows')), str(page.select_one('[data-bs-panel]')), str(page.select_one('.cap2')),
                page.select_one('#bw-build-scout')['data-sources'], str(page.select_one('.bs-pop-summary')))

    before = parts(soup(client, f'{PATH}?scan=1'))
    copy_of(coll)
    copy_of(coll, 'disassembled')
    page = soup(client, f'{PATH}?scan=1')

    assert parts(page) == before
    assert not page.select_one('input[name=donors]').has_attr('checked') and not page.select_one('input[name=disassembled]').has_attr('checked')
    assert 'donors' not in page.select_one('#bw-build-scout')['data-sources']


def test_without_a_switch_build_it_answers_as_before_and_lends_nothing(client, coll, world):
    copy_of(coll)
    response, _ = build(client, world)
    body = response.get_json()
    assert body['message'].startswith('Made a copy · 6 pieces and 1 figure moved out of loose stock') and 'made' not in body
    assert coll.db.execute('SELECT count(*) FROM copy_lending').fetchone()[0] == 0


# ---------- the numbers in Parts from ----------

def test_no_donor_or_disassembled_copy_says_so(client, coll, world):
    page = soup(client, PATH)
    assert 'No donor or disassembled copies yet.' in page.select_one('.bs-popbody').get_text()
    assert page.select_one('input[name=donors]') is None and page.select_one('.bs-unchecked') is None


def test_the_numbers_of_copies_and_parts_and_the_not_checked_line(client, coll, world):
    one_line(coll, 'parted_out', 3)
    one_line(coll, 'disassembled', 2)
    copy_of(coll, lines=0)
    page = soup(client, PATH)
    words = [text(s) for s in page.select('.bs-copy small')]
    assert words == ['1 copy · 3 parts available. Build it marks them as lent.',
                     '1 copy · 2 parts. Only counted: Build it does not take from them.']
    assert 'Copies, counted on top' in page.select_one('.bs-popbody').get_text()
    assert text(page.select_one('.bs-unchecked')) == '1 more copy is not checked and does not count.'

    copy_of(coll, 'disassembled', lines=0)
    assert text(soup(client, f'{PATH}?scan=1&donors=1').select_one('.bs-unchecked')) == '2 more copies are not checked and do not count.'


def test_a_chosen_switch_stays_when_no_copy_is_left(client, coll, world):
    page = soup(client, f'{PATH}?scan=1&donors=1')
    assert page.select_one('input[name=donors]').has_attr('checked') and not page.select_one('input[name=disassembled]').has_attr('checked')
    assert text(page.select('.bs-copy small')[0]).startswith('0 copies · 0 parts available.')


# ---------- the address ----------

def test_every_link_keeps_the_switches(client, coll, world):
    copy_of(coll)
    copy_of(coll, 'disassembled')
    coll.sql('UPDATE stock SET archived_at=? WHERE id=?', (GONE, world.stock_plate))
    page = soup(client, f'{PATH}?{ON}')
    links = [a['href'] for a in page.select('a.bs-row')] + [a['data-select'] for a in page.select('a.bs-row')]
    links += [a['href'] for a in page.select('a[href*="missing.xml"]')]
    own = soup(client, f'{PATH}/{world.keep}?{ON}')
    links.append(own.select_one('.crumb a')['href'])

    assert links and all('donors=1' in link and 'disassembled=1' in link for link in links)
    assert text(page.select_one('.bs-pop-summary')) == 'All loose stock + copies'
    assert page.select_one('input[name=donors]').has_attr('checked') and page.select_one('input[name=disassembled]').has_attr('checked')


def test_the_bare_address_starts_no_scan(client, coll, world, monkeypatch):
    copy_of(coll)
    monkeypatch.setattr(B, 'scout', lambda *a, **k: pytest.fail('opening Build Scout ran a scan'))
    monkeypatch.setattr(B, 'scout_for', lambda *a, **k: pytest.fail('opening Build Scout built the index'))
    assert soup(client, PATH).select_one('.bs-start')


def test_the_result_head_and_the_rows_name_the_copies(client, coll, world):
    one_loose_plate(coll, world)
    one_line(coll, 'parted_out', 1)
    page = soup(client, f'{PATH}?scan=1&min_percent=0&donors=1')
    assert '1 loose and 1 donor pieces counted' in page.select_one('.cap2').get_text()
    assert any('from donors' in s.get_text() for s in page.select('.bs-from'))
    assert not any('disassembled' in s.get_text() for s in page.select('.bs-from'))


# ---------- the panel and Build it ----------

def test_the_panel_adds_up_and_the_donor_amounts_are_what_build_it_lends(client, coll, world):
    one_loose_plate(coll, world)
    donor = copy_of(coll, lines=1)
    copy_of(coll, 'disassembled')
    panel = set_page(client, world)
    loose, lent, apart = amounts(panel)
    title = workbench.copy_title(coll.db, donor)

    assert loose == 1 and lent > 0 and apart > 0 and loose + lent + apart == 6
    assert '6 of 6' in panel.select_one('.bs-count').get_text()
    words = text(panel.select_one('.bs-plan'))
    assert f'of {title} as lent to the new copy' in words and f'The copy starts with {loose + lent} of 6 parts' in words
    assert words.endswith('there. You can undo it in one step.')

    response, _ = build(client, world, donors=True)
    body = response.get_json()
    assert response.status_code == 200, body
    assert body['made'].startswith('Syn Castle Keep, Copy ') and body['made'].endswith(' is made.')
    assert body['message'] == f'1 part and 1 figure from loose stock, {lent} lent by {title}.'
    assert coll.db.execute('SELECT sum(quantity) FROM copy_lending').fetchone()[0] == lent


def test_one_undo_takes_back_the_whole_build(client, coll, world):
    one_loose_plate(coll, world)
    copy_of(coll, lines=1)

    def snapshot(new=''):
        queries = ('SELECT * FROM stock ORDER BY id', 'SELECT * FROM copy_lending ORDER BY id',
                   'SELECT * FROM copy WHERE id!=? ORDER BY id', 'SELECT * FROM copy_part WHERE copy_id!=? ORDER BY id',
                   'SELECT * FROM stock_transfer WHERE copy_id!=? ORDER BY id')
        return [[tuple(r) for r in coll.db.execute(q, (new,) if '?' in q else ())] for q in queries]

    before = snapshot()
    response, token = build(client, world, donors=True)
    body = response.get_json()
    new = body['url'].split('copy=')[1]
    undone = client.post(f'{PATH}/undo', json=dict(csrf_token=token, event_id=body['event_id']))

    assert undone.status_code == 200
    assert snapshot(new) == before
    assert coll.db.execute('SELECT archived_at FROM copy WHERE id=?', (new,)).fetchone()[0] is not None


def test_a_built_copy_is_told_as_made_when_its_lenders_cannot_be_read(client, coll, world, monkeypatch):
    one_loose_plate(coll, world)
    copy_of(coll, lines=1)

    def gone(*_):
        raise sqlite3.OperationalError('disk I/O error')

    monkeypatch.setattr(B, 'lent_to', gone)
    response, _ = build(client, world, donors=True)

    assert response.status_code == 200
    assert response.get_json()['message'].startswith('Made a copy · ') and response.get_json()['event_id']


def test_only_disassembled_parts_leave_build_it_off(client, coll, world):
    coll.sql("UPDATE stock SET archived_at=? WHERE kind IN ('part','minifigure')", (GONE,))
    copy_of(coll, 'disassembled')
    panel = set_page(client, world)

    assert panel.select_one('[data-bs-build]').has_attr('disabled')
    assert 'Only disassembled copies have parts this set needs.' in panel.select_one('.bs-plan').get_text()
    response, _ = build(client, world, donors=True, disassembled=True)
    assert response.status_code == 400


def test_a_donor_that_is_short_by_then_saves_nothing(client, coll, world, monkeypatch):
    one_loose_plate(coll, world)
    donor = copy_of(coll, lines=1)
    line = lines_of(coll, donor)[0]
    monkeypatch.setattr(B, 'plan_lends', lambda db, set_item_id, rows, takes: [(line, 99)])
    response, _ = build(client, world, donors=True)

    assert response.status_code == 400
    assert response.get_json()['message'] == 'Nothing was saved · the stock may have changed. Review and try again.'
    assert coll.db.execute('SELECT count(*) FROM copy_lending').fetchone()[0] == 0


def test_a_name_with_markup_stays_text(client, coll, world, monkeypatch):
    one_loose_plate(coll, world)
    copy_of(coll, lines=1)
    monkeypatch.setattr(workbench, 'copy_titles', lambda db, copy_ids: {copy_id: '<i>Set · Copy 1' for copy_id in copy_ids})
    response = client.get(f'{PATH}/{world.keep}?{ON}')
    html = response.get_data(as_text=True)

    assert '&lt;i&gt;Set' in html and '<i>Set' not in html
    built, _ = build(client, world, donors=True)
    body = built.get_json()                                   # JSON, which the script puts on the page with textContent
    assert body['made'] == '<i>Set, Copy 1 is made.' and 'lent by <i>Set · Copy 1.' in body['message']
