"""#690 B2: Brickset minifigure pull (loose stock, wishes, unmatched, undo, direction setting)."""
from uuid import uuid4

import pytest

from brickwork.core.sync import run as sync_run
from tests.app4 import Coll, app4, client, pair, table_digest  # noqa: F401
from tests.test_bw_sync import EXTRA
from tests.test_sync_brickset_page import apply_run, choose, connected, db_of, preview_of, remote, start  # noqa: F401


@pytest.fixture
def pair(tmp_path):  # noqa: F811
    from tests.app4 import make_pair
    return make_pair(tmp_path, rich=True, extra_dump=EXTRA)


def _add_minifig(pair, number, name='Castle Guard'):
    with db_of(pair) as db:
        return Coll(db).local('minifigure', name, born_key=number)


def _add_stock(pair, item_id, quantity, *, condition=None, archived=False):
    with db_of(pair) as db:
        sid = Coll(db).add_stock('minifigure', item_id, quantity=max(1, quantity), condition=condition)
        if archived or quantity == 0:
            db.execute(
                'UPDATE main.stock SET archived_at=?, quantity=? WHERE id=?',
                ('2026-01-01T00:00:00.000Z' if archived else None, quantity, sid),
            )
            db.commit()
        return sid


def _add_wish(pair, item_id, quantity=1, wish_list='default'):
    wid = uuid4().hex
    with db_of(pair) as db:
        db.execute(
            "INSERT INTO main.wish(id, wishlist_id, kind, item_id, quantity, added_at, updated_at)"
            " VALUES(?, ?, 'minifigure', ?, ?, '2026-01-01T00:00:00.000Z', '2026-01-01T00:00:00.000Z')",
            (wid, wish_list, item_id, quantity),
        )
        db.commit()
    return wid


def _stock(db, item_id):
    return db.execute(
        'SELECT id, kind, condition, quantity, archived_at FROM main.stock WHERE item_id=? ORDER BY id',
        (item_id,),
    ).fetchall()


def _wishes(db, item_id):
    return db.execute(
        'SELECT id, wishlist_id, kind, quantity, archived_at FROM main.wish WHERE item_id=? ORDER BY id',
        (item_id,),
    ).fetchall()


def _start_minifig_run(client, csrf, *, minifigs='both', field=(), sets_dir='off'):
    kwargs = {'field': list(field)} if field else {}
    choose(client, csrf, start='0', fields_posted='1', sets_dir=sets_dir, minifigs=minifigs, **kwargs)
    return start(client, csrf)


def _assert_undo_guarded(pair, run_id, stock_id, applied_qty):
    with db_of(pair) as db:
        event_id = sync_run.load(db, run_id)[0]['stages']['fields']['event']
        db.execute('UPDATE main.stock SET quantity=9 WHERE id=?', (stock_id,))
        db.commit()
        before = table_digest(db)
        with pytest.raises(ValueError, match='changed since'):
            sync_run.undo_run(db, event_id)
        assert table_digest(db) == before
        db.execute('UPDATE main.stock SET quantity=? WHERE id=?', (applied_qty, stock_id))
        db.commit()
        sync_run.undo_run(db, event_id)


def test_loose_add_row_inserts_unconditioned_stock(client, remote, pair):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas001')
    _add_stock(pair, fig_id, 1, condition='used')
    remote.minifigs['cas001'] = dict(name='Castle Guard', loose=3, in_sets=0, wanted=False)

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        plan_row = next(r for r in plans['fields']['rows'] if r['item_id'] == fig_id)
        assert plan_row['kind'] == 'minifig_loose'
        assert plan_row['quantity'] == 2
        assert plan_row['default'] is True and plan_row['tickable'] is True

    apply_run(client, csrf, run_id, preview_of(client, run_id))
    with db_of(pair) as db:
        added = [r for r in _stock(db, fig_id) if r[2] is None]
        assert len(added) == 1
        assert added[0][1] == 'minifigure' and added[0][2] is None and added[0][3] == 2 and added[0][4] is None


def test_merge_key_updates_existing_unconditioned_row_without_duplicating(client, remote, pair):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas002', 'Knight')
    stock_id = _add_stock(pair, fig_id, 1, condition=None)
    remote.minifigs['cas002'] = dict(name='Knight', loose=3, in_sets=0, wanted=False)

    run_id = _start_minifig_run(client, csrf)
    apply_run(client, csrf, run_id, preview_of(client, run_id))

    with db_of(pair) as db:
        rows = _stock(db, fig_id)
        assert len(rows) == 1
        assert rows[0][0] == stock_id and rows[0][3] == 3 and rows[0][4] is None


def test_archived_row_with_same_keys_is_unarchived_at_remote_quantity(client, remote, pair):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas003', 'Archer')
    stock_id = _add_stock(pair, fig_id, 0, condition=None, archived=True)
    remote.minifigs['cas003'] = dict(name='Archer', loose=2, in_sets=0, wanted=False)

    run_id = _start_minifig_run(client, csrf)
    apply_run(client, csrf, run_id, preview_of(client, run_id))

    with db_of(pair) as db:
        rows = _stock(db, fig_id)
        assert len(rows) == 1
        assert rows[0][0] == stock_id and rows[0][3] == 2 and rows[0][4] is None


def test_undo_of_each_written_row_and_changed_since_guard(client, remote, pair):
    csrf = connected(client, pair)

    fig1 = _add_minifig(pair, 'cas004a', 'Guard A')
    _add_stock(pair, fig1, 1, condition='used')
    remote.minifigs['cas004a'] = dict(name='Guard A', loose=3, in_sets=0, wanted=False)
    run1 = _start_minifig_run(client, csrf)
    apply_run(client, csrf, run1, preview_of(client, run1))
    with db_of(pair) as db:
        sid1 = next(r[0] for r in _stock(db, fig1) if r[2] is None)
    _assert_undo_guarded(pair, run1, sid1, 2)
    with db_of(pair) as db:
        assert next(r for r in _stock(db, fig1) if r[0] == sid1)[4] is not None

    remote.minifigs.clear()
    fig2 = _add_minifig(pair, 'cas004b', 'Guard B')
    sid2 = _add_stock(pair, fig2, 1, condition=None)
    remote.minifigs['cas004b'] = dict(name='Guard B', loose=3, in_sets=0, wanted=False)
    run2 = _start_minifig_run(client, csrf)
    apply_run(client, csrf, run2, preview_of(client, run2))
    _assert_undo_guarded(pair, run2, sid2, 3)
    with db_of(pair) as db:
        row2 = _stock(db, fig2)[0]
        assert row2[3] == 1 and row2[4] is None

    remote.minifigs.clear()
    fig3 = _add_minifig(pair, 'cas004c', 'Guard C')
    sid3 = _add_stock(pair, fig3, 0, condition=None, archived=True)
    remote.minifigs['cas004c'] = dict(name='Guard C', loose=2, in_sets=0, wanted=False)
    run3 = _start_minifig_run(client, csrf)
    apply_run(client, csrf, run3, preview_of(client, run3))
    _assert_undo_guarded(pair, run3, sid3, 2)
    with db_of(pair) as db:
        assert _stock(db, fig3)[0][4] is not None


def test_fewer_at_brickset_is_unticked_info_and_writes_nothing(client, remote, pair):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas005', 'Peasant')
    _add_stock(pair, fig_id, 2, condition=None)
    remote.minifigs['cas005'] = dict(name='Peasant', loose=0, in_sets=1, wanted=False)

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        plan_row = next(r for r in plans['fields']['rows'] if r['item_id'] == fig_id)
        assert plan_row['kind'] == 'minifig_fewer' and plan_row['default'] is None and not plan_row['tickable']
        preview_row = next(r for r in sync_run.rows(db, run, plans) if r['item_id'] == fig_id)
        assert preview_row['state'] == 'fewer'
        assert preview_row['reason'] == 'Fewer at Brickset: kept here'
        assert preview_row['default'] is None and preview_row['options'] == []

    apply_run(client, csrf, run_id, preview_of(client, run_id))
    with db_of(pair) as db:
        rows = _stock(db, fig_id)
        assert len(rows) == 1 and rows[0][3] == 2 and rows[0][4] is None


def test_wanted_with_no_wish_creates_wish_of_quantity_one(client, remote, pair):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas006', 'Wizard')
    remote.minifigs['cas006'] = dict(name='Wizard', loose=0, in_sets=0, wanted=True)

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        plan_row = next(r for r in plans['fields']['rows'] if r['item_id'] == fig_id)
        assert plan_row['kind'] == 'minifig_wish' and plan_row['default'] is True

    apply_run(client, csrf, run_id, preview_of(client, run_id))
    with db_of(pair) as db:
        wishes = _wishes(db, fig_id)
        assert len(wishes) == 1
        assert wishes[0][1] == 'default' and wishes[0][2] == 'minifigure' and wishes[0][3] == 1 and wishes[0][4] is None


def test_wanted_with_existing_wish_keeps_quantity(client, remote, pair):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas007', 'Dragon Knight')
    _add_wish(pair, fig_id, quantity=3)
    remote.minifigs['cas007'] = dict(name='Dragon Knight', loose=0, in_sets=0, wanted=True)

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        assert plans['fields'] is None

    apply_run(client, csrf, run_id)
    with db_of(pair) as db:
        wishes = _wishes(db, fig_id)
        assert len(wishes) == 1 and wishes[0][3] == 3 and wishes[0][4] is None


def test_not_wanted_with_live_wish_is_unticked_and_archives_only_when_ticked(client, remote, pair):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas008', 'Black Falcon')
    _add_wish(pair, fig_id, quantity=1)
    remote.minifigs['cas008'] = dict(name='Black Falcon', loose=0, in_sets=1, wanted=False)

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        plan_row = next(r for r in plans['fields']['rows'] if r['item_id'] == fig_id)
        assert plan_row['kind'] == 'minifig_remove'
        assert plan_row['default'] is False and plan_row['tickable'] is True
        key = plan_row['key']

    apply_run(client, csrf, run_id, preview_of(client, run_id))
    with db_of(pair) as db:
        assert _wishes(db, fig_id)[0][4] is None

    run_id = _start_minifig_run(client, csrf)
    page = preview_of(client, run_id)
    apply_run(client, csrf, run_id, page, **{f'choice:{key}': 'pull'})
    with db_of(pair) as db:
        assert _wishes(db, fig_id)[0][4] is not None


def test_unmatched_minifig_goes_to_minifig_unmatched_and_run_row_has_kind_label(client, remote, pair):
    csrf = connected(client, pair)
    remote.minifigs['no-such-fig'] = dict(name='Unknown Fig', loose=1, in_sets=0, wanted=False)

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        fplan = plans['fields']
        assert fplan['unmatched'] == []
        assert len(fplan['minifig_unmatched']) == 1
        entry = fplan['minifig_unmatched'][0]
        assert entry['number'] == 'no-such-fig'
        assert entry['name'] == 'Not matched'
        assert entry['reason'] == 'No minifigure here with this number'
        preview_row = next(r for r in sync_run.rows(db, run, plans) if r['key'] == entry['key'])
        assert preview_row['kind_label'] == 'Loose minifigure'


def test_owned_in_sets_is_never_pulled(client, remote, pair):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas010', 'Forestman')
    remote.minifigs['cas010'] = dict(name='Forestman', loose=0, in_sets=2, wanted=False)

    run_id = _start_minifig_run(client, csrf)
    assert 'getMinifigCollection' in [m for m, _ in remote.calls]
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        assert plans['fields'] is None

    apply_run(client, csrf, run_id)
    with db_of(pair) as db:
        assert _stock(db, fig_id) == [] and _wishes(db, fig_id) == []


@pytest.mark.parametrize('direction', ['off', 'to'])
def test_setting_off_or_to_does_not_read_get_minifig_collection(client, remote, pair, direction):
    csrf = connected(client, pair)
    _add_minifig(pair, 'cas011', 'Wolfpack')
    remote.minifigs['cas011'] = dict(name='Wolfpack', loose=2, in_sets=0, wanted=True)

    run_id = _start_minifig_run(client, csrf, minifigs=direction, field=['owned', 'wanted'], sets_dir='both')
    assert 'getMinifigCollection' not in [m for m, _ in remote.calls]
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        assert plans['fields'] is None or not any(r['kind'].startswith('minifig') for r in plans['fields']['rows'])


def test_minifig_pull_never_calls_set_minifig_methods(client, remote, pair):
    csrf = connected(client, pair)
    _add_minifig(pair, 'cas012', 'Majisto')
    remote.minifigs['cas012'] = dict(name='Majisto', loose=2, in_sets=1, wanted=True)

    run_id = _start_minifig_run(client, csrf)
    apply_run(client, csrf, run_id, preview_of(client, run_id))

    assert not any(m.startswith('setMinifig') for m, _ in remote.calls)
