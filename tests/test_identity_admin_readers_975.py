"""Pins the plain-words refusals, the merge-target search and the variant search of identity_admin before their helpers are shared (#975).
Invented data only."""
import pytest

from brickwork.core import identity_admin
from tests.app4 import RICH, app4, client, coll, make_pair, world  # noqa: F401  (the fixtures)


@pytest.fixture
def pair(tmp_path):
    extra = {'minifigs': [['fig-000005', 'Syn Reissue Figure', 1, '']], 'inventories': [*RICH['inventories'], [99001, 1, 'fig-000005']],
             'inventory_parts': [*RICH['inventory_parts'], [99001, '3023', 15, 1, 'False', '']]}
    return make_pair(tmp_path, rich=True, extra_dump=extra)


def test_the_refusal_explainers_pin_both_full_sentences_and_the_searches_pin_their_dicts(coll, world):
    db = coll.db
    for text, who in (('copy abc holds item 5 for both items · more', 'One of your copies holds item 5 for both items'),
                      ('loose figure abc holds item 5 for both items', 'One of your loose figures holds item 5 for both items'),
                      ('fetched part list abc holds item 5 for both items', 'A fetched part list holds item 5 for both items'),
                      ('fetched figure list abc holds item 5 for both items', 'A fetched figure list holds item 5 for both items')):
        assert identity_admin.explain_refusal(db, text, world.brick, world.figure) == who + '. Correct that line by hand first, then merge again.'
        assert identity_admin.explain_variant_refusal(db, text, world.brick, world.figure) == who + '. Correct that line by hand first, then change the variant.'
    assert identity_admin.explain_refusal(db, 'merged already', 987654321, world.figure) == 'item 987654321 is merged into another item already.'
    assert identity_admin.explain_refusal(db, 'merged already', world.brick, world.figure).endswith(' is merged into another item already.')
    assert identity_admin.explain_variant_refusal(db, 'is merged already', 987654321, world.figure) == 'item 987654321 is merged into another item already.'
    wide = coll.local('part', 'Wide Brick Frame', born_key='wf1')
    narrow = coll.local('part', 'Narrow Frame', born_key='nf1')
    coll.local('minifigure', 'Wide Brick Figure', born_key='wf2')
    assert identity_admin.survivors(db, world.brick, 'wide brick') == [
        dict(item_id=wide, how='search', name='Wide Brick Frame', number_text='wf1 (BrickLink)', image=None, kind='part', year=None)]
    assert identity_admin.survivors(db, world.brick, 'frame') == [
        dict(item_id=narrow, how='search', name='Narrow Frame', number_text='nf1 (BrickLink)', image=None, kind='part', year=None),
        dict(item_id=wide, how='search', name='Wide Brick Frame', number_text='wf1 (BrickLink)', image=None, kind='part', year=None)]
    assert identity_admin.survivors(db, world.brick, 'nothing-like-this') == []
    reissue = coll.item('minifigs', 'fig-000005')
    assert identity_admin.variants(db, world.figure, 'syn') == [
        dict(item_id=reissue, how='search', name='Syn Reissue Figure', number_text='fig-000005', image=None, kind='minifigure', year=None)]
    assert identity_admin.variants(db, world.figure, '') == []


WAIT = 'A job for one of these items {} (job 7). Wait for it to finish{}, then {}.'
BULK, DOWNLOAD = ', or cancel the bulk action in Jobs', ', or cancel the download where you started it'


@pytest.mark.parametrize('detail, what, hint', [
    ('bricklink_subsets, running', 'is still running', ''), ('rebrickable_set, queued', 'is queued', ''),
    ('item, queued, batched', 'is queued', BULK), ('item, waiting_for_budget, batched', "is waiting for the day's budget", BULK),
    ('item, queued', 'is queued', ''), ('item, running, batched', 'is still running', ''), ('item, running', 'is still running', ''),
    ('instruction_download, queued', 'is queued', DOWNLOAD), ('instruction_download, running', 'is still running', '')])
def test_the_refusal_points_to_a_cancel_only_where_one_works(coll, world, detail, what, hint):
    db = coll.db
    text = f'job 7 ({detail}) is still in flight for item 5 · wait for it to finish, then try again'
    assert identity_admin.explain_refusal(db, text, world.brick, world.figure) == WAIT.format(what, hint, 'merge')
    assert identity_admin.explain_variant_refusal(db, text, world.brick, world.figure) == WAIT.format(what, hint, 'change the variant')
    assert identity_admin._job_wait(text, 'unmerge') == WAIT.format(what, hint, 'unmerge')


def test_a_fetch_job_waiting_to_retry_is_not_called_running(coll, world):
    text = 'job 7 (bricklink_subsets, waiting to retry) is still in flight for item 5 · wait for it to finish, then try again'
    assert identity_admin._job_wait(text, 'merge') == 'A job for one of these items is waiting to retry (job 7). Wait for it to finish, then merge.'


def _job(coll, kind, state, payload='{}', retry_at=None, item=None):
    coll.sql("INSERT INTO job(source,kind,item_id,state,payload,retry_at,via,created_at,updated_at) VALUES('bricklink',?,?,?,?,?,'app',"
             "'2026-01-01T00:00:00.000Z','2026-01-01T00:00:00.000Z')", (kind, item, state, payload, retry_at))
    return coll.db.execute('SELECT max(id) FROM main.job').fetchone()[0]


@pytest.mark.parametrize('kind, state, payload, retry_at, hint, what', [
    ('bricklink_subsets', 'queued', '{"number": "1-1"}', None, '', 'is queued'),
    ('bricklink_subsets', 'failed', '{"number": "1-1"}', '2999-01-01T00:00:00.000Z', '', 'is waiting to retry'),
    ('item', 'queued', '{"batch": "b1"}', None, BULK, 'is queued'),
    ('item', 'queued', 'not json', None, '', 'is queued'),
    ('item', 'queued', '{}', None, '', 'is queued'),
    ('item', 'running', '{"batch": "b1"}', None, '', 'is still running')])
def test_unmerge_blocker_reads_the_real_job(coll, world, kind, state, payload, retry_at, hint, what):
    db = coll.db
    loser = coll.local('part', 'Merged Away', born_key='ma1')
    merge = identity_admin.merge_item(db, loser, world.brick)['merge_id']
    assert identity_admin.unmerge_blocker(db, merge) is None
    job = _job(coll, kind, state, payload, retry_at, world.brick)
    assert identity_admin.unmerge_blocker(db, merge) == f'A job for one of these items {what} (job {job}). Wait for it to finish{hint}, then unmerge.'


def test_a_download_job_without_an_item_leaves_the_item_out_of_the_refusal(coll, world):
    from brickwork.store4.errors import MergeRefused
    from brickwork.store4 import merge
    db = coll.db
    local = coll.local('set', 'Local set', born_key='instructions-1')
    search = coll.sql("INSERT INTO job(source,kind,item_id,state,via,created_at,updated_at) VALUES('import','instruction_search',?,'done','app','2026-01-01T00:00:00.000Z','2026-01-01T00:00:00.000Z')",
                      (local,)).lastrowid
    coll.sql('INSERT INTO instruction_search(job_id,item_id,updated_at) VALUES(?,?,?)', (search, local, '2026-01-01T00:00:00.000Z'))
    cid = coll.sql("INSERT INTO instruction_candidate(item_id,search_job,source,title,booklet,booklets,url) VALUES(?,?,'import','Booklet',1,1,'u')",
                   (local, search)).lastrowid
    job = _job(coll, 'instruction_download', 'queued')
    db.execute("INSERT INTO job_step(job_id,name,position,state,sources,updated_at) VALUES(?,?,0,'queued','[]','2026-01-01T00:00:00.000Z')", (job, str(cid)))
    db.commit()
    with pytest.raises(MergeRefused) as refused:
        merge._refuse_active_jobs(db, local)
    assert str(refused.value) == f'job {job} (instruction_download, queued) is still in flight · wait for it to finish, then try again'
    assert identity_admin._job_wait(str(refused.value), 'merge') == (
        f'A job for one of these items is queued (job {job}). Wait for it to finish{DOWNLOAD}, then merge.')


def test_jobs_cancel_is_offered_only_when_it_would_stop_every_job_in_flight(coll, world):
    # #1250 (item 21): Jobs' Cancel skips a queued job with an owner row, and the refusal counts every job in flight, not only the first.
    from brickwork.store4.errors import MergeRefused
    from brickwork.store4 import merge
    db = coll.db
    first = _job(coll, 'item', 'queued', '{"batch": "b1"}', item=world.brick)
    with pytest.raises(MergeRefused) as refused:
        merge._refuse_active_jobs(db, world.brick)
    assert identity_admin._job_wait(str(refused.value), 'merge') == WAIT.replace('7', str(first)).format('is queued', BULK, 'merge')
    second = _job(coll, 'item', 'waiting_for_budget', '{"batch": "b1"}', item=world.brick)
    with pytest.raises(MergeRefused) as refused:
        merge._refuse_active_jobs(db, world.brick)
    assert identity_admin._job_wait(str(refused.value), 'merge') == (
        f'Jobs for these items are still in flight (job {first} and 1 more). Wait for them to finish{BULK}, then merge.')
    coll.sql("INSERT INTO job_owner(job_id,pid,claimed_at) VALUES(?,1,'2026-01-01T00:00:00.000Z')", (first,))
    with pytest.raises(MergeRefused) as refused:
        merge._refuse_active_jobs(db, world.brick)
    assert identity_admin._job_wait(str(refused.value), 'merge') == (
        f'Jobs for these items are still in flight (job {first} and 1 more). Wait for them to finish, then merge.')
    assert second


def test_jobs_in_two_batches_get_no_bulk_cancel_hint(coll, world):
    # #1250 review: Cancel in Jobs stops one batch, so jobs of two batches are not all stopped by it.
    from brickwork.store4.errors import MergeRefused
    from brickwork.store4 import merge
    first = _job(coll, 'item', 'queued', '{"batch": "b1"}', item=world.brick)
    _job(coll, 'item', 'queued', '{"batch": "b2"}', item=world.brick)
    with pytest.raises(MergeRefused) as refused:
        merge._refuse_active_jobs(coll.db, world.brick)
    assert identity_admin._job_wait(str(refused.value), 'merge') == (
        f'Jobs for these items are still in flight (job {first} and 1 more). Wait for them to finish, then merge.')
