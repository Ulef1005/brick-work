"""#690 B1 part A: Brickset new and used counts (pull and push)."""
import json
from urllib.parse import parse_qs

import pytest

from brickwork.core import sync
from brickwork.core.sync import adapters, brickset_fields, set_fields
from brickwork.core.sync import run as sync_run
from brickwork.core.transaction import transaction
from tests.app4 import Coll, app4, client, pair  # noqa: F401
from tests.test_bw_sync import EXTRA
from tests.test_sync_brickset_page import apply_run, choose, connected, db_of, remote, start  # noqa: F401
from tests.test_sync_brickset_run_fields import ALL_FIELDS, _getsets


@pytest.fixture
def pair(tmp_path):  # noqa: F811
    from tests.app4 import make_pair
    return make_pair(tmp_path, rich=True, extra_dump=EXTRA)


@pytest.fixture
def counts_remote(remote, monkeypatch):
    """Wrap the fake Brickset transport so `remote.counts[number] = (new, used)` feeds getSets(owned=1)."""
    remote.counts = {}
    base_transport = adapters.transport

    def wrapped(request):
        raw = base_transport(request)
        if request.full_url.endswith('/getSets') and request.data:
            qs = parse_qs(request.data.decode())
            params = json.loads((qs.get('params') or ['{}'])[0])
            if params.get('owned'):
                reply = raw if isinstance(raw, dict) else json.loads(raw)
                for item in reply.get('sets') or ():
                    number = f"{item['number']}-{item['numberVariant']}"
                    if number in remote.counts:
                        new_c, used_c = remote.counts[number]
                        col = item.setdefault('collection', {})
                        if new_c is not None:
                            col['qtyOwnedNew'] = new_c
                        if used_c is not None:
                            col['qtyOwnedUsed'] = used_c
                return json.dumps(reply)
        return raw

    monkeypatch.setattr(adapters, 'transport', wrapped)
    return remote


def _copies(db, number='2070-1'):
    return db.execute(
        'SELECT c.id, c.condition, c.completeness, c.created_at FROM copy c JOIN item i ON i.id=c.item_id '
        'WHERE i.born_key=? AND c.archived_at IS NULL ORDER BY c.created_at, c.id',
        (number,),
    ).fetchall()


def _prepare_copies(pair, number, specs):
    """Ensure `number` has copies matching `specs` = [(condition, completeness, created_at), ...], returning their ids."""
    with db_of(pair) as db:
        existing = [r[0] for r in _copies(db, number)]
        coll = Coll(db)
        while len(existing) < len(specs):
            coll.add_copy(number)
            existing = [r[0] for r in _copies(db, number)]
        ids = existing[:len(specs)]
        for cid, (cond, comp, created_at) in zip(ids, specs):
            db.execute(
                'UPDATE copy SET condition=?, completeness=?, created_at=? WHERE id=?',
                (cond, comp, created_at, cid),
            )
        db.commit()
        return ids


def _condition_by_id(pair, copy_id):
    with db_of(pair) as db:
        row = db.execute('SELECT condition FROM copy WHERE id=? AND archived_at IS NULL', (copy_id,)).fetchone()
        return row[0] if row else None


def test_fetch_reads_qty_owned_new_and_used_without_extra_get_sets_calls(client, counts_remote, pair):
    csrf = connected(client, pair)
    counts_remote.owned['1000-1'] = (1001, 3)
    counts_remote.counts['1000-1'] = (2, 1)
    counts_remote.counts['1000-4'] = (0, 3)
    with db_of(pair) as db:
        fetched = adapters.adapter(db, 'brickset').fetch({})
    assert fetched['fields']['1000-1']['counts'] == dict(new=2, used=1)
    assert fetched['fields']['1000-4']['counts'] == dict(new=0, used=3)
    assert 'counts' not in fetched['fields']['1000-2']

    counts_remote.counts.clear()
    before = _getsets(counts_remote)
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'wanted'], sets_dir='into')
    start(client, csrf, owned_dir='into', wishlist_dir='into')
    plain = _getsets(counts_remote) - before

    counts_remote.counts['1000-1'] = (1, 0)
    before = _getsets(counts_remote)
    choose(client, csrf, start='0', fields_posted='1', field=ALL_FIELDS, sets_dir='into')
    start(client, csrf, owned_dir='into', wishlist_dir='into')
    with_counts = _getsets(counts_remote) - before
    assert plain == with_counts == 2


def test_counts_conflict_row_defaults_to_keep_and_leaves_conditions_unchanged(client, counts_remote, pair):
    csrf = connected(client, pair)
    c1, c2 = _prepare_copies(pair, '2070-1', [
        ('new', 'complete', '2026-01-01T10:00:00+00:00'),
        ('new', 'complete', '2026-01-02T10:00:00+00:00'),
    ])
    counts_remote.owned['2070-1'] = (1003, 2)
    counts_remote.counts['2070-1'] = (1, 1)
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'counts'], sets_dir='into')
    run_id = start(client, csrf, owned_dir='into', wishlist_dir='off')
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        row = next(r for r in plans['fields']['rows'] if r['kind'] == 'counts')
        assert row['state'] == 'conflict' and row['default'] == 'keep'
        assert row['options'] == ['keep', 'take'] and row['tickable'] is False
        assert row['here'] == 'New 2, used 0' and row['remote'] == 'New 1, used 1'
        res = set_fields.apply(db, plans['fields']['id'])
        assert res['counts'].get('conditions', 0) == 0
    assert _condition_by_id(pair, c1) == 'new'
    assert _condition_by_id(pair, c2) == 'new'


def test_taking_counts_conflict_changes_oldest_copy_first_and_preview_names_it(client, counts_remote, pair):
    csrf = connected(client, pair)
    newer_id, older_id = _prepare_copies(pair, '2070-1', [
        ('used', 'complete', '2026-02-01T10:00:00+00:00'),
        ('used', 'complete', '2026-01-01T10:00:00+00:00'),
    ])
    counts_remote.owned['2070-1'] = (1003, 2)
    counts_remote.counts['2070-1'] = (1, 1)
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'counts'], sets_dir='into')
    run_id = start(client, csrf, owned_dir='into', wishlist_dir='off')
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        row = next(r for r in plans['fields']['rows'] if r['kind'] == 'counts')
        assert row['changes'] == [dict(id=older_id, before='used', after='new')]
        assert len(row['names']) == 1
        assert older_id[:8] in row['names'][0] and '2026-01-01' in row['names'][0] and 'used to new' in row['names'][0]
        assert newer_id[:8] not in row['names'][0]
        set_fields.apply(db, plans['fields']['id'], choices={row['key']: 'take'})
    assert _condition_by_id(pair, older_id) == 'new'
    assert _condition_by_id(pair, newer_id) == 'used'


def test_sealed_copy_never_becomes_used_and_shortfall_makes_no_row(client, counts_remote, pair):
    csrf = connected(client, pair)
    sealed_id, open_id = _prepare_copies(pair, '2070-1', [
        ('new', 'sealed', '2026-01-01T10:00:00+00:00'),
        ('new', 'complete', '2026-02-01T10:00:00+00:00'),
    ])
    s1, s2 = _prepare_copies(pair, '1000-3', [
        ('new', 'sealed', '2026-01-01T10:00:00+00:00'),
        ('new', 'sealed', '2026-02-01T10:00:00+00:00'),
    ])
    counts_remote.owned['2070-1'] = (1003, 2)
    counts_remote.counts['2070-1'] = (1, 1)
    counts_remote.owned['1000-3'] = (1003, 2)
    counts_remote.counts['1000-3'] = (1, 1)
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'counts'], sets_dir='into')
    run_id = start(client, csrf, owned_dir='into', wishlist_dir='off')
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        counts_rows = [r for r in plans['fields']['rows'] if r['kind'] == 'counts']
        assert len(counts_rows) == 1 and counts_rows[0]['number'] == '2070-1'
        assert counts_rows[0]['changes'] == [dict(id=open_id, before='new', after='used')]
        assert plans['fields']['not_kept']['counts'] == 1
        set_fields.apply(db, plans['fields']['id'], choices={counts_rows[0]['key']: 'take'})
    assert _condition_by_id(pair, sealed_id) == 'new'
    assert _condition_by_id(pair, open_id) == 'used'
    assert _condition_by_id(pair, s1) == 'new'
    assert _condition_by_id(pair, s2) == 'new'


def test_null_condition_produces_no_counts_row_and_increments_not_kept(client, counts_remote, pair):
    csrf = connected(client, pair)
    _prepare_copies(pair, '2070-1', [
        ('new', 'complete', '2026-01-01T10:00:00+00:00'),
        (None, None, '2026-01-02T10:00:00+00:00'),
    ])
    counts_remote.owned['2070-1'] = (1003, 2)
    counts_remote.counts['2070-1'] = (1, 1)
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'counts'], sets_dir='into')
    with db_of(pair) as db:
        fetched = adapters.adapter(db, 'brickset').fetch({})
        filtered = brickset_fields.filtered(fetched['fields'], brickset_fields.effective(db), False)
        created = set_fields.plan(db, filtered, {})
        plan = sync.load_plan(db, created['id'], 'fields')
    assert [r for r in plan['rows'] if r['kind'] == 'counts'] == []
    assert plan['not_kept']['counts'] == 1


def test_push_full_split_sends_new_and_used_params(client, counts_remote, pair, monkeypatch):
    monkeypatch.setattr(adapters, 'SPLIT_PUSH_VERIFIED', True)
    csrf = connected(client, pair)
    _prepare_copies(pair, '2070-1', [
        ('new', 'sealed', '2026-01-01T10:00:00+00:00'),
        ('new', 'complete', '2026-01-02T10:00:00+00:00'),
        ('used', 'complete', '2026-01-03T10:00:00+00:00'),
    ])
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'qty_owned', 'counts'], sets_dir='to')
    run_id = start(client, csrf, owned_dir='to', wishlist_dir='off')
    before = len(counts_remote.calls)
    apply_run(client, csrf, run_id)
    sends = [(m, b) for m, b in counts_remote.calls[before:] if m == 'setCollection' and b['SetID'] == '1003']
    assert len(sends) == 1
    sent_params = json.loads(sends[0][1]['params'])
    assert sent_params == {
        'own': 1,
        'qtyOwned': 3,
        adapters.SPLIT_PARAMS['new']: 2,
        adapters.SPLIT_PARAMS['used']: 1,
    }


def test_push_partial_split_respects_partial_split_accepted(client, counts_remote, pair, monkeypatch):
    monkeypatch.setattr(adapters, 'SPLIT_PUSH_VERIFIED', True)
    csrf = connected(client, pair)
    _prepare_copies(pair, '2070-1', [
        ('new', 'complete', '2026-01-01T10:00:00+00:00'),
        ('used', 'complete', '2026-01-02T10:00:00+00:00'),
        (None, None, '2026-01-03T10:00:00+00:00'),
    ])
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'qty_owned', 'counts'], sets_dir='to')

    monkeypatch.setattr(adapters, 'PARTIAL_SPLIT_ACCEPTED', False)
    run_id = start(client, csrf, owned_dir='to', wishlist_dir='off')
    before = len(counts_remote.calls)
    apply_run(client, csrf, run_id)
    sends = [(m, b) for m, b in counts_remote.calls[before:] if m == 'setCollection' and b['SetID'] == '1003']
    assert len(sends) == 1
    assert json.loads(sends[0][1]['params']) == {'own': 1, 'qtyOwned': 3}

    _prepare_copies(pair, '1000-3', [
        ('new', 'complete', '2026-01-01T10:00:00+00:00'),
        (None, None, '2026-01-02T10:00:00+00:00'),
    ])
    monkeypatch.setattr(adapters, 'PARTIAL_SPLIT_ACCEPTED', True)
    run_id = start(client, csrf, owned_dir='to', wishlist_dir='off')
    before = len(counts_remote.calls)
    apply_run(client, csrf, run_id)
    sends = [(m, b) for m, b in counts_remote.calls[before:] if m == 'setCollection' and b['SetID'] == '1004']
    assert len(sends) == 1
    assert json.loads(sends[0][1]['params']) == {
        'own': 1,
        'qtyOwned': 2,
        adapters.SPLIT_PARAMS['new']: 1,
        adapters.SPLIT_PARAMS['used']: 0,
    }


def test_push_with_counts_ticked_sends_no_split_params(client, counts_remote, pair):
    csrf = connected(client, pair)
    _prepare_copies(pair, '2070-1', [
        ('new', 'complete', '2026-01-01T10:00:00+00:00'),
        ('used', 'complete', '2026-02-01T10:00:00+00:00'),
    ])
    counts_remote.owned['2070-1'] = (1003, 1)
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'qty_owned', 'counts'], sets_dir='to')
    run_id = start(client, csrf, owned_dir='to', wishlist_dir='off')
    before = len(counts_remote.calls)
    apply_run(client, csrf, run_id)
    sends = [(m, b) for m, b in counts_remote.calls[before:] if m == 'setCollection' and b['SetID'] == '1003']
    assert len(sends) == 1
    sent_params = json.loads(sends[0][1]['params'])
    assert sent_params == {'own': 1, 'qtyOwned': 2}
    assert adapters.SPLIT_PARAMS['new'] not in sent_params
    assert adapters.SPLIT_PARAMS['used'] not in sent_params


def test_push_with_counts_unticked_sends_no_split_params(client, counts_remote, pair):
    csrf = connected(client, pair)
    _prepare_copies(pair, '2070-1', [('new', 'sealed', '2026-01-01T10:00:00+00:00')])
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'qty_owned'], sets_dir='to')
    run_id = start(client, csrf, owned_dir='to', wishlist_dir='off')
    before = len(counts_remote.calls)
    apply_run(client, csrf, run_id)
    sends = [(m, b) for m, b in counts_remote.calls[before:] if m == 'setCollection' and b['SetID'] == '1003']
    assert len(sends) == 1
    assert json.loads(sends[0][1]['params']) == {'own': 1, 'qtyOwned': 1}


def test_undo_restores_original_copy_condition(client, counts_remote, pair):
    csrf = connected(client, pair)
    older_id, newer_id = _prepare_copies(pair, '2070-1', [
        ('used', 'complete', '2026-01-01T10:00:00+00:00'),
        ('used', 'complete', '2026-02-01T10:00:00+00:00'),
    ])
    counts_remote.owned['2070-1'] = (1003, 2)
    counts_remote.counts['2070-1'] = (1, 1)
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'counts'], sets_dir='into')
    run_id = start(client, csrf, owned_dir='into', wishlist_dir='off')
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        row = next(r for r in plans['fields']['rows'] if r['kind'] == 'counts')
        res = set_fields.apply(db, plans['fields']['id'], choices={row['key']: 'take'})
    assert _condition_by_id(pair, older_id) == 'new'
    assert _condition_by_id(pair, newer_id) == 'used'

    with db_of(pair) as db:
        event = db.execute('SELECT id, new_value FROM main.event WHERE id=?', (res['event_id'],)).fetchone()
        with transaction(db):
            set_fields._undo(db, event, 'app', 'test')
    assert _condition_by_id(pair, older_id) == 'used'
    assert _condition_by_id(pair, newer_id) == 'used'


def test_undo_does_not_restore_used_on_a_copy_sealed_after_the_take(client, counts_remote, pair):
    csrf = connected(client, pair)
    taken_id, other_id = _prepare_copies(pair, '2070-1', [
        ('used', 'complete', '2026-01-01T10:00:00+00:00'),
        ('used', 'complete', '2026-02-01T10:00:00+00:00'),
    ])
    counts_remote.owned['2070-1'] = (1003, 2)
    counts_remote.counts['2070-1'] = (1, 1)
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'counts'], sets_dir='into')
    run_id = start(client, csrf, owned_dir='into', wishlist_dir='off')
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        row = next(r for r in plans['fields']['rows'] if r['kind'] == 'counts')
        assert row['changes'] == [dict(id=taken_id, before='used', after='new')]
        res = set_fields.apply(db, plans['fields']['id'], choices={row['key']: 'take'})
        db.execute("UPDATE copy SET completeness='sealed' WHERE id=?", (taken_id,))
        db.commit()
    assert _condition_by_id(pair, taken_id) == 'new'

    with db_of(pair) as db:
        event = db.execute('SELECT id, new_value FROM main.event WHERE id=?', (res['event_id'],)).fetchone()
        with transaction(db):
            undone = set_fields._undo(db, event, 'app', 'test')
        report = json.loads(db.execute('SELECT new_value FROM main.event WHERE id=?', (undone['event_id'],)).fetchone()[0])
    assert report['skipped'] == 1
    assert _condition_by_id(pair, taken_id) == 'new'
    assert _condition_by_id(pair, other_id) == 'used'


def test_undo_refuses_when_a_sealed_copy_also_changed_condition(client, counts_remote, pair):
    csrf = connected(client, pair)
    taken_id, _ = _prepare_copies(pair, '2070-1', [
        ('used', 'complete', '2026-01-01T10:00:00+00:00'),
        ('used', 'complete', '2026-02-01T10:00:00+00:00'),
    ])
    counts_remote.owned['2070-1'] = (1003, 2)
    counts_remote.counts['2070-1'] = (1, 1)
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'counts'], sets_dir='into')
    run_id = start(client, csrf, owned_dir='into', wishlist_dir='off')
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        row = next(r for r in plans['fields']['rows'] if r['kind'] == 'counts')
        res = set_fields.apply(db, plans['fields']['id'], choices={row['key']: 'take'})
        db.execute("UPDATE copy SET condition=NULL, completeness='sealed' WHERE id=?", (taken_id,))   # changed since, and sealed
        db.commit()
    with db_of(pair) as db:
        event = db.execute('SELECT id, new_value FROM main.event WHERE id=?', (res['event_id'],)).fetchone()
        with pytest.raises(ValueError, match='changed since'):
            with transaction(db):
                set_fields._undo(db, event, 'app', 'test')
    assert _condition_by_id(pair, taken_id) is None
