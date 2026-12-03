"""#1213: characterisation of what #1056 simplifies in `sync/run.py`, for Brick Owl: `retry_send` (tested before only for Rebrickable) and the
Keep memory a run writes (`remember_choices` -> `sync.remember_kept`, and the `kept=` argument of the pull stage). Invented data against the
stateful Brick Owl fake of `test_sync_brickowl_run.py`; no network. Pins what the code does now: outcomes, stored rows, messages, what is
pruned and what is kept."""
from contextlib import closing
import json
import logging

import pytest
from werkzeug.datastructures import MultiDict

from brickwork.core import errors, sync
from brickwork.core.connect import connect
from brickwork.core.sync import run as sync_run
from brickwork.core.sync import run_job
from tests.app4 import Coll
from tests.test_sync_brickowl_run import LINK, BrickOwl, db, have, pair, remote  # noqa: F401

RATE_LIMIT = {'error': {'status': 'Rate limit exceeded'}}
UNREACHED = 'Brick Owl could not be reached'


def start(db, *, owned='to', wishlist='off', source_link=True):
    if source_link:
        sync.link(db, 'brickowl', LINK)
    sync_run.save_choices(db, dict(owned_dir=owned, wishlist_dir=wishlist, wish_list='default', wishlist_id='8101'), 'brickowl')
    return sync_run.start(db, source='brickowl')['id']


def shown(db, run_id):
    run, plans = sync_run.load(db, run_id)
    return {(r['kind'], r['number']): r for r in sync_run.rows(db, run, plans)}


def form_of(db, run_id, **overrides):
    """What the preview posts by default, with the rows named in `overrides` (`'<kind>:<number>': choice`) set as given."""
    fields = {}
    for (kind, number), row in shown(db, run_id).items():
        choice = overrides.get(f'{kind}:{number}', row['default'])
        if choice:
            fields['choice:' + row['key']] = choice
    return fields


def stage(db, run_id):
    return sync_run.load(db, run_id)[0]['stages']['send']


def by_key(results):
    return {r['key']: r for r in results}


def three_lots(db, remote):
    """A run whose preview sends three sets Brick Owl holds nothing of; returns its id and the row keys in preview order."""
    remote.lots = {'owned': [], 'wanted': []}
    for number in ('1000-1', '1000-2', '2070-1'):
        have(db, number, 1)
    run_id = start(db)
    keys = [row['key'] for row in shown(db, run_id).values()]
    assert len(keys) == 3 and all(r['default'] == 'send' for r in shown(db, run_id).values())
    return run_id, keys


# ---- retry_send for Brick Owl -----------------------------------------------------------------------------------------------------------

def test_retry_sends_again_only_the_lot_that_failed_and_leaves_the_rows_that_went(db, remote):
    run_id, keys = three_lots(db, remote)
    remote.fail['collection/create_lot'] = [None, OSError('cut off')]            # the second create call dies
    done = sync_run.apply(db, run_id, form_of(db, run_id))
    first = done['stages']['send']
    assert first['status'] == 'partial' and first['counts'] == dict(sent=2, failed=1) and first['rows'] == 3
    results = by_key(first['results'])
    failed = next(k for k, r in results.items() if r['result'] == 'failed')
    assert results[failed]['detail'] == UNREACHED and 'at' not in results[failed]
    went = {k: r for k, r in results.items() if k != failed}
    assert all(r['result'] == 'sent' and r['at'] for r in went.values())
    assert len(remote.lots['owned']) == 2
    creates = remote.paths().count('collection/create_lot')

    retried = sync_run.retry_send(db, run_id)
    assert retried['stages']['send']['status'] == 'done' and retried['stages']['send']['counts'] == dict(sent=3)
    assert retried['stages']['send']['rows'] == 3
    after = by_key(retried['stages']['send']['results'])
    assert set(after) == set(keys) and all(r['result'] == 'sent' for r in after.values())
    assert after[failed]['at'] and all(after[k] == went[k] for k in went)       # the rows that went are the stored ones, not sent or stamped again
    assert remote.paths().count('collection/create_lot') == creates + 1           # one call for the one row
    assert all(remote.held('owned', n) == 1 for n in ('1000-1', '1000-2', '2070-1')) and len(remote.lots['owned']) == 3
    assert stage(db, run_id) == retried['stages']['send']                         # stored, not only returned


def test_the_retry_of_a_run_with_nothing_left_is_refused_with_its_own_message(db, remote):
    run_id, _ = three_lots(db, remote)
    sync_run.apply(db, run_id, form_of(db, run_id))
    assert stage(db, run_id)['status'] == 'done'
    calls = len(remote.calls)
    with pytest.raises(errors.ValidationFailed, match='^Everything this run sent went through$'):
        sync_run.retry_send(db, run_id)
    assert len(remote.calls) == calls and stage(db, run_id)['status'] == 'done'


def test_the_retry_of_a_run_that_sent_nothing_is_refused(db, remote):
    remote.lots = {'owned': [], 'wanted': []}
    run_id = start(db, owned='into')                                              # a pull only: no send stage
    have(db, '1000-1', 1)
    with pytest.raises(errors.ValidationFailed, match='^This run sent nothing that can be retried$'):
        sync_run.retry_send(db, run_id)                                           # not even applied
    sync_run.apply(db, run_id, form_of(db, run_id))
    assert not sync_run.load(db, run_id)[0]['stages'].get('send')
    with pytest.raises(errors.ValidationFailed, match='^This run sent nothing that can be retried$'):
        sync_run.retry_send(db, run_id)


def test_a_retry_that_fails_again_leaves_the_row_failed_and_a_later_one_sends_it(db, remote):
    run_id, keys = three_lots(db, remote)
    remote.fail['collection/create_lot'] = [None, OSError('cut off')]
    sync_run.apply(db, run_id, form_of(db, run_id))
    failed = next(r['key'] for r in stage(db, run_id)['results'] if r['result'] == 'failed')
    remote.fail['collection/create_lot'] = [OSError('still down')]
    again = sync_run.retry_send(db, run_id)['stages']['send']
    assert again['status'] == 'partial' and again['counts'] == dict(sent=2, failed=1)
    row = by_key(again['results'])[failed]
    assert row['result'] == 'failed' and row['detail'] == UNREACHED
    assert len(remote.lots['owned']) == 2
    last = sync_run.retry_send(db, run_id)['stages']['send']
    assert last['status'] == 'done' and last['counts'] == dict(sent=3) and len(remote.lots['owned']) == 3


def test_a_retry_that_meets_the_rate_limit_pauses_the_row_and_a_later_one_sends_it(db, remote):
    run_id, keys = three_lots(db, remote)
    remote.fail['collection/create_lot'] = [None, OSError('cut off')]
    sync_run.apply(db, run_id, form_of(db, run_id))
    failed = next(r['key'] for r in stage(db, run_id)['results'] if r['result'] == 'failed')
    remote.fail['collection/create_lot'] = [RATE_LIMIT]
    paused = sync_run.retry_send(db, run_id)['stages']['send']
    assert paused['status'] == 'partial' and paused['counts'] == dict(sent=2, paused=1)      # a paused row did not go out: not done
    row = by_key(paused['results'])[failed]
    assert row['result'] == 'paused' and row['detail'] == 'Waiting for the daily budget' and row['retry_at']
    assert len(remote.lots['owned']) == 2
    db.execute('DELETE FROM main.source_budget')
    db.commit()
    done = sync_run.retry_send(db, run_id)['stages']['send']
    assert done['status'] == 'done' and done['counts'] == dict(sent=3) and len(remote.lots['owned']) == 3


def test_a_row_that_may_have_gone_out_is_left_unless_asked_for(db, remote):
    run_id, keys = three_lots(db, remote)
    remote.fail['collection/create_lot'] = [None, OSError('cut off')]
    sync_run.apply(db, run_id, form_of(db, run_id))
    run = sync_run.load(db, run_id)[0]
    failed = next(r for r in run['stages']['send']['results'] if r['result'] == 'failed')
    failed['result'] = 'unknown'                                                  # as a restart that cut the send off leaves the row in flight
    sync._store_plan(db, run)
    calls = len(remote.calls)

    with pytest.raises(errors.ValidationFailed, match='^Only a row that may have gone out is left. Check it, then choose Send it too on that row$'):
        sync_run.retry_send(db, run_id)                                           # every other row went: nothing to send, one to check
    assert len(remote.calls) == calls

    sent = sync_run.retry_send(db, run_id, also=[failed['key']])['stages']['send']
    assert sent['status'] == 'done' and sent['counts'] == dict(sent=3) and len(remote.lots['owned']) == 3
    assert by_key(sent['results'])[failed['key']]['result'] == 'sent'


def test_a_retry_leaves_a_row_that_may_have_gone_out_and_the_run_stays_interrupted(db, remote):
    run_id, keys = three_lots(db, remote)
    remote.fail['collection/create_lot'] = [None, OSError('cut off')]
    sync_run.apply(db, run_id, form_of(db, run_id))
    remote.fail['collection/create_lot'] = [OSError('cut off too')]
    run = sync_run.load(db, run_id)[0]
    results = run['stages']['send']['results']
    failed = next(r for r in results if r['result'] == 'failed')
    failed_key = failed['key']
    unknown = next(r for r in results if r['result'] == 'sent')
    unknown['result'] = 'unknown'                                                 # a sent row is not one: pick the one that went and call it unchecked
    sync._store_plan(db, run)
    marks = "SELECT new_value FROM main.event WHERE entity_kind='sync' AND entity_id='brickowl' AND field='send' AND new_value LIKE '%\"interrupted\": true%'"
    assert db.execute(marks).fetchall() == []

    stored = sync_run.retry_send(db, run_id)['stages']['send']                    # the failed row is retried (and fails again), the unknown one is left
    assert stored['status'] == 'failed' and stored['message'] == sync_run.INTERRUPTED_MESSAGE
    rows = by_key(stored['results'])
    assert rows[unknown['key']]['result'] == 'unknown' and rows[failed_key]['result'] == 'failed'
    assert stored['rows'] == 3 and stored['counts'] == dict(sent=1, failed=1, unknown=1)
    (note,) = db.execute(marks).fetchall()                                        # the sync log says so too
    assert json.loads(note[0]) == dict(counts=dict(sent=1, failed=1, unknown=1), interrupted=True, plan=sync_run.load(db, run_id)[1]['send']['id'], pulls=[], run=run_id)
    assert stage(db, run_id) == stored


def test_the_retry_of_a_job_run_updates_the_send_step_and_clears_the_job_error(db, remote):
    run_id, keys = three_lots(db, remote)
    remote.fail['collection/create_lot'] = [None, OSError('cut off')]
    job_id = run_job.queue(db, run_id, MultiDict(form_of(db, run_id)))
    run_job.drain(db)
    first = stage(db, run_id)
    assert first['status'] == 'partial' and first['counts'] == dict(sent=2, failed=1)
    assert tuple(db.execute('SELECT state, error FROM main.job WHERE id=?', (job_id,)).fetchone()) == ('done', 'Some changes were not made; see the result')
    assert tuple(db.execute("SELECT state, count, total FROM main.job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()) == ('done', 2, 3)
    calls = remote.paths().count('collection/create_lot')

    retried = sync_run.retry_send(db, run_id)
    assert retried['stages']['send']['status'] == 'done' and retried['stages']['send']['counts'] == dict(sent=3)
    assert remote.paths().count('collection/create_lot') == calls + 1
    assert tuple(db.execute('SELECT state, error FROM main.job WHERE id=?', (job_id,)).fetchone()) == ('done', None)
    assert tuple(db.execute("SELECT state, count, total FROM main.job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()) == ('done', 3, 3)


def test_a_job_retry_that_still_fails_counts_what_has_gone_out_and_keeps_the_job_error(db, remote):
    run_id, keys = three_lots(db, remote)
    remote.fail['collection/create_lot'] = [OSError('cut off'), OSError('cut off')]
    job_id = run_job.queue(db, run_id, MultiDict(form_of(db, run_id)))
    run_job.drain(db)
    assert stage(db, run_id)['counts'] == dict(sent=1, failed=2)
    assert tuple(db.execute("SELECT count FROM main.job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()) == (1,)
    remote.fail['collection/create_lot'] = [None, OSError('down again')]
    retried = sync_run.retry_send(db, run_id)['stages']['send']
    assert retried['status'] == 'partial' and retried['counts'] == dict(sent=2, failed=1)
    assert tuple(db.execute('SELECT state, error FROM main.job WHERE id=?', (job_id,)).fetchone()) == ('done', 'Some changes were not made; see the result')
    assert tuple(db.execute("SELECT state, count, total FROM main.job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()) == ('done', 2, 3)


# ---- the Keep memory a run writes (remember_choices -> sync.remember_kept, and the pull stage's kept=) -----------------------------------

def baseline(db):
    return sync._setting(db, 'brickowl', 'baseline')


def ids(db, *numbers):
    return [str(Coll(db).item('sets', n)) for n in numbers]


def conflicts(db, remote):
    """Brick Owl holds 1000-1 twice, 1000-4 three times and wishes 1000-3 three times; here there is one of each. Both sides moved off the
    counts of the last read (3, 3 and 2), so each is a conflict (1000-4 is 'gone there' by its row state, not a conflict). Returns the item ids."""
    sync.link(db, 'brickowl', LINK)
    remote.lots = {'owned': [['1', '1000-1', 2], ['2', '1000-4', 3]], 'wanted': [['201', '1000-3', 3]]}
    have(db, '1000-1', 1)
    have(db, '1000-4', 1)
    Coll(db).add_wish(Coll(db).item('sets', '1000-3'), quantity=1)
    i1, i4, i3 = ids(db, '1000-1', '1000-4', '1000-3')
    sync._put(db, 'brickowl', 'baseline', dict(at='2026-11-01T00:00:00', remote={'owned': {i1: 3, i4: 3}, 'wanted@8101': {i3: 2}},
                                               here={'owned': {i1: 3, i4: 3}, 'wanted@8101': {i3: 2}}))
    db.commit()
    return i1, i4, i3


def test_the_conflicts_a_run_keeps_are_written_per_kind_and_wishlist_with_no_receipt(db, remote):
    i1, i4, i3 = conflicts(db, remote)
    run_id = start(db, owned='both', wishlist='both', source_link=False)
    rows = shown(db, run_id)
    assert (rows['owned', '1000-1']['state'], rows['owned', '1000-1']['remote'], rows['owned', '1000-1']['here']) == ('conflict', 2, 1)
    assert [o['id'] for o in rows['owned', '1000-1']['options']] == ['keep', 'take', 'send'] and rows['owned', '1000-1']['default'] is None
    assert rows['owned', '1000-4']['state'] == 'gone'
    calls = len(remote.calls)
    seen = db.execute('SELECT max(id) FROM main.event').fetchone()[0]
    done = sync_run.apply(db, run_id, form_of(db, run_id, **{'owned:1000-1': 'keep'}))
    assert done['stages'] == dict(pull=dict(status='none'), send=dict(status='none'))      # nothing else ran: the Keep is all the run wrote
    kept = baseline(db)
    assert kept['kept'] == {'owned': {i1: [2, 1]}, 'wanted@8101': {i3: [3, 1]}}           # [Brick Owl, here]; a conflict without a choice is kept too
    assert kept['remote'] == {'owned': {i1: 3, i4: 3}, 'wanted@8101': {i3: 2}} and kept['here'] == kept['remote'] and kept['at'] == '2026-11-01T00:00:00'
    assert not {'collection/create_lot', 'collection/update_lot', 'collection/delete_lot', 'wishlist/create_lot', 'wishlist/update_lot'} & set(remote.paths()[calls:])      # nothing sent
    assert remote.lots['owned'] == [['1', '1000-1', 2], ['2', '1000-4', 3]]
    assert [tuple(r) for r in db.execute('SELECT entity_kind, field FROM main.event WHERE id>?', (seen,))] == [('sync', 'run')]      # the run's own entry: no pull receipt, so nothing to undo


def test_a_taken_conflict_is_pruned_from_the_kept_and_the_unresolved_one_stays(db, remote):
    i1, i4, i3 = conflicts(db, remote)
    first = start(db, owned='both', wishlist='both', source_link=False)
    sync_run.apply(db, first, form_of(db, first, **{'owned:1000-1': 'keep'}))
    assert baseline(db)['kept'] == {'owned': {i1: [2, 1]}, 'wanted@8101': {i3: [3, 1]}}
    second = start(db, owned='both', wishlist='both', source_link=False)
    rows = shown(db, second)
    assert rows['owned', '1000-1']['kept'] and rows['owned', '1000-1']['state'] == 'conflict'      # the preview knows it was kept
    done = sync_run.apply(db, second, form_of(db, second, **{'owned:1000-1': 'take'}))
    assert done['stages']['pull']['status'] == 'done' and count(db, 'copy', '1000-1') == 2
    assert baseline(db)['kept'] == {'wanted@8101': {i3: [3, 1]}}                      # taken: no longer kept; the wishlist conflict still is


def test_a_kept_entry_whose_counts_met_is_dropped_and_a_stale_one_of_a_set_not_picked_stays(db, remote):
    sync.link(db, 'brickowl', LINK)
    remote.lots = {'owned': [['1', '1000-1', 2], ['2', '1000-2', 2], ['3', '1000-4', 1]], 'wanted': []}
    have(db, '1000-1', 1)
    have(db, '1000-2', 1)
    have(db, '1000-4', 1)
    i1, i2, i4 = ids(db, '1000-1', '1000-2', '1000-4')
    old = dict(at='2026-11-01T00:00:00', remote={'owned': {i1: 3, i2: 3, i4: 3}}, here={'owned': {i1: 3, i2: 3, i4: 3}},
               kept={'owned': {i2: [5, 1], i4: [2, 1]}})       # 1000-2 kept at a pair that no longer holds (now 2 / 1); 1000-4 kept at 2 / 1 and since met at 1 / 1
    sync._put(db, 'brickowl', 'baseline', old)
    db.commit()
    everything = start(db, owned='both', source_link=False)
    assert sorted(r['number'] for r in shown(db, everything).values()) == ['1000-1', '1000-2']       # 1000-4 agrees: no row, not a candidate
    sync_run.apply(db, everything, form_of(db, everything, **{'owned:1000-1': 'keep', 'owned:1000-2': 'keep'}))
    assert baseline(db)['kept'] == {'owned': {i1: [2, 1], i2: [2, 1]}}                  # the met entry is gone, the stale pair is replaced by what was seen
    sync._put(db, 'brickowl', 'baseline', old)
    db.commit()
    picked = start(db, owned='both', source_link=False)
    sync_run.save_pick(db, picked, [int(i1)])                                            # 1000-2 is a set the run could touch and the person did not pick
    sync_run.apply(db, picked, form_of(db, picked, **{'owned:1000-1': 'keep'}))
    assert baseline(db)['kept'] == {'owned': {i1: [2, 1], i2: [5, 1]}}                  # its entry stays as it was, stale or not; the met one is still dropped


def test_a_kind_the_run_leaves_off_keeps_its_kept_entries_and_a_taken_one_is_pruned(db, remote):
    i1, i4, i3 = conflicts(db, remote)
    sync._put(db, 'brickowl', 'baseline', dict(baseline(db), kept={'wanted@8101': {i3: [3, 1]}, 'wanted@8102': {i3: [2, 1]}}))
    db.commit()
    run_id = start(db, owned='both', wishlist='off', source_link=False)                # the wishlists are not covered
    sync_run.apply(db, run_id, form_of(db, run_id, **{'owned:1000-1': 'keep'}))
    assert baseline(db)['kept'] == {'owned': {i1: [2, 1]}, 'wanted@8101': {i3: [3, 1]}, 'wanted@8102': {i3: [2, 1]}}      # both wishlist buckets stay as they were
    run_id = start(db, owned='off', wishlist='both', source_link=False)                # now the owned sets are not covered
    sync_run.apply(db, run_id, form_of(db, run_id, **{'wanted:1000-3': 'take'}))
    assert baseline(db)['kept'] == {'owned': {i1: [2, 1]}}      # the taken one is pruned; the owned entry stays (kind off); a wishlist the link does not hold is no row of the run, so its entry goes too


def test_a_keep_chosen_in_a_run_that_also_pulls_survives_the_pull_stage_and_the_baseline_it_writes(db, remote):
    i1, i4, i3 = conflicts(db, remote)
    remote.lots['owned'].append(['3', '2070-1', 1])
    run_id = start(db, owned='both', wishlist='off', source_link=False)
    assert shown(db, run_id)['owned', '2070-1']['default'] == 'pull'
    done = sync_run.apply(db, run_id, form_of(db, run_id, **{'owned:1000-1': 'keep'}))
    assert done['stages']['pull']['status'] == 'done' and count(db, 'copy', '2070-1') == 1
    new = baseline(db)
    assert new['at'] != '2026-11-01T00:00:00' and new['remote']['owned'][i1] == 2 and new['here']['owned'][i1] == 1      # the pull wrote the baseline: this read's counts
    assert new['kept']['owned'] == {i1: [2, 1]}                                         # the Keep went into the same baseline through `kept=`
    assert 'wanted@8101' not in new['kept']


def test_a_keep_that_cannot_be_written_is_only_forgotten_and_the_run_goes_on(db, remote, monkeypatch, caplog):
    i1, i4, i3 = conflicts(db, remote)
    remote.lots['owned'].append(['3', '2070-1', 1])

    def refuse(*args, **kwargs):
        raise errors.ValidationFailed('no room')

    monkeypatch.setattr(sync, 'remember_kept', refuse)
    run_id = start(db, owned='both', wishlist='off', source_link=False)
    with caplog.at_level(logging.WARNING, logger=sync_run.LOG.name):
        done = sync_run.apply(db, run_id, form_of(db, run_id, **{'owned:1000-1': 'keep'}))
    assert 'The Keep choices of a run could not be written: ValidationFailed' in caplog.text and 'no room' not in caplog.text
    assert done['stages']['pull']['status'] == 'done' and done['applied'] and count(db, 'copy', '2070-1') == 1
    assert baseline(db)['kept']['owned'] == {i1: [2, 1]}                                # only the pull stage's own `kept=` wrote it


def test_a_run_that_reads_no_pull_and_no_send_plan_writes_no_keep_and_prunes_nothing(db, remote):
    sync.link(db, 'brickowl', LINK)
    remote.lots = {'owned': [['1', '1000-1', 1]], 'wanted': []}
    have(db, '1000-1', 1)
    run_id = start(db, owned='off', wishlist='off', source_link=False)
    run, plans = sync_run.load(db, run_id)
    assert not (plans['pull'] or plans['send'])
    sync._put(db, 'brickowl', 'baseline', dict(at='2026-11-01T00:00:00', remote={'owned': {}}, here={'owned': {}}, kept={'owned': {'99': [2, 1]}}))
    db.commit()
    sync_run.apply(db, run_id, {})
    assert baseline(db)['kept'] == {'owned': {'99': [2, 1]}}                            # not even a stale entry is pruned: remember_choices returns first


def count(db, table, number):
    column = 'count(*)' if table == 'copy' else 'coalesce(sum(x.quantity), 0)'
    return db.execute(f'SELECT {column} FROM main.{table} x JOIN main.item i ON i.id=x.item_id WHERE i.born_key=? AND x.archived_at IS NULL', (number,)).fetchone()[0]
