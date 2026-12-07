"""#1099 slice 5 part A: the `omr` step of the item job (OMR lookup, model download, spacing, waits, batches)."""
import json
from pathlib import Path
from urllib.error import URLError

import pytest

from brickwork.core import model_fetch, models3d, omr_source, pipeline
from brickwork.core.instruction_sources import RetryAfter
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction
from brickwork.store4 import omr
from brickwork.store4.connect import now
from tests.app4 import Coll, coll, pair  # noqa: F401

NUMBER = '1000-1'
PAGE = f'https://library.ldraw.org/omr/set/{NUMBER}'
MAIN = 'https://library.ldraw.org/media/omr_models/123/10294-1.mpd'
ALT = 'https://library.ldraw.org/media/omr_models/124/10294-1-alt.mpd'
MODEL = (b'0 Titanic\n0 Name: 10294-1.mpd\n0 Author: Jane Doe [jdoe]\n'
         b'0 !LICENSE Redistributable under CCAL version 2.0 : see CAreadme.txt\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n')
NO_MODELS = b'<html><body><div>No Models Yet</div></body></html>'
CHANGED = b'<html><body><div>A brand new page design</div></body></html>'
PAST = '2000-01-01T00:00:00.000Z'


def _page(*models):
    """An OMR set page in the shape `omr.lookup` reads: a tile and a detail block per (id, file stem, title)."""
    tiles = ''.join(f'<button wire:key="model-tile-{i}" wire:click="openModal({i})">'
                    f'<img src="https://library.ldraw.org/media/omr_models/{i}/{stem}.png"><div>{title}</div></button>'
                    for i, stem, title in models)
    details = ''.join(f'<div><div>{title}</div><div><span>Author:</span> Jane Doe</div>'
                      '<div><span>Missing Parts</span>No</div><div><span>Missing Patterns</span>No</div>'
                      '<div><span>Missing Stickers</span>No</div></div>' for _, _, title in models)
    return f'<html><body><div>Models</div>{tiles}{details}</body></html>'.encode()


ONE = _page((123, '10294-1', 'Main Model'))
TWO = _page((123, '10294-1', 'Main Model'), (124, '10294-1-alt', 'Alternate Build'))


class FakeOmr:
    """The adapter: a reply per URL (bytes, an exception to raise, or a list taken in turn whose last entry repeats)."""

    def __init__(self, replies):
        self.replies, self.calls = dict(replies), []

    def fetch(self, url, limit):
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
    """No live fetch, no adapter left over, a fresh spacing table and a fake clock whose `sleep` moves it."""
    monkeypatch.delenv('BW_OMR_FETCH', raising=False)
    monkeypatch.setattr(omr_source, 'ADAPTER', None)
    monkeypatch.setattr(model_fetch, '_LAST_REQUEST', {})
    state = {'now': 1000.0, 'sleeps': []}

    def sleep(seconds):
        state['sleeps'].append(seconds)
        state['now'] += seconds

    monkeypatch.setattr(model_fetch, 'sleep', sleep)
    monkeypatch.setattr(model_fetch, 'monotonic', lambda: state['now'])
    return state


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


def test_set_with_a_model_ends_pending_with_its_file(db, monkeypatch):
    _adapter(monkeypatch, {PAGE: ONE, MAIN: MODEL})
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
    assert db.execute("SELECT count(*) FROM main.job_step WHERE name='convert'").fetchone()[0] == 0


def test_a_downloaded_file_is_not_fetched_again(db, monkeypatch):
    fake = _adapter(monkeypatch, {PAGE: ONE, MAIN: MODEL})
    item = _set(db)
    for _ in range(2):
        [job] = _queue(db, [item])
        assert _run(db, job)[1]['state'] == 'done'
    assert fake.calls == [PAGE, MAIN, PAGE]
    assert [row['state'] for row in models3d.for_item(db, item)] == ['pending']


def test_a_model_file_404_leaves_its_row_found_and_the_step_done(db, monkeypatch):
    _adapter(monkeypatch, {PAGE: TWO, MAIN: MODEL, ALT: omr.OmrHttpStatus(404)})
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('done', 'done', None)
    assert '1 of 2' in step['error'] and 'not available' in step['error']
    rows = models3d.for_item(db, item)
    assert [(row['omr_file'], row['state']) for row in rows] == [('10294-1.mpd', 'pending'), ('10294-1-alt.mpd', 'found')]
    assert sorted(path.name for path in _models_folder(db).iterdir()) == [f"{rows[0]['id']}.mpd"]


def test_another_status_on_a_model_file_is_a_network_error(db, monkeypatch):
    _adapter(monkeypatch, {PAGE: ONE, MAIN: omr.OmrHttpStatus(500)})
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state']) == ('waiting_for_budget', 'waiting_for_budget')
    assert [row['state'] for row in models3d.for_item(db, item)] == ['found']


@pytest.mark.parametrize('reply, page', [(NO_MODELS, PAGE), (omr.OmrHttpStatus(404), omr.OMR_SETS_URL)])
def test_no_model_yet_and_an_unknown_set_end_done_with_a_none_row(db, monkeypatch, reply, page):
    _adapter(monkeypatch, {PAGE: reply})
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('done', 'done', None)
    [row] = models3d.for_item(db, item)
    assert (row['state'], row['omr_url'], row['source_path']) == ('none', page, None)


def test_a_changed_page_fails_with_invalid_reply_and_can_be_retried(db, monkeypatch):
    fake = _adapter(monkeypatch, {PAGE: CHANGED})
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('failed', 'failed', 'invalid_reply')
    assert models3d.for_item(db, item) == []
    pipeline.Pipeline(db).queue_retry(job, 'omr')
    assert pipeline.Pipeline(db).status(job)['steps'][0]['state'] == 'queued'
    fake.replies.update({PAGE: ONE, MAIN: MODEL})
    status, step = _run(db, job)
    assert (status['state'], step['state']) == ('done', 'done')
    assert [row['state'] for row in models3d.for_item(db, item)] == ['pending']


def test_a_file_over_the_limit_fails_and_leaves_no_file(db, monkeypatch):
    _adapter(monkeypatch, {PAGE: ONE, MAIN: MODEL})
    monkeypatch.setattr(model_fetch, 'FILE_LIMIT', 16)
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('failed', 'failed', 'source_error')
    assert [row['state'] for row in models3d.for_item(db, item)] == ['found']
    folder = _models_folder(db)
    assert not folder.exists() or not any(folder.iterdir())


def test_a_refused_write_leaves_no_file(db, monkeypatch):
    _adapter(monkeypatch, {PAGE: ONE, MAIN: MODEL})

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


def test_the_second_request_to_the_omr_waits_two_seconds(db, monkeypatch, clock):
    fake = _adapter(monkeypatch, {PAGE: ONE, MAIN: MODEL})
    item = _set(db)
    [job] = _queue(db, [item])
    _run(db, job)
    assert fake.calls == [PAGE, MAIN]
    assert clock['sleeps'] == [2.0] == [model_fetch.DELAY]


def test_retry_after_makes_the_step_wait(db, monkeypatch):
    _adapter(monkeypatch, {PAGE: RetryAfter('120')})
    item = _set(db)
    [job] = _queue(db, [item])
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('waiting_for_budget', 'waiting_for_budget', 'budget')
    assert step['retry_at'] > now() and status['retry_at'] == step['retry_at']
    assert models3d.for_item(db, item) == []


def test_a_network_error_waits_twice_then_fails(db, monkeypatch):
    fake = _adapter(monkeypatch, {PAGE: URLError('the OMR is down')})
    item = _set(db)
    [job] = _queue(db, [item])
    for _ in range(2):
        status, step = _run(db, job)
        assert (status['state'], step['state']) == ('waiting_for_budget', 'waiting_for_budget')
        _due(db, job)
    status, step = _run(db, job)
    assert (status['state'], step['state'], step['error_code']) == ('failed', 'failed', 'source_error')
    assert fake.calls == [PAGE] * 3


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
