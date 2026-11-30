"""#690: the Brickset run reads notes, flags, rating and wanted priority into Brick Work."""
from contextlib import closing

import pytest

from brickwork.core.connect import connect
from brickwork.core.sync import run as sync_run
from tests.app4 import Coll, app4, client, pair  # noqa: F401
from tests.test_bw_sync import EXTRA
from tests.test_sync_brickset_page import (BASE, CHOICES, apply_run, choose, connected, db_of, preview_of, remote, rows_of,
                                           run_data, soup, start)  # noqa: F401


@pytest.fixture
def pair(tmp_path):  # noqa: F811
    from tests.app4 import make_pair
    return make_pair(tmp_path, rich=True, extra_dump=EXTRA)


def _copy(db, number='2070-1'):
    return db.execute(
        'SELECT c.id, c.note, c.rating FROM copy c JOIN item i ON i.id=c.item_id '
        'WHERE i.born_key=? AND c.archived_at IS NULL ORDER BY c.id', (number,),
    ).fetchall()


def _tags(db, copy_id):
    return {r[0] for r in db.execute(
        'SELECT f.name FROM copy_flag cf JOIN flag f ON f.id=cf.flag_id WHERE cf.copy_id=?', (copy_id,),
    )}


def _set_note(pair, note):
    with db_of(pair) as db:
        copy_id = _copy(db)[0][0]
        db.execute('UPDATE copy SET note=? WHERE id=?', (note, copy_id))
        db.commit()


def _remote_fields(remote):
    remote.owned['2070-1'] = (1003, 1)
    remote.notes['2070-1'] = 'from brickset'
    remote.ratings['2070-1'] = 4
    remote.flags['2070-1'] = {1, 2, 5}
    remote.labels = [{'flagNo': 1, 'label': 'Gift'}]


def _kind_rows(page, number, kind):
    found = []
    for row in page.select('[data-sy-row]'):
        text = row.get_text(' ', strip=True)
        if (number in text or row.get('data-name', '').startswith(number)) and kind.lower() in text.lower():
            found.append(row)
    return found


def _getsets(remote):
    return len([call for call in remote.calls if call[0] == 'getSets'])


ALL_FIELDS = ['owned', 'wanted', 'qty_owned', 'qty_wanted', 'notes', 'rating', 'priority', 'counts']


def test_the_run_brings_a_note_a_rating_and_only_the_ticked_flags_into_brick_work(client, remote, pair):
    csrf = connected(client, pair)
    _remote_fields(remote)
    choose(client, csrf, start='0', fields_posted='1', field=ALL_FIELDS, flag=[1, 2], sets_dir='both')
    run_id = start(client, csrf)
    page = preview_of(client, run_id)
    assert _kind_rows(page, '2070-1', 'Note')
    assert _kind_rows(page, '2070-1', 'Rating')
    assert len(_kind_rows(page, '2070-1', 'Flag')) == 2
    apply_run(client, csrf, run_id, page)
    with db_of(pair) as db:
        copy_id, note, rating = _copy(db)[0]
        assert (note, rating) == ('from brickset', 4)
        assert _tags(db, copy_id) == {'Gift', 'Brickset flag 2'}
        run, _plans = sync_run.load(db, run_id)
        assert run['stages']['fields']['status'] == 'done'


def test_a_local_note_that_differs_is_a_conflict_kept_by_default_and_taken_when_chosen(client, remote, pair):
    csrf = connected(client, pair)
    remote.owned['2070-1'] = (1003, 1)
    remote.notes['2070-1'] = 'from brickset'
    _set_note(pair, 'local note')
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'notes'], sets_dir='both')
    run_id = start(client, csrf)
    page = preview_of(client, run_id)
    apply_run(client, csrf, run_id, page)
    with db_of(pair) as db:
        assert _copy(db)[0][1] == 'local note'
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'notes'], sets_dir='both')
    run_id = start(client, csrf)
    page = preview_of(client, run_id)
    note_row = _kind_rows(page, '2070-1', 'Note')[0]
    key = note_row.select_one('input[type=radio]')['name'].removeprefix('choice:')
    apply_run(client, csrf, run_id, page, **{f'choice:{key}': 'take'})
    with db_of(pair) as db:
        assert _copy(db)[0][1] == 'from brickset'


def test_fields_unticked_make_no_fields_plan_and_no_extra_get_sets_call(client, remote, pair):
    csrf = connected(client, pair)
    _remote_fields(remote)
    before = _getsets(remote)
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'wanted'], sets_dir='both')
    run_id = start(client, csrf)
    plain = _getsets(remote) - before
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        assert run['fields'] is None and plans['fields'] is None
    apply_run(client, csrf, run_id)
    with db_of(pair) as db:
        copy_id, note, rating = _copy(db)[0]
        assert note is None and rating is None and _tags(db, copy_id) == set()
    before = _getsets(remote)
    choose(client, csrf, start='0', fields_posted='1', field=ALL_FIELDS, flag=[1, 2], sets_dir='both')
    start(client, csrf)
    with_fields = _getsets(remote) - before
    assert plain == with_fields


def test_undo_takes_back_the_note_rating_and_flags_the_run_brought_in(client, remote, pair):
    csrf = connected(client, pair)
    _remote_fields(remote)
    choose(client, csrf, start='0', fields_posted='1', field=ALL_FIELDS, flag=[1, 2], sets_dir='both')
    run_id = start(client, csrf)
    apply_run(client, csrf, run_id, preview_of(client, run_id))
    with db_of(pair) as db:
        copy_id, note, rating = _copy(db)[0]
        assert note == 'from brickset' and rating == 4 and _tags(db, copy_id)
    site = soup(client.get(BASE))
    undo = site.select_one('[data-rb-runs] form[action$="/workbench/sync/brickset/undo"]')
    assert undo is not None
    response = client.post(BASE + '/undo', data={'csrf_token': csrf, 'event': undo.select_one('input[name=event]')['value']})
    assert response.location.endswith(BASE)
    with db_of(pair) as db:
        copy_id, note, rating = _copy(db)[0]
        assert note is None and rating is None and _tags(db, copy_id) == set()
