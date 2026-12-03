"""The request checks the API v2 readers share (P114, #991): the `kind` check, the `direction` check and the colour check, pinned before they
move into one helper each. A filter that is empty is accepted where the reader normalises it and a 422 where it passes the raw value on. Invented data."""
import pytest

from tests.api2 import call, stored_token, v2, write  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401

KIND_MESSAGE = 'kind is one of set, part, minifigure, instructions, box, gear, book, catalog'

STORE_MESSAGE = 'X'


def stamp(day):
    return f'2026-10-{day:02d}T12:00:00.000Z'


@pytest.mark.parametrize('path', ['/catalogue/items', '/items', '/instruction-files', '/links', '/stock', '/wishes',
                                  '/wishes?number=3001', '/prices?number=3001'])
def test_an_unknown_kind_is_422_on_every_view_that_filters_by_kind(v2, world, path):
    answer = call(v2, path + ('&' if '?' in path else '?') + 'kind=widget')
    assert answer.status_code == 422 and answer.json['code'] == 'validation_failed' and answer.json['detail'] == KIND_MESSAGE


@pytest.mark.parametrize('path', ['/catalogue/items', '/items', '/instruction-files', '/stock', '/wishes'])
def test_an_empty_kind_is_no_filter_where_the_reader_normalises_it(v2, world, path):
    assert call(v2, path + '?kind=').status_code == 200


@pytest.mark.parametrize('path', ['/links', '/wishes?number=3001', '/prices?number=3001'])
def test_an_empty_kind_is_422_where_the_reader_passes_it_on_raw(v2, world, path):
    answer = call(v2, path + ('&' if '?' in path else '?') + 'kind=')
    assert answer.status_code == 422 and answer.json['detail'] == KIND_MESSAGE


def test_a_bad_direction_is_400_unknown_filter_on_every_view_that_orders(v2, world):
    paths = ['/events', '/identifications', '/jobs', '/orders', f'/items/{world.brick}/prices/history', '/sources', '/tokens']
    for path in paths:
        answer = call(v2, path + '?direction=bad')
        assert answer.status_code == 400 and answer.json['code'] == 'unknown_filter' and answer.json['detail'] == 'direction is asc or desc', path


def order_of(v2, path, key='id'):
    """The keys of a list in the order it comes in with no direction, with `asc` and with `desc`."""
    answers = [call(v2, path + suffix) for suffix in ('', '?direction=asc' if '?' not in path else '&direction=asc',
                                                       '?direction=desc' if '?' not in path else '&direction=desc')]
    assert [a.status_code for a in answers] == [200, 200, 200], path
    return [[r[key] for r in a.json['data']] for a in answers]


def test_events_come_newest_first_by_default(v2, world):
    default, asc, desc = order_of(v2, '/events')
    assert len(default) > 1 and default == desc == asc[::-1] and asc == sorted(asc)


def test_jobs_come_newest_first_by_default(v2, coll):
    for _ in range(3):
        coll.sql("INSERT INTO job(source,kind,state,via,created_at,updated_at) VALUES('bricklink','inventory','queued','api','x','x')")
    default, asc, desc = order_of(v2, '/jobs')
    assert len(default) == 3 and default == desc == asc[::-1] and asc == sorted(asc)


def test_prices_history_comes_newest_first_by_default(v2, coll, world):
    for day in (3, 1, 2):
        coll.price(world.brick, f'0.{day}0', colour=world.red, observed=stamp(day))
    default, asc, desc = order_of(v2, f'/items/{world.brick}/prices/history')
    assert len(default) == 4 and default == desc == asc[::-1]
    moments = [r['observed_at'] for r in call(v2, f'/items/{world.brick}/prices/history').json['data']]
    assert moments == sorted(moments, reverse=True)


def test_identifications_come_oldest_first_by_default(v2, coll):
    for day in (2, 1, 3):
        coll.sql("INSERT INTO identification(id,created_at,has_thumb,candidates) VALUES(?,?,0,'[]')", (f'ident-{day}', stamp(day)))
    default, asc, desc = order_of(v2, '/identifications')
    assert default == asc == ['ident-1', 'ident-2', 'ident-3'] and desc == asc[::-1]


def test_orders_come_oldest_first_by_default(v2, coll):
    for number in ('300', '100', '200'):
        coll.sql("INSERT INTO purchase_order(bricklink_order_id,store,date_ordered,created_at,updated_at) VALUES(?,'shop','2026-10-01','x','x')", (number,))
    default, asc, desc = order_of(v2, '/orders', 'bricklink_order_id')
    assert default == asc == ['100', '200', '300'] and desc == asc[::-1]


def test_sources_come_in_name_order_by_default(v2, world):
    default, asc, desc = order_of(v2, '/sources', 'source')
    assert len(default) > 1 and default == asc and desc == asc[::-1]


def test_tokens_come_in_order_by_default(v2, pair):
    stored_token(pair, ['read'], name='first-client')
    stored_token(pair, ['read'], name='second-client')
    default, asc, desc = order_of(v2, '/tokens', 'name')
    assert len(default) == 2 and default == asc and desc == asc[::-1]


def test_an_unknown_colour_is_422_on_a_read_filter_and_on_a_write(v2, world):
    assert call(v2, '/prices?color=zebra').status_code == 422
    unknown = write(v2, '/stock', body={'item': {'kind': 'part', 'key': '3001'}, 'color': 9999, 'quantity': 1})
    assert unknown.status_code == 422 and unknown.json['code'] == 'validation_failed' and unknown.json['detail'] == STORE_MESSAGE
