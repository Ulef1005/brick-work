"""#1299: values the plan did not check made every Apply of that plan fail (a TypeError, a binding error or an overflow).
Each is now a plan problem that names the field, and Apply of the rest of the file goes through. Invented data."""
from contextlib import closing
import json

import pytest

from brickwork.core import errors, own_export, own_import
from brickwork.core.connect import connect
from tests.app4 import app4, coll, make_pair, pair, read, world  # noqa: F401
from tests.test_own_import import _edit_jsonl, _fresh_db, _repack


NOTE = 'Note must be text'
CASES = [
    # (table, how the row is changed, the reason the plan gives)
    ('flag', {'kind': ['tag']}, 'Flag kind must be status, tag or owner'),
    ('flag', {'kind': {'k': 'tag'}}, 'Flag kind must be status, tag or owner'),
    ('storage', {'note': ['a']}, NOTE),
    ('lot', {'note': {'a': 1}}, NOTE),
    ('copy', {'note': {'text': 'x'}}, NOTE),
    ('storage', {'name': '\ud800'}, 'Name must be text'),
    ('wish', {'quantity': 2**63}, 'Quantity must be a whole number'),
    ('wish', {'note': ['a']}, NOTE),
    ('wishlist', {'note': '\ud800'}, NOTE),
    ('place', {'kind': ['Shop']}, 'This kind of place is not one this install knows'),
    ('storage', {'type': {'t': 'Box'}}, 'This storage type is not one this install knows'),
    ('wishlist', {'sort': 'first'}, 'Sort must be a whole number'),
    ('wishlist', {'sort': 10**20}, 'Sort must be a whole number'),
    ('wish', {'qty_filled_manual': '2'}, 'Filled by hand must be a whole number, zero or more'),
    ('wish', {'qty_filled_manual': -1}, 'Filled by hand must be a whole number, zero or more'),
    ('copy', {'part_missing': 'two'}, 'Missing and damaged on a line must be whole numbers'),
    ('copy', {'part_damaged': [1]}, 'Missing and damaged on a line must be whole numbers'),
    ('copy', {'flags': 1}, 'Flags must be a list'),
    ('wish', {'flags': 'tag'}, 'Flags must be a list'),
    ('storage', {'id': '\ud800'}, 'Row id must be text'),
]
APPENDED = ('storage', 'place', 'flag', 'lot', 'wishlist')          # one row of each, appended under a new id so it is new here


def _bad_file(content, table, change):
    def mutate(name, data):
        if name != f'data/{table}.jsonl':
            return data

        def edit(rows):
            if table in APPENDED:
                rows.append({**rows[0], 'id': 'bad-1299', 'name': 'Invented 1299', **change})
                return
            row = next(r for r in rows if not any(k.startswith('part_') for k in change) or (r.get('lines') or {}).get('parts'))
            row['id'] = 'bad-1299'
            for key, value in change.items():
                if key.startswith('part_'):
                    row['lines']['parts'][0][key[len('part_'):]] = value
                else:
                    row[key] = value
        return _edit_jsonl(data, edit)
    return _repack(content, mutate=mutate)


@pytest.mark.parametrize(('table', 'change', 'reason'), CASES, ids=[f'{t}-{next(iter(c))}-{i}' for i, (t, c, _r) in enumerate(CASES)])
def test_a_value_apply_cannot_write_is_a_plan_problem_and_the_rest_applies(coll, world, tmp_path, table, change, reason):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, _bad_file(content, table, change))
        bad_id = change.get('id', 'bad-1299')
        row = next(r for r in planned['rows'][table] if r.get('id') == bad_id)
        assert (row['status'], row['reason']) == ('unresolved', reason)
        own_import.apply(db, planned['id'], queue=False)            # before #1299: TypeError, binding error or OverflowError
        written = {r[0] for r in db.execute(f'SELECT id FROM main.{table}')}
        assert bad_id not in written
        assert written, 'the rest of the file applied'


FOUND = lambda ref: 1                                               # noqa: E731  every reference resolves
NOT_FOUND = lambda ref: None                                         # noqa: E731


@pytest.mark.parametrize('line', [{'missing': 'x'}, {'damaged': [2]}, {'missing': float('inf')}])
def test_a_matched_stock_part_line_count_apply_cannot_read_is_a_plan_problem(line):
    row = {'kind': 'minifigure', 'quantity': 1, 'lines': [{'item': {'key': 'x'}, 'color': {'key': 1}, **line}]}
    assert own_import._line_counts_problem('stock', row, FOUND, FOUND) == 'Missing and damaged on a line must be whole numbers'


def test_a_line_apply_does_not_match_keeps_its_counts_unread():
    # Apply counts an unmatched line without reading its counts, so the row is not refused for them (round 2, finding 4)
    stock = {'lines': [{'item': {'key': 'x'}, 'color': {'key': 999}, 'missing': '2 pieces'}]}
    copy = {'lines': {'figures': [{'item': {'key': 'f'}, 'missing': 'x'}], 'parts': [{'item': {'key': 'p'}, 'color': {'key': 1}, 'figure': {'key': 'f'}, 'damaged': 'x'}]}}
    assert own_import._line_counts_problem('stock', stock, FOUND, NOT_FOUND) is None
    assert own_import._line_counts_problem('copy', copy, lambda ref: None if ref.get('key') == 'f' else 1, FOUND) is None


def test_a_stock_line_with_an_unknown_figure_is_still_matched_and_checked():
    # round 3: Apply matches stock part lines on item and colour only, so the figure reference does not exempt them
    stock = {'lines': [{'item': {'key': 'x'}, 'color': {'key': 1}, 'figure': {'key': 'nope'}, 'missing': 'x'}]}
    finder = lambda ref: None if ref.get('key') == 'nope' else 1      # noqa: E731
    assert own_import._line_counts_problem('stock', stock, finder, FOUND) == 'Missing and damaged on a line must be whole numbers'


@pytest.mark.parametrize('member', ['manifest.json', 'data/copy.jsonl'])
def test_a_number_too_long_to_read_is_a_bad_file(coll, world, tmp_path, member):
    content = own_export.build(coll.db)['content']
    long_number = ('{"id": ' + '1' * 5000 + '}').encode()
    patched = _repack(content, mutate=lambda name, data: long_number if name == member else data, keep_counts=True)
    with closing(connect(_fresh_db(tmp_path))) as db:
        with pytest.raises(errors.ValidationFailed, match='This is not a Brick Work export file' if member == 'manifest.json' else 'line 1: not a JSON object'):
            own_import.plan(db, patched, store=False)


def test_a_minifigure_quantity_its_part_list_would_overflow_is_a_plan_problem():
    assert own_import._field_problem('stock', {'kind': 'minifigure', 'quantity': 2**62}) == 'Quantity is too large for a minifigure'
    assert own_import._field_problem('stock', {'kind': 'part', 'quantity': 2**62}) is None


def test_good_values_stay_accepted():
    assert own_import._field_problem('flag', {'kind': 'tag', 'note': None}) is None
    assert own_import._field_problem('place', {'kind': None}) is None
    assert own_import._field_problem('storage', {'type': 'Box', 'note': 'top shelf'}) is None
    assert own_import._field_problem('wishlist', {'sort': -3}) is None
    assert own_import._field_problem('wish', {'qty_filled_manual': 0}) is None
    assert own_import._line_counts_problem('copy', {'lines': {'figures': [{'missing': 1}], 'parts': [{'missing': None, 'damaged': 0}, 'odd']}}, FOUND, FOUND) is None
    assert own_import._line_counts_problem('stock', {'lines': [{'missing': '2', 'damaged': 2.0}, {'missing': True, 'damaged': ''}, {'missing': 2**70}]}, FOUND, FOUND) is None
    assert own_import._field_problem('stock', {'note': 5, 'flags': []}) is None
    assert own_import._field_problem('wish', {'note': True, 'qty_filled_manual': True}) is None   # values Apply wrote before #1299 stay accepted
    assert own_import._field_problem('flag', {'kind': True}) == 'Flag kind must be status, tag or owner'
    assert own_import._field_problem('stock', {'note': ['x']}) == 'Note must be text'


def test_a_stock_quantity_or_count_past_64_bits_is_a_plan_problem():
    row = {'kind': 'minifigure', 'quantity': 2**63, 'missing': 0}
    assert own_import._value_problem('stock', row) == 'Quantity must be a whole number'
    assert own_import._value_problem('stock', dict(row, quantity=1, damaged=2**64)) == 'Missing and damaged must be whole numbers'


def test_older_price_and_date_forms_plan_and_normalise_on_apply(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/copy.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.copy_a:
                        r['purchase_price'] = '+5'
                        r['purchase_currency'] = 'EUR'
                        r['current_value'] = '1_000'
                        r['current_value_currency'] = 'EUR'
                        r['purchase_date'] = '20240105'
                    elif r['id'] == world.copy_b:
                        r['purchase_price'] = '1e5'
                        r['purchase_currency'] = 'EUR'
                        r['current_value'] = '-0'
                        r['current_value_currency'] = 'EUR'
            return _edit_jsonl(data, edit)
        if name == 'data/lot.jsonl':
            return _edit_jsonl(data, lambda rows: rows.extend([
                {**rows[0], 'id': 'lot-plus', 'name': 'Plus Lot',
                 'purchase_price': '+5', 'purchase_currency': 'EUR', 'purchase_date': '20240105'},
                {**rows[0], 'id': 'lot-underscore', 'name': 'Underscore Lot',
                 'purchase_price': '1_000', 'purchase_currency': 'EUR'},
                {**rows[0], 'id': 'lot-sci', 'name': 'Sci Lot',
                 'purchase_price': '1e5', 'purchase_currency': 'EUR'},
                {**rows[0], 'id': 'lot-minus-zero', 'name': 'Minus Zero Lot',
                 'purchase_price': '-0', 'purchase_currency': 'EUR'},
            ]))
        return data

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched)
        assert planned['counts']['copy']['unresolved'] == 0
        assert planned['counts']['lot']['unresolved'] == 0
        applied = own_import.apply(db, planned['id'], queue=False)
        origin_map = json.loads(db.execute('SELECT new_value FROM main.event WHERE id=?', (applied['event_id'],)).fetchone()[0])['origin']
        copy_a = db.execute('SELECT purchase_price, current_value, purchase_date FROM main.copy WHERE id=?', (origin_map[world.copy_a],)).fetchone()
        assert (copy_a['purchase_price'], copy_a['current_value'], copy_a['purchase_date']) == ('5', '1000', '2024-01-05')
        copy_b = db.execute('SELECT purchase_price, current_value FROM main.copy WHERE id=?', (origin_map[world.copy_b],)).fetchone()
        assert (copy_b['purchase_price'], copy_b['current_value']) == ('100000', '0')
        for lot_id, expected_price, expected_date in (
            ('lot-plus', '5', '2024-01-05'),
            ('lot-underscore', '1000', None),
            ('lot-sci', '100000', None),
            ('lot-minus-zero', '0', None),
        ):
            lot_row = db.execute('SELECT purchase_price, purchase_date FROM main.lot WHERE id=?', (lot_id,)).fetchone()
            assert lot_row['purchase_price'] == expected_price
            if expected_date is not None:
                assert lot_row['purchase_date'] == expected_date


def test_older_price_and_date_forms_match_normalised_stored_values(coll, world):
    lot_id = coll.db.execute('SELECT id FROM main.lot WHERE archived_at IS NULL LIMIT 1').fetchone()[0]
    coll.sql("UPDATE lot SET purchase_price='5', purchase_currency='EUR', purchase_date='2024-01-05' WHERE id=?", (lot_id,))
    coll.sql("UPDATE copy SET purchase_price='5', purchase_currency='EUR', current_value='5', current_value_currency='EUR', purchase_date='2024-01-05' WHERE id=?", (world.copy_a,))
    coll.sql("UPDATE stock SET purchase_price='5', purchase_currency='EUR', purchase_date='2024-01-05' WHERE id=?", (world.stock_brick,))
    coll.sql("UPDATE wish SET max_price='5', max_price_currency='EUR', max_price_boxed='5', max_price_boxed_currency='EUR' WHERE id=?", (world.wish_part,))
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/lot.jsonl':
            return _edit_jsonl(data, lambda rows: [r.update({'purchase_price': '+5', 'purchase_date': '20240105'}) for r in rows if r['id'] == lot_id])
        if name == 'data/copy.jsonl':
            return _edit_jsonl(data, lambda rows: [r.update({'purchase_price': '+5', 'current_value': '+5', 'purchase_date': '20240105'}) for r in rows if r['id'] == world.copy_a])
        if name == 'data/stock.jsonl':
            return _edit_jsonl(data, lambda rows: [r.update({'purchase_price': '+5', 'purchase_date': '20240105'}) for r in rows if r['id'] == world.stock_brick])
        if name == 'data/wish.jsonl':
            return _edit_jsonl(data, lambda rows: [r.update({'max_price': '+5', 'max_price_boxed': '+5'}) for r in rows if r['id'] == world.wish_part])
        return data

    planned = own_import.plan(coll.db, _repack(content, mutate=mutate), store=False)
    for table, row_id in (('lot', lot_id), ('copy', world.copy_a), ('stock', world.stock_brick), ('wish', world.wish_part)):
        assert planned['counts'][table]['difference'] == 0
        row = next(r for r in planned['rows'][table] if r['id'] == row_id)
        assert row['status'] == 'here'


def test_differs_on_stored_out_of_bounds_price_does_not_raise():
    existing = {
        'name': 'Lot', 'note': None, 'storage_id': None, 'place_id': None,
        'purchase_date': None, 'purchase_price': '1e999999999', 'purchase_currency': 'EUR',
        'archived_at': None,
    }
    row = {
        'name': 'Lot', 'note': None, 'storage_id': None, 'place_id': None,
        'purchase_date': None, 'purchase_price': '5', 'purchase_currency': 'EUR',
    }
    assert own_import._differs('lot', row, existing, {}, {}) == ['purchase_price']


def test_money_problem_refuses_huge_exponent():
    assert own_import._money_problem('lot', {'purchase_price': '1E+999999999', 'purchase_currency': 'EUR'}) == 'Price must be zero or more'


def test_a_price_text_of_many_digits_is_refused_unparsed_and_a_zero_with_an_exponent_is_zero(monkeypatch):
    """#851: the length is checked before the text is parsed, with the usual message."""
    from brickwork.core import add, collection
    assert collection._price('0E+2') == '0' and collection._price('0E+12') == '0'

    def parsed(text):
        raise AssertionError('a long text was parsed')
    monkeypatch.setattr(collection, 'Decimal', parsed)
    monkeypatch.setattr(add, 'Decimal', parsed)
    with pytest.raises(ValueError, match='Enter a price of zero or more'):
        collection._price('x' * 41)
    with pytest.raises(ValueError, match='Invalid MAXPRICE'):
        add._max_price_text('1' * 41)
