"""Issue #2005, part A: the barcode state on unresolved rows of Add's Paste, asked for with `resolve(..., barcode_states=True)`.

Invented replies only; the HTTP seam is `brickwork.core.sources.base.transport`. An autouse fixture fails any unexpected request."""
import json

import pytest

from brickwork.core import add
from brickwork.core.sources import base, brickset
from tests.app4 import app4, client, coll, csrf, pair, read  # noqa: F401
from tests.sources4 import keyed, unkeyed
from tests.test_add_barcode import (MSG_CHECK_DIGIT, MSG_DISABLED, MSG_LATER, MSG_NO_KEY, MSG_NONE, MSG_REFUSED, MSG_SEVERAL,
                                    MSG_UNREACHABLE, MSG_UNUSABLE, FakeBrickset, disable_brickset, gs1, set_entry,
                                    sets_reply, wrong)

SECRET = 'made-up-exception-text'
MSG_PAUSED = 'Brickset is paused: the daily budget is used up.'


@pytest.fixture(autouse=True)
def no_unexpected_http(monkeypatch):
    def fail(request):
        raise AssertionError(f'unexpected HTTP request: {request.full_url}')
    monkeypatch.setattr(base, 'transport', fail)


def review(db, text):
    return add.resolve(db, add.paste(text, 'set'), 'owned', barcode_states=True)


def answer_with(monkeypatch, answers=None, default=None):
    fake = FakeBrickset(answers, default)
    monkeypatch.setattr(base, 'transport', fake)
    return fake


def only_row(result):
    assert result['items'] == []
    (row,) = result['unresolved']
    return row


def named(number, name, variant=1, image=None, **codes):
    entry = {**set_entry(number, variant, **codes), 'name': name}
    if image is not None:
        entry['image'] = image
    return entry


def test_no_set_gives_none(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000101')
    answer_with(monkeypatch, {code: sets_reply()})
    assert only_row(review(coll.db, code)) == {'number': code, 'reason': MSG_NONE, 'barcode': {'state': 'none'}}


def test_several_lists_matching_sets_from_the_stored_reply(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000102')
    other = gs1('570000000103')
    reply = sets_reply(
        named('1000', 'Invented One', ean=code, image={'thumbnailURL': 'https://example.invalid/1.jpg', 'imageURL': 'https://example.invalid/big.jpg'}),
        named('2000', 'Invented Other', ean=other),
        named('3000', 'Invented Two', 2, upc=code, image={'imageURL': 'https://example.invalid/3.jpg'}),
        named('4000', 'Invented Bare'),
        named('5000', 'Invented Three', ean=code),
    )
    fake = answer_with(monkeypatch, {code: reply})
    expected = {'number': code, 'reason': MSG_SEVERAL, 'barcode': {'state': 'several', 'sets': [
        {'number': '1000-1', 'name': 'Invented One', 'image': None},
        {'number': '3000-2', 'name': 'Invented Two', 'image': None},
        {'number': '5000-1', 'name': 'Invented Three', 'image': None},
    ]}}
    assert only_row(review(coll.db, code)) == expected
    assert len(fake.requests) == 1
    assert only_row(review(coll.db, code)) == expected
    assert len(fake.requests) == 1


def test_several_by_match_count_leaves_out_sets_without_the_code(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000104')
    answer_with(monkeypatch, {code: sets_reply(named('1000', 'Invented One', ean=gs1('570000000105')), matches=7)})
    row = only_row(review(coll.db, code))
    assert row['reason'] == MSG_SEVERAL
    assert row['barcode'] == {'state': 'several', 'sets': []}


def test_wrong_check_digit_and_cut_off_code_give_check(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    bad = wrong(gs1('570000000106'))
    assert only_row(review(coll.db, bad)) == {'number': bad, 'reason': MSG_CHECK_DIGIT, 'barcode': {'state': 'check'}}
    short = gs1('570000000107')[:11]
    result = add.resolve(coll.db, [dict(kind='set', number=short, quantity=1, barcode=True)], 'owned', barcode_states=True)
    assert only_row(result) == {'number': short, 'reason': MSG_CHECK_DIGIT, 'barcode': {'state': 'check'}}


def test_no_key_and_disabled(coll, monkeypatch):
    code = gs1('570000000108')
    unkeyed(monkeypatch)
    assert only_row(review(coll.db, code)) == {'number': code, 'reason': MSG_NO_KEY, 'barcode': {'state': 'key'}}
    keyed(monkeypatch, 'brickset')
    disable_brickset(coll.db)
    assert only_row(review(coll.db, code)) == {'number': code, 'reason': MSG_DISABLED, 'barcode': {'state': 'off'}}


@pytest.mark.parametrize('reply, state, reason', [
    (OSError(SECRET), 'unreachable', MSG_UNREACHABLE),
    ({'status': 'error', 'message': f'Invalid API key {SECRET}'}, 'refused', MSG_REFUSED),
    ({'status': 'error', 'message': SECRET}, 'unreachable', MSG_UNUSABLE),
    ({'status': 'success', 'sets': SECRET}, 'unreachable', MSG_UNUSABLE),
])
def test_failed_lookups_never_expose_the_exception_text(coll, monkeypatch, reply, state, reason):
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000109')
    answer_with(monkeypatch, {code: reply})
    row = only_row(review(coll.db, code))
    assert row == {'number': code, 'reason': reason, 'barcode': {'state': state}}
    assert SECRET not in json.dumps(row)


def test_used_up_budget_gives_limit(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000110')
    answer_with(monkeypatch, {code: {'status': 'error', 'message': 'API limit exceeded'}})
    row = only_row(review(coll.db, code))
    assert row['reason'].startswith(MSG_PAUSED)
    assert row['barcode'] == {'state': 'limit'}


def test_invalid_budget_setting_gives_limit(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    monkeypatch.setenv('BW_BRICKSET_DAILY_BUDGET', 'many')
    row = only_row(review(coll.db, gs1('570000000111')))
    assert row['reason'] == 'The daily limit for Brickset is not valid · check BW_BRICKSET_DAILY_BUDGET, or use the set number'
    assert row['barcode'] == {'state': 'limit'}


def test_stop_after_a_source_failure_gives_later(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    first, second = gs1('570000000112'), gs1('570000000113')
    fake = answer_with(monkeypatch, {first: OSError(SECRET)})
    rows = review(coll.db, f'{first}\n{second}')['unresolved']
    assert rows[1] == {'number': second, 'reason': MSG_LATER, 'barcode': {'state': 'later'}}
    assert len(fake.requests) == 1


def test_lookup_budget_of_one_review_gives_later(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    codes = [gs1(f'57000004{i:04d}') for i in range(add.BARCODE_LOOKUPS + 1)]
    fake = answer_with(monkeypatch, default=sets_reply())
    rows = review(coll.db, '\n'.join(codes))['unresolved']
    assert [r['barcode'] for r in rows] == [{'state': 'none'}] * add.BARCODE_LOOKUPS + [{'state': 'later'}]
    assert rows[-1]['reason'] == MSG_LATER
    assert len(fake.requests) == add.BARCODE_LOOKUPS


def test_rows_that_are_not_barcode_failures_have_no_barcode_key(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    assert set(only_row(review(coll.db, 'not a line !'))) == {'number', 'reason'}


def test_without_barcode_states_the_row_is_unchanged(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000115')
    answer_with(monkeypatch, {code: sets_reply()})
    assert only_row(add.resolve(coll.db, add.paste(code, 'set'), 'owned')) == {'number': code, 'reason': MSG_NONE}


def test_stored_barcode_sets_is_empty_without_a_stored_reply(coll):
    assert brickset.stored_barcode_sets(coll.db, gs1('570000000114')) == []


@pytest.mark.parametrize('code', ['12345678901234'])
def test_barcode_like_digits_not_in_catalogue_give_check(coll, monkeypatch, code):
    keyed(monkeypatch, 'brickset')
    assert only_row(review(coll.db, code)) == {'number': code, 'reason': MSG_CHECK_DIGIT, 'barcode': {'state': 'check'}}


def test_catalogue_set_number_with_and_without_variant_gives_item_without_barcode(coll, monkeypatch):
    target = coll.item('sets', '1000-1')
    with_variant = review(coll.db, '1000-1')
    assert with_variant['unresolved'] == []
    assert [r['item_id'] for r in with_variant['items']] == [target]
    assert 'barcode' not in with_variant['items'][0]

    ambiguous = review(coll.db, '1000')
    assert ambiguous['items'] == []
    assert len(ambiguous['unresolved']) == 1
    assert 'barcode' not in ambiguous['unresolved'][0]

    real_find = add.items.find

    def find_unique(db, kind, number, limit=20, **kwargs):
        if kind == 'set' and number in ('1000', '1234567'):
            return [{'item_id': target, 'matched_by': 'born' if number == '1234567' else 'link'}]
        return real_find(db, kind, number, limit=limit, **kwargs)

    monkeypatch.setattr(add.items, 'find', find_unique)
    result = review(coll.db, '1000-1\n1000\n1234567')
    assert result['unresolved'] == []
    assert [r['item_id'] for r in result['items']] == [target, target, target]
    assert all('barcode' not in r for r in result['items'])


@pytest.mark.parametrize('code', [gs1('67340000011'), gs1('570000000116')])
def test_valid_twelve_and_thirteen_digit_codes_take_barcode_path(coll, monkeypatch, code):
    unkeyed(monkeypatch)
    assert only_row(review(coll.db, code)) == {'number': code, 'reason': MSG_NO_KEY, 'barcode': {'state': 'key'}}


def test_a_found_set_carries_its_theme_and_year_only_when_asked(coll):
    (row,) = review(coll.db, '1000-1')['items']
    assert (row['item_id'], row['theme'], row['year']) == (coll.item('sets', '1000-1'), 'Castle', 1990)
    (plain,) = add.resolve(coll.db, add.paste('1000-1', 'set'), 'owned')['items']
    assert 'theme' not in plain and 'year' not in plain


def test_the_sets_to_choose_from_show_the_catalogues_picture(coll, monkeypatch):
    """The page can only load the app's own pictures, never Brickset's address."""
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000104')
    answer_with(monkeypatch, {code: sets_reply(named('1000', 'Invented One', ean=code, image={'thumbnailURL': 'https://example.invalid/1.jpg'}),
                                               named('7999', 'Not in the catalogue', ean=code))})
    known = coll.item('sets', '1000-1')
    monkeypatch.setattr(add, 'decorate', lambda db, row: {**row, 'image': 'syn.jpg' if row['item_id'] == known else None})
    sets = only_row(review(coll.db, code))['barcode']['sets']
    assert [(s['number'], s['image']) for s in sets] == [('1000-1', 'syn.jpg'), ('7999-1', None)]


def test_one_odd_candidate_does_not_refuse_the_review(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000111')
    answer_with(monkeypatch, {code: sets_reply(named('1000', 'Invented One', ean=code), named('7999', 'Own number', ean=code))})
    identify = add._identify

    def picky(db, row):
        if row.get('number') == '7999-1':
            raise ValueError('This number belongs to your own set')
        return identify(db, row)

    monkeypatch.setattr(add, '_identify', picky)
    result = review(coll.db, code + '\n1000-1')
    assert [r['number'] for r in result['items']] == ['1000-1']
    assert [(s['number'], s['image']) for s in only_barcode(result)['sets']] == [('1000-1', None), ('7999-1', None)]


def test_a_linked_candidate_carries_the_catalogues_number(coll, monkeypatch):
    """Choose sends the number of the card: it must be the set that the card shows."""
    from brickwork.core.sources import brickset
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000112')
    answer_with(monkeypatch, {code: sets_reply(named('7998', 'Linked', ean=code), named('7999', 'Other', ean=code))})
    monkeypatch.setattr(brickset, 'linked_item', lambda db, number: coll.item('sets', '1000-1') if number == '7998-1' else None)
    assert [s['number'] for s in only_barcode(review(coll.db, code))['sets']] == ['1000-1', '7999-1']


def test_a_seven_digit_set_number_is_no_cut_off_barcode(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    assert review(coll.db, '5006744')['items'][0]['unknown'] is True
    assert only_row(review(coll.db, '50067441'))['barcode'] == {'state': 'check'}


def only_barcode(result):
    (row,) = result['unresolved']
    return row['barcode']


def test_two_conditions_of_one_set_are_saved_as_two_copies(coll):
    """The Scan page sends one row per condition; the second one is another copy."""
    item = coll.item('sets', '1000-1')
    proposal = add.resolve(coll.db, [dict(item_id=item, color_id=None, quantity=1, condition=c) for c in ('new', 'used')], 'owned')['items']
    edits = [{**row, 'condition': c, 'completeness': done, 'decision': d}
             for row, c, done, d in zip(proposal, ('new', 'used'), ('sealed', 'complete'), ('', 'another'))]
    add.confirm(coll.db, add.validate_edits(coll.db, proposal, edits, batch='scan'), batch='scan')
    saved = coll.db.execute('SELECT condition, completeness FROM main.copy WHERE item_id=? ORDER BY condition', (item,)).fetchall()
    assert [tuple(r) for r in saved] == [('new', 'sealed'), ('used', 'complete')]
