"""Looking up the 3D model of a set nobody owns, only on a tap (#1586, backend slice #1979). Invented data only, no network."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import socket
import sqlite3
import time
from types import SimpleNamespace
import uuid

import pytest

from brickwork.core import collection, model_fetch, models3d, omr_list, omr_source, pipeline, site_builds
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction
from brickwork.store4 import custom_items
from brickwork.web import model_views
from tests import model3d_helpers
from tests.app4 import STAMP, app4, client, coll, csrf, pair  # noqa: F401 (fixtures)
from tests.test_model_parts import _library
from tests.test_own_models import AS
from tests.test_site_build_load import PAGE, _io, _seed, _use
from tests.test_site_builds import _build

BUTTON = 'Find and download 3D model'
LOOKING = 'Looking for a 3D model of this set. Reload the page to see the result.'
FAILED = 'The 3D model of this set could not be loaded or converted.'
UNFINISHED = 'The last search for a 3D model did not finish.'
CANCELLED = 'The last search for a 3D model was cancelled.'
FOUND = 'A 3D model was found but not downloaded.'
SENTENCES = (LOOKING, FAILED, UNFINISHED, CANCELLED, FOUND)
_WORDS = {'lookup_failed': UNFINISHED, 'lookup_cancelled': CANCELLED, 'no_number': UNFINISHED}
TABLES = ('item', 'item_link', 'set_model', 'job', 'job_step', 'event')


class NoRequest:
    """A model source that fails the test when it is asked for anything."""

    def fetch(self, *args, **kwargs):
        raise AssertionError('no request is expected')


def _refuse(*args, **kwargs):
    raise AssertionError('no network in tests')


@pytest.fixture(autouse=True)
def workers(monkeypatch):
    """Fetching off, no source, no socket; returns the list of worker starts."""
    for name in ('BW_OMR_FETCH', 'BW_READ_ONLY', 'BW_MEDIA_PATH'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(omr_source, 'ADAPTER', None)
    monkeypatch.setattr(socket.socket, 'connect', _refuse)
    monkeypatch.setattr(socket, 'create_connection', _refuse)
    monkeypatch.setattr('brickwork.web.models_setup.missing', lambda _paths: [])
    monkeypatch.setattr('brickwork.web.models_setup.show', lambda _paths: False)
    monkeypatch.setattr('brickwork.web.catalogue_jobs.read', lambda _paths: None)
    started = []
    monkeypatch.setattr(model_views, '_start_worker', lambda: started.append(1))
    omr_list.reset()
    yield started
    omr_list.reset()


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', NoRequest())


@pytest.fixture
def keep(coll):
    """A set known only to the catalogue: no row in `main.item`."""
    item = coll.item('sets', '1000-1')
    assert coll.db.execute('SELECT 1 FROM main.item WHERE id=?', (item,)).fetchone() is None
    return item


def _read_only(monkeypatch):
    monkeypatch.setenv('BW_READ_ONLY', '1')
    monkeypatch.setattr(model_views, '_is_read_only', lambda: True)


def _rows(coll):
    return {table: sorted((tuple(row) for row in coll.db.execute(f'SELECT * FROM main.{table}')), key=repr) for table in TABLES}


def _count(coll, table):
    return coll.db.execute(f'SELECT count(*) FROM main.{table}').fetchone()[0]


def _jobs(coll):
    return [json.loads(row[0]) for row in coll.db.execute("SELECT payload FROM main.job WHERE kind='item' ORDER BY id")]


def _ago(**delta):
    return datetime.now(timezone.utc) - timedelta(**delta)


def _project(coll, item_id):
    if coll.db.execute('SELECT 1 FROM main.item WHERE id=?', (item_id,)).fetchone() is None:
        coll.project(item_id)


def _row(coll, item_id, state, **fields):
    _project(coll, item_id)
    if state == 'pending':
        fields.setdefault('source_path', 'data/models/_placeholder.mpd')
    model = model3d_helpers.add_model(coll.db, item_id, state=state, **fields)
    coll.db.commit()
    return model


def _url(item_id):
    return f'/collection/item/{item_id}/3d/look-up'


def _post(client, item_id, token=None, **data):
    token = csrf(client) if token is None else token
    return client.post(_url(item_id), data={'csrf_token': token, **data})


def _queue(coll, item_id, *, download=True, batch=None):
    _project(coll, item_id)
    with transaction(coll.db):
        [job] = model_fetch.queue(coll.db, [item_id], download=download, batch=batch, via='app')
    return job


def _drain(coll, monkeypatch, error):
    """Run the queued job with a lookup that raises `error`; no request is made."""
    def broken(*args):
        raise error
    monkeypatch.setattr(model_fetch, '_models_of', broken)
    pipeline.drain(coll.db)


def _end(coll, monkeypatch, kind, keep):
    """A set whose only lookup ended as `kind`; returns its id."""
    if kind == 'no_number':
        item = coll.local('set', 'Unnumbered set')
        _queue(coll, item)
        pipeline.drain(coll.db)
        return item
    if kind == 'lookup_cancelled':
        _queue(coll, keep, batch='models-test')
        assert pipeline.cancel_batch(coll.db, 'models-test') == 1
    else:
        _queue(coll, keep)
        _drain(coll, monkeypatch, RuntimeError('invented'))
    return keep


def _page_model(app4, coll, item_id, args=None):
    with app4.test_request_context(f'/collection/item/{item_id}'):
        return model_views.set_page_model(collection.detail(coll.db, item_id), args or {})


def _on_tap(app4, coll, item_id, args=None):
    return _page_model(app4, coll, item_id, args)['on_tap']


def _expected(item_id, state, *, button=False, sentence=None, queue_failed=False):
    return {'state': state, 'sentence': sentence, 'button': BUTTON if button else None,
            'post_url': _url(item_id) if button else None, 'queue_failed': queue_failed}


# --- 1. the page stores and searches nothing -------------------------------------------------------

def test_opening_the_page_writes_nothing_and_starts_no_worker(source, client, coll, keep, workers):
    before = _rows(coll)
    assert client.get(f'/collection/item/{keep}').status_code == 200
    assert _rows(coll) == before
    assert workers == []


# --- 2. the tap ------------------------------------------------------------------------------------

def test_the_first_tap_makes_the_row_and_one_job_and_a_second_adds_nothing(source, client, coll, keep, workers):
    items = _count(coll, 'item')
    token = csrf(client)
    answer = client.post(_url(keep) + '?next=/elsewhere&copy=abc', data={'csrf_token': token, 'next': '/elsewhere', 'copy': 'abc'})
    assert answer.status_code == 302
    assert answer.headers['Location'] == f'/collection/item/{keep}'
    assert _count(coll, 'item') == items + 1
    assert coll.db.execute('SELECT kind FROM main.item WHERE id=?', (keep,)).fetchone()[0] == 'set'
    [payload] = _jobs(coll)
    assert payload['download'] is True and payload['steps'] == ['omr']
    assert workers == [1]
    after = _count(coll, 'item'), _count(coll, 'job'), _count(coll, 'job_step')
    assert _post(client, keep, token).status_code == 302
    assert (_count(coll, 'item'), _count(coll, 'job'), _count(coll, 'job_step')) == after
    assert workers == [1, 1]      # the worker may not have started the first time


def test_a_tap_upgrades_a_live_lookup_without_download(source, client, coll, keep, workers):
    _queue(coll, keep, download=False)
    assert _jobs(coll)[0]['download'] is False
    assert _post(client, keep).status_code == 302
    [payload] = _jobs(coll)
    assert payload['download'] is True
    assert workers == [1]


# --- 3. the recheck rule ---------------------------------------------------------------------------

@pytest.mark.parametrize('age, queued', [
    ({'days': 0}, 0),
    ({'days': 27, 'hours': 23}, 0),
    ({'days': 29}, 1),
])
def test_a_none_answer_is_asked_again_only_after_28_days(source, client, coll, keep, workers, age, queued):
    _row(coll, keep, 'none', fetched_at=_ago(**age))
    assert _post(client, keep).status_code == 302
    assert _count(coll, 'job') == queued
    assert len(workers) == queued


def test_answer_is_recent_uses_the_cutoff():
    now = datetime(2026, 12, 28, tzinfo=timezone.utc)
    cutoff = models3d._now_iso(now - timedelta(days=28))
    assert models3d.answer_is_recent({'fetched_at': cutoff}, now=now) is True
    assert models3d.answer_is_recent({'fetched_at': models3d._now_iso(now - timedelta(days=28, seconds=1))}, now=now) is False
    assert models3d.answer_is_recent({'fetched_at': None}, now=now) is False


# --- 4. refusals -----------------------------------------------------------------------------------

def _custom(coll):
    item = custom_items.create(coll.db, name='My design', number='MOC-1', is_own=False, designer=None, link=None, licence=None, stamp=STAMP)
    coll.db.commit()
    return item


@pytest.mark.parametrize('what, status', [('custom', 400), ('part', 400), ('minifigure', 400), ('unknown', 404), ('too large', 404)])
def test_only_an_existing_set_can_be_looked_up(source, client, coll, workers, what, status):
    item = {'custom': lambda: _custom(coll), 'part': lambda: coll.item('parts', '3001'), 'minifigure': lambda: coll.item('minifigs', 'fig-000004'),
            'unknown': lambda: 999_999_999, 'too large': lambda: 2**63}[what]()
    token = csrf(client)
    before = _rows(coll)
    assert _post(client, item, token).status_code == status
    assert _rows(coll) == before
    assert workers == []


def test_read_only_refuses_the_tap(source, client, coll, keep, workers, monkeypatch):
    token = csrf(client)
    before = _rows(coll)
    _read_only(monkeypatch)
    assert _post(client, keep, token).status_code == 403
    assert _rows(coll) == before and workers == []


def test_no_token_no_login_and_no_get(source, app4, client, coll, keep, workers):
    before = _rows(coll)
    assert client.post(_url(keep), data={}).status_code == 400
    no_get = client.get(_url(keep)).status_code
    assert no_get == client.get(f'/collection/item/{keep}/3d/convert-again').status_code
    assert no_get in (404, 405)
    anonymous = app4.test_client()
    refused = anonymous.post(_url(keep), data={}).status_code
    assert refused == anonymous.post(f'/collection/item/{keep}/3d/convert-again', data={}).status_code
    assert refused != 200
    assert _rows(coll) == before and workers == []


def test_without_a_source_nothing_is_written_and_there_is_no_button(app4, client, coll, keep, workers):
    before = _rows(coll)
    answer = _post(client, keep)
    assert answer.status_code == 302 and answer.headers['Location'] == f'/collection/item/{keep}'
    assert _rows(coll) == before and workers == []
    assert _on_tap(app4, coll, keep) == _expected(keep, 'no_source')


@pytest.mark.parametrize('state, queued', [('ready', 0), ('pending', 0), ('failed', 0), ('found', 1)])
def test_only_a_set_with_something_to_ask_queues(source, client, coll, keep, state, queued):
    _row(coll, keep, state)
    assert _post(client, keep).status_code == 302
    assert _count(coll, 'job') == queued


def test_a_database_error_on_the_tap_rolls_back_and_says_so(source, client, coll, keep, workers, monkeypatch):
    def locked(*args, **kwargs):
        raise sqlite3.OperationalError('database is locked')
    monkeypatch.setattr(model_fetch, 'queue', locked)
    before = _rows(coll)
    answer = _post(client, keep)
    assert answer.status_code == 302
    assert answer.headers['Location'] == f'/collection/item/{keep}?lookup_failed=1'
    assert _rows(coll) == before and workers == []


def test_start_lookup_needs_a_transaction(source, coll, keep):
    with pytest.raises(ValueError, match='transaction'):
        model_fetch.start_lookup(coll.db, keep, via='app')
    assert _count(coll, 'item') == 0


# --- 5. the state the page is given ----------------------------------------------------------------

def test_not_asked_offers_the_button_and_a_failed_tap_is_marked(source, app4, coll, keep):
    assert _on_tap(app4, coll, keep) == _expected(keep, 'not_asked', button=True)
    assert _on_tap(app4, coll, keep, {'lookup_failed': '1'}) == _expected(keep, 'not_asked', button=True, queue_failed=True)
    assert _on_tap(app4, coll, keep, {'lookup_failed': '0'}) == _expected(keep, 'not_asked', button=True)
    assert _page_model(app4, coll, keep)['state'] == 'unknown'


@pytest.mark.parametrize('how', ['queued', 'running', 'waiting_for_budget'])
def test_a_live_job_is_looking(source, app4, coll, keep, monkeypatch, how):
    job = _queue(coll, keep)
    if how == 'running':
        coll.sql("UPDATE main.job SET state='running' WHERE id=?", (job,))
        coll.sql("UPDATE main.job_step SET state='running' WHERE job_id=?", (job,))
    elif how == 'waiting_for_budget':
        _drain(coll, monkeypatch, OSError('down'))
    assert coll.db.execute('SELECT state FROM main.job WHERE id=?', (job,)).fetchone()[0] == how
    assert _on_tap(app4, coll, keep) == _expected(keep, 'looking', sentence=LOOKING)
    _row(coll, keep, 'none', fetched_at=_ago(minutes=-1))      # a live job wins over an answer
    assert _on_tap(app4, coll, keep) == _expected(keep, 'looking', sentence=LOOKING)


@pytest.mark.parametrize('state, sentence, button', [
    ('pending', None, False), ('ready', None, False), ('found', FOUND, True), ('failed', FAILED, False),
])
def test_the_state_of_a_model_row(source, app4, coll, keep, state, sentence, button):
    _row(coll, keep, state)
    assert _on_tap(app4, coll, keep) == _expected(keep, state, button=button, sentence=sentence)


@pytest.mark.parametrize('days, button', [(0, False), (40, True)])
def test_the_state_of_a_none_answer(source, app4, coll, keep, days, button):
    _row(coll, keep, 'none', fetched_at=_ago(days=days))
    assert _on_tap(app4, coll, keep) == _expected(keep, 'none', button=button)


@pytest.mark.parametrize('kind', ['lookup_failed', 'lookup_cancelled', 'no_number'])
def test_an_unfinished_lookup(source, app4, coll, keep, monkeypatch, kind):
    item = _end(coll, monkeypatch, kind, keep)
    assert _on_tap(app4, coll, item) == _expected(item, kind, button=True, sentence=_WORDS[kind])


@pytest.mark.parametrize('kind', ['lookup_failed', 'lookup_cancelled', 'no_number'])
@pytest.mark.parametrize('age, job_wins, button', [
    ({'days': 40}, True, True),
    ({'days': 1}, True, False),      # a recent answer queues nothing
    ({'minutes': -1}, False, False),
])
def test_the_newer_of_an_unfinished_lookup_and_an_answer_wins(source, app4, coll, keep, monkeypatch, kind, age, job_wins, button):
    item = _end(coll, monkeypatch, kind, keep)
    _row(coll, item, 'none', fetched_at=_ago(**age))
    expected = (_expected(item, kind, button=button, sentence=_WORDS[kind]) if job_wins else _expected(item, 'none', button=button))
    assert _on_tap(app4, coll, item) == expected


def test_a_retried_older_job_is_the_latest(source, app4, coll, keep, monkeypatch):
    first = _queue(coll, keep)
    _drain(coll, monkeypatch, RuntimeError('invented'))
    time.sleep(0.01)
    second = _queue(coll, keep, batch='models-test')
    assert pipeline.cancel_batch(coll.db, 'models-test') == 1
    assert model_fetch.latest_lookup(coll.db, keep)['job'] == second
    assert _on_tap(app4, coll, keep) == _expected(keep, 'lookup_cancelled', button=True, sentence=CANCELLED)
    time.sleep(0.01)
    pipeline.Pipeline(coll.db).queue_retry(first)
    pipeline.drain(coll.db)
    latest = model_fetch.latest_lookup(coll.db, keep)
    assert (latest['job'], latest['state']) == (first, 'failed') and latest['ended_at'] is not None
    assert _on_tap(app4, coll, keep) == _expected(keep, 'lookup_failed', button=True, sentence=UNFINISHED)


def test_read_only_offers_nothing(source, app4, coll, keep, monkeypatch):
    _read_only(monkeypatch)
    assert _on_tap(app4, coll, keep) == _expected(keep, 'read_only')
    _row(coll, keep, 'ready')
    assert _on_tap(app4, coll, keep) == _expected(keep, 'ready')


def test_a_custom_set(source, app4, coll):
    item = _custom(coll)
    assert _on_tap(app4, coll, item) == _expected(item, 'custom')


def test_no_source_with_and_without_an_answer(app4, coll, keep):
    assert _on_tap(app4, coll, keep) == _expected(keep, 'no_source')
    _row(coll, keep, 'none', fetched_at=_ago(days=40))
    assert _on_tap(app4, coll, keep) == _expected(keep, 'no_source')


def test_an_owned_set_has_no_key_until_its_copy_is_archived(source, app4, coll, keep):
    copy = coll.add_copy('1000-1')
    model = _page_model(app4, coll, keep)
    assert model is not None and 'on_tap' not in model
    coll.sql('UPDATE copy SET archived_at=? WHERE id=?', (STAMP, copy))
    assert _on_tap(app4, coll, keep) == _expected(keep, 'not_asked', button=True)


def test_a_wished_set_has_no_key(source, app4, coll, keep):
    coll.add_wish(keep)
    model = _page_model(app4, coll, keep)
    assert model is not None and 'on_tap' not in model


def test_a_custom_set_with_a_copy_has_no_key(source, app4, coll):
    item = _custom(coll)
    coll.sql(
        'INSERT INTO copy(id,item_id,inventory_source,inventory_digest,created_at,updated_at) VALUES(?,?,?,?,?,?)',
        (uuid.uuid4().hex, item, 'none', 'none', STAMP, STAMP),
    )
    model = _page_model(app4, coll, item)
    assert model is None or 'on_tap' not in model


@pytest.mark.parametrize('held_as', ['copy', 'wish'])
def test_a_held_set_may_use_the_same_post_under_the_same_limits(source, client, coll, keep, workers, monkeypatch, held_as):
    if held_as == 'copy':
        coll.add_copy('1000-1')
    else:
        coll.add_wish(keep)
    token = csrf(client)
    answer = _post(client, keep, token)
    assert answer.status_code == 302
    assert answer.headers['Location'] == f'/collection/item/{keep}'
    [payload] = _jobs(coll)
    assert payload['download'] is True and payload['steps'] == ['omr']
    assert workers == [1]
    after = _count(coll, 'job'), _count(coll, 'job_step')
    assert _post(client, keep, token).status_code == 302
    assert (_count(coll, 'job'), _count(coll, 'job_step')) == after
    monkeypatch.setattr(model_fetch, '_models_of', lambda *args: [])
    pipeline.drain(coll.db)
    assert model_fetch.latest_lookup(coll.db, keep)['state'] == 'done'
    assert coll.sql(
        "UPDATE main.set_model SET fetched_at=? WHERE item_id=? AND state='none'",
        (models3d._now_iso(_ago(days=1)), keep),
    ).rowcount == 1
    assert _post(client, keep, token).status_code == 302
    assert _count(coll, 'job') == 1
    assert workers == [1, 1]


# --- 6. no background recheck ----------------------------------------------------------------------

def test_a_set_nobody_owns_is_not_rechecked_by_itself(source, coll, keep):
    _row(coll, keep, 'none', fetched_at=_ago(days=40))
    assert models3d.queue_due(coll.db) == []
    assert keep not in models3d.unchecked_sets(coll.db, wished=True)
    coll.add_wish(keep)      # the same row is due as soon as somebody wishes the set
    assert keep in models3d.unchecked_sets(coll.db, wished=True)
    assert len(models3d.queue_due(coll.db)) == 1


# --- 7. site builds --------------------------------------------------------------------------------

def test_a_site_build_loads_onto_a_set_known_only_to_the_catalogue(source, coll, keep, monkeypatch):
    monkeypatch.setenv('BW_OMR_FETCH', '1')
    root = Path(media_root(coll.db))
    model3d_helpers._require_temp_media_root(root)
    _library(root)
    _seed(monkeypatch, SimpleNamespace(db=coll.db, root=root), _build(sets=['1000-1']))
    _use(monkeypatch, _io())
    model_id, _event = site_builds.load(coll.db, root, keep, PAGE, **AS)
    row = coll.db.execute('SELECT item_id, origin, state, link FROM main.set_model WHERE id=?', (model_id,)).fetchone()
    assert tuple(row) == (keep, 'own', 'pending', PAGE)


# --- 8. the HTML does not change -------------------------------------------------------------------

def _clean(client, html):
    with client.session_transaction() as session:
        token = session.get('bw_add_csrf')
    if token:
        html = html.replace(token, 'TOKEN')
    html = re.sub(r'nonce="[^"]*"', 'nonce=""', html)
    return re.sub(r'· [0-9]+ms', '· TIMEms', html)


@pytest.mark.parametrize('case', ['not_asked', 'looking', 'found', 'none', 'failed', 'lookup_failed', 'ready', 'read_only', 'read_only_found'])
def test_the_html_is_the_same_as_without_the_new_key(source, app4, client, coll, keep, monkeypatch, case):
    if case == 'looking':
        _queue(coll, keep)
    elif case == 'lookup_failed':
        _end(coll, monkeypatch, case, keep)
    elif case == 'none':
        _row(coll, keep, 'none', fetched_at=_ago(days=40))
    elif case in ('found', 'failed', 'ready', 'read_only_found'):
        _row(coll, keep, 'found' if case == 'read_only_found' else case)
    csrf(client)
    if case.startswith('read_only'):
        _read_only(monkeypatch)
    assert _on_tap(app4, coll, keep) is not None
    address = f'/collection/item/{keep}?lookup_failed=1'
    client.get(address)      # the first view may set up the session
    with_key = client.get(address)
    called = []
    monkeypatch.setattr(model_views, '_on_tap', lambda *args: called.append(1))
    without_key = client.get(address)
    assert with_key.status_code == without_key.status_code == 200
    assert called
    assert _clean(client, with_key.text) == _clean(client, without_key.text)
    for text in (*SENTENCES, BUTTON, '/3d/look-up'):
        assert text not in with_key.text
