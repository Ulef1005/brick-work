"""Issue #8 (slice 1, #2003): pasted EAN and UPC barcodes in Add's Paste.

Invented replies only; the HTTP seam is `brickwork.core.sources.base.transport`. An autouse fixture fails any unexpected request."""
from datetime import timedelta
import json
import logging
import sqlite3
from urllib.parse import parse_qs

import pytest

from brickwork.core import add
from brickwork.core.sources import base, brickset
from brickwork.store4 import connect
from tests.app4 import app4, client, coll, csrf, pair, read  # noqa: F401
from tests.sources4 import keyed, unkeyed

KEY = 'synthetic-bw_brickset_api_key'
MSG_CHECK_DIGIT = 'The check digit is wrong · check the barcode'
MSG_NONE = 'Brickset knows no set with this barcode · use the set number'
MSG_SEVERAL = 'Brickset names several sets for this barcode · use the set number'
MSG_NO_KEY = 'A barcode needs a Brickset key · add one in Tools & Admin, or use the set number'
MSG_DISABLED = 'Brickset is turned off · use the set number'
MSG_REFUSED = 'Brickset refused the key · check it in Tools & Admin'
MSG_UNUSABLE = 'Brickset gave no usable answer · review again, or use the set number'
MSG_LATER = 'Not looked up yet · review again'
MSG_UNREACHABLE = 'Brickset did not answer · review again, or use the set number'
MSG_TIMEOUT = 'Brickset did not answer · timeout · review again, or use the set number'
MSG_LOCAL = 'The barcode could not be looked up because of an error on this server · review again, or use the set number'


def gs1(prefix):
    """Append a GS1 check digit to an 11- or 12-digit prefix (the test's own helper, not the app's)."""
    padded = prefix.zfill(12)
    total = sum(int(digit) * (1 if index % 2 == 0 else 3) for index, digit in enumerate(padded))
    return prefix + str((10 - total % 10) % 10)


def wrong(code):
    """The same digits with the last (check) digit changed."""
    return code[:-1] + str((int(code[-1]) + 1) % 10)


def set_entry(number, variant=1, *, ean=None, upc=None):
    codes = {}
    if ean is not None:
        codes['EAN'] = ean
    if upc is not None:
        codes['UPC'] = upc
    return {'number': number, 'numberVariant': variant, 'barcode': codes}


def sets_reply(*entries, matches=None):
    reply = {'status': 'success', 'sets': list(entries)}
    reply['matches'] = len(entries) if matches is None else matches
    return reply


class FakeBrickset:
    """Fake Brickset transport answering by the `query` value in the POST form body."""

    def __init__(self, answers=None, default=None):
        self.answers = dict(answers or {})
        self.default = default
        self.requests = []
        self.params = []
        self.queries = []

    def __call__(self, request):
        self.requests.append(request)
        form = parse_qs(request.data.decode('utf-8'))
        body = json.loads(form['params'][0])
        self.params.append(body)
        query = body.get('query')
        self.queries.append(query)
        answer = self.answers.get(query, self.default)
        if answer is None:
            raise AssertionError(f'unexpected Brickset query: {query}')
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple):
            status, payload = answer
            reply = base.Reply(payload if isinstance(payload, str) else json.dumps(payload))
            reply.status = status
            return reply
        return answer if isinstance(answer, str) else json.dumps(answer)


def review(db, text, where='owned'):
    return add.resolve(db, add.paste(text, 'set'), where)


def disable_brickset(db):
    updated = db.execute("UPDATE main.source SET enabled=0 WHERE id='brickset'").rowcount
    if updated == 0:
        db.execute("INSERT INTO main.source(id, enabled) VALUES('brickset', 0)")
    db.commit()


def move_back(db, days):
    when = base.stamp(base.now() - timedelta(days=days))
    db.execute("UPDATE main.source_record SET fetched_at=? WHERE source='brickset' AND kind='getSets'", (when,))
    db.commit()


def table_counts(db):
    return {table: db.execute(f'SELECT count(*) FROM main.{table}').fetchone()[0] for table in ('item', 'copy', 'event')}


@pytest.fixture(autouse=True)
def no_unexpected_http(monkeypatch):
    def fail(request):
        raise AssertionError(f'unexpected HTTP request: {request.full_url}')
    monkeypatch.setattr(base, 'transport', fail)


def test_ean_and_both_upc_forms_resolve_and_share_one_stored_answer(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    ean = gs1('570000000001')
    upc = gs1('67340000001')
    upc_zero = '0' + upc
    fake = FakeBrickset({
        ean: sets_reply(set_entry('1000', ean=ean)),
        upc: sets_reply(set_entry('1000', upc=upc)),
    })
    monkeypatch.setattr(base, 'transport', fake)

    target = coll.item('sets', '1000-1')
    ean_result = review(coll.db, f'{ean} x2')
    assert ean_result['unresolved'] == []
    assert [(r['item_id'], r['quantity']) for r in ean_result['items']] == [(target, 2)]
    assert fake.params[0] == {'query': ean, 'pageSize': 5}

    upc_result = review(coll.db, f'{upc}\n{upc_zero} x2')
    assert upc_result['unresolved'] == []
    assert [(r['item_id'], r['quantity']) for r in upc_result['items']] == [(target, 1), (target, 2)]
    assert fake.params[1] == {'query': upc, 'pageSize': 5}
    assert len(fake.requests) == 2


def test_repeated_and_cached_barcodes_and_recheck_window(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    known = gs1('570000000002')
    unknown = gs1('570000000003')
    fake = FakeBrickset({
        known: sets_reply(set_entry('1000', ean=known)),
        unknown: [sets_reply(), sets_reply(set_entry('1000', ean=unknown))],
    })
    monkeypatch.setattr(base, 'transport', fake)

    target = coll.item('sets', '1000-1')
    first = review(coll.db, f'{known}\n{known}')
    assert [r['item_id'] for r in first['items']] == [target, target]
    assert len(fake.requests) == 1

    # Second review and a match stored for 400 days make no extra call.
    assert [r['item_id'] for r in review(coll.db, known)['items']] == [target]
    move_back(coll.db, 400)
    assert [r['item_id'] for r in review(coll.db, known)['items']] == [target]
    assert len(fake.requests) == 1

    # An unknown barcode is asked once within a review, across reviews and at 27 days, then asked again after 28 days.
    miss = review(coll.db, f'{unknown}\n{unknown}')
    assert miss['items'] == []
    assert [r['reason'] for r in miss['unresolved']] == [MSG_NONE, MSG_NONE]
    assert len(fake.requests) == 2
    assert [r['reason'] for r in review(coll.db, unknown)['unresolved']] == [MSG_NONE]
    assert len(fake.requests) == 2

    move_back(coll.db, 27)
    assert [r['reason'] for r in review(coll.db, unknown)['unresolved']] == [MSG_NONE]
    assert len(fake.requests) == 2

    move_back(coll.db, 29)
    found = review(coll.db, unknown)
    assert found['unresolved'] == []
    assert [r['item_id'] for r in found['items']] == [target]
    assert len(fake.requests) == 3


def test_stored_match_works_without_key_and_when_disabled(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    ean = gs1('570000000004')
    fake = FakeBrickset({ean: sets_reply(set_entry('1000', ean=ean))})
    monkeypatch.setattr(base, 'transport', fake)
    assert len(review(coll.db, ean)['items']) == 1
    assert len(fake.requests) == 1

    unkeyed(monkeypatch)
    disable_brickset(coll.db)

    def fail(request):
        raise AssertionError('stored match must not send a request')
    monkeypatch.setattr(base, 'transport', fail)
    result = review(coll.db, ean)
    assert result['unresolved'] == []
    assert result['items'][0]['item_id'] == coll.item('sets', '1000-1')


def test_differing_ean_and_upc_is_stored_as_no_match(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000005')
    other_ean = gs1('570000000006')
    other_upc = gs1('67340000002')
    fake = FakeBrickset({code: sets_reply(set_entry('1000', ean=other_ean, upc=other_upc))})
    monkeypatch.setattr(base, 'transport', fake)

    first = review(coll.db, code)
    assert first['items'] == []
    assert first['unresolved'] == [{'number': code, 'reason': MSG_NONE}]
    row = coll.db.execute("SELECT status FROM main.source_record WHERE source='brickset' AND kind='getSets'").fetchone()
    assert row[0] == 'success'

    second = review(coll.db, code)
    assert second['unresolved'] == [{'number': code, 'reason': MSG_NONE}]
    assert len(fake.requests) == 1


def test_more_matches_or_two_sets_gives_several(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    more = gs1('570000000007')
    two = gs1('570000000008')
    fake = FakeBrickset({
        more: sets_reply(set_entry('1000', ean=more), matches=2),
        two: sets_reply(set_entry('1000', 1, ean=two), set_entry('1000', 2, ean=two)),
    })
    monkeypatch.setattr(base, 'transport', fake)

    result = review(coll.db, f'{more}\n{two}')
    assert result['items'] == []
    assert result['unresolved'] == [
        {'number': more, 'reason': MSG_SEVERAL},
        {'number': two, 'reason': MSG_SEVERAL},
    ]


def test_failure_messages_keep_normal_lines_and_original_number(coll, monkeypatch):
    target = coll.item('sets', '1000-1')
    upc_zero = '0' + gs1('67340000003')
    bad_check = wrong(upc_zero)
    none_code = gs1('570000000010')
    several_code = gs1('570000000011')
    refused_code = gs1('570000000012')
    malformed_code = gs1('570000000013')
    os_code = gs1('570000000014')
    timeout_code = gs1('570000000015')
    no_key_code = gs1('570000000016')
    disabled_code = gs1('570000000017')

    # Wrong check digit makes no request and keeps the typed number.
    keyed(monkeypatch, 'brickset')
    result = review(coll.db, f'{bad_check}\n1000-1')
    assert [r['item_id'] for r in result['items']] == [target]
    assert result['unresolved'] == [{'number': bad_check, 'reason': MSG_CHECK_DIGIT}]

    # No key.
    unkeyed(monkeypatch)
    result = review(coll.db, f'{no_key_code}\n1000-1')
    assert [r['item_id'] for r in result['items']] == [target]
    assert result['unresolved'] == [{'number': no_key_code, 'reason': MSG_NO_KEY}]

    # Disabled.
    keyed(monkeypatch, 'brickset')
    disable_brickset(coll.db)
    result = review(coll.db, f'{disabled_code}\n1000-1')
    assert [r['item_id'] for r in result['items']] == [target]
    assert result['unresolved'] == [{'number': disabled_code, 'reason': MSG_DISABLED}]
    coll.sql("UPDATE main.source SET enabled=1 WHERE id='brickset'")

    cases = [
        (none_code, sets_reply(), MSG_NONE),
        (several_code, sets_reply(set_entry('1000', ean=several_code), matches=3), MSG_SEVERAL),
        (refused_code, {'status': 'error', 'message': 'Invalid API key'}, MSG_REFUSED),
        (malformed_code, {'status': 'success', 'sets': 'not-a-list'}, MSG_UNUSABLE),
        (os_code, OSError('network down'), MSG_UNREACHABLE),
        (timeout_code, TimeoutError('timed out'), MSG_TIMEOUT),
    ]
    for code, reply, expected in cases:
        fake = FakeBrickset({code: reply})
        monkeypatch.setattr(base, 'transport', fake)
        result = review(coll.db, f'{code}\n1000-1')
        assert [r['item_id'] for r in result['items']] == [target]
        assert result['unresolved'] == [{'number': code, 'reason': expected}]


def test_budget_limits_report_paused_for_every_remaining_line(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    first = gs1('570000000018')
    second = gs1('570000000019')
    third = gs1('570000000020')
    target = coll.item('sets', '1000-1')

    # Local daily budget of 1.
    monkeypatch.setenv('BW_BRICKSET_DAILY_BUDGET', '1')
    fake = FakeBrickset({first: sets_reply(set_entry('1000', ean=first))})
    monkeypatch.setattr(base, 'transport', fake)
    local = review(coll.db, f'{first}\n{second}\n{third}\n1000-1')
    assert [r['item_id'] for r in local['items']] == [target, target]
    assert len(fake.requests) == 1
    assert [r['number'] for r in local['unresolved']] == [second, third]
    assert all(r['reason'].startswith('Brickset is paused: the daily budget is used up.') for r in local['unresolved'])

    # Remote "API limit exceeded" blocks the source for the rest of the review without another request.
    monkeypatch.setenv('BW_BRICKSET_DAILY_BUDGET', '100')
    coll.sql("DELETE FROM main.source_budget WHERE source='brickset'")
    fourth = gs1('570000000021')
    fifth = gs1('570000000022')
    remote_fake = FakeBrickset({fourth: {'status': 'error', 'message': 'API limit exceeded'}})
    monkeypatch.setattr(base, 'transport', remote_fake)
    remote = review(coll.db, f'{fourth}\n{fifth}\n1000-1')
    assert [r['item_id'] for r in remote['items']] == [target]
    assert len(remote_fake.requests) == 1
    assert [r['number'] for r in remote['unresolved']] == [fourth, fifth]
    assert all(r['reason'].startswith('Brickset is paused: the daily budget is used up.') for r in remote['unresolved'])


def test_malformed_reply_is_failed_and_asked_again(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000023')
    fake = FakeBrickset({
        code: [
            {'status': 'success', 'sets': [{'number': '1000', 'numberVariant': 1, 'barcode': ['bad']}]},
            sets_reply(set_entry('1000', ean=code)),
        ],
    })
    monkeypatch.setattr(base, 'transport', fake)

    first = review(coll.db, code)
    assert first['unresolved'] == [{'number': code, 'reason': MSG_UNUSABLE}]
    status = coll.db.execute("SELECT status FROM main.source_record WHERE source='brickset' AND kind='getSets'").fetchone()[0]
    assert status == 'failed'

    second = review(coll.db, code)
    assert second['unresolved'] == []
    assert second['items'][0]['item_id'] == coll.item('sets', '1000-1')
    assert len(fake.requests) == 2


def test_set_missing_from_catalogue_gives_unknown_row_with_offers(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000024')
    fake = FakeBrickset({code: sets_reply(set_entry('9999', 1, ean=code))})
    monkeypatch.setattr(base, 'transport', fake)

    result = review(coll.db, code)
    assert result['unresolved'] == []
    (row,) = result['items']
    assert row['unknown'] is True
    assert row['item_id'] is None
    assert row['number'] == '9999-1'
    assert row['offers']['unidentified'] is True


def test_known_twelve_digit_catalogue_number_makes_no_call_even_with_wrong_check_digit(coll, monkeypatch):
    bad_twelve = wrong(gs1('67340000004'))
    target = coll.item('sets', '1000-1')
    real_find = add.items.find

    def find_with_long(db, kind, number, limit=20, **kwargs):
        if kind == 'set' and number == bad_twelve:
            return [{'item_id': target, 'matched_by': 'born'}]
        return real_find(db, kind, number, limit=limit, **kwargs)

    monkeypatch.setattr(add.items, 'find', find_with_long)
    result = review(coll.db, bad_twelve)
    assert result['unresolved'] == []
    assert result['items'][0]['item_id'] == target


def test_other_kinds_and_file_imports_are_not_marked_and_make_no_call(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    fake = FakeBrickset(default=sets_reply())
    monkeypatch.setattr(base, 'transport', fake)
    ean = gs1('570000000025')
    assert 'barcode' not in add.paste('1000-1', 'set')[0]
    for kind in ('part', 'minifigure', 'instructions', 'box', 'gear', 'book', 'catalog'):
        rows = add.paste(ean, kind)
        assert 'barcode' not in rows[0]
        add.resolve(coll.db, rows, 'owned')

    csv_rows = add.file_rows(f'set_num,quantity\n{ean},1\n'.encode('utf-8'), 'sets.csv', 'set', 'owned')
    assert 'barcode' not in csv_rows[0]
    add.resolve(coll.db, csv_rows, 'owned')

    xml_data = f'<INVENTORY><ITEM><ITEMTYPE>S</ITEMTYPE><ITEMID>{ean}</ITEMID><QTY>1</QTY></ITEM></INVENTORY>'.encode('utf-8')
    xml_rows = add.file_rows(xml_data, 'sets.xml', 'set', 'owned')
    assert 'barcode' not in xml_rows[0]
    add.resolve(coll.db, xml_rows, 'owned')
    assert fake.requests == []

    # The same key and fake do answer a set line, so the empty list above means something.
    review(coll.db, ean)
    assert fake.queries == [ean]


def test_twenty_five_unknown_codes_cap_and_stored_answers_do_not_count(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    stored_codes = [gs1(f'57000001{i:04d}') for i in range(3)]
    codes = [gs1(f'57000002{i:04d}') for i in range(25)]
    answers = {code: sets_reply(set_entry('1000', ean=code)) for code in stored_codes}
    answers.update({code: sets_reply() for code in codes})
    fake = FakeBrickset(answers)
    monkeypatch.setattr(base, 'transport', fake)

    # Pre-store 3 matched answers.
    assert len(review(coll.db, '\n'.join(stored_codes))['items']) == 3
    assert len(fake.requests) == 3

    # 3 stored + 25 unknown: 20 new calls, 5 deferred; stored answers do not count towards the 20.
    first = review(coll.db, '\n'.join(stored_codes + codes))
    assert len(first['items']) == 3
    assert len(fake.requests) == 23
    reasons = [r['reason'] for r in first['unresolved']]
    assert reasons.count(MSG_NONE) == 20
    assert reasons.count(MSG_LATER) == 5

    second = review(coll.db, '\n'.join(codes))
    assert len(fake.requests) == 28
    assert [r['reason'] for r in second['unresolved']] == [MSG_NONE] * 25


def test_unreachable_stops_further_requests_but_stored_barcode_still_resolves(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    cached = gs1('570000000030')
    first_bad = gs1('570000000031')
    after_bad = gs1('570000000032')
    fake = FakeBrickset({
        cached: sets_reply(set_entry('1000', ean=cached)),
        first_bad: OSError('connection refused'),
        after_bad: sets_reply(set_entry('1000', ean=after_bad)),
    })
    monkeypatch.setattr(base, 'transport', fake)
    target = coll.item('sets', '1000-1')

    assert len(review(coll.db, cached)['items']) == 1
    assert len(fake.requests) == 1

    result = review(coll.db, f'{first_bad}\n{after_bad}\n{cached}\n1000-1')
    assert len(fake.requests) == 2
    assert [r['item_id'] for r in result['items']] == [target, target]
    assert result['unresolved'] == [
        {'number': first_bad, 'reason': MSG_UNREACHABLE},
        {'number': after_bad, 'reason': MSG_LATER},
    ]


def test_an_unusable_reply_does_not_stop_the_barcodes_below_it(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    broken = gs1('570000000033')
    good = gs1('570000000034')
    fake = FakeBrickset({broken: {'status': 'success', 'sets': 'not-a-list'}, good: sets_reply(set_entry('1000', ean=good))})
    monkeypatch.setattr(base, 'transport', fake)
    result = review(coll.db, f'{broken}\n{good}')
    assert fake.queries == [broken, good]
    assert [r['item_id'] for r in result['items']] == [coll.item('sets', '1000-1')]
    assert result['unresolved'] == [{'number': broken, 'reason': MSG_UNUSABLE}]


def test_unusable_replies_count_towards_the_limit_of_one_review(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    codes = [gs1(f'57000003{i:04d}') for i in range(add.BARCODE_LOOKUPS + 2)]
    fake = FakeBrickset(default={'status': 'success', 'sets': 'not-a-list'})
    monkeypatch.setattr(base, 'transport', fake)
    reasons = [r['reason'] for r in review(coll.db, '\n'.join(codes))['unresolved']]
    assert len(fake.requests) == add.BARCODE_LOOKUPS
    assert reasons == [MSG_UNUSABLE] * add.BARCODE_LOOKUPS + [MSG_LATER] * 2


def test_a_wrong_budget_setting_keeps_stored_answers_and_names_the_setting(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    stored = gs1('570000000035')
    new = gs1('570000000036')
    fake = FakeBrickset({stored: sets_reply(set_entry('1000', ean=stored))})
    monkeypatch.setattr(base, 'transport', fake)
    review(coll.db, stored)
    monkeypatch.setenv('BW_BRICKSET_DAILY_BUDGET', 'many')
    result = review(coll.db, f'{new}\n{stored}')
    assert [r['item_id'] for r in result['items']] == [coll.item('sets', '1000-1')]
    assert result['unresolved'] == [{'number': new, 'reason': 'The daily limit for Brickset is not valid · check BW_BRICKSET_DAILY_BUDGET, or use the set number'}]
    assert len(fake.requests) == 1


def test_a_confirmed_brickset_link_names_the_set(coll, monkeypatch):
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000037')
    monkeypatch.setattr(base, 'transport', FakeBrickset({code: sets_reply(set_entry('7777', ean=code))}))
    target = coll.item('sets', '1000-1')
    add.items.ensure(coll.db, target)                                 # a link belongs to an item of the user's own store
    coll.sql("INSERT INTO main.item_link(item_id, provider, provider_kind, provider_key, status, method, origin, decided_at) "
             "VALUES(?, 'brickset', 'S', '7777-1', 'to_check', 'user', 'user', '2026-12-01T00:00:00Z')", (target,))
    assert review(coll.db, code)['items'][0]['item_id'] is None
    coll.sql("UPDATE main.item_link SET status='manual' WHERE provider='brickset'")
    (row,) = review(coll.db, code)['items']
    assert row['item_id'] == target


def test_a_link_on_a_merged_item_does_not_hide_the_live_one(coll):
    target = coll.item('sets', '1000-1')
    add.items.ensure(coll.db, target)
    other = add._unidentified_item(coll.db, 'set', 'merged-one', 'app', None)
    for item_id in (target, other):
        coll.db.execute("INSERT INTO main.item_link(item_id, provider, provider_kind, provider_key, status, method, origin, decided_at) "
                        "VALUES(?, 'brickset', 'S', '7777-1', 'manual', 'user', 'user', '2026-12-01T00:00:00Z')", (item_id,))
    coll.db.commit()
    assert brickset.linked_item(coll.db, '7777-1') is None             # two live items
    # A real merge moves every link first; drop its guard to leave one behind on the merged item.
    guards = coll.db.execute("""SELECT name FROM main.sqlite_master WHERE type='trigger' AND sql LIKE '%merge:%'
                                UNION SELECT name FROM temp.sqlite_master WHERE type='trigger' AND sql LIKE '%merge:%'""").fetchall()
    for guard in guards:
        coll.db.execute(f'DROP TRIGGER "{guard[0]}"')
    coll.db.execute('UPDATE main.item SET merged_into=? WHERE id=?', (target, other))
    coll.db.commit()
    assert brickset.linked_item(coll.db, '7777-1') == target


@pytest.mark.parametrize('payload', ['not json', '{"sets": "not-a-list"}'])
def test_a_damaged_stored_reply_is_asked_again(coll, monkeypatch, payload):
    keyed(monkeypatch, 'brickset')
    code = gs1('570000000060')
    first = sets_reply(set_entry('1000', ean=code))
    second = sets_reply(dict(set_entry('1000', ean=code), name='Invented'))
    fake = FakeBrickset({code: [first, second]})
    monkeypatch.setattr(base, 'transport', fake)
    review(coll.db, code)
    coll.db.execute("UPDATE main.source_record SET payload=? WHERE source='brickset' AND kind='getSets'", (payload,))
    coll.db.commit()

    assert brickset.stored_barcode(coll.db, code) is None
    assert brickset.stored_barcode_sets(coll.db, code) == []
    result = review(coll.db, code)
    assert result['unresolved'] == []
    assert result['items'][0]['item_id'] == coll.item('sets', '1000-1')
    assert len(fake.requests) == 2
    assert brickset.stored_barcode(coll.db, code) == ('one', '1000-1')


@pytest.mark.parametrize('failure', [sqlite3.OperationalError('database is locked'), OSError('disk error')])
@pytest.mark.parametrize('asked', [False, True])
def test_a_local_error_is_not_worded_as_a_brickset_answer(coll, monkeypatch, failure, asked):
    keyed(monkeypatch, 'brickset')
    monkeypatch.setattr(add, 'BARCODE_LOOKUPS', 1)
    bad = gs1('570000000061')
    good = gs1('570000000062')
    fake = FakeBrickset({good: sets_reply(set_entry('1000', ean=good))})
    monkeypatch.setattr(base, 'transport', fake)
    real_stored = brickset.stored_barcode
    real_by_barcode = brickset.Brickset.by_barcode

    def stored(db, code, **kwargs):
        if code == bad and not asked:
            raise failure
        return real_stored(db, code, **kwargs)

    def by_barcode(self, code):
        if code == bad:
            raise failure
        return real_by_barcode(self, code)

    monkeypatch.setattr(brickset, 'stored_barcode', stored)
    monkeypatch.setattr(brickset.Brickset, 'by_barcode', by_barcode)

    result = add.resolve(coll.db, add.paste(f'{bad}\n{good}', 'set'), 'owned', barcode_states=True)
    expected = [{'number': bad, 'reason': MSG_LOCAL, 'barcode': {'state': 'unreachable'}}]
    if asked:                                                          # the failed request used the one lookup of this review
        expected.append({'number': good, 'reason': MSG_LATER, 'barcode': {'state': 'later'}})
    assert result['unresolved'] == expected
    assert len(result['items']) == (0 if asked else 1)


def test_api_key_never_leaks_to_messages_records_or_logs(coll, monkeypatch, caplog):
    keyed(monkeypatch, 'brickset')
    caplog.set_level(logging.DEBUG)
    cases = [
        (gs1('570000000040'), sets_reply(set_entry('1000', ean=gs1('570000000040')))),
        (gs1('570000000041'), {'status': 'error', 'message': f'Invalid API key {KEY}'}),
        (gs1('570000000042'), OSError(KEY)),
        (gs1('570000000043'), {'status': 'success', 'sets': KEY}),
        (gs1('570000000044'), {'status': 'error', 'message': 'API limit exceeded'}),
    ]
    for code, reply in cases:
        coll.sql("DELETE FROM main.source_budget WHERE source='brickset'")
        monkeypatch.setattr(base, 'transport', FakeBrickset({code: reply}))
        result = review(coll.db, code)
        for item in result['unresolved']:
            assert KEY not in item['reason']
    for row in coll.db.execute("SELECT key, payload, status FROM main.source_record WHERE source='brickset'").fetchall():
        assert all(KEY not in str(value) for value in row)
    assert KEY not in caplog.text


def test_review_route_and_schema_version_and_no_collection_writes(coll, client, monkeypatch):
    keyed(monkeypatch, 'brickset')
    ean = gs1('570000000050')
    fake = FakeBrickset({ean: sets_reply(set_entry('1000', ean=ean))})
    monkeypatch.setattr(base, 'transport', fake)

    stored_version = coll.db.execute("SELECT value FROM main.meta WHERE key='schema_version'").fetchone()[0]
    assert stored_version == connect.SCHEMA_VERSION

    before = table_counts(coll.db)
    response = client.post('/manage/add/review', json=dict(csrf_token=csrf(client), where='owned', mode='paste', kind='set', text=f'{ean} x2'))
    assert response.status_code == 200
    data = response.get_json()
    assert data['unresolved'] == []
    assert [(r['item_id'], r['quantity']) for r in data['items']] == [(coll.item('sets', '1000-1'), 2)]
    assert table_counts(coll.db) == before
    assert brickset.barcode('0' + gs1('67340000099')) == gs1('67340000099')
