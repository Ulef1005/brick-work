"""Build Scout and Build it with donor copies over API v2 (#1826), on the world of `tests/test_api2_build_scout.py`.

Set 1000-1 needs 3001 red x4 and 3023 white x2. A donor is a live parted-out copy. Invented data, no network."""
import pytest

from tests.api2 import app4, call, coll, pair, row, rows, stored_token, v2, validate, world, write  # noqa: F401
from tests.test_api2_build_scout import PATH, build, data, digest, keep_row
from tests.test_model_state import ties_env  # noqa: F401  (fixture)


@pytest.fixture
def donor(coll, world):
    """A whole, checked, parted-out copy of 1000-1, with all loose stock but one red brick gone."""
    coll.sql('UPDATE stock SET quantity=0')
    coll.sql('UPDATE stock SET quantity=1 WHERE id=?', (world.stock_brick,))
    cid = coll.add_copy('1000-1', build_state='parted_out')
    coll.sql('UPDATE copy_part SET checked=1 WHERE copy_id=?', (cid,))
    return cid


def test_the_ranking_counts_donors_only_when_asked(v2, coll, world, donor):
    unchecked = coll.add_copy('1000-1', build_state='disassembled')
    coll.sql('UPDATE copy_part SET checked=0 WHERE copy_id=?', (unchecked,))
    off = data(call(v2, PATH + '?min_percent=0'))
    assert keep_row(off, world)['parts_available'] == 1
    assert 'not_checked' not in off and not {'donors', 'disassembled'} & set(off['source'])
    assert data(call(v2, PATH + '?min_percent=0&donors=false&disassembled=false')) == off

    on = data(call(v2, PATH + '?min_percent=0&donors=true&disassembled=true'))

    assert keep_row(on, world)['parts_available'] == 6 and on['not_checked'] == [unchecked]
    assert (on['source']['donors'], on['source']['disassembled']) == (True, True)
    assert on['source']['text'] == 'All loose stock · donor copies · disassembled copies'


def test_a_switch_is_true_or_false(v2, world):
    assert call(v2, PATH + '?donors=yes').status_code == 400
    assert call(v2, '/sets/by-number/1000-1/models/1/buildable?donors=yes').status_code == 400


def test_build_it_takes_loose_stock_first_and_lends_the_rest_with_one_undo(v2, world, pair, donor):
    before, parts = digest(pair), rows(pair, 'SELECT * FROM main.copy_part WHERE copy_id=? ORDER BY id', (donor,))

    done = build(v2, world.keep, {'donors': True})

    assert done.status_code == 200, done.get_data(as_text=True)
    validate(done, 'post_items_by_id_build')
    body = done.json['data']
    assert (body['pieces'], body['lent'], body['missing_parts']) == (1, 5, 0)
    assert row(pair, 'SELECT sum(quantity) AS n FROM main.copy_lending WHERE ended_at IS NULL')['n'] == 5
    assert rows(pair, 'SELECT * FROM main.copy_part WHERE copy_id=? ORDER BY id', (donor,)) == parts

    undone = write(v2, f"/events/{done.json['event_id']}/undo")

    assert undone.status_code == 200 and digest(pair) == before
    assert rows(pair, 'SELECT id FROM main.copy_lending') == []
    assert row(pair, 'SELECT archived_at FROM main.copy WHERE id=?', (body['copy_id'],))['archived_at'] is not None


def test_undo_of_a_build_is_refused_once_a_part_was_returned(v2, world, pair, donor):
    done = build(v2, world.keep, {'donors': True})
    assert write(v2, f'/copies/{donor}/lendings/return-all').status_code == 200
    before = digest(pair)

    refused = write(v2, f"/events/{done.json['event_id']}/undo")

    assert refused.status_code == 409, refused.get_data(as_text=True)
    assert digest(pair) == before


def test_a_replay_lends_once(v2, world, pair, donor):
    first = build(v2, world.keep, {'donors': True}, key='same-key')
    again = build(v2, world.keep, {'donors': True}, key='same-key')
    assert again.json['idempotent_replay'] is True and again.json['data'] == first.json['data']
    assert row(pair, 'SELECT sum(quantity) AS n FROM main.copy_lending')['n'] == 5


def test_without_the_switch_build_it_lends_nothing_and_a_disassembled_copy_is_no_choice(v2, world, pair, donor):
    assert build(v2, world.keep, {'disassembled': True}).status_code == 422
    body = build(v2, world.keep, {}).json['data']
    assert (body['pieces'], body['missing_parts']) == (1, 5) and 'lent' not in body
    assert rows(pair, 'SELECT id FROM main.copy_lending') == []


def test_a_model_counts_the_donors_when_asked(ties_env, v2):
    path = f"/sets/by-number/1000-1/models/{ties_env['model_id']}/buildable"
    copy_id = ties_env['coll'].add_copy('1000-1', build_state='parted_out')
    ties_env['coll'].sql('UPDATE copy_part SET checked=1 WHERE copy_id=?', (copy_id,))

    off, on = call(v2, path), call(v2, path + '?donors=true')

    for response in (off, on):
        validate(response, 'get_sets_by_number_by_no_models_by_id_buildable')
    assert 'not_checked' not in off.json['data'] and on.json['data']['not_checked'] == []
    assert on.json['data']['parts_available'] > off.json['data']['parts_available']
