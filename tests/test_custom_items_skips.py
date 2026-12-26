"""#1870: jobs and sync leave a custom set alone. Its parts stay normal items."""
import socket
import uuid

import pytest

from brickwork.core import add, admin, errors, identity_admin, instructions, model_convert, model_fetch, models3d, omr_source, pictures, pipeline, sync
from brickwork.core.custom_items import NOT_SENT, REFUSED
from brickwork.core.sync import lost_parts_send
from brickwork.core.transaction import transaction
from brickwork.store4 import jobs as store_jobs
from brickwork.store4.errors import Store4Error
from tests.api2 import app4, coll, pair, row, v2, wire, world, write  # noqa: F401
from tests.test_custom_items_known import CUSTOM, OTHER, _custom_set
from tests.test_custom_items_store import COLOR, TS, _add_copy, _add_item

PART = 1900000011
COPY = 'custom-copy'


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Every connection attempt is recorded and refused; none may be made."""
    attempts = []

    def refuse(*args, **kwargs):
        attempts.append(args)
        raise OSError('network forbidden')

    monkeypatch.setattr(socket.socket, 'connect', refuse)
    monkeypatch.setattr(socket, 'create_connection', refuse)
    yield
    assert attempts == []


def _colour(db):
    found = db.execute('SELECT id FROM main.color ORDER BY id LIMIT 1').fetchone()
    if found:
        return found[0]
    db.execute("INSERT INTO main.color(id,origin,name,rgb,is_trans,born_provider,born_key,created_at,updated_at)"
               " VALUES(?,'local','Test Red','FF0000',0,'bricklink','5',?,?)", (COLOR, TS, TS))
    return COLOR


def _missing_line(db, copy_id, item_id):
    """A part line of a copy with one piece missing; other required columns get a plain value."""
    values = {'copy_id': copy_id, 'item_id': item_id, 'color_id': _colour(db), 'quantity': 2, 'missing': 1}
    for _, name, kind, notnull, default, key in db.execute('PRAGMA main.table_info(copy_part)').fetchall():
        whole = 'INT' in kind.upper()
        if name not in values and default is None and (notnull and not key or key and not whole):
            values[name] = str(uuid.uuid4()) if key else 0 if whole else TS
    db.execute(f"INSERT INTO main.copy_part({', '.join(values)}) VALUES({', '.join('?' * len(values))})", tuple(values.values()))


def _seed(db):
    """A custom set with a live copy, a wish for it and a missing part line of a numbered part."""
    _custom_set(db)
    _add_item(db, PART, 'part', kind_source='bricklink', born_provider='bricklink', born_namespace='P', born_key='bwtest1')
    _add_copy(db, COPY, CUSTOM)
    _missing_line(db, COPY, PART)
    db.commit()
    with transaction(db):
        add._add_wish(db, dict(list_id='default', item_id=CUSTOM, color_id=None, kind='set', decision='another', condition='any', quantity=1),
                      {}, 'app', None)


def _normal_set(db):
    _add_item(db, OTHER, 'set', kind_source='bricklink', born_provider='bricklink', born_namespace='S', born_key='777001-1')
    db.commit()
    return OTHER


def _count(db, table):
    return db.execute(f'SELECT count(*) FROM main.{table}').fetchone()[0]


def _jobs_of(db, item_id):
    return db.execute('SELECT count(*) FROM main.job WHERE item_id=?', (item_id,)).fetchone()[0]


def test_a_queue_steps_queues_only_the_conversion_of_a_custom_set(coll, world):
    db = coll.db
    _seed(db)
    before = [_count(db, table) for table in ('job', 'job_step', 'event')]
    pipe = pipeline.Pipeline(db)
    with transaction(db):
        assert pipe.queue_steps(CUSTOM, via='app') is None
    for step in pipeline.STEPS + pipeline.OPTIONAL_STEPS:
        if step == 'convert':
            continue
        for steps in ([step], ['convert', step]):
            with pytest.raises(errors.Conflict) as exc:
                with transaction(db):
                    pipe.queue_steps(CUSTOM, steps, via='app')
            assert str(exc.value) == REFUSED['fetch']
    assert [_count(db, table) for table in ('job', 'job_step', 'event')] == before
    with transaction(db):
        job = pipe.queue_steps(CUSTOM, ['convert'], via='app')
    assert [s['name'] for s in pipe.status(job)['steps']] == ['convert']


def test_a_no_parts_list_is_queued_for_a_custom_set(coll, world):
    db = coll.db
    _seed(db)
    before = _count(db, 'job')
    with pytest.raises(Store4Error) as exc:
        with transaction(db):
            store_jobs.queue_in(db, 'bricklink_subsets', item_id=CUSTOM, payload='777002-1', via='app')
    assert str(exc.value) == REFUSED['choice']
    assert _count(db, 'job') == before


def test_b_an_add_of_a_custom_set_queues_no_job_for_it(coll, world, monkeypatch):
    db = coll.db
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    _seed(db)
    proposal = add.resolve(db, [dict(item_id=CUSTOM, quantity=1)], 'owned')
    rows = add.validate_edits(db, proposal['items'], [dict(decision='another')])
    receipts = add.confirm(db, rows, batch='custom-batch', via='app', find_instructions=True)
    assert [(len(r['copies']), r['job_id'], r['instruction_jobs']) for r in receipts] == [(1, None, [])]
    assert db.execute('SELECT count(*) FROM main.copy WHERE item_id=? AND archived_at IS NULL', (CUSTOM,)).fetchone()[0] == 2
    assert _jobs_of(db, CUSTOM) == 0
    normal = _normal_set(db)
    with transaction(db):
        queued = pipeline.queue_new_items(db, [CUSTOM, normal])
    assert [db.execute('SELECT item_id FROM main.job WHERE id=?', (job,)).fetchone()[0] for job in queued] == [normal]
    assert _jobs_of(db, CUSTOM) == 0


def test_c_pictures_neither_queue_nor_count_a_custom_set(coll, world, monkeypatch):
    db = coll.db

    def totals():
        state, matrix = pictures.state(db), pictures.matrix(db)
        by_kind = {s['kind']: s for s in state['summary']}
        return by_kind['set'], by_kind['part']['total'], state['unidentified'], matrix['set'], matrix['part']['all']['count']

    sets, parts, unidentified, matrix_sets, matrix_parts = totals()
    _seed(db)
    assert totals() == (sets, parts + 1, unidentified, matrix_sets, matrix_parts + 1)
    for scope in ('missing', 'all'):
        chosen = pictures.selection(db, scope, ['set', 'part'])['item_ids']
        assert PART in chosen and CUSTOM not in chosen
    assert len(pictures.queue_missing(db, [CUSTOM, PART], via='app')) == 1
    assert _jobs_of(db, PART) == 1
    for scope in ('missing', 'all'):
        _, count = pictures.queue(db, scope, ['set', 'part'])
        assert count == len(pictures.selection(db, scope, ['set', 'part'])['item_ids'])
    assert _jobs_of(db, PART) == 1 and _jobs_of(db, CUSTOM) == 0
    _link(db, CUSTOM, 'manual', '777002-1')     # with a link the item counts as identified, so only the custom-set check stops the fetch
    db.commit()
    monkeypatch.setattr(pictures, 'fetch', lambda *args, **kwargs: pytest.fail('a source was asked for a custom set'))
    assert pictures.preview(db, CUSTOM) is None
    db.execute("INSERT INTO main.picture(item_id,color_id,source,kind,local_path,width,height,fetched_at)"
               " VALUES(?,NULL,'bricklink','photo','data/images/custom.png',4,3,?)", (CUSTOM, TS))
    db.commit()
    assert pictures.preview(db, CUSTOM) == db.execute('SELECT id FROM main.picture WHERE item_id=?', (CUSTOM,)).fetchone()[0]


def test_d_no_model_is_looked_up_for_a_custom_set(coll, world, monkeypatch):
    db = coll.db
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    _seed(db)
    normal = _normal_set(db)
    _add_copy(db, 'normal-copy', normal)
    for item_id in (CUSTOM, normal):
        db.execute("INSERT INTO set_model(item_id, position, omr_file, omr_url, title, flags, state, fetched_at)"
                   " VALUES(?, 0, NULL, 'https://example.test/sets', NULL, '[]', 'none', '2020-01-01T00:00:00.000Z')", (item_id,))
    db.commit()
    assert CUSTOM not in models3d.collection_sets(db) and CUSTOM not in models3d.collection_sets(db, wished=True)
    models3d.queue_due(db)
    assert _jobs_of(db, normal) == 1 and _jobs_of(db, CUSTOM) == 0
    for item_id in (CUSTOM, normal):
        db.execute("INSERT INTO set_model(item_id, position, omr_file, omr_url, title, flags, state, fetched_at)"
                   " VALUES(?, 1, 'a.mpd', 'https://example.test/a.mpd', 'A', '[]', 'found', ?)", (item_id, TS))
    db.commit()
    model_fetch.check_sets(db, via='app', download=True)
    model_fetch.queue_missing(db, via='app')
    model_fetch.download_found(db, None, via='app')
    with transaction(db):
        assert model_fetch.queue(db, [CUSTOM], download=True, via='app') == []
    assert _jobs_of(db, CUSTOM) == 0
    with transaction(db):   # an own row names its file as `own/<64 hex>` and has no repository address
        own = db.execute("INSERT INTO set_model(item_id, position, omr_file, title, flags, state, origin, file_name, source_path, fetched_at)"
                         " VALUES(?, 2, ?, 'Mine', '[]', 'pending', 'own', 'mine.mpd', 'data/models/mine.mpd', ?)",
                         (CUSTOM, 'own/' + 'a' * 64, TS)).lastrowid
        model_convert.queue(db, own, batch=pipeline.new_batch('models'))
    assert [r[0] for r in db.execute('SELECT s.name FROM main.job j JOIN main.job_step s ON s.job_id=j.id WHERE j.item_id=?', (CUSTOM,))] == ['convert']


def test_e_no_instructions_are_looked_for_for_a_custom_set(coll, world, app4, monkeypatch):
    db = coll.db
    _seed(db)
    normal = _normal_set(db)
    _add_copy(db, 'normal-copy', normal)
    db.commit()
    before = [_count(db, table) for table in ('job', 'job_step', 'instruction_search')]
    with pytest.raises(errors.Conflict) as exc:
        instructions.queue_find(db, [normal, CUSTOM])
    assert str(exc.value) == REFUSED['fetch']
    assert [_count(db, table) for table in ('job', 'job_step', 'instruction_search')] == before
    with pytest.raises(ValueError) as exc:
        instructions.links_for(db, CUSTOM)
    assert str(exc.value) == REFUSED['fetch']

    monkeypatch.setattr('brickwork.web.views.bw_start_worker', lambda: False)
    monkeypatch.setitem(app4.config, 'LOGIN_DISABLED', True)
    client = app4.test_client()
    with client.session_transaction() as session:
        session['bw_add_csrf'] = 'csrf'
    response = client.post('/manage/instructions/find', json=dict(csrf_token='csrf', action='find'))
    assert response.status_code == 202, response.get_data(as_text=True)[:500]
    assert _jobs_of(db, normal) == 1 and _jobs_of(db, CUSTOM) == 0


def _link(db, item_id, status, key):
    db.execute("INSERT INTO main.item_link(item_id, provider, provider_kind, provider_key, status, method, origin, preferred, decided_at, decided_by)"
               " VALUES(?, 'bricklink', 'S', ?, ?, 'set_number', 'user', 0, ?, 'user')", (item_id, key, status, TS))


def test_f_no_price_is_stale_or_refreshed_for_a_custom_set(coll, world):
    db = coll.db
    _seed(db)
    _link(db, CUSTOM, 'manual', '777002-1')     # even with a link that would make it count as identified
    db.commit()
    assert CUSTOM not in [r['item_id'] for r in admin.stale_prices(db)]
    before = _count(db, 'job')
    assert admin.queue_refresh(db, [dict(item_id=CUSTOM)]) == []
    assert _count(db, 'job') == before


def test_g_the_api_refuses_to_import_or_price_a_custom_set(v2, coll, world, pair):
    _seed(coll.db)
    before = row(pair, 'SELECT count(*) AS n FROM main.job')['n']
    for path in (f'/items/{CUSTOM}/prices/refresh', f'/items/{CUSTOM}/import'):
        refused = write(v2, path, 'post', {})
        assert refused.status_code == 409, (path, refused.get_data(as_text=True)[:500])
        assert refused.json['detail'] == REFUSED['fetch']
    assert row(pair, 'SELECT count(*) AS n FROM main.job')['n'] == before


def test_h_unresolved_does_not_list_a_custom_set(coll, world):
    db = coll.db
    _seed(db)

    def open_decisions(item_id, key):
        _link(db, item_id, 'to_check', key)
        db.execute("INSERT INTO main.item_provider_status(item_id, provider, status, reason, checked_at)"
                   " VALUES(?, 'bricklink', 'to_check', 'no_candidate', ?)", (item_id, TS))
        db.commit()

    def shown():
        return ([e['item_id'] for e in identity_admin.unresolved(db)], identity_admin.count_unresolved(db),
                identity_admin.reason_counts(db))

    ids, count, reasons = shown()
    open_decisions(CUSTOM, '777002-1')
    assert shown() == (ids, count, reasons)
    assert CUSTOM not in ids
    _add_item(db, OTHER, 'set')                 # the same rows on another local set are listed
    open_decisions(OTHER, '777003-1')
    listed, total, by_reason = shown()
    assert OTHER in listed and CUSTOM not in listed and total == count + 1
    assert by_reason == dict(reasons, link=reasons['link'] + 1, status=reasons['status'] + 1)


class _Site:
    """A site client for a send plan: only the id lookups, each number asked is recorded."""

    def __init__(self):
        self.asked = []

    def set_ids(self, numbers):
        self.asked += list(numbers)
        return {number: 1 for number in numbers}

    def lookup_ids(self, todo):
        self.asked += list(todo)
        return {number: '1' for number in todo}, [], None, [], []


def _send_plan(db, source, there=None):
    """A send plan of `source` against a site that holds `there` owned and wanted, and the numbers asked of it."""
    site, link_value = _Site(), {}
    remote = dict(owned=dict(there or {}), wanted=dict(there or {}))
    if source == 'rebrickable':
        remote.update(per_list={}, owned_lists=[])
    if source == 'brickowl':
        link_value = dict(wishlists=[dict(wish_list='default', wishlist_id='7')], wish_list='default', wishlist_id='7')
        remote['lots'] = dict(owned={}, wanted={}, lists={'7': {}})
    return sync.plan_send(db, source, fetched=(site, link_value, remote)), site.asked


@pytest.mark.parametrize('source', sync.SOURCES)
def test_i_a_send_names_a_custom_set_as_left_out(coll, world, source):
    from brickwork.web.sync_site import REFUSED_TEXTS
    db = coll.db
    _seed(db)
    normal = _normal_set(db)
    _add_copy(db, 'normal-copy', normal)
    db.commit()
    assert sync.reverse(db, [CUSTOM]) == {CUSTOM: None}
    for there in ({}, {'BW-7': 1}):
        planned, asked = _send_plan(db, source, there)
        mine = [r for r in planned['rows'] if r['item_id'] == CUSTOM]
        assert sorted(r['kind'] for r in mine) == ['owned', 'wanted']
        assert [(r['number'], r['remote_no'], r['state'], r['action'], r['tickable'], r['reason']) for r in mine] == [
            ('BW-7', None, 'unmatched', None, False, NOT_SENT)] * 2
        assert 'BW-7' not in asked
        if source != 'rebrickable':
            assert '777001-1' in asked      # the other set is still looked up
        assert sorted((u['kind'], u['remote_no']) for u in planned['unmatched']) == ([('owned', 'BW-7'), ('wanted', 'BW-7')] if there else [])
    assert NOT_SENT in sync.REFUSED and REFUSED_TEXTS[NOT_SENT] == 'Not sent: a custom set has no number there.'
    assert sync.placement_problem(db, dict(kind='owned'), CUSTOM) == REFUSED['link']


def test_j_lost_parts_of_a_custom_set_are_listed_as_not_sent(coll, world):
    db = coll.db
    normal = _normal_set(db)
    other_part = 1900000012
    _add_item(db, other_part, 'part', kind_source='bricklink', born_provider='bricklink', born_namespace='P', born_key='bwtest2')
    _add_copy(db, 'normal-copy', normal, inventory_source='rebrickable', inventory_version=1, inventory_digest='d')
    _missing_line(db, 'normal-copy', other_part)
    db.execute("UPDATE main.copy_part SET missing=0 WHERE copy_id='normal-copy'")
    db.commit()
    remote = dict(rows=[dict(set_no='777001-1', part_no='3001', color_id=4, is_spare=False, quantity=2, ids=[11], inv_part_id=501)],
                  unreadable=0, inv_parts={})

    def planned():
        return lost_parts_send.plan(db, remote, sync.translate, rule='everything', on=True)

    before = planned()
    assert [r['state'] for r in before['rows'] if r['set_no'] == '777001-1'] == ['remove']      # the fixture's own sets have rows too
    _seed(db)
    after = planned()
    assert after['rows'] == before['rows']
    (entry,) = [u for u in after['unmatched'] if u not in before['unmatched']]
    assert (entry['set_no'], entry['reason'], entry['parts'], entry['pieces'], entry['copy_id']) == ('BW-7', NOT_SENT, 1, 1, COPY)
    assert entry['copy_label']
    assert after['summary']['unmatched'] == len(after['unmatched'])


def test_k_no_bulk_action_leaves_a_job_for_a_custom_set(coll, world, wire, monkeypatch):
    db = coll.db
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    _seed(db)
    with transaction(db):
        pipeline.queue_new_items(db, [CUSTOM])
    pictures.queue_missing(db, [CUSTOM, PART], via='app')
    for scope in ('missing', 'all'):
        pictures.queue(db, scope, ['set', 'part'])
    models3d.queue_due(db)
    model_fetch.check_sets(db, via='app', download=True)
    model_fetch.queue_missing(db, via='app')
    model_fetch.download_found(db, None, via='app')
    admin.queue_refresh(db, admin.stale_prices(db))
    with pytest.raises(errors.Conflict):
        instructions.queue_find(db, [CUSTOM])
    proposal = add.resolve(db, [dict(item_id=CUSTOM, quantity=1)], 'owned')
    rows = add.validate_edits(db, proposal['items'], [dict(decision='another')])
    add.confirm(db, rows, batch='custom-batch', via='app', find_instructions=True)
    for source in sync.SOURCES:
        _send_plan(db, source)
    pipeline.drain(db)
    assert _jobs_of(db, CUSTOM) == 0
    assert _jobs_of(db, PART) >= 1      # its part is a normal item
    assert not [r.full_url for r in wire.requests if 'BW-7' in r.full_url or str(CUSTOM) in r.full_url]
