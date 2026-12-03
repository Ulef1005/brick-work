"""Collection sync (#10) on a 4.0 collection against mocked Rebrickable and Brickset transports (M.8j, issue #110). All data invented; no network.

The sets are the fixture catalogue's: `1000-1`, `1000-2`, `2070-1` and the two this file adds (`1000-3`, `1000-4`); `10018247-1` is a gear item, which
a pull places as loose stock, not as a copy (design 3.5). The API test (v1, 410 on this line) moved to test_bw_sync_api.py (M.11)."""
from contextlib import closing
import json
import logging
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
import pytest

from brickwork.core import errors, sync
from brickwork.core.connect import connect
from brickwork.core.sources import base
from brickwork.core.transaction import transaction
from tests.app4 import RICH, Coll, make_pair, table_digest

PASSWORD = 'synthetic-password-never-stored'
TOKEN = 'rbusertoken0123456789abcdef'
HASH = 'bsuserhash0123456789'
SETS = ['1000-1', '1000-2', '2070-1', '1000-3', '1000-4']
GEAR = '10018247-1'

# Two more Castle sets with a part list each, on top of RICH (invented, marked syn).
EXTRA = {
    'sets': RICH['sets'] + [['1000-3', 'Syn Castle Tower', 1992, 600, 2, ''], ['1000-4', 'Syn Castle Wall', 1993, 600, 2, '']],
    'inventories': RICH['inventories'] + [[9003, 1, '1000-3'], [9004, 1, '1000-4']],
    'inventory_parts': RICH['inventory_parts'] + [[9003, '3001', 4, 2, 'False', ''], [9004, '3023', 15, 2, 'False', '']],
}


class Rebrickable:
    """A small stateful Rebrickable: set lists 1 (owned), 2 (owned), 9 (wishlist)."""

    def __init__(self):
        self.lists = {1: {'1000-1': 2, '1000-2': 1, 'rb-only-9': 1}, 2: {'2070-1': 1, GEAR: 1}, 9: {'1000-3': 1}}
        self.calls = []
        self.token_reply = {'user_token': TOKEN}

    def __call__(self, request):
        url = urlparse(request.full_url)
        method = request.get_method()
        body = parse_qs(request.data.decode()) if request.data else {}
        self.calls.append((method, url.path, body))
        path = url.path.removeprefix('/api/v3/users/')
        if path == '_token/':
            return self.token_reply
        token, rest = path.split('/', 1)
        if token != TOKEN:
            reply = base.Reply(json.dumps({'detail': 'Invalid token.'}))
            reply.status = 401
            return reply
        parts = rest.strip('/').split('/')
        if parts == ['setlists']:
            return {'count': 3, 'next': None, 'results': [
                {'id': i, 'name': f'List {i}', 'num_sets': len(v)} for i, v in self.lists.items()]}
        list_id = int(parts[1])
        if len(parts) == 3 and method == 'GET':
            return {'count': len(self.lists[list_id]), 'next': None, 'results': [
                {'list_id': list_id, 'quantity': q, 'include_spares': True, 'set': {'set_num': n, 'name': 'Invented'}}
                for n, q in self.lists[list_id].items()]}
        if len(parts) == 3 and method == 'POST':
            self.lists[list_id][body['set_num'][0]] = int(body['quantity'][0])
            return {'quantity': int(body['quantity'][0])}
        number = parts[3]
        if method == 'PUT':
            self.lists[list_id][number] = int(body['quantity'][0])
            return {'quantity': int(body['quantity'][0])}
        if method == 'DELETE':
            del self.lists[list_id][number]
            return ''
        raise AssertionError((method, url.path))


class Brickset:
    def __init__(self):
        self.owned = {'1000-1': (1001, 1), '1000-4': (1005, 3)}
        self.wanted = {'1000-2': 1002}
        self.qty_wanted = {}                      # number -> qtyWanted; a wanted set without an entry has 1
        self.notes = {}                           # number -> the user's note at Brickset
        self.flags = {}                           # number -> the flag numbers that are on
        self.labels = []                          # what getUserFlagLabels answers: [{'flagNo': 1, 'label': 'Display'}]
        self.ratings = {}                         # number -> the user's rating; a set without an entry has 0 (none)
        self.priorities = {}                      # number -> wantedPriority; a set without an entry has 1, Brickset's default
        self.ids = {'1000-1': 1001, '1000-2': 1002, '2070-1': 1003, '1000-3': 1004, '1000-4': 1005}
        self.minifigs = {}                        # number -> dict(name=..., loose=int, in_sets=int, wanted=bool)
        self.calls = []

    def __call__(self, request):
        method = request.full_url.rsplit('/', 1)[1]
        body = {k: v[0] for k, v in parse_qs(request.data.decode()).items()}
        self.calls.append((method, body))
        if method == 'login':
            if body['password'] != PASSWORD:
                return {'status': 'error', 'message': 'Invalid username and/or password'}
            return {'status': 'success', 'hash': HASH}
        if body.get('userHash') != HASH:
            return {'status': 'error', 'message': 'Invalid user hash'}
        if method == 'checkUserHash':
            return {'status': 'success'}
        if method == 'getUserFlagLabels':
            return {'status': 'success', 'matches': len(self.labels), 'flags': self.labels}
        if method == 'getSets':
            params = json.loads(body['params'])

            def row(number, set_id, qty=None, wanted_qty=None):
                n, v = number.rsplit('-', 1)
                collection = {'qtyOwned': qty or 0, 'notes': self.notes.get(number, ''), 'rating': self.ratings.get(number, 0),
                              'wantedPriority': self.priorities.get(number, 1),
                              'flags': [{'flagNo': f, 'value': f in self.flags.get(number, ())} for f in range(1, 9)] if number in self.flags else []}
                if wanted_qty is not None:
                    collection['qtyWanted'] = wanted_qty
                return {'setID': set_id, 'number': n, 'numberVariant': int(v), 'collection': collection}
            if params.get('owned'):
                rows = [row(n, i, q) for n, (i, q) in self.owned.items()]
            elif params.get('wanted'):
                rows = [row(n, i, wanted_qty=self.qty_wanted.get(n, 1)) for n, i in self.wanted.items()]
            else:
                rows = [row(n, self.ids[n]) for n in params['setNumber'].split(',') if n in self.ids]
            return {'status': 'success', 'matches': len(rows), 'sets': rows}
        if method == 'getMinifigCollection':
            params = json.loads(body['params'])
            rows = [
                dict(minifigNumber=number, name=fig.get('name', ''),
                     ownedLoose=fig.get('loose', 0), ownedInSets=fig.get('in_sets', 0),
                     ownedTotal=fig.get('loose', 0) + fig.get('in_sets', 0), wanted=bool(fig.get('wanted')))
                for number, fig in self.minifigs.items()
                if (params.get('owned') and (fig.get('loose', 0) > 0 or fig.get('in_sets', 0) > 0))
                or (params.get('wanted') and fig.get('wanted'))
            ]
            return {'status': 'success', 'matches': len(rows), 'minifigs': rows}
        if method == 'setCollection':
            params = json.loads(body['params'])
            number = next(n for n, i in self.ids.items() if i == int(body['SetID']))
            if 'own' in params:
                if params['own']:
                    self.owned[number] = (int(body['SetID']), params['qtyOwned'])
                else:
                    self.owned.pop(number, None)
            if params.get('qtyWanted'):
                self.wanted[number] = int(body['SetID'])
                self.qty_wanted[number] = params['qtyWanted']
            if 'want' in params:
                if params['want']:
                    self.wanted[number] = int(body['SetID'])
                else:
                    self.wanted.pop(number, None)
                    self.qty_wanted.pop(number, None)
            if 'notes' in params:
                self.notes[number] = params['notes']
            for key, value in params.items():
                if key.startswith('flag'):
                    (self.flags.setdefault(number, set()).add if value else self.flags.setdefault(number, set()).discard)(int(key[4:]))
            return {'status': 'success'}
        raise AssertionError(method)


@pytest.fixture
def pair(tmp_path):
    return make_pair(tmp_path, rich=True, extra_dump=EXTRA)


@pytest.fixture
def store(pair, tmp_path, monkeypatch):
    """A 4.0 collection with two copies of `2070-1` (`here-1`, `here-2` in the old text), keys in the environment, no network."""
    from brickwork.core.sync import adapters
    monkeypatch.setattr(adapters.RebrickableUser, 'minimum_spacing', 0)
    monkeypatch.setattr(base, 'transport', lambda request: (_ for _ in ()).throw(AssertionError('network forbidden')))
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    monkeypatch.setenv('BW_REBRICKABLE_API_KEY', 'synthetic-rebrickable-key')
    monkeypatch.setenv('BW_BRICKSET_API_KEY', 'synthetic-brickset-key')
    for name in ('BW_REBRICKABLE_USER_TOKEN', 'BW_BRICKSET_USER_HASH'):
        monkeypatch.delenv(name, raising=False)
    with closing(connect(pair)) as db:
        coll = Coll(db)
        coll.add_copy('2070-1')
        coll.add_copy('2070-1')
    db = connect(pair)
    yield db
    db.close()


def everything(db):
    rows = []
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        rows += [json.dumps(list(r), default=repr) for r in db.execute(f'SELECT * FROM "{table}"')]
    return '\n'.join(rows)


def live_copies(db, number):
    return db.execute("SELECT c.* FROM copy c JOIN item i ON i.id=c.item_id WHERE i.born_key=? AND c.archived_at IS NULL", (number,)).fetchall()


def key(db, number):
    """The `owned:<id>` row key of a set number."""
    return db.execute('SELECT id FROM main.item WHERE born_key=? UNION SELECT id FROM catalogue.item WHERE born_key=?', (number, number)).fetchone()[0]


def test_connect_stores_only_the_token(store, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    remote = Rebrickable()
    state = sync.connect(store, 'rebrickable', 'synthetic-user', PASSWORD, http=remote)
    assert state['user']['configured'] and state['user']['origin'] == 'stored'
    assert PASSWORD not in everything(store) and TOKEN not in everything(store)
    assert PASSWORD not in json.dumps(state) and PASSWORD not in caplog.text
    leaked = [p.name for p in tmp_path.rglob("*") if p.is_file() and p.suffix in ('.db', '.json') and PASSWORD.encode() in p.read_bytes()]
    assert not leaked, leaked
    remote.token_reply = {'non_field_errors': ['Unable to log in']}
    with pytest.raises(errors.ValidationFailed) as refused:
        sync.connect(store, 'rebrickable', 'synthetic-user', 'wrong-' + PASSWORD, http=remote)
    assert PASSWORD not in str(refused.value) and 'synthetic-user' not in str(refused.value)
    bs = Brickset()
    with pytest.raises(errors.ValidationFailed):
        sync.connect(store, 'brickset', 'synthetic-user', 'nope-' + PASSWORD, http=bs)
    sync.connect(store, 'brickset', 'synthetic-user', PASSWORD, http=bs)
    assert sync.test(store, 'brickset', http=bs)['ok'] and HASH not in everything(store)


def test_brickset_connect_stops_when_daily_budget_is_used_up(store, monkeypatch):
    monkeypatch.setenv('BW_BRICKSET_DAILY_BUDGET', '1')
    bs = Brickset()
    sync.connect(store, 'brickset', 'synthetic-user', PASSWORD, http=bs)
    events = lambda: store.execute("SELECT count(*) FROM main.event WHERE entity_kind='sync' AND entity_id='brickset' AND field='login'").fetchone()[0]
    before = events()
    with pytest.raises(base.WaitingForBudget):
        sync.connect(store, 'brickset', 'synthetic-user', PASSWORD, http=bs)
    assert [c[0] for c in bs.calls] == ['login']                # the budget stops it: nothing more goes to Brickset
    assert events() == before + 1                                # the local cap counted the attempt first


def test_brickset_login_cap_never_spends_the_budget(store, monkeypatch):
    from brickwork.core.sync import adapters
    monkeypatch.setattr(adapters, "LOGIN_PER_DAY", 1)
    bs = Brickset()
    sync.connect(store, 'brickset', 'synthetic-user', PASSWORD, http=bs)
    used = lambda: store.execute("SELECT coalesce(sum(used), 0) FROM source_budget WHERE source='brickset'").fetchone()[0]
    spent = used()
    for _ in range(3):
        with pytest.raises(base.WaitingForBudget):
            sync.connect(store, 'brickset', 'synthetic-user', PASSWORD, http=bs)
    assert used() == spent                                       # refused by the local cap: Brickset's budget is untouched


def test_brickset_connect_api_limit_exceeded_waits_for_budget(store):
    remote = lambda request: {'status': 'error', 'message': 'API limit exceeded'}
    with pytest.raises(base.WaitingForBudget) as wait:
        sync.connect(store, 'brickset', 'synthetic-user', PASSWORD, http=remote)
    assert not isinstance(wait.value, errors.ValidationFailed)
    assert PASSWORD not in everything(store)
    assert store.execute("SELECT blocked FROM source_budget WHERE source='brickset'").fetchone()[0] == 1


def test_paste_remove_and_rejected_token(store):
    sync.paste(store, 'rebrickable', 'wrong-token-1234567')
    with pytest.raises(base.KeyRejected):
        sync.test(store, 'rebrickable', http=Rebrickable())
    assert not sync.remove(store, 'rebrickable')['user']['configured']
    with pytest.raises(base.SourceNotConfigured):
        sync.plan_pull(store, 'rebrickable', http=Rebrickable())


def rebrickable_ready(store, remote=None):
    sync.paste(store, 'rebrickable', TOKEN)
    sync.link(store, 'rebrickable', {'owned': [1, 2], 'wishlist': 9, 'send_to': 1})
    return remote or Rebrickable()


def test_the_link_lives_on_sync_state(store):
    rebrickable_ready(store)
    row = store.execute("SELECT link_json, baseline_json, last_pull_json, last_send_json FROM sync_state WHERE source='rebrickable'").fetchone()
    assert json.loads(row[0]) == {'owned': [1, 2], 'send_to': 1, 'wishlist': 9}
    assert row[1:] == (None, None, None)
    assert not store.execute("SELECT 1 FROM sync_state WHERE source='brickset'").fetchone()


def test_pull_plan_rows(store):
    remote = rebrickable_ready(store)
    plan = sync.plan_pull(store, 'rebrickable', http=remote)
    rows = {r['key']: r for r in plan['rows']}
    by_number = {r['number']: r for r in plan['rows'] if r['kind'] == 'owned'}
    assert by_number['1000-1']['state'] == 'add' and by_number['1000-1']['count'] == 2
    assert by_number['2070-1']['state'] == 'differs' and by_number['2070-1']['here'] == 2
    assert by_number[GEAR]['state'] == 'add' and by_number[GEAR]['count'] == 1
    assert {r['number']: r['state'] for r in plan['rows'] if r['kind'] == 'wanted'} == {'1000-3': 'add'}
    assert [u['remote_no'] for u in plan['unmatched']] == ['rb-only-9']
    assert all(k.split(':')[1].isdigit() for k in rows), 'rows are keyed by item id'
    assert TOKEN not in everything(store)
    assert not live_copies(store, '1000-1')


def test_an_applied_pull_plan_answers_already_applied_once_its_file_is_gone(store):      # #1205
    remote = rebrickable_ready(store)
    plan = sync.plan_pull(store, 'rebrickable', http=remote)
    first = sync.apply_pull(store, plan['id'])
    (sync._root(store) / (plan['id'] + '.json')).unlink()
    again = sync.apply_pull(store, plan['id'])
    assert again['already_applied'] and again['event_id'] == first['event_id']
    with pytest.raises(errors.ValidationFailed, match='expired'):
        sync.apply_pull(store, 'f' * 32)      # a plan that was never applied still says expired


def test_an_applied_pull_plan_past_the_ttl_still_answers_already_applied(store):      # #1205: the marker is not filtered or pruned by age
    from datetime import timedelta
    remote = rebrickable_ready(store)
    plan = sync.plan_pull(store, 'rebrickable', http=remote)
    first = sync.apply_pull(store, plan['id'])
    old = (sync.now() - sync.PLAN_TTL - timedelta(days=2)).isoformat()
    stale = sync.load_plan(store, plan['id'])
    stale['created_at'] = old
    sync._store_plan(store, stale)
    store.execute('UPDATE main.plan SET created_at=? WHERE id=?', (old, plan['id']))
    store.commit()
    with pytest.raises(sync.PlanExpired):
        sync.load_plan(store, plan['id'])
    assert sync.apply_pull(store, plan['id'])['event_id'] == first['event_id']


def test_a_plan_of_the_wrong_kind_is_still_refused_before_the_applied_marker_is_read(store):      # #1205
    remote = rebrickable_ready(store)
    pull = sync.plan_pull(store, 'rebrickable', http=remote)
    sync.apply_pull(store, pull['id'])
    send = sync.plan_send(store, 'rebrickable', http=remote)
    with pytest.raises(errors.ValidationFailed, match='This is a send plan'):
        sync.apply_pull(store, send['id'])
    with pytest.raises(errors.ValidationFailed, match='This is a pull plan'):
        sync.apply_send(store, pull['id'])


def test_apply_pull_one_event_flag_and_exact_undo(store):
    remote = rebrickable_ready(store)
    plan = sync.plan_pull(store, 'rebrickable', http=remote)
    digest = table_digest(store)
    before = store.execute('SELECT max(id) FROM event').fetchone()[0]
    result = sync.apply_pull(store, plan['id'])
    receipts = store.execute("SELECT entity_kind, field FROM event WHERE id>? AND entity_kind='sync'", (before,)).fetchall()
    assert [tuple(r) for r in receipts] == [('sync', 'receipt')]
    copies = live_copies(store, '1000-1')
    assert len(copies) == 2 and all(c['condition'] is None and c['completeness'] is None for c in copies)
    assert copies[0]['inventory_source'] == 'rebrickable'                        # design 4.3's preselection, as Add
    names = {r[0] for r in store.execute('SELECT f.name FROM copy_flag c JOIN flag f ON f.id=c.flag_id WHERE c.copy_id=?', (copies[0]['id'],))}
    assert names == {'imported from Rebrickable'}
    gear = store.execute("SELECT s.* FROM stock s JOIN item i ON i.id=s.item_id WHERE i.born_key=?", (GEAR,)).fetchone()
    assert gear['kind'] == 'gear' and gear['quantity'] == 1 and gear['archived_at'] is None
    assert store.execute("SELECT w.quantity FROM wish w JOIN item i ON i.id=w.item_id WHERE i.born_key='1000-3' AND w.archived_at IS NULL").fetchone()[0] == 1
    assert result['counts'] == dict(copies=3, stock=1, wishes_added=1, wishes_changed=0)      # 2 + 1 (1000-2), the gear, one wish
    assert sync.apply_pull(store, plan['id'])['already_applied']
    assert store.execute("SELECT count(*) FROM job WHERE item_id IN (SELECT id FROM item WHERE born_key='1000-1')").fetchone()[0] == 1
    baseline = json.loads(store.execute("SELECT baseline_json FROM sync_state WHERE source='rebrickable'").fetchone()[0])
    assert baseline['remote']['owned'][str(key(store, '1000-1'))] == 2
    assert store.execute("SELECT kind, event_id IS NOT NULL, json_extract(counts_json, '$.copies') FROM plan WHERE id=?", (plan['id'],)).fetchone()[:] == ('sync_pull', 1, 3)
    undone = sync.undo(store, result['event_id'])
    assert not undone['already_undone']
    assert not live_copies(store, '1000-1') and not live_copies(store, '1000-2')
    assert not store.execute("SELECT 1 FROM wish WHERE archived_at IS NULL").fetchone()
    assert not store.execute("SELECT 1 FROM flag WHERE name LIKE 'imported from%'").fetchone()
    assert store.execute("SELECT quantity FROM stock WHERE id=?", (gear['id'],)).fetchone()[0] == 1 and store.execute(
        "SELECT archived_at IS NOT NULL FROM stock WHERE id=?", (gear['id'],)).fetchone()[0] == 1
    assert sync.undo(store, result['event_id'])['already_undone']
    assert store.execute("SELECT baseline_json FROM sync_state WHERE source='rebrickable'").fetchone()[0] is None
    changed = {t: v for t, v in table_digest(store).items() if digest.get(t) != v}
    assert set(changed) <= {'copy', 'copy_part', 'copy_figure', 'stock', 'stock_part', 'wish', 'job', 'job_step', 'item', 'item_property',
                            'item_link', 'color', 'color_link', 'sync_state', 'plan', 'item_provider_status', 'flag'}, changed


def test_undo_guarded_and_ticks(store):
    remote = rebrickable_ready(store)
    plan = sync.plan_pull(store, 'rebrickable', http=remote)
    with pytest.raises(errors.ValidationFailed):
        sync.apply_pull(store, plan['id'], [f"owned:{key(store, '2070-1')}"])           # nothing to pull: not tickable
    result = sync.apply_pull(store, plan['id'], [f"owned:{key(store, '1000-1')}"])
    assert result['counts']['copies'] == 2 and result['counts']['wishes_added'] == 0
    store.execute("UPDATE copy SET note='later' WHERE item_id=?", (key(store, '1000-1'),))
    store.commit()
    with pytest.raises(errors.UndoBlocked, match='changed since'):
        sync.undo(store, result['event_id'])
    assert len(live_copies(store, '1000-1')) == 2


def test_changed_in_both_places_is_a_conflict(store):
    remote = rebrickable_ready(store)
    sync.apply_pull(store, sync.plan_pull(store, 'rebrickable', http=remote)['id'])
    remote.lists[1]['1000-1'] = 4      # changed there
    store.execute("UPDATE copy SET archived_at='2026-01-01' WHERE id=(SELECT id FROM copy WHERE item_id=? LIMIT 1)", (key(store, '1000-1'),))
    store.commit()                      # changed here
    rows = {r['number']: r for r in sync.plan_pull(store, 'rebrickable', http=remote)['rows'] if r['kind'] == 'owned'}
    conflict = rows['1000-1']
    assert conflict['state'] == 'conflict' and conflict['action'] is None and conflict['remote'] == 4 and conflict['here'] == 1


def test_the_first_sync_has_no_baseline_and_so_no_conflict(store):
    """Design 8: the migration carries the link only; with no baseline `_changed_both` has nothing to compare against."""
    remote = rebrickable_ready(store)
    remote.lists[1]['1000-1'] = 4
    plan = sync.plan_pull(store, 'rebrickable', http=remote)
    assert not [r for r in plan['rows'] if r['state'] == 'conflict']
    assert all(r['baseline_remote'] is None and r['baseline_here'] is None for r in plan['rows'])


def test_send_plan_untick_removal_and_results(store):
    remote = rebrickable_ready(store)
    sync.apply_pull(store, sync.plan_pull(store, 'rebrickable', http=remote)['id'], [])             # a baseline, nothing pulled
    plan = sync.plan_send(store, 'rebrickable', http=remote)
    rows = {r['number']: r for r in plan['rows'] if r['kind'] == 'owned'}
    assert rows['2070-1']['send'] == 2 and rows['2070-1']['action'] == 'send'
    assert rows['1000-1']['state'] == 'remove' and rows['1000-1']['action'] is None
    assert 'cannot reverse' in plan['note']
    result = sync.apply_send(store, plan['id'], http=remote)
    # Default ticks only: list 2 keeps its one, list 1 (send_to) gets the second; no removal sent.
    assert {r['key']: r['result'] for r in result['rows']} == {f"owned:{key(store, '2070-1')}": 'sent'}
    assert remote.lists[1]['2070-1'] == 1 and remote.lists[2]['2070-1'] == 1 and remote.lists[1]['1000-1'] == 2
    assert 'not undone' in result['note']
    # Sending to list 2 cannot lower list 1's count: that row fails with a reason, the next one still runs.
    sync.link(store, 'rebrickable', {'send_to': 2})
    store.execute("UPDATE copy SET archived_at='2026-01-01' WHERE id=(SELECT id FROM copy WHERE item_id=? LIMIT 1)", (key(store, '2070-1'),))
    store.commit()
    plan = sync.plan_send(store, 'rebrickable', http=remote)
    ticked = [f"owned:{key(store, '2070-1')}", f"owned:{key(store, '1000-1')}"]
    result = sync.apply_send(store, plan['id'], ticked, http=remote)
    outcome = {r['key']: r['result'] for r in result['rows']}
    assert outcome == {ticked[0]: 'sent', ticked[1]: 'failed'}
    assert sync.status(store, 'rebrickable')['waiting'] == 1
    last = json.loads(store.execute("SELECT last_send_json FROM sync_state WHERE source='rebrickable'").fetchone()[0])
    assert {r['key']: r['detail'] for r in last['rows']}[ticked[1]] == 'Other linked lists hold more · change them on Rebrickable'   # #514
    baseline = json.loads(store.execute("SELECT baseline_json FROM sync_state WHERE source='rebrickable'").fetchone()[0])
    assert baseline['remote']['owned'][str(key(store, '2070-1'))] == 1


def test_send_removal_only_when_ticked_and_budget_pause(store, monkeypatch):
    remote = rebrickable_ready(store)
    sync.link(store, 'rebrickable', {'owned': [1], 'send_to': 1})
    plan = sync.plan_send(store, 'rebrickable', http=remote)
    ticked = [f"owned:{key(store, '1000-1')}", f"owned:{key(store, '1000-2')}"]
    result = sync.apply_send(store, plan['id'], ticked, http=remote)
    assert all(r['result'] == 'sent' for r in result['rows']) and '1000-1' not in remote.lists[1]
    monkeypatch.setenv('BW_REBRICKABLE_DAILY_BUDGET', '1')
    with pytest.raises(base.WaitingForBudget):
        sync.plan_send(store, 'rebrickable', http=remote)       # the budget is spent by the fetch itself on the next run


def test_brickset_pull_and_send(store):
    bs = Brickset()
    sync.paste(store, 'brickset', HASH)
    plan = sync.plan_pull(store, 'brickset', http=bs)
    rows = {r['number']: r for r in plan['rows']}
    assert rows['1000-4']['count'] == 3 and rows['1000-2']['state'] == 'add' and rows['1000-2']['kind'] == 'wanted'
    sync.apply_pull(store, plan['id'])
    send = sync.plan_send(store, 'brickset', http=bs)
    rows = {r['number']: r for r in send['rows'] if r['kind'] == 'owned'}
    assert rows['2070-1']['send'] == 2 and rows['2070-1']['action'] == 'send'
    sync.apply_send(store, send['id'], http=bs)
    assert bs.owned['2070-1'] == (1003, 2)
    assert all(c[0] != 'setCollection' or json.loads(c[1]['params']).get('own') != 0 for c in bs.calls)


def test_link_validation(store):
    with pytest.raises(errors.ValidationFailed):
        sync.link(store, 'rebrickable', {'owned': [1], 'wishlist': 1})
    with pytest.raises(errors.ValidationFailed):
        sync.link(store, 'brickset', {'owned': [1]})
    with pytest.raises(errors.NotFound):
        sync.status(store, 'bricklink')


def test_send_pauses_on_budget_and_retries_only_unsent(store, monkeypatch):
    remote = rebrickable_ready(store)
    sync.link(store, 'rebrickable', {'owned': [1], 'send_to': 1})
    Coll(store).add_copy('1000-4')
    plan = sync.plan_send(store, 'rebrickable', http=remote)
    sendable = [r['key'] for r in plan['rows'] if r['action']]
    assert len(sendable) == 2
    used = base.budget_used(store, 'rebrickable', base.now().date().isoformat())
    monkeypatch.setenv('BW_REBRICKABLE_DAILY_BUDGET', str(used + 1))
    first = {r['key']: r['result'] for r in sync.apply_send(store, plan['id'], http=remote)['rows']}
    assert sorted(first.values()) == ['paused', 'sent']
    monkeypatch.setenv('BW_REBRICKABLE_DAILY_BUDGET', '1000')
    calls = len(remote.calls)
    second = {r['key']: r['result'] for r in sync.apply_send(store, plan['id'], http=remote)['rows']}
    assert sorted(second.values()) == ['sent', 'sent'] and len(remote.calls) == calls + 1


def test_unidentified_items_are_not_sent_and_are_listed(store):
    """Design 3.8: an item with no number cannot be named to a site; the send plan lists it as not on the site and ticks nothing."""
    remote = rebrickable_ready(store)
    sync.link(store, 'rebrickable', {'owned': [1], 'send_to': 1})
    coll = Coll(store)
    mystery = coll.local('gear', 'Mystery thing')
    coll.add_stock('gear', mystery, quantity=2, condition='new')
    plan = sync.plan_send(store, 'rebrickable', http=remote)
    row = next(r for r in plan['rows'] if r['item_id'] == mystery)
    assert row['state'] == 'unmatched' and row['action'] is None and not row['tickable'] and 'no number yet' in row['reason']
    with pytest.raises(errors.ValidationFailed):
        sync.apply_send(store, plan['id'], [row['key']], http=remote)
    # A BrickLink-born local set is sent by its BrickLink number, and a Rebrickable-born one by its own.
    local = coll.local('set', 'Only on BrickLink', born_key='9999-1')
    store.execute("INSERT INTO copy(id, item_id, inventory_source, created_at, updated_at) VALUES('local-copy', ?, 'none', '2026-10-26T12:00:00.000Z', '2026-10-26T12:00:00.000Z')", (local,))
    store.commit()
    row = next(r for r in sync.plan_send(store, 'rebrickable', http=remote)['rows'] if r['item_id'] == local)
    assert row['remote_no'] == '9999-1' and row['action'] == 'send'


def test_numbers_are_translated_by_born_key_then_by_a_confirmed_bricklink_link(store):
    coll = Coll(store)
    local = coll.local('set', 'Local set', born_key='lego-77')
    coll.link(local, '77-1', kind='S')
    numbers = ['1000-1', GEAR, '77-1', 'nothing-1', 'fig-000004', '3001']
    found = sync.translate(store, numbers)
    assert found['1000-1'] == coll.item('sets', '1000-1') and found[GEAR] == coll.item('sets', GEAR)
    assert found['77-1'] == local
    assert found['nothing-1'] is None and found['fig-000004'] is None and found['3001'] is None      # a part or figure is not a set
    assert sync.reverse(store, [local, coll.item('sets', '1000-1')]) == {local: '77-1', coll.item('sets', '1000-1'): '1000-1'}


def test_a_number_two_items_share_prefers_the_rebrickable_one_and_a_merged_item_follows_its_survivor(store):
    from brickwork.store4 import merge
    coll = Coll(store)
    survivor = coll.item('sets', '1000-1')
    twin = coll.local('set', 'Local twin', born_key='1000-1')
    assert sync.translate(store, ['1000-1'])['1000-1'] == survivor                      # the number is Rebrickable's: its item wins a local twin
    other = coll.local('set', 'Other local', born_key='5555-1')
    again = coll.local('gear', 'Another local', born_key='5555-1')      # another BrickLink type, the same number
    assert sync.translate(store, ['5555-1'])['5555-1'] is None                          # two local items, no born one: not guessed
    store.execute('BEGIN IMMEDIATE')
    merge.merge_in(store, twin, survivor, via='cli')
    store.commit()
    assert sync.translate(store, ['1000-1'])['1000-1'] == survivor and other != again


def test_cli_status_pull_and_apply(store, monkeypatch, capsys):
    from brickwork.core.sync import adapters
    from brickwork.web import cli
    remote = rebrickable_ready(store)
    monkeypatch.setattr(adapters, 'transport', remote)
    monkeypatch.setenv('BW_DB_PATH', store.execute('PRAGMA database_list').fetchone()[2])
    assert cli.main(['sync', 'rebrickable', 'status', '--json']) == 0
    assert json.loads(capsys.readouterr().out)['credentials']['user']['configured']
    assert cli.main(['sync', 'rebrickable', 'pull', '--json']) == 0
    plan = json.loads(capsys.readouterr().out)
    assert cli.main(['sync', 'rebrickable', 'pull', '--apply', plan['id'], '--tick', f"owned:{key(store, '1000-1')}", '--json']) == 0
    assert json.loads(capsys.readouterr().out)['counts']['copies'] == 2
    assert store.execute("SELECT via FROM event WHERE entity_kind='sync' AND field='receipt'").fetchone()[0] == 'cli'
    assert cli.main(['sync', 'rebrickable', 'connect', '--json']) == 1
    assert '--username' in capsys.readouterr().err


def test_a_second_submit_after_a_lost_file_write_applies_nothing(store):
    """#64: the plan file not yet marked (a second tab, or a crash before the file write); the `plan` table decides."""
    plan = sync.plan_pull(store, 'rebrickable', http=rebrickable_ready(store))
    first = sync.apply_pull(store, plan['id'])
    stale = sync.load_plan(store, plan['id'], 'pull')
    stale.pop('applied')
    sync._store_plan(store, stale)
    copies = store.execute('SELECT count(*) FROM copy').fetchone()[0]
    again = sync.apply_pull(store, plan['id'])
    assert again['already_applied'] and again['event_id'] == first['event_id']
    assert store.execute('SELECT count(*) FROM copy').fetchone()[0] == copies


def test_a_rolled_back_apply_can_be_applied_again(store):
    """#64: inside an outer write that fails, the marker rolls back with the rows."""
    plan = sync.plan_pull(store, 'rebrickable', http=rebrickable_ready(store))
    with pytest.raises(RuntimeError):
        with transaction(store):
            sync.apply_pull(store, plan['id'])
            raise RuntimeError('outer write failed')
    assert not live_copies(store, '1000-1')
    assert not store.execute('SELECT 1 FROM plan').fetchone()
    result = sync.apply_pull(store, plan['id'])
    assert not result['already_applied'] and result['counts']['copies'] == 3


def test_undo_keeps_a_tag_the_pile_already_had(store):
    """P2 (review): a pull that merges onto an existing pile must not remove a flag link it did not make."""
    coll = Coll(store)
    gear = coll.item('sets', GEAR)
    pile = coll.add_stock('gear', gear, quantity=1, condition=None)
    flag = coll.flag('imported from Rebrickable', 'tag')
    coll.tag('stock', pile, flag)
    remote = rebrickable_ready(store)
    remote.lists[2][GEAR] = 2
    result = sync.apply_pull(store, sync.plan_pull(store, 'rebrickable', http=remote)['id'])
    assert store.execute('SELECT quantity FROM stock WHERE id=?', (pile,)).fetchone()[0] == 2
    sync.undo(store, result['event_id'])
    assert store.execute('SELECT quantity FROM stock WHERE id=?', (pile,)).fetchone()[0] == 1
    assert store.execute('SELECT 1 FROM stock_flag WHERE stock_id=? AND flag_id=?', (pile, flag)).fetchone()


def pictures_jobs(db, number):
    return db.execute("SELECT count(*) FROM job j JOIN job_step s ON s.job_id=j.id JOIN item i ON i.id=j.item_id WHERE i.born_key=? AND s.name='pictures'", (number,)).fetchone()[0]


def test_a_pull_queues_the_picture_step_once_and_again_for_an_item_with_an_old_job_but_no_picture(store):
    """#183: new items get the whole import job; an item that had a job before but still has no picture gets a pictures job; none is queued twice."""
    from brickwork.core import pipeline
    old = key(store, '1000-2')
    with transaction(store):
        pipeline.Pipeline(store).queue_steps(old, ['market_price'], via='app')            # an earlier job, not for pictures
    remote = rebrickable_ready(store)
    sync.apply_pull(store, sync.plan_pull(store, 'rebrickable', http=remote)['id'])
    assert pictures_jobs(store, '1000-1') == 1, 'new item: one job, one pictures step'
    assert pictures_jobs(store, '1000-2') == 1, 'old job without a pictures step, no picture'
    assert pictures_jobs(store, GEAR) == 1


def test_a_pull_queues_no_picture_step_for_an_item_with_its_picture_and_an_old_job(store):
    from brickwork.core import pipeline
    old = key(store, '1000-2')
    with transaction(store):
        pipeline.Pipeline(store).queue_steps(old, ['market_price'], via='app')
    store.execute("INSERT INTO picture(item_id,color_id,source,kind,local_path,fetched_at) VALUES(?,NULL,'bricklink','photo','data/images/x.png','a')", (old,))
    store.commit()
    remote = rebrickable_ready(store)
    sync.apply_pull(store, sync.plan_pull(store, 'rebrickable', http=remote)['id'])
    assert pictures_jobs(store, '1000-2') == 0


def test_a_wish_is_not_offered_for_sending_without_a_linked_wishlist(store):
    """#514: on the test instance 184 wishes were offered with no Rebrickable wishlist linked, and every one failed."""
    remote = rebrickable_ready(store)
    sync.link(store, 'rebrickable', {'wishlist': None})
    coll = Coll(store)
    coll.add_wish(coll.item('sets', '1000-1'))
    store.commit()
    plan = sync.plan_send(store, 'rebrickable', http=remote)
    wishes = [r for r in plan['rows'] if r['kind'] == 'wanted']
    assert wishes and all(not r['tickable'] and r['action'] is None for r in wishes)
    assert {r['reason'] for r in wishes} == {'Link a Rebrickable wishlist to send wishes to'}
    sync.link(store, 'rebrickable', {'wishlist': 9})                          # a conflict or a removal of a wish is not offered either
    sync.apply_send(store, sync.plan_send(store, 'rebrickable', http=remote)['id'], [w['key'] for w in wishes], http=remote)
    sync.link(store, 'rebrickable', {'wishlist': None})                       # the review's case: unlinked, then the wish raised to 2
    store.execute('UPDATE wish SET quantity=2 WHERE archived_at IS NULL')
    store.commit()
    conflict = [r for r in sync.plan_send(store, 'rebrickable', http=remote)['rows'] if r['kind'] == 'wanted']
    assert [r['state'] for r in conflict] == ['conflict'] and not conflict[0]['tickable']
    with pytest.raises(errors.ValidationFailed, match='Only rows with something to do'):
        sync.apply_send(store, plan['id'], [wishes[0]['key']], http=remote)


def test_gone_there_of_an_unpicked_set_survives_the_run(store):
    """#819: a set a run could touch but did not pick keeps its old counts, so the next run still offers Remove here."""
    from brickwork.core.sync import run as sync_run
    remote = rebrickable_ready(store)
    remote.lists = {1: {'1000-1': 1}, 2: {'2070-1': 2}, 9: {}}       # set A: one there; set B (`2070-1`): two there
    Coll(store).add_copy('1000-1')                                   # A: one here; B's two come from the store fixture
    sync.apply_pull(store, sync.plan_pull(store, 'rebrickable', http=remote)['id'], [])      # baseline: A 1/1, B 2/2
    del remote.lists[1]['1000-1']                                    # A is gone there
    remote.lists[2]['2070-1'] = 3                                    # B has one more there: the run takes B, not A
    run = sync_run.start(store, http=remote)
    sync_run.save_pick(store, run['id'], [key(store, '2070-1')])
    sync_run.apply(store, run['id'], {'choice:owned:' + str(key(store, '2070-1')): 'pull'}, http=remote)
    baseline = json.loads(store.execute("SELECT baseline_json FROM sync_state WHERE source='rebrickable'").fetchone()[0])
    assert baseline['remote']['owned'][str(key(store, '1000-1'))] == 1
    nxt = sync_run.start(store, http=remote)
    preview, plans = sync_run.load(store, nxt['id'])
    row = next(r for r in sync_run.rows(store, preview, plans) if r['number'] == '1000-1')
    assert row['state'] == 'gone_there'
    assert [(o['id'], o['label']) for o in row['options']] == [('removehere', 'Remove here')]


def test_gone_there_survives_when_the_owned_kind_is_off(store):
    """#819: with owned off and the wishlist applied, the owned bucket is carried from the baseline, not from this read."""
    from brickwork.core.sync import lost_parts, lost_parts_send, run as sync_run
    remote = rebrickable_ready(store)
    remote.lists = {1: {'1000-1': 1}, 2: {'2070-1': 2}, 9: {'1000-3': 1}}
    Coll(store).add_copy('1000-1')
    sync.apply_pull(store, sync.plan_pull(store, 'rebrickable', http=remote)['id'], [])      # baseline: A 1/1, B 2/2
    del remote.lists[1]['1000-1']                                    # A is gone there
    form = dict(owned_dir='off', wishlist_dir='into', parts_dir='off', lost_dir='off',
                lost_rule=lost_parts.rule(store), send_rule=lost_parts_send.send_rule(store),
                wish_list='default', owned=[1, 2], wishlist=9, send_to=1, part_lists=[], keep_list_names=False)
    sync_run.save_choices(store, form)
    run = sync_run.start(store, http=remote)
    sync_run.save_pick(store, run['id'], [key(store, '1000-3')])
    sync_run.apply(store, run['id'], {'choice:wanted:' + str(key(store, '1000-3')): 'pull'}, http=remote)
    baseline = json.loads(store.execute("SELECT baseline_json FROM sync_state WHERE source='rebrickable'").fetchone()[0])
    assert baseline['remote']['owned'][str(key(store, '1000-1'))] == 1
    sync_run.save_choices(store, dict(form, owned_dir='both'))
    nxt = sync_run.start(store, http=remote)
    preview, plans = sync_run.load(store, nxt['id'])
    row = next(r for r in sync_run.rows(store, preview, plans) if r['number'] == '1000-1')
    assert row['state'] == 'gone_there'
    assert [(o['id'], o['label']) for o in row['options']] == [('removehere', 'Remove here')]


def test_an_owned_kind_off_on_the_first_run_is_baselined_from_the_read(store):
    """#819 review: with no earlier baseline, a kind the run did not cover is written from this read, so a later drop there is still seen."""
    from brickwork.core.sync import lost_parts, lost_parts_send, run as sync_run
    remote = rebrickable_ready(store)
    remote.lists = {1: {'1000-1': 1}, 2: {'2070-1': 2}, 9: {'1000-3': 1}}
    Coll(store).add_copy('1000-1')
    form = dict(owned_dir='off', wishlist_dir='into', parts_dir='off', lost_dir='off',
                lost_rule=lost_parts.rule(store), send_rule=lost_parts_send.send_rule(store),
                wish_list='default', owned=[1, 2], wishlist=9, send_to=1, part_lists=[], keep_list_names=False)
    sync_run.save_choices(store, form)
    run = sync_run.start(store, http=remote)
    sync_run.save_pick(store, run['id'], [key(store, '1000-3')])
    sync_run.apply(store, run['id'], {'choice:wanted:' + str(key(store, '1000-3')): 'pull'}, http=remote)
    baseline = json.loads(store.execute("SELECT baseline_json FROM sync_state WHERE source='rebrickable'").fetchone()[0])
    assert baseline['remote']['owned'][str(key(store, '1000-1'))] == 1
    del remote.lists[1]['1000-1']                                    # A is gone there
    sync_run.save_choices(store, dict(form, owned_dir='both'))
    nxt = sync_run.start(store, http=remote)
    preview, plans = sync_run.load(store, nxt['id'])
    row = next(r for r in sync_run.rows(store, preview, plans) if r['number'] == '1000-1')
    assert row['state'] == 'gone_there'


def test_an_unpicked_set_keeps_its_old_pair_as_one(store):
    """#819 round 2: a skipped set whose old pair had nothing here keeps that pair whole, not the old count there with this read's here."""
    from brickwork.core.sync import run as sync_run
    remote = rebrickable_ready(store)
    remote.lists = {1: {'1000-1': 1}, 2: {'2070-1': 2}, 9: {}}       # A: one there, none here
    sync.apply_pull(store, sync.plan_pull(store, 'rebrickable', http=remote)['id'], [])      # baseline: A 1 there, absent here
    Coll(store).add_copy('1000-1')                                   # A: one here now
    remote.lists[1]['1000-1'] = 3                                    # and three there
    remote.lists[2]['2070-1'] = 3                                    # B has one more there: the run takes B, not A
    run = sync_run.start(store, http=remote)
    sync_run.save_pick(store, run['id'], [key(store, '2070-1')])
    sync_run.apply(store, run['id'], {'choice:owned:' + str(key(store, '2070-1')): 'pull'}, http=remote)
    baseline = json.loads(store.execute("SELECT baseline_json FROM sync_state WHERE source='rebrickable'").fetchone()[0])
    a = str(key(store, '1000-1'))
    assert baseline['remote']['owned'][a] == 1 and a not in baseline['here']['owned']


def _send_plan(db, source, rows, link, state):
    """A send plan made by hand: the rows the three send callers group and count, without a fetch."""
    from uuid import uuid4
    plan = dict(id=uuid4().hex, created_at=base.now().isoformat(), direction='send', source=source, link=link, state=state, rows=rows, unmatched=[])
    return sync._save_plan(db, plan)


def _send_row(db, number, kind='owned', send=1):
    item = key(db, number)
    return dict(key=f'{kind}:{item}', kind=kind, item_id=item, number=number, name=number, remote_no=number, remote=0, here=send, send=send,
                state='send', action='send', tickable=True, removable=False)


def _stored(db, source, column):
    return json.loads(db.execute(f'SELECT {column} FROM sync_state WHERE source=?', (source,)).fetchone()[0])


def _rejecting(remote, nth):
    """An http that answers the nth call with a refused token and every other call as `remote` does."""
    calls = []

    def http(request):
        calls.append(request.full_url)
        if len(calls) == nth:
            reply = base.Reply(json.dumps({'detail': 'Invalid token.'}))
            reply.status = 401
            return reply
        return remote(request)
    return http, calls


def test_apply_send_on_rebrickable_stops_at_a_rejected_key_and_records_the_report(store):
    remote = rebrickable_ready(store)
    rows = [_send_row(store, n) for n in ('1000-1', '1000-2', '2070-1')]
    plan = _send_plan(store, 'rebrickable', rows, {'send_to': 1}, {'per_list': {}})
    http, calls = _rejecting(remote, 2)
    result = sync.apply_send(store, plan['id'], http=http)
    assert [r['result'] for r in result['rows']] == ['sent', 'key_rejected', 'key_rejected']
    assert result['counts'] == {'sent': 1, 'key_rejected': 2} and len(calls) == 2
    assert [r['key'] for r in result['rows']] == [r['key'] for r in rows]
    assert result['rows'][2]['detail'] is None and result['rows'][1]['detail'] == 'Rebrickable refused the key or user token'
    baseline = _stored(store, 'rebrickable', 'baseline_json')
    first = str(rows[0]['item_id'])
    assert baseline['remote']['owned'] == {first: 1} and baseline['here']['owned'] == {first: 1}
    last = _stored(store, 'rebrickable', 'last_send_json')
    assert last['plan'] == plan['id'] and last['counts'] == result['counts']
    assert [(r['key'], r['result']) for r in last['rows']] == [(r['key'], r['result']) for r in result['rows']]


def test_apply_send_on_rebrickable_pauses_on_the_budget_and_a_resend_goes_on(store, monkeypatch):
    remote = rebrickable_ready(store)
    rows = [_send_row(store, n) for n in ('1000-1', '1000-2', '2070-1')]
    plan = _send_plan(store, 'rebrickable', rows, {'send_to': 1}, {'per_list': {}})
    monkeypatch.setenv('BW_REBRICKABLE_DAILY_BUDGET', str(base.budget_used(store, 'rebrickable', base.now().date().isoformat()) + 1))
    result = sync.apply_send(store, plan['id'], http=remote)
    assert [r['result'] for r in result['rows']] == ['sent', 'paused', 'paused']
    assert result['counts'] == {'sent': 1, 'paused': 2}
    assert result['rows'][1]['detail'] == 'Waiting for the daily budget' and result['rows'][2]['detail'] is None
    assert _stored(store, 'rebrickable', 'last_send_json')['counts'] == {'sent': 1, 'paused': 2}
    monkeypatch.setenv('BW_REBRICKABLE_DAILY_BUDGET', '1000')
    again = sync.apply_send(store, plan['id'], http=remote)
    assert again['counts'] == {'sent': 3}
    baseline = _stored(store, 'rebrickable', 'baseline_json')
    assert baseline['remote']['owned'] == {str(r['item_id']): 1 for r in rows}


def _brickset_send_plan(store):
    """Owned and wanted rows of 1000-1 share a set number; 1000-2 and 2070-1 stand alone: three Brickset calls, not five."""
    sync.paste(store, 'brickset', HASH)
    rows = [_send_row(store, '1000-1'), _send_row(store, '1000-2'), _send_row(store, '1000-1', 'wanted'), _send_row(store, '2070-1'),
            _send_row(store, '2070-1', 'wanted')]
    state = dict(ids={'1000-1': 1001, '1000-2': 1002, '2070-1': 1003})
    return rows, _send_plan(store, 'brickset', rows, {}, state)


def _set_calls(bs):
    return [int(c[1]['SetID']) for c in bs.calls if c[0] == 'setCollection']


def test_apply_send_on_brickset_makes_one_call_per_set_number_and_a_rejected_hash_stops_the_rest(store):
    bs = Brickset()
    rows, plan = _brickset_send_plan(store)
    result = sync.apply_send(store, plan['id'], http=bs)
    assert _set_calls(bs) == [1001, 1002, 1003]
    assert result['counts'] == {'sent': 5} and [r['key'] for r in result['rows']] == [rows[i]['key'] for i in (0, 2, 1, 3, 4)]
    baseline = _stored(store, 'brickset', 'baseline_json')
    owned = {str(r['item_id']) for r in rows if r['kind'] == 'owned'}
    assert set(baseline['remote']['owned']) == owned == set(baseline['here']['owned']) and len(owned) == 3
    assert set(baseline['remote']['wanted']) == {str(r['item_id']) for r in rows if r['kind'] == 'wanted'} == set(baseline['here']['wanted'])
    last = _stored(store, 'brickset', 'last_send_json')
    assert last['plan'] == plan['id'] and last['counts'] == {'sent': 5} and len(last['rows']) == 5
    other = Brickset()
    rows, plan = _brickset_send_plan(store)
    seen = []

    def refusing(request):
        if request.full_url.endswith('setCollection'):
            seen.append(1)
            if len(seen) == 2:
                return {'status': 'error', 'message': 'Invalid user hash'}
        return other(request)
    stopped = sync.apply_send(store, plan['id'], http=refusing)
    assert [r['result'] for r in stopped['rows']] == ['sent', 'sent', 'key_rejected', 'key_rejected', 'key_rejected']
    assert stopped['counts'] == {'sent': 2, 'key_rejected': 3} and len(seen) == 2    # one call per set number: the third set is not called
    assert _stored(store, 'brickset', 'last_send_json')['counts'] == {'sent': 2, 'key_rejected': 3}


def _per_key_run(source, plan):
    return dict(id=plan['id'][::-1], source=source, stages={})


def test_stage_send_per_key_and_an_interrupted_send_group_rows_as_apply_send_does(store):
    from brickwork.core.sync import run_job
    bs = Brickset()
    rows, plan = _brickset_send_plan(store)
    keys = [r['key'] for r in rows]
    before = []
    run = _per_key_run('brickset', plan)
    stage = sync_run_stage_send(store, run, plan, keys, bs, before)
    assert before == [keys[0], keys[1], keys[3]]            # the wanted row rides with its owned row: its key is never a unit's first
    assert _set_calls(bs) == [1001, 1002, 1003] and stage['status'] == 'done' and stage['counts'] == {'sent': 5}
    fresh = _send_plan(store, 'brickset', rows, {}, dict(ids={}))
    for flight, together in ((keys[0], {keys[0], keys[2]}), (keys[1], {keys[1]}), (keys[4], {keys[3], keys[4]})):
        run = dict(job_progress=dict(in_flight=flight))
        interrupted = run_job._interrupted(store, run, {'send': fresh}, dict(chosen={k: 'send' for k in keys}), 'send')
        assert {r['key'] for r in interrupted['results'] if r['result'] == 'unknown'} == together
        assert interrupted['counts'] == {'unknown': len(together), 'failed': 5 - len(together)} and interrupted['status'] == 'failed'
    remote = rebrickable_ready(store)
    rows = [_send_row(store, n) for n in ('1000-1', '1000-2', '2070-1')]
    keys = [r['key'] for r in rows]
    plan = _send_plan(store, 'rebrickable', rows, {'send_to': 1}, {'per_list': {}})
    before = []
    stage = sync_run_stage_send(store, _per_key_run('rebrickable', plan), plan, keys, remote, before)
    assert before == keys and stage['status'] == 'done' and stage['counts'] == {'sent': 3}
    again = _send_plan(store, 'rebrickable', rows, {'send_to': 1}, {'per_list': {}})
    interrupted = run_job._interrupted(store, dict(job_progress=dict(in_flight=keys[1])), {'send': again}, dict(chosen={k: 'send' for k in keys}), 'send')
    assert [r['result'] for r in interrupted['results']] == ['failed', 'unknown', 'failed']


def sync_run_stage_send(db, run, plan, keys, http, before):
    from brickwork.core.sync import run as sync_run
    return sync_run.stage_send(db, run, {'send': plan}, dict(chosen={k: 'send' for k in keys}), http=http, per_key=True,
                               on_call=lambda step, k, done, **extra: before.append(k) if step == 'before' else None)
