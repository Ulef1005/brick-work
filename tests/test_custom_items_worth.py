"""#1878 (piece A): a copy of a custom set is worth the sum of its parts, its set page says it has no set price, and the wishlist export leaves it out."""
import csv
import io

from bs4 import BeautifulSoup
from flask import url_for
import pytest

from brickwork.core import build_scout, items, lending, valuation, wishlists
from brickwork.core.sources.base import now
from brickwork.store4 import copies, fetched
from brickwork.web import valuation_views
from tests.app4 import app4, client, coll, pair, world  # noqa: F401 (fixtures)
from tests.test_custom_items_import import NO_COLOUR, _create, _line, _link, _parts

REASON = 'Custom set, not in any catalogue'
NO_SET_PRICE = 'A custom set has no set price.'


@pytest.fixture
def bits(coll):  # noqa: F811
    """Three distinct (item, colour) pairs, with EUR prices of the region 'eu' the ones in use."""
    coll.setting('bricklink_region', 'eu')
    coll.setting('bricklink_currency', 'EUR')
    brick, plate = coll.item('parts', '3001'), coll.item('parts', '3023')
    return (brick, coll.colour('4')), (plate, coll.colour('15')), (plate, coll.colour('14'))


def custom(coll, *lines, number='MOC-100', condition='used'):  # noqa: F811
    """A custom set and its copy; each line is `((item, colour), quantity)` or `((item, colour), quantity, spare)`."""
    parts = _parts(*[_line(n, line[0], line[1], spare=len(line) > 2 and line[2]) for n, line in enumerate(lines)]) if lines else None
    made = _create(coll.db, number=number, parts=parts)
    coll.sql('UPDATE copy SET condition=? WHERE id=?', (condition, made['copy_id']))
    return made


def price(coll, pair_, value, **more):  # noqa: F811
    item, colour = pair_
    more = dict(dict(region='eu', currency='EUR', condition='used', observed=now().isoformat()), **more)
    coll.price(item, value, colour=colour, **more)


def rate(coll, currency, per_eur):  # noqa: F811
    coll.sql('INSERT OR REPLACE INTO exchange_rate(currency, per_eur, as_of, source) VALUES(?,?,?,?)', (currency, per_eur, '2026-10-20', 'manual'))


def one(coll, copy_id):  # noqa: F811
    return next(r for r in valuation.copies(coll.db) if r['id'] == copy_id)


def amount(row):
    return None if row['worth'] is None else str(row['worth']['amount'])


def table(coll):  # noqa: F811
    return list(csv.reader(io.StringIO(valuation.report_csv(coll.db))))[1:]


def test_the_worth_is_the_sum_of_quantity_times_price(coll, bits):  # noqa: F811
    brick, plate, _ = bits
    made = custom(coll, (brick, 4), (plate, 3))
    price(coll, brick, '2.50', observed='2026-10-09T08:00:00+00:00')
    price(coll, plate, '0.10', observed='2026-10-01T08:00:00+00:00')
    r = one(coll, made['copy_id'])
    assert (amount(r), r['worth_reason'], r['worth_source'], r['worth_date']) == ('10.30', None, 'parts', '2026-10-01')
    assert (r['worth_sales'], r['worth_price_source'], r['worth_discount_pct'], r['_deduction']) == (None, None, None, None)
    assert (r['worth_parts_priced'], r['worth_parts'], r['worth']['converted']) == (7, 7, False)


def test_a_listing_price_is_no_worth(coll, bits):  # noqa: F811
    brick, plate, _ = bits
    made = custom(coll, (brick, 4), (plate, 3))
    price(coll, brick, '2.00', guide='stock')
    r = one(coll, made['copy_id'])
    assert (r['worth'], r['worth_reason'], r['worth_parts_priced']) == (None, 'no_quote', 0)
    price(coll, plate, '1.00')
    r = one(coll, made['copy_id'])
    assert (amount(r), r['worth_parts_priced'], r['worth_parts']) == ('3.00', 3, 7)


def test_a_price_of_zero_is_no_price(coll, bits):  # noqa: F811
    brick, plate, _ = bits
    made = custom(coll, (brick, 4), (plate, 3))
    price(coll, brick, '0.00')
    price(coll, plate, '1.00')
    r = one(coll, made['copy_id'])
    assert (amount(r), r['worth_parts_priced'], r['worth_parts']) == ('3.00', 3, 7)


@pytest.mark.parametrize('source, mark', [('used', 'Age not recorded'), ('parts', '')])
def test_only_a_sum_of_parts_hides_an_age_that_is_not_recorded(source, mark):
    row = dict(worth=dict(amount=1, currency='EUR'), worth_source=source, worth_date=None)
    assert valuation_views._age(row) == mark


def test_missing_pieces_are_left_out_without_a_discount_and_a_damaged_piece_counts(coll, bits):  # noqa: F811
    brick, plate, _ = bits
    made = custom(coll, (brick, 4), (plate, 3), (brick, 9, True))
    price(coll, brick, '2.00')
    price(coll, plate, '1.00')
    coll.sql("INSERT OR REPLACE INTO setting(key,value) VALUES('incomplete_discount_pct','25')")
    coll.sql('UPDATE copy_part SET missing=1 WHERE copy_id=? AND item_id=? AND color_id=? AND is_spare=0', (made['copy_id'], *brick))
    coll.sql('UPDATE copy_part SET damaged=1 WHERE copy_id=? AND item_id=? AND color_id=?', (made['copy_id'], *plate))
    r = one(coll, made['copy_id'])
    assert (amount(r), r['worth_parts_priced'], r['worth_parts'], r['worth_discount_pct']) == ('9.00', 6, 6, None)      # no spare, no missing


def test_lent_pieces_are_left_out(coll, bits, monkeypatch):  # noqa: F811
    brick, plate, _ = bits
    made = custom(coll, (brick, 4), (plate, 3))
    price(coll, brick, '2.00')
    price(coll, plate, '1.00')
    monkeypatch.setattr(lending, 'lent_sql', lambda alias: f'(CASE WHEN {alias}.quantity=4 THEN 3 ELSE 0 END)')   # three of the four are lent
    r = one(coll, made['copy_id'])
    assert (amount(r), r['worth_parts_priced'], r['worth_parts']) == ('5.00', 4, 4)


@pytest.mark.parametrize('priced, unpriced, share', [(199, 1, 99), (1, 999, 1), (5, 0, 100)])
def test_the_share_counts_pieces(coll, bits, priced, unpriced, share):  # noqa: F811
    brick, plate, _ = bits
    made = custom(coll, (brick, priced), *([(plate, unpriced)] if unpriced else []))
    price(coll, brick, '1.00')
    r = one(coll, made['copy_id'])
    assert (r['worth_parts_priced'], r['worth_parts']) == (priced, priced + unpriced)
    assert valuation.parts_share(r) == f'Prices for {share} % of its parts'


def test_a_figure_counts_once_as_a_whole(coll, bits):  # noqa: F811
    brick = bits[0]
    figure = coll.item('minifigs', 'fig-000004')
    made = custom(coll, (brick, 1), ((figure, NO_COLOUR), 2))
    components = 'SELECT item_id, color_id FROM copy_part WHERE copy_id=? AND copy_figure_id IS NOT NULL'
    inner = [tuple(r) for r in coll.db.execute(components, (made['copy_id'],))]
    if not inner:       # the catalogue has no parts list for this figure: arrange one component
        [row] = coll.db.execute('SELECT id FROM copy_figure WHERE copy_id=? AND item_id=?', (made['copy_id'], figure)).fetchall()
        coll.sql('INSERT INTO copy_part(copy_id,copy_figure_id,item_id,color_id,is_spare,quantity) VALUES(?,?,?,?,?,?)',
                 (made['copy_id'], row['id'], coll.project(coll.item('parts', '3023')), coll.colour('15'), 0, 2))
        inner = [tuple(r) for r in coll.db.execute(components, (made['copy_id'],))]
    assert inner and brick not in inner
    for component in inner:
        price(coll, component, '100.00')
    price(coll, brick, '1.00')
    price(coll, (figure, None), '8.00')
    r = one(coll, made['copy_id'])
    assert (amount(r), r['worth_parts_priced'], r['worth_parts']) == ('17.00', 3, 3)


def test_each_copy_takes_the_quotes_of_its_condition(coll, bits):  # noqa: F811
    brick, _, _ = bits
    used = custom(coll, (brick, 2))
    new = custom(coll, (brick, 2), number='MOC-101', condition='new')
    price(coll, brick, '1.00')
    price(coll, brick, '3.00', condition='new')
    rows = {r['id']: amount(r) for r in valuation.copies(coll.db)}
    assert (rows[used['copy_id']], rows[new['copy_id']]) == ('2.00', '6.00')


def test_the_own_value_wins(coll, bits):  # noqa: F811
    brick, _, _ = bits
    made = custom(coll, (brick, 2))
    price(coll, brick, '1.00')
    coll.sql("UPDATE copy SET current_value='70.00', current_value_currency='EUR' WHERE id=?", (made['copy_id'],))
    r = one(coll, made['copy_id'])
    assert (amount(r), r['worth_source'], r['worth_parts_priced'], r['worth_parts']) == ('70.00', 'override', None, None)


def test_a_stale_quote_counts_and_is_marked(coll, bits):  # noqa: F811
    brick, _, _ = bits
    made = custom(coll, (brick, 2))
    coll.sql("INSERT OR REPLACE INTO source_freshness(source,kind,max_age_days) VALUES('bricklink','prices',30)")
    price(coll, brick, '1.00', observed='2026-01-01T00:00:00+00:00')
    r = one(coll, made['copy_id'])
    assert (amount(r), r['worth_stale']) == ('2.00', True)


def test_without_a_price_there_is_no_worth(coll, bits):  # noqa: F811
    brick, plate, _ = bits
    made = custom(coll, (brick, 2), (plate, 3))
    empty = custom(coll, number='MOC-101')
    for copy_id, pieces in ((made['copy_id'], 5), (empty['copy_id'], 0)):
        r = one(coll, copy_id)
        assert (r['worth'], r['worth_reason'], r['worth_source'], r['worth_date'], r['worth_stale']) == (None, 'no_quote', 'parts', None, False)
        assert (r['worth_parts_priced'], r['worth_parts'], valuation.parts_share(r)) == (0, pieces, None)
    for row in table(coll):
        assert (row[8], row[10]) == ('', '') and NO_SET_PRICE in row[13] and 'No sales' not in row[13]


def test_a_missing_rate_leaves_that_piece_unpriced(coll, bits, app4):  # noqa: F811
    brick, plate, _ = bits
    made = custom(coll, (brick, 2), (plate, 3))
    price(coll, plate, '10.00', currency='GBP')
    r = one(coll, made['copy_id'])
    assert (r['worth'], r['worth_reason'], r['worth_parts_priced'], r['worth_parts']) == (None, 'no_rate', 0, 5)
    assert table(coll)[0][10] == 'Sum of its parts'
    with app4.test_request_context():
        assert valuation_views.module(r, 'Set')['source']['text'] == 'Sum of its parts'
        assert valuation_views._row(valuation.report(coll.db)['rows'][0])['worth']['source'] == 'Sum of its parts'
    price(coll, brick, '2.00')
    r = one(coll, made['copy_id'])
    assert (amount(r), r['worth_reason'], r['worth_parts_priced'], r['worth_parts']) == ('4.00', None, 2, 5)


def test_two_currencies_are_added_and_every_presentation_takes_them(coll, bits, app4, client):  # noqa: F811
    brick, plate, _ = bits
    rate(coll, 'USD', '1.25')
    made = custom(coll, (brick, 2), (plate, 3))
    coll.sql("UPDATE copy SET purchase_price='10', purchase_currency='EUR' WHERE id=?", (made['copy_id'],))
    price(coll, brick, '2.00')
    price(coll, plate, '10.00', currency='USD')
    r = one(coll, made['copy_id'])
    assert (amount(r), r['worth']['converted'], r['worth']['original'], r['worth']['rate'], r['worth']['rate_as_of']) == (
        '28.00', True, None, None, '2026-10-20')
    assert valuation.valuation(coll.db)['copies'][0]['worth']['original'] is None
    assert valuation.report(coll.db)['header']['worth'] == '28.00'
    assert 'Value ' not in table(coll)[0][13]
    with app4.test_request_context():
        assert valuation_views.module(r, 'Set')['notes'] == []
        assert valuation_views._row(valuation.report(coll.db)['rows'][0])['worth']['small'] == ''
        assert valuation_views.paid_vs_value(coll.db)['state'] == 'few'
    assert client.get('/manage/insurance-report').status_code == 200
    assert client.get('/manage/insurance-report?print=1').status_code == 200


def test_the_number_of_queries_does_not_grow_with_the_custom_copies(coll, bits):  # noqa: F811
    brick, plate, _ = bits
    made = custom(coll, (brick, 2), (plate, 3))
    price(coll, brick, '1.00')

    def queries():
        seen = []
        coll.db.set_trace_callback(seen.append)
        try:
            valuation.copies(coll.db)
        finally:
            coll.db.set_trace_callback(None)
        return len([q for q in seen if q.lstrip().upper().startswith(('SELECT', 'WITH'))])
    few = queries()
    for _ in range(7):
        copies.create_copy(coll.db, made['item_id'], None, via='app')
    coll.sql("UPDATE copy SET condition='used'")
    assert len(valuation.copies(coll.db)) == 8 and queries() == few


def test_an_ordinary_set_has_the_same_row_beside_a_custom_one(coll, bits):  # noqa: F811
    brick, _, _ = bits
    coll.price(coll.item('sets', '1000-1'), '61.00', condition='used', sold=5)
    copy_id = coll.add_copy('1000-1', condition='used', completeness='complete', price='24', currency='EUR')
    before = one(coll, copy_id)
    custom(coll, (brick, 2))
    after = one(coll, copy_id)
    assert after == before and (after['worth_parts_priced'], after['worth_parts']) == (None, None)


def test_the_csv_names_the_source_and_the_share(coll, bits):  # noqa: F811
    brick, plate, _ = bits
    custom(coll, (brick, 17), (plate, 1))
    price(coll, brick, '1.00')
    [row] = table(coll)
    assert (row[8], row[10]) == ('17.00', 'Sum of its parts') and 'Prices for 94 % of its parts' in row[13]


def _page(client, path):  # noqa: F811
    response = client.get(path)
    assert response.status_code == 200
    return BeautifulSoup(response.data, 'html.parser')


def _text(node):
    return ' '.join(node.get_text(' ').split())


@pytest.mark.parametrize('key_missing', [False, True])
@pytest.mark.parametrize('all_priced', [False, True])
def test_the_set_page_of_a_custom_set(coll, bits, client, app4, monkeypatch, key_missing, all_priced):  # noqa: F811
    brick, plate, _ = bits
    monkeypatch.setitem(app4.jinja_env.globals, 'bw_key_missing', lambda source: key_missing)
    made = custom(coll, (brick, 17), (plate, 1))
    price(coll, brick, '1.00')
    if all_priced:
        price(coll, plate, '1.00')
    page = _page(client, f"/collection/item/{made['item_id']}?copy={made['copy_id']}")
    value, prices = page.select_one('[data-module=value]'), page.select_one('[data-module=prices]')
    share = 100 if all_priced else 94
    assert 'Sum of its parts' in _text(value) and f'Prices for {share} % of its parts' in _text(value)
    assert NO_SET_PRICE in _text(prices)
    assert not prices.select_one('[data-bc-partout]') and not prices.select_one('[data-bc-fetch-status]')
    for gone in ('Update price', 'Fetch part prices', 'Value of its parts', 'Not enough prices yet', 'No sales'):
        assert gone not in _text(prices)
    if key_missing:
        assert not prices.select_one('[data-needs-key]')
        coll.add_copy('1000-1', condition='used', completeness='complete')
        ordinary = _page(client, f"/collection/item/{coll.item('sets', '1000-1')}").select_one('[data-module=prices]')
        assert ordinary.select_one('[data-needs-key]')      # what `needs_key` prints, so its absence above means something


def test_the_set_page_of_a_custom_set_without_a_priced_piece(coll, bits, client):  # noqa: F811
    brick, plate, _ = bits
    made = custom(coll, (brick, 2), (plate, 3))
    value = _page(client, f"/collection/item/{made['item_id']}?copy={made['copy_id']}").select_one('[data-module=value]')
    worth = value.select('.bc-value-row')[1].select_one('.bc-value-figure')      # not the folded header, which has its own word
    assert _text(worth) == 'No worth yet' and 'no sales' not in _text(value)
    assert _text(value.select_one('.bc-value-source')) == NO_SET_PRICE


@pytest.mark.parametrize('stale', [False, True])
def test_the_set_page_marks_a_stale_quote_of_a_piece(coll, bits, client, stale):  # noqa: F811
    brick, _, _ = bits
    made = custom(coll, (brick, 2))
    coll.sql("INSERT OR REPLACE INTO source_freshness(source,kind,max_age_days) VALUES('bricklink','prices',30)")
    price(coll, brick, '1.00', **({'observed': '2026-01-01T00:00:00+00:00'} if stale else {}))
    value = _page(client, f"/collection/item/{made['item_id']}?copy={made['copy_id']}").select_one('[data-module=value]')
    assert [_text(mark) for mark in value.select('.bc-value-source em')] == (['stale'] if stale else [])


def test_the_set_page_without_a_copy_and_of_an_ordinary_set(coll, bits, client):  # noqa: F811
    brick, _, _ = bits
    made = custom(coll, (brick, 1))
    coll.sql("UPDATE copy SET archived_at='2026-12-01T00:00:00Z' WHERE id=?", (made['copy_id'],))
    prices = _page(client, f"/collection/item/{made['item_id']}").select_one('[data-module=prices]')
    assert NO_SET_PRICE in _text(prices) and 'No sales' not in _text(prices) and 'Update price' not in _text(prices)
    coll.add_copy('1000-1', condition='used', completeness='complete')
    ordinary = _page(client, f"/collection/item/{coll.item('sets', '1000-1')}").select_one('[data-module=prices]')
    assert 'Update price' in _text(ordinary) and NO_SET_PRICE not in _text(ordinary)


def _wished_custom(coll):  # noqa: F811
    made = _create(coll.db)
    coll.sql("UPDATE copy SET archived_at='2026-12-01T00:00:00Z' WHERE id=?", (made['copy_id'],))
    build_scout.wish_set(coll.db, made['item_id'])
    coll.db.commit()
    return dict(coll.db.execute('SELECT * FROM wish WHERE item_id=? AND archived_at IS NULL', (made['item_id'],)).fetchone())


def _wished_set(coll):  # noqa: F811
    """A wish for an ordinary set that both sites can name."""
    item = coll.project(coll.item('sets', '1000-1'))
    if items.labels(coll.db, {(item, None)})[item, None].bricklink is None:
        _link(coll.db, '1000-1', 'set', '1000-1')
    build_scout.wish_set(coll.db, item)
    coll.db.commit()


@pytest.mark.parametrize('format, kind', [('bricklink', 'parts'), ('rebrickable', 'parts'), ('rebrickable', 'sets')])
def test_the_export_leaves_a_custom_set_out_and_names_it(coll, format, kind):  # noqa: F811
    wish = _wished_custom(coll)
    _wished_set(coll)
    coll.add_wish(coll.item('parts', '3001'), kind='part', colour=coll.colour('4'))
    result = wishlists.export(coll.db, format=format, kind=kind)
    assert [o for o in result['summary']['omitted'] if o['id'] == wish['id']] == [dict(id=wish['id'], item_no='MOC-100', reason=REASON)]
    assert 'MOC-100' not in result['content']
    assert result['summary']['exported'] >= 1
    assert {'bricklink': '1000-1', 'rebrickable': '3001' if kind == 'parts' else '1000-1'}[format] in result['content']


def _notes(client, app4, list_id):  # noqa: F811
    with app4.test_request_context():
        url = url_for('web.bw_sync_bl_wanted', list=list_id)
    box = _page(client, url).select_one('[data-bl-wl-file]')
    return [_text(p) for p in box.select('p.sr-note')], _text(box)


def test_the_wanted_list_page_names_the_custom_set(coll, client, app4):  # noqa: F811
    wish = _wished_custom(coll)
    sentence = f'1 left out: MOC-100 ({REASON}).'
    notes, shown = _notes(client, app4, wish['wishlist_id'])
    assert sentence in notes and 'Nothing to put in a file for this choice' in shown
    plain = fetched.create_local_item(coll.db, kind='set', born_provider=None, born_namespace=None, born_key=None, name='Plain',
                                      kind_source='manual', events=None)
    coll.db.commit()
    build_scout.wish_set(coll.db, plain)
    coll.db.commit()
    notes, _ = _notes(client, app4, wish['wishlist_id'])
    assert sentence in notes and '1 left out: Plain (No BrickLink number).' in notes
