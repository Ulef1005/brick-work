"""#1099 slice 5 part A: the `omr` step of the item job (OMR lookup, model download, spacing, waits, batches)."""
from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import sqlite3
from urllib.error import URLError

import pytest

from brickwork.core import add, admin, drainer, model_fetch, models3d, omr_list, omr_source, pipeline
from brickwork.core.instruction_sources import RetryAfter
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction
from brickwork.store4 import jobs, omr, reconcile_job
from brickwork.store4.connect import now
from brickwork.web import admin_ops
from tests.app4 import Coll, app4, coll, pair  # noqa: F401

NUMBER = '1000-1'
PAGE = f'https://library.ldraw.org/omr/set/{NUMBER}'
MAIN = 'https://library.ldraw.org/media/omr_models/123/10294-1.mpd'
ALT = 'https://library.ldraw.org/media/omr_models/124/10294-1-alt.mpd'
MODEL = (b'0 Titanic\n0 Name: 10294-1.mpd\n0 Author: Jane Doe [jdoe]\n'
         b'0 !LICENSE Redistributable under CCAL version 2.0 : see CAreadme.txt\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n')
LIST = omr.LIST_URL
PAST = '2000-01-01T00:00:00.000Z'


def _list(*rows):
    """The OMR's list with a row per (set number, id, file stem, title), and one row of a set no test looks up."""
    lines = [','.join(omr.LIST_HEADER)]
    for number, i, stem, title in (('77-1', 1, '77-1', 'Main Model'), *rows):
        lines.append(f'{number},"A set","{title}",https://library.ldraw.org/media/omr_models/{i}/{stem}.mpd?v=1758937603,false,false,false')
    return ('\n'.join(lines) + '\n').encode()


ONE = _list((NUMBER, 123, '10294-1', 'Main Model'))
TWO = _list((NUMBER, 123, '10294-1', 'Main Model'), (NUMBER, 124, '10294-1-alt', 'Alternate Build'))
NO_MODELS = _list()
CHANGED = b'<html><body><div>A brand new page design</div></body></html>\n'


class FakeOmr:
    """The adapter: a reply per URL (bytes, an exception to raise, or a list taken in turn whose last entry repeats)."""

    def __init__(self, replies):
        self.replies, self.calls = dict(replies), []

    def fetch_list(self, url, limit, *, etag=None, last_modified=None):
        return {'body': self._reply(url, limit), 'etag': '"1"', 'last_modified': None}

    def fetch(self, url, limit):
        return self._reply(url, limit)

    def _reply(self, url, limit):
        self.calls.append(url)
        reply = self.replies[url]
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        if isinstance(reply, BaseException):
            raise reply
        if len(reply) > limit:
            raise ValueError('Response exceeds the download limit')
        return reply


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """No live fetch, no adapter or list left over, a fresh spacing table and a fake clock whose `sleep` moves it; `utc` is the list's clock."""
    monkeypatch.delenv('BW_OMR_FETCH', raising=False)
    monkeypatch.setattr(omr_source, 'ADAPTER', None)
    monkeypatch.setattr(model_fetch, '_LAST_REQUEST', {})
    monkeypatch.setattr(omr, 'MIN_ROWS', 1)
    omr_list.reset()
    state = {'now': 1000.0, 'sleeps': [], 'utc': datetime.now(timezone.utc)}
    monkeypatch.setattr(omr_list, 'utcnow', lambda: state['utc'])

    def sleep(seconds):
        state['sleeps'].append(seconds)
        state['now'] += seconds

    monkeypatch.setattr(model_fetch, 'sleep', sleep)
    monkeypatch.setattr(model_fetch, 'monotonic', lambda: state['now'])
    yield state
    omr_list.reset()


@pytest.fixture
def one_attempt(monkeypatch):
    """A job that fails on its first bad answer instead of waiting for another try."""
    monkeypatch.setattr(model_fetch, 'MAX_ATTEMPTS', 1)


@pytest.fixture
def db(coll):
    return coll.db


def _adapter(monkeypatch, replies):
    fake = FakeOmr(replies)
    monkeypatch.setattr(omr_source, 'ADAPTER', fake)
    return fake


def _set(db, number=NUMBER):
    """A catalogue set (projected) or a local set without a number."""
    c = Coll(db)
    if number is None:
        return c.local('set', 'Set without number')
    return c.project(c.item('sets', number))


def _queue(db, item_ids, download=True, batch=None):
    with transaction(db):
        return model_fetch.queue(db, item_ids, download=download, batch=batch, via='app', actor=None)


def _run(db, job):
    status = pipeline.Pipeline(db).run(job)
    [step] = status['steps']
    return status, step


def _due(db, job):
    with transaction(db):
        db.execute('UPDATE main.job SET retry_at=? WHERE id=?', (PAST, job))
        db.execute('UPDATE main.job_step SET retry_at=? WHERE job_id=?', (PAST, job))


def _payload(db, job):
    return json.loads(pipeline.Pipeline(db).status(job)['payload'])


def _models_folder(db):
    return Path(media_root(db)) / 'data' / 'models'


def _omr_jobs(db, item_id):
    return db.execute(
        "SELECT j.id, j.payload FROM main.job j JOIN main.job_step s ON s.job_id=j.id WHERE j.item_id=? AND s.name='omr' ORDER BY j.id",
        (item_id,),
    ).fetchall()


def test_set_with_a_model_ends_pending_with_its_file(db, monkeypatch):
    _adapter(monkeypatch, {LIST: ONE, MAIN: MODEL})
    item = _set(db)
    [job] = _queue(db, [item])
    assert _payload(db, job) == {'steps': ['omr'], 'download': True}
    status, step = _run(db, job)
    assert (status['state'], step['name'], step['state'], step['error_code']) == ('done', 'omr', 'done', None)
    [row] = models3d.for_item(db, item)
    assert row['state'] == 'pending'
    assert row['source_path'] == f"data/models/{row['id']}.mpd"
    assert (row['author'], row['licence']) == ('Jane Doe [jdoe]', 'CC BY 2.0')
    assert (row['omr_file'], row['omr_url']) == ('10294-1.mpd', MAIN)
    assert (Path(media_root(db)) / row['source_path']).read_bytes() == MODEL
    assert not list(_models_folder(db).glob('*.part'))
    assert db.execute("SELECT count(*) FROM main.job_step WHERE name='convert'").fetchone()[0] == 1


def test_a_downloaded_file_is_not_fetched_again(db, monkeypatch):
    fake = _adapter(monkeypatch, {LIST: ONE, MAIN: MODEL})
    item = _set(db)
    for _ in range(2):
        [job] = _queue(db, [item])
        assert _run(db, job)[1]['state'] == 'done'
    assert fake.calls == [LIST, MAIN]
    assert [row['state'] for row in models3d.for_item(db, item)] == ['pending']


def test_a_model_downloaded_before_the_list_is_kept_as_it_is(db, monkeypatch):
    """#1811: the list gives the file name, url, title and flags the set pages gave, so a stored model is the same model."""
    fake = _adapter(monkeypatch, {LIST: ONE, MAIN: MODEL})
    item = _set(db)
    with transaction(db):
        [row] = models3d.put_lookup(db, item, {'models': [{'omr_file': '10294-1.mpd', 'url': MAIN, 'title': 'Main Model', 'flags': []}]})
        path = f"data/models/{row['id']}.mpd"
        before = models3d.set_pending(db, row['id'], source_path=path, author='Jane Doe [jdoe]', licence='CC BY 2.0')
    _models_folder(db).mkdir(parents=True, exist_ok=True)
    (Path(media_root(db)) / path).write_bytes(MODEL)
    [job] = _queue(db, [item])
    assert _run(db, job)[1]['state'] == 'done'
    [after] = models3d.for_item(db, item)
    assert {**after, 'fetched_at': None} == {**before, 'fetched_at': None}
    assert fake.calls == [LIST]


def test_a_set_gone_from_the_list_keeps_its_model(db, monkeypatch, clock):
    fake = _adapter(monkeypatch, {LIST: [ONE, _list(('78-1', 2, '78-1', 'Main Model'))], MAIN: MODEL})
    item = _set(db)
    [job] = _queue(db, [item])
    _run(db, job)
    before = models3d.for_item(db, item)
    clock['utc'] += timedelta(hours=25)
    [job] = _queue(db, [item])
    step = _run(db, job)[1]
    assert (step['state'], step['error']) == ('done', None)
    assert fake.calls == [LIST, MAIN, LIST]
    assert models3d.for_item(db, item) == before
    assert (Path(media_root(db)) / before[0]['source_path']).read_bytes() == MODEL


def test_a_check_of_many_sets_sends_one_list_request(db, monkeypatch):
    numbers = ('1000-1', '1000-2', '2070-1')
    fake = _adapter(monkeypatch, {LIST: _list(*((number, n, number, 'Main Model') for n, number in enumerate(numbers, 10)))})
    items = [_set(db, number) for number in numbers]
    for job in _queue(db, items, download=False):
        assert _run(db, job)[0]['state'] == 'done'
    assert fake.calls == [LIST]
    assert [[row['omr_file'] for row in models3d.for_item(db, item)] for item in items] == [[f'{number}.mpd'] for number in numbers]
    assert (Path(media_root(db)) / 'data' / 'omr' / 'list.json').is_file()


@pytest.mark.parametrize('reply', [URLError('down'), omr.OmrHttpStatus(500), omr.OmrHttpStatus(404), RetryAfter('120'), ValueError('too long'), CHANGED])
def test_a_check_of_many_sets_shares_a_failed_list_request(db, monkeypatch, reply):
    fake = _adapter(monkeypatch, {LIST: reply})
    items = [_set(db, number) for number in ('1000-1', '1000-2', '2070-1')]
    with transaction(db):
        models3d.put_lookup(db, items[0], {'models': [{'omr_file': '10294-1.mpd', 'url': MAIN, 'title': 'Main Model', 'flags': []}]})
    before = models3d.for_item(db, items[0])
    for job in _queue(db, items):
        assert _run(db, job)[0]['state'] == 'waiting_for_budget'
    assert fake.calls == [LIST]
    assert [models3d.for_item(db, item) for item in items] == [before, [], []]


@pytest.mark.parametrize('reply', [URLError('down'), omr.OmrHttpStatus(500), RetryAfter('120'), ValueError('too long'), CHANGED])
def test_a_failed_list_request_goes_on_with_the_last_good_list(db, monkeypatch, clock, reply):
    rows = (NUMBER, 123, '10294-1', 'Main Model'), (NUMBER, 124, '10294-1-alt', 'Alternate Build'), ('1000-2', 125, '1000-2', 'Main Model')
    fake = _adapter(monkeypatch, {LIST: [_list(*rows), reply]})
    item, other = _set(db), _set(db, '1000-2')
    [job] = _queue(db, [item], download=False)
    _run(db, job)
    before = [{**row, 'fetched_at': None} for row in models3d.for_item(db, item)]
    clock['utc'] += timedelta(hours=25)
    for job in _queue(db, [item, other], download=False):
        assert _run(db, job)[0]['state'] == 'done'
    assert fake.calls == [LIST, LIST]
    assert [{**row, 'fetched_at': None} for row in models3d.for_item(db, item)] == before
    assert len(before) == 2
    assert [row['omr_file'] for row in models3d.for_item(db, other)] == ['1000-2.mpd']          # answered from the last good list


def test_model_files_wait_as_long_as_the_list_request_was_told_to(db, monkeypatch, clock):
    fake = _adapter(monkeypatch, {LIST: [ONE, RetryAfter('120')], MAIN: MODEL})
    item = _set(db)
    [job] = _queue(db, [item], download=False)
    _run(db, job)
    clock['utc'] += timedelta(hours=25)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['error']) == ('waiting_for_budget', model_fetch.ASKED_TO_WAIT)
    assert fake.calls == [LIST, LIST]
    clock['utc'] += timedelta(seconds=121)                # over, though the list itself is left alone for an hour
    _due(db, job)
    assert _run(db, job)[1]['state'] == 'done'
    assert fake.calls == [LIST, LIST, MAIN]


def test_a_model_file_404_marks_its_row_failed_and_the_step_done(coll, db, monkeypatch):
    coll.add_copy(NUMBER)
    both = _list((NUMBER, 123, '10294-1', 'Main Model'), (NUMBER, 124, '10294-1-alt', 'Alternate Build'), ('1000-2', 123, '10294-1', 'Main Model'))
    _adapter(monkeypatch, {LIST: both, MAIN: MODEL, ALT: omr.OmrHttpStatus(404)})
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('done', 'done', None)
    assert '1 of 2' in step['error'] and 'not available' in step['error']
    rows = models3d.for_item(db, item)
    assert [(row['omr_file'], row['state']) for row in rows] == [('10294-1.mpd', 'pending'), ('10294-1-alt.mpd', 'failed')]
    assert rows[1]['source_path'] is None
    assert sorted(path.name for path in _models_folder(db).iterdir()) == [f"{rows[0]['id']}.mpd"]

    coll.add_copy('1000-2')
    only_failed = _set(db, '1000-2')
    _adapter(monkeypatch, {MAIN: omr.OmrHttpStatus(404)})
    [only_job] = _queue(db, [only_failed])
    assert _run(db, only_job)[1]['state'] == 'done'
    [failed_row] = models3d.for_item(db, only_failed)
    assert (failed_row['state'], failed_row['source_path']) == ('failed', None)
    assert model_fetch.download_found(db, None, via='test')[1] == []


def test_another_status_on_a_model_file_is_a_network_error(db, monkeypatch):
    _adapter(monkeypatch, {LIST: ONE, MAIN: omr.OmrHttpStatus(500)})
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state']) == ('waiting_for_budget', 'waiting_for_budget')
    assert [row['state'] for row in models3d.for_item(db, item)] == ['found']


def test_a_set_not_in_the_list_ends_done_with_a_none_row(db, monkeypatch):
    _adapter(monkeypatch, {LIST: NO_MODELS})
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('done', 'done', None)
    assert step['error'] == 'The OMR has no 3D model of this set yet'
    [row] = models3d.for_item(db, item)
    assert (row['state'], row['omr_url'], row['source_path']) == ('none', omr.OMR_SETS_URL, None)


@pytest.mark.parametrize('reply', [CHANGED, ONE[:-20], ValueError('Download took too long')])
def test_an_unreadable_list_waits_twice_then_fails_and_can_be_retried(db, monkeypatch, clock, reply):
    fake = _adapter(monkeypatch, {LIST: reply})
    item = _set(db)
    [job] = _queue(db, [item])
    for _ in range(2):
        status, step = _run(db, job)
        assert (status['state'], step['state'], step['error_code']) == ('waiting_for_budget', 'waiting_for_budget', 'budget')
        assert step['error'] == 'The list of 3D models could not be read · trying again later'
        _due(db, job)
        clock['utc'] += model_fetch.NETWORK_PAUSE
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('failed', 'failed', 'invalid_reply')
    assert step['error'] == 'The list of 3D models could not be read'
    assert fake.calls == [LIST] * 3
    assert models3d.for_item(db, item) == []
    pipeline.Pipeline(db).queue_retry(job, 'omr')
    assert pipeline.Pipeline(db).status(job)['steps'][0]['state'] == 'queued'
    clock['utc'] += model_fetch.NETWORK_PAUSE
    fake.replies.update({LIST: ONE, MAIN: MODEL})
    status, step = _run(db, job)
    assert (status['state'], step['state']) == ('done', 'done')
    assert [row['state'] for row in models3d.for_item(db, item)] == ['pending']


def test_a_file_over_the_limit_fails_and_leaves_no_file(db, monkeypatch):
    _adapter(monkeypatch, {LIST: ONE, MAIN: MODEL})
    monkeypatch.setattr(model_fetch, 'FILE_LIMIT', 16)
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('failed', 'failed', 'source_error')
    assert [row['state'] for row in models3d.for_item(db, item)] == ['found']
    folder = _models_folder(db)
    assert not folder.exists() or not any(folder.iterdir())


def test_a_refused_write_leaves_no_file(db, monkeypatch):
    _adapter(monkeypatch, {LIST: ONE, MAIN: MODEL})

    def refuse(*args, **kwargs):
        raise ValueError('set_model refused the row')

    monkeypatch.setattr(models3d, 'set_pending', refuse)
    item = _set(db)
    [job] = _queue(db, [item])
    assert _run(db, job)[1]['state'] == 'failed'
    assert [row['state'] for row in models3d.for_item(db, item)] == ['found']
    assert not any(_models_folder(db).iterdir())


def test_a_live_job_is_not_queued_twice_and_a_download_request_upgrades_it(db, monkeypatch):
    _adapter(monkeypatch, {})
    item = _set(db)
    [job] = _queue(db, [item], download=False)
    assert _payload(db, job)['download'] is False
    assert _queue(db, [item], download=False) == []
    assert _payload(db, job)['download'] is False
    assert _queue(db, [item], download=True) == []
    assert _payload(db, job)['download'] is True
    assert db.execute('SELECT count(*) FROM main.job WHERE item_id=?', (item,)).fetchone()[0] == 1


def test_a_download_asked_while_the_lookup_runs_is_done_by_the_same_job(db, monkeypatch):
    item = _set(db)
    _adapter(monkeypatch, {})
    [job] = _queue(db, [item], download=False)
    upgraded = []

    class UpgradingOmr(FakeOmr):
        def fetch_list(self, url, limit, **known):
            if not upgraded:
                upgraded.append(_queue(db, [item], download=True))
            return super().fetch_list(url, limit, **known)

    fake = UpgradingOmr({LIST: ONE, MAIN: MODEL})
    monkeypatch.setattr(omr_source, 'ADAPTER', fake)
    status, step = _run(db, job)
    assert upgraded == [[]]
    assert (status['state'], step['state']) == ('done', 'done')
    assert MAIN in fake.calls
    [row] = models3d.for_item(db, item)
    assert row['state'] == 'pending'
    assert (Path(media_root(db)) / row['source_path']).read_bytes() == MODEL
    assert [j['id'] for j in _omr_jobs(db, item)] == [job]


def test_a_download_asked_after_the_run_decided_is_queued_as_a_new_job(db, monkeypatch):
    item = _set(db)
    fake = _adapter(monkeypatch, {LIST: ONE, MAIN: MODEL})
    [job] = _queue(db, [item], download=False)
    queued = []
    real_finish = pipeline.Pipeline._finish

    def finish(self, finished_job):
        if finished_job == job and not queued:
            queued.append(_queue(db, [item], download=True))
        return real_finish(self, finished_job)

    monkeypatch.setattr(pipeline.Pipeline, '_finish', finish)
    status, step = _run(db, job)
    assert len(queued) == 1 and len(queued[0]) == 1
    [new_job] = queued[0]
    assert new_job != job
    assert (status['state'], step['state']) == ('done', 'done')
    assert _payload(db, job)['download_closed'] is True
    assert _payload(db, job)['download'] is False
    assert MAIN not in fake.calls
    assert models3d.for_item(db, item)[0]['state'] == 'found'
    assert pipeline.Pipeline(db).status(new_job)['state'] in pipeline.LIVE_STATES
    assert _payload(db, new_job)['download'] is True
    assert [j['id'] for j in _omr_jobs(db, item)] == [job, new_job]

    status2, step2 = _run(db, new_job)
    assert (status2['state'], step2['state']) == ('done', 'done')
    [row] = models3d.for_item(db, item)
    assert row['state'] == 'pending'
    assert (Path(media_root(db)) / row['source_path']).read_bytes() == MODEL


def test_a_download_asked_after_a_failed_lookup_is_queued_as_a_new_job(db, monkeypatch, one_attempt):
    item = _set(db)
    _adapter(monkeypatch, {LIST: CHANGED})
    [job] = _queue(db, [item], download=False)
    queued = []
    real_finish = pipeline.Pipeline._finish

    def finish(self, finished_job):
        if finished_job == job and not queued:
            queued.append(_queue(db, [item], download=True))
        return real_finish(self, finished_job)

    monkeypatch.setattr(pipeline.Pipeline, '_finish', finish)
    status, step = _run(db, job)
    assert len(queued) == 1 and len(queued[0]) == 1
    [new_job] = queued[0]
    assert new_job != job
    assert (status['state'], step['state'], step['error_code']) == ('failed', 'failed', 'invalid_reply')
    assert _payload(db, job)['download_closed'] is True
    assert _payload(db, job)['download'] is False
    assert pipeline.Pipeline(db).status(new_job)['state'] in pipeline.LIVE_STATES
    assert _payload(db, new_job)['download'] is True
    assert [j['id'] for j in _omr_jobs(db, item)] == [job, new_job]


def test_a_download_asked_after_a_skipped_run_is_queued_as_a_new_job(db, monkeypatch):
    fake = _adapter(monkeypatch, {})
    item = _set(db, number=None)
    [job] = _queue(db, [item], download=False)
    queued = []
    real_finish = pipeline.Pipeline._finish

    def finish(self, finished_job):
        if finished_job == job and not queued:
            queued.append(_queue(db, [item], download=True))
        return real_finish(self, finished_job)

    monkeypatch.setattr(pipeline.Pipeline, '_finish', finish)
    status, step = _run(db, job)
    assert len(queued) == 1 and len(queued[0]) == 1
    [new_job] = queued[0]
    assert new_job != job
    assert (status['state'], step['state'], step['error']) == ('done', 'done', model_fetch.NO_NUMBER)
    assert _payload(db, job)['download_closed'] is True
    assert _payload(db, job)['download'] is False
    assert fake.calls == []
    assert pipeline.Pipeline(db).status(new_job)['state'] in pipeline.LIVE_STATES
    assert _payload(db, new_job)['download'] is True
    assert [j['id'] for j in _omr_jobs(db, item)] == [job, new_job]


def test_a_download_upgrade_racing_a_failed_lookup_is_requeued(db, monkeypatch, one_attempt):
    item = _set(db)
    _adapter(monkeypatch, {LIST: CHANGED})
    [job] = _queue(db, [item], download=False)
    upgraded = []
    real_close = model_fetch._close_download

    def close(conn, current_job, *args, **kwargs):
        if current_job.get('id') == job and not upgraded:
            with transaction(db):
                upgraded.append(model_fetch.queue(db, [item], download=True, via='app'))
        return real_close(conn, current_job, *args, **kwargs)

    monkeypatch.setattr(model_fetch, '_close_download', close)
    status, step = _run(db, job)
    assert upgraded == [[]]
    assert (status['state'], step['state'], step['error_code']) == ('failed', 'failed', 'invalid_reply')
    assert _payload(db, job)['download'] is False
    assert _payload(db, job)['download_closed'] is True
    rows = _omr_jobs(db, item)
    assert len(rows) == 2 and rows[0]['id'] == job
    new_job = rows[1]['id']
    assert new_job != job
    assert pipeline.Pipeline(db).status(new_job)['state'] in pipeline.LIVE_STATES
    assert _payload(db, new_job)['download'] is True


def test_a_download_upgrade_taken_by_the_run_is_not_queued_again_when_it_fails(db, monkeypatch):
    _adapter(monkeypatch, {LIST: ONE})
    item = _set(db)
    [job] = _queue(db, [item], download=False)
    real_put = models3d.put_lookup

    def put(conn, *args, **kwargs):
        model_fetch.queue(conn, [item], download=True, via='app')          # arrives before the run re-reads its payload
        return real_put(conn, *args, **kwargs)

    def broken(*args, **kwargs):
        raise ValueError('The model file is too large')

    monkeypatch.setattr(model_fetch.models3d, 'put_lookup', put)
    monkeypatch.setattr(model_fetch, '_download_all', broken)
    status, step = _run(db, job)
    assert (status['state'], step['error_code']) == ('failed', 'source_error')
    assert [row['id'] for row in _omr_jobs(db, item)] == [job]


def test_a_late_upgrade_for_a_set_that_cannot_be_queued_keeps_the_result(db, monkeypatch, one_attempt):
    _adapter(monkeypatch, {LIST: CHANGED})
    item = _set(db)
    [job] = _queue(db, [item], download=False)
    real_close = model_fetch._close_download

    def gone(*args, **kwargs):
        raise ValueError('Choose an existing set')

    def close(conn, current_job, *args, **kwargs):
        with transaction(db):
            model_fetch.queue(db, [item], download=True, via='app')
        monkeypatch.setattr(model_fetch, 'queue', gone)
        return real_close(conn, current_job, *args, **kwargs)

    monkeypatch.setattr(model_fetch, '_close_download', close)
    status, step = _run(db, job)
    assert (status['state'], step['error_code']) == ('failed', 'invalid_reply')
    assert _payload(db, job)['download_closed'] is True


def test_a_download_upgrade_racing_a_skipped_run_is_requeued(db, monkeypatch):
    fake = _adapter(monkeypatch, {})
    item = _set(db, number=None)
    [job] = _queue(db, [item], download=False)
    upgraded = []
    real_close = model_fetch._close_download

    def close(conn, current_job, *args, **kwargs):
        if current_job.get('id') == job and not upgraded:
            with transaction(db):
                upgraded.append(model_fetch.queue(db, [item], download=True, via='app'))
        return real_close(conn, current_job, *args, **kwargs)

    monkeypatch.setattr(model_fetch, '_close_download', close)
    status, step = _run(db, job)
    assert upgraded == [[]]
    assert (status['state'], step['state'], step['error']) == ('done', 'done', model_fetch.NO_NUMBER)
    assert fake.calls == []
    assert _payload(db, job)['download'] is False
    assert _payload(db, job)['download_closed'] is True
    rows = _omr_jobs(db, item)
    assert len(rows) == 2 and rows[0]['id'] == job
    new_job = rows[1]['id']
    assert new_job != job
    assert pipeline.Pipeline(db).status(new_job)['state'] in pipeline.LIVE_STATES
    assert _payload(db, new_job)['download'] is True


def test_a_failing_download_job_is_not_requeued(db, monkeypatch, one_attempt):
    item = _set(db)
    _adapter(monkeypatch, {LIST: CHANGED})
    [job] = _queue(db, [item], download=True)
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('failed', 'failed', 'invalid_reply')
    assert [j['id'] for j in _omr_jobs(db, item)] == [job]
    assert _payload(db, job)['download'] is True


def test_a_lookup_only_request_reuses_a_closed_live_job(db, monkeypatch):
    _adapter(monkeypatch, {})
    item = _set(db)
    [job] = _queue(db, [item], download=False)
    with transaction(db):
        payload = {**_payload(db, job), 'download_closed': True}
        db.execute('UPDATE main.job SET payload=?, updated_at=? WHERE id=?', (json.dumps(payload), now(), job))
    assert _queue(db, [item], download=False) == []
    assert [j['id'] for j in _omr_jobs(db, item)] == [job]
    assert _payload(db, job)['download'] is False
    [second] = _queue(db, [item], download=True)
    assert second != job
    assert _queue(db, [item], download=True) == []
    assert [j['id'] for j in _omr_jobs(db, item)] == [job, second]


def test_the_second_request_to_the_omr_waits_two_seconds(db, monkeypatch, clock):
    fake = _adapter(monkeypatch, {LIST: ONE, MAIN: MODEL})
    item = _set(db)
    [job] = _queue(db, [item])
    _run(db, job)
    assert fake.calls == [LIST, MAIN]
    assert clock['sleeps'] == [2.0] == [model_fetch.DELAY]


def test_retry_after_makes_the_step_wait(db, monkeypatch):
    _adapter(monkeypatch, {LIST: RetryAfter('120')})
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('waiting_for_budget', 'waiting_for_budget', 'budget')
    assert step['retry_at'] > now() and status['retry_at'] == step['retry_at']
    assert models3d.for_item(db, item) == []


def test_a_network_error_waits_twice_then_fails(db, monkeypatch, clock):
    fake = _adapter(monkeypatch, {LIST: URLError('the OMR is down')})
    item = _set(db)
    [job] = _queue(db, [item])
    for _ in range(2):
        status, step = _run(db, job)
        assert (status['state'], step['state']) == ('waiting_for_budget', 'waiting_for_budget')
        assert step['error'] == 'The OMR did not answer · trying again later'
        _due(db, job)
        clock['utc'] += model_fetch.NETWORK_PAUSE
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('failed', 'failed', 'source_error')
    assert fake.calls == [LIST] * 3


def test_without_an_adapter_nothing_is_queued_and_the_step_is_skipped(db, monkeypatch):
    item = _set(db)
    assert _queue(db, [item]) == []
    assert db.execute('SELECT count(*) FROM main.job WHERE item_id=?', (item,)).fetchone()[0] == 0
    _adapter(monkeypatch, {})
    [job] = _queue(db, [item])
    monkeypatch.setattr(omr_source, 'ADAPTER', None)
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error']) == ('done', 'done', model_fetch.NO_SOURCE)
    assert models3d.for_item(db, item) == []


def test_a_set_without_a_number_is_skipped(db, monkeypatch):
    fake = _adapter(monkeypatch, {})
    item = _set(db, number=None)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error']) == ('done', 'done', model_fetch.NO_NUMBER)
    assert fake.calls == []


def test_a_batch_shows_as_one_card_and_can_be_cancelled(db, monkeypatch):
    _adapter(monkeypatch, {})
    sets = [_set(db, '1000-1'), _set(db, '1000-2')]
    batch = pipeline.new_batch('omr')
    jobs = _queue(db, sets, batch=batch)
    assert len(jobs) == 2
    assert _payload(db, jobs[0]) == {'steps': ['omr'], 'download': True, 'batch': batch}
    [card] = [b for b in pipeline.batches(db) if b['batch'] == batch]
    assert (card['total'], card['steps'], card['state']) == (2, ['omr'], 'running')
    assert pipeline.cancel_batch(db, batch) == 2
    for job in jobs:
        status = pipeline.Pipeline(db).status(job)
        assert (status['state'], status['error'], status['steps'][0]['state']) == ('failed', pipeline.CANCELLED, 'failed')


def test_adding_a_set_queues_omr_and_other_kinds_do_not(coll, db, monkeypatch):
    _adapter(monkeypatch, {})
    rows = [
        ({'kind': 'set', 'number': '1000-1', 'quantity': 1}, 'owned', 'b-set'),
        ({'kind': 'part', 'number': '3001', 'color_id': coll.colour('4'), 'quantity': 2}, 'loose', 'b-part'),
        ({'kind': 'minifigure', 'number': 'fig-000004', 'quantity': 1}, 'loose', 'b-fig'),
        ({'kind': 'set', 'number': '1000-2', 'quantity': 1}, 'wishlist', 'b-wish'),
    ]
    for row, where, batch in rows:
        proposal = add.resolve(db, [row], where)
        edits = add.validate_edits(db, proposal['items'], [{}])
        add.confirm(db, edits, batch=batch, via='app')

    [omr_job] = _omr_jobs(db, coll.item('sets', '1000-1'))
    assert json.loads(omr_job['payload']) == {'steps': ['omr'], 'download': True}
    assert _omr_jobs(db, coll.item('parts', '3001')) == []
    assert _omr_jobs(db, coll.item('minifigs', 'fig-000004')) == []
    [wish_job] = _omr_jobs(db, coll.item('sets', '1000-2'))      # a new wish of a set asks as well (#1859)
    assert json.loads(wish_job['payload']) == {'steps': ['omr'], 'download': True}


def test_adding_without_an_adapter_and_queue_errors_never_block_add(coll, db, monkeypatch):
    proposal = add.resolve(db, [{'kind': 'set', 'number': '1000-1', 'quantity': 1}], 'owned')
    edits = add.validate_edits(db, proposal['items'], [{}])
    [receipt] = add.confirm(db, edits, batch='b-no-adapter', via='app')
    assert len(receipt['copies']) == 1
    assert _omr_jobs(db, coll.item('sets', '1000-1')) == []

    _adapter(monkeypatch, {})
    monkeypatch.setattr(model_fetch, 'queue', lambda *a, **kw: (_ for _ in ()).throw(RuntimeError('omr queue down')))
    proposal = add.resolve(db, [{'kind': 'set', 'number': '1000-2', 'quantity': 1}], 'owned')
    edits = add.validate_edits(db, proposal['items'], [{}])
    [receipt] = add.confirm(db, edits, batch='b-queue-err', via='app')
    assert len(receipt['copies']) == 1
    assert _omr_jobs(db, coll.item('sets', '1000-2')) == []


def test_settled_fetch_queues_omr_for_copy_and_for_a_new_wish(db, monkeypatch):
    _adapter(monkeypatch, {})
    monkeypatch.setattr(jobs, '_configured', lambda source: True)
    fetched_owned = _set(db, '1000-1')
    fetched_wish = _set(db, '1000-2')
    for number, where, batch, target in (('9999-1', 'owned', 'b-f1', fetched_owned), ('9998-1', 'wishlist', 'b-f2', fetched_wish)):
        proposal = add.resolve(db, [{'kind': 'set', 'number': number, 'quantity': 1}], where)
        edits = add.validate_edits(db, proposal['items'], [{'decision': 'fetch'}])
        [receipt] = add.confirm(db, edits, batch=batch, via='app')
        with transaction(db):
            db.execute("UPDATE main.job SET state='done', item_id=? WHERE id=?", (target, receipt['fetch_job']))

    assert add.settle_fetches(db, via='app') == 2
    [omr_job] = _omr_jobs(db, fetched_owned)
    assert json.loads(omr_job['payload']) == {'steps': ['omr'], 'download': True}
    [wish_job] = _omr_jobs(db, fetched_wish)
    assert json.loads(wish_job['payload']) == {'steps': ['omr'], 'download': True}


def test_queue_due_queues_29_day_none_rows_and_upgrades_live_jobs(coll, pair, monkeypatch):
    _adapter(monkeypatch, {})
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    coll.add_copy('2070-1')
    set_due, set_recent, set_live = coll.item('sets', '1000-1'), coll.item('sets', '1000-2'), coll.item('sets', '2070-1')
    current = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    with transaction(coll.db):
        models3d.put_lookup(coll.db, set_due, {'models': [], 'omr_page': PAGE}, now=current - timedelta(days=29))
        models3d.put_lookup(coll.db, set_recent, {'models': [], 'omr_page': 'https://library.ldraw.org/omr/set/1000-2'}, now=current - timedelta(days=27))
        models3d.put_lookup(coll.db, set_live, {'models': [], 'omr_page': 'https://library.ldraw.org/omr/set/2070-1'}, now=current - timedelta(days=29))
    [live_job] = _queue(coll.db, [set_live], download=False)

    queued = models3d.queue_due(coll.db, now=current)
    assert len(queued) == 1
    assert coll.db.execute('SELECT item_id FROM main.job WHERE id=?', (queued[0],)).fetchone()[0] == set_due
    assert _payload(coll.db, queued[0])['download'] is True
    assert _payload(coll.db, live_job)['download'] is True
    assert len(_omr_jobs(coll.db, set_live)) == 1
    assert _omr_jobs(coll.db, set_recent) == []

    with transaction(coll.db):
        models3d.put_lookup(coll.db, set_recent, {'models': [], 'omr_page': 'https://library.ldraw.org/omr/set/1000-2'}, now=datetime.now(timezone.utc) - timedelta(days=29))
    drainer.queue_startup_work(pair)
    [startup_job] = _omr_jobs(coll.db, set_recent)
    assert json.loads(startup_job['payload'])['download'] is True


def test_app_start_runs_the_worker_for_lookups_it_queued_itself(coll, app4, monkeypatch):
    from brickwork.web import views
    _adapter(monkeypatch, {})
    coll.add_copy('1000-1')
    item = coll.item('sets', '1000-1')
    with transaction(coll.db):
        coll.db.execute('DELETE FROM main.job_step')
        coll.db.execute('DELETE FROM main.job')
        models3d.put_lookup(coll.db, item, {'models': [], 'omr_page': PAGE}, now=datetime.now(timezone.utc) - timedelta(days=29))
    started = []
    monkeypatch.setattr(views, 'bw_start_worker', lambda: started.append(True))
    views.bw_resume_imports(app4)
    assert len(_omr_jobs(coll.db, item)) == 1
    assert started == [True]


def test_live_import_job_ignores_omr_only_jobs_and_keeps_other_steps(coll, monkeypatch):
    _adapter(monkeypatch, {})
    item = coll.project(coll.item('sets', '1000-1'))
    with transaction(coll.db):
        [omr_job] = model_fetch.queue(coll.db, [item], download=True, via='app', actor=None)
    assert omr_job
    assert admin.live_import_job(coll.db, item) is None

    with transaction(coll.db):
        import_job = pipeline.Pipeline(coll.db).queue_steps(item, ['market_price'], via='app')
    live = admin.live_import_job(coll.db, item)
    assert live is not None
    if isinstance(live, int) and not isinstance(live, bool):
        assert live == import_job
    elif hasattr(live, 'keys'):
        assert live['id' if 'id' in live.keys() else 'job_id'] == import_job


def test_an_oversized_first_file_does_not_stop_the_second_and_still_fails(db, monkeypatch):
    _adapter(monkeypatch, {LIST: TWO, MAIN: MODEL + b'\n', ALT: MODEL})
    monkeypatch.setattr(model_fetch, 'FILE_LIMIT', len(MODEL))
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('failed', 'failed', 'source_error')
    rows = models3d.for_item(db, item)
    assert [(row['omr_file'], row['state']) for row in rows] == [('10294-1.mpd', 'found'), ('10294-1-alt.mpd', 'pending')]
    assert sorted(path.name for path in _models_folder(db).iterdir()) == [f"{rows[1]['id']}.mpd"]


def test_an_unexpected_error_fails_the_step_and_logs_instead_of_raising(db, monkeypatch, caplog):
    _adapter(monkeypatch, {LIST: ONE, MAIN: MODEL})
    monkeypatch.setattr(models3d, 'put_lookup', lambda *a, **kw: (_ for _ in ()).throw(sqlite3.OperationalError('database is locked')))
    item = _set(db)
    [job] = _queue(db, [item])
    with caplog.at_level(logging.WARNING, logger=model_fetch.__name__):
        status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code'], step['error']) == ('failed', 'failed', 'source_error', 'The model lookup failed')
    assert any(r.levelno == logging.WARNING and r.exc_info for r in caplog.records)


def test_queue_startup_work_logs_models3d_failure_and_continues(pair, monkeypatch, caplog):
    seen = []
    monkeypatch.setattr(models3d, 'queue_due', lambda db: (_ for _ in ()).throw(sqlite3.OperationalError('no such table: set_model')))
    monkeypatch.setattr(reconcile_job, 'queue_if_due', lambda db, via='app': seen.append(via) or 42)
    with caplog.at_level(logging.WARNING, logger=drainer.__name__):
        assert drainer.queue_startup_work(pair) == 42
    assert seen == ['app']
    assert any(r.levelno == logging.WARNING and r.exc_info for r in caplog.records)


def test_adding_a_set_queues_omr_after_the_import_job(coll, db, monkeypatch):
    _adapter(monkeypatch, {})
    proposal = add.resolve(db, [{'kind': 'set', 'number': '1000-1', 'quantity': 1}], 'owned')
    edits = add.validate_edits(db, proposal['items'], [{}])
    [receipt] = add.confirm(db, edits, batch='b-order', via='app')
    [omr_job] = _omr_jobs(db, coll.item('sets', '1000-1'))
    assert receipt['job_id'] is not None
    assert omr_job['id'] > receipt['job_id']

    monkeypatch.setattr(jobs, '_configured', lambda source: True)
    fetched_owned = _set(db, '1000-2')
    proposal = add.resolve(db, [{'kind': 'set', 'number': '9997-1', 'quantity': 1}], 'owned')
    edits = add.validate_edits(db, proposal['items'], [{'decision': 'fetch'}])
    [fetch_receipt] = add.confirm(db, edits, batch='b-fetch-order', via='app')
    with transaction(db):
        db.execute("UPDATE main.job SET state='done', item_id=? WHERE id=?", (fetched_owned, fetch_receipt['fetch_job']))
    assert add.settle_fetches(db, via='app') == 1
    [fetched_omr] = _omr_jobs(db, fetched_owned)
    fetched_event = db.execute(
        "SELECT new_value FROM main.event WHERE entity_kind='add' AND entity_id=? AND field='fetched'",
        ('b-fetch-order',),
    ).fetchone()
    fetched_job_id = json.loads(fetched_event['new_value'])['job_id']
    assert fetched_job_id is not None
    assert fetched_omr['id'] > fetched_job_id


def test_omr_batch_has_a_human_label_on_the_jobs_page(db, monkeypatch):
    _adapter(monkeypatch, {})
    item = _set(db)
    batch = pipeline.new_batch('omr')
    _queue(db, [item], batch=batch)
    assert admin_ops.BATCH_LABELS['omr'] == 'Look for 3D models'
    [card] = admin_ops._jobs_page(db)['batches']
    assert card['batch'] == batch
    assert card['label'] == 'Look for 3D models'


def test_a_network_error_after_an_oversized_file_still_makes_the_step_wait(db, monkeypatch):
    _adapter(monkeypatch, {LIST: TWO, MAIN: MODEL + b'\n', ALT: URLError('the OMR is down')})
    monkeypatch.setattr(model_fetch, 'FILE_LIMIT', len(MODEL))
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state']) == ('waiting_for_budget', 'waiting_for_budget')


def test_a_cancelled_recheck_is_not_queued_again_at_start(coll, pair, monkeypatch):
    """#1499: a 28-day recheck cancelled in Jobs is not queued again by the next start; Find and download 3D models checks it."""
    _adapter(monkeypatch, {})
    coll.add_copy('1000-1')
    item = coll.item('sets', '1000-1')
    current = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    with transaction(coll.db):
        models3d.put_lookup(coll.db, item, {'models': [], 'omr_page': PAGE}, now=current - timedelta(days=29))
    [job] = models3d.queue_due(coll.db, now=current)
    batch = json.loads(coll.db.execute('SELECT payload FROM main.job WHERE id=?', (job,)).fetchone()[0])['batch']
    assert pipeline.cancel_batch(coll.db, batch) == 1

    assert models3d.queue_due(coll.db, now=current) == []
    assert [j['id'] for j in _omr_jobs(coll.db, item)] == [job]

    _, checked = model_fetch.check_sets(coll.db, via='app')
    assert len(checked) == 1


def test_queue_due_reads_the_cancels_in_its_write_transaction(coll, monkeypatch):
    """#1499 review: queue_due reads the stale rows and the cancels in the transaction that queues."""
    _adapter(monkeypatch, {})
    coll.add_copy('1000-1')
    item = coll.item('sets', '1000-1')
    current = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    with transaction(coll.db):
        models3d.put_lookup(coll.db, item, {'models': [], 'omr_page': PAGE}, now=current - timedelta(days=29))
    seen = []
    real = pipeline.cancelled_last

    def spy(conn, *args, **kwargs):
        result = real(conn, *args, **kwargs)
        other = sqlite3.connect(conn.execute('PRAGMA database_list').fetchone()[2], timeout=0)
        try:                                                        # a Cancel from another connection right after the read
            other.execute('BEGIN IMMEDIATE')
            other.rollback()
            seen.append(False)
        except sqlite3.OperationalError as error:
            seen.append('locked' in str(error))
        finally:
            other.close()
        return result

    monkeypatch.setattr(pipeline, 'cancelled_last', spy)
    assert len(models3d.queue_due(coll.db, now=current)) == 1
    assert seen == [True]
