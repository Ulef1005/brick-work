"""#690 B2: Brickset minifigure pull (loose stock, wishes, unmatched, undo, direction setting)."""
import json
from uuid import uuid4

import pytest

from brickwork.core.sources.base import SourceError

from brickwork.core import sync
from brickwork.core.sync import adapters, minifig_fields
from brickwork.core.sync import run as sync_run
from tests.app4 import Coll, app4, client, pair, table_digest  # noqa: F401
from tests.test_bw_sync import EXTRA
from tests.test_sync_brickset_counts import _condition_by_id, _prepare_copies, counts_remote  # noqa: F401
from tests.test_sync_brickset_page import BASE, apply_run, choose, connected, db_of, preview_of, remote, soup, start  # noqa: F401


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


def _refuse_minifig_read(remote, monkeypatch):
    """The fake Brickset answers getMinifigCollection with an error, so the run has to say why no figures came in."""
    real = remote.__call__

    def transport(request):
        if request.full_url.rsplit('/', 1)[1] == 'getMinifigCollection':
            return {'status': 'error', 'message': 'Brickset did not answer'}
        return real(request)
    monkeypatch.setattr(adapters, 'transport', transport)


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


def test_catalogue_only_figure_is_projected_and_both_rows_read_added_via_brickset(client, remote, pair):
    csrf = connected(client, pair)
    with db_of(pair) as db:
        found = db.execute(
            "SELECT id, born_key FROM catalogue.item WHERE born_key LIKE 'fig-%' ORDER BY born_key LIMIT 1",
        ).fetchone()
        assert found is not None
        fig_id, number = found[0], found[1]
        assert db.execute('SELECT 1 FROM main.item WHERE id=? OR born_key=?', (fig_id, number)).fetchone() is None
    remote.minifigs[number] = dict(name='Catalogue Guard', loose=2, in_sets=0, wanted=True)

    def added_via_brickset(db, row_id):
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            for row in db.execute(f'SELECT * FROM main."{table}"'):
                cells = [str(value) for value in row]
                if any(row_id in cell for cell in cells) and any('brickset' in cell.lower() for cell in cells):
                    return True
        return False

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        kinds = {r['kind'] for r in plans['fields']['rows'] if r['item_id'] == fig_id}
        assert kinds == {'minifig_loose', 'minifig_wish'}

    apply_run(client, csrf, run_id, preview_of(client, run_id))
    with db_of(pair) as db:
        assert db.execute('SELECT 1 FROM main.item WHERE id=?', (fig_id,)).fetchone()
        stock_rows, wish_rows = _stock(db, fig_id), _wishes(db, fig_id)
        assert len(stock_rows) == 1 and stock_rows[0][1] == 'minifigure' and stock_rows[0][2] is None
        assert stock_rows[0][3] == 2 and stock_rows[0][4] is None
        assert len(wish_rows) == 1 and wish_rows[0][1] == 'default' and wish_rows[0][2] == 'minifigure'
        assert wish_rows[0][3] == 1 and wish_rows[0][4] is None
        receipt = json.loads(db.execute(
            "SELECT new_value FROM event WHERE entity_kind='sync' AND field='fields_receipt' ORDER BY id DESC LIMIT 1",
        ).fetchone()[0])
        assert [entry['id'] for entry in receipt['stock_added']] == [stock_rows[0][0]]
        assert [entry['id'] for entry in receipt['wishes_added']] == [wish_rows[0][0]]
        assert added_via_brickset(db, stock_rows[0][0]) and added_via_brickset(db, wish_rows[0][0])


def test_wish_of_a_number_brickset_never_returns_is_an_unticked_remove(client, remote, pair):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas009', 'Lost Fig')
    _add_stock(pair, fig_id, 2, condition=None)               # no false Fewer row for a number Brickset did not return
    wish_id = _add_wish(pair, fig_id, quantity=1)

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        rows = [r for r in plans['fields']['rows'] if r['item_id'] == fig_id]
        assert [r['kind'] for r in rows] == ['minifig_remove']
        row = rows[0]
        assert row['table'] == 'wish' and row['target_id'] == wish_id
        assert row['default'] is False and row['tickable'] is True
        key = row['key']

    apply_run(client, csrf, run_id, preview_of(client, run_id))
    with db_of(pair) as db:
        assert _wishes(db, fig_id)[0][4] is None

    run_id = _start_minifig_run(client, csrf)
    apply_run(client, csrf, run_id, preview_of(client, run_id), **{f'choice:{key}': 'pull'})
    with db_of(pair) as db:
        assert _wishes(db, fig_id)[0][4] is not None


def test_undo_of_a_restored_stock_row_brings_back_its_archived_quantity(client, remote, pair):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas016', 'Restored Guard')
    stock_id = _add_stock(pair, fig_id, 5, condition=None, archived=True)
    remote.minifigs['cas016'] = dict(name='Restored Guard', loose=2, in_sets=0, wanted=False)

    run_id = _start_minifig_run(client, csrf)
    apply_run(client, csrf, run_id, preview_of(client, run_id))
    with db_of(pair) as db:
        restored = db.execute('SELECT quantity, archived_at FROM main.stock WHERE id=?', (stock_id,)).fetchone()
        assert restored[0] == 2 and restored[1] is None

    _assert_undo_guarded(pair, run_id, stock_id, 2)
    with db_of(pair) as db:
        undone = db.execute('SELECT quantity, archived_at FROM main.stock WHERE id=?', (stock_id,)).fetchone()
        assert undone[0] == 5 and undone[1] is not None


def test_result_page_lede_counts_only_the_minifigure_changes(client, remote, pair):
    csrf = connected(client, pair)
    for n in (1, 2):
        fig_id = _add_minifig(pair, f'loose{n}', f'Loose {n}')
        _add_stock(pair, fig_id, 1, condition='used')
        remote.minifigs[f'loose{n}'] = dict(name=f'Loose {n}', loose=3, in_sets=0, wanted=False)
        fig_id = _add_minifig(pair, f'wanted{n}', f'Wanted {n}')
        remote.minifigs[f'wanted{n}'] = dict(name=f'Wanted {n}', loose=0, in_sets=0, wanted=True)
        fig_id = _add_minifig(pair, f'removed{n}', f'Removed {n}')
        _add_wish(pair, fig_id)
        remote.minifigs[f'removed{n}'] = dict(name=f'Removed {n}', loose=0, in_sets=1, wanted=False)

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        keys = [r['key'] for r in plans['fields']['rows'] if r['kind'] == 'minifig_remove']
        assert len(keys) == 2

    apply_run(client, csrf, run_id, preview_of(client, run_id), **{f'choice:{key}': 'pull' for key in keys})
    result = soup(client.get(f'{BASE}/run/{run_id}/result'))
    lede = result.select_one('[data-rb-here] .sr-lede').get_text(' ', strip=True)
    assert '2 loose minifigures added from Brickset' in lede
    assert '2 minifigure wishes added from Brickset' in lede
    assert '2 minifigure wishes removed' in lede
    assert 'Nothing changed here.' not in lede


def test_a_failed_minifig_read_keeps_other_plans_and_says_so_on_choose(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    _refuse_minifig_read(remote, monkeypatch)

    message = sync_run.MINIFIG_ERROR
    assert message == 'Minifigures were not read: Brickset did not answer'

    run_id = _start_minifig_run(client, csrf, sets_dir='both', field=['owned', 'wanted'])
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        assert plans['pull']['rows']
        assert plans['fields']['minifig_error'] == message
        assert not [r for r in plans['fields']['rows'] if r['kind'].startswith('minifig')]
        assert not plans['fields']['minifig_unmatched']
        assert next(r for r in sync_run.rows(db, run, plans) if r['key'] == 'minifig:error')['reason'] == message

    assert preview_of(client, run_id).get_text().count(message) == 1


def test_a_failed_minifig_read_on_a_minifig_only_run_says_so_on_choose(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    _refuse_minifig_read(remote, monkeypatch)

    message = sync_run.MINIFIG_ERROR
    choose(client, csrf, start='0', fields_posted='1', sets_dir='off', minifigs='both')
    run_id = start(client, csrf, owned_dir='off', wishlist_dir='off')      # only the figure read is left, and it fails
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        assert plans['pull'] is None and plans['send'] is None
        assert plans['fields']['minifig_error'] == message
        assert plans['fields']['rows'] == []
        assert plans['fields']['minifig_unmatched'] == []
        assert [r['key'] for r in sync_run.rows(db, run, plans)] == ['minifig:error']

    assert preview_of(client, run_id).get_text().count(message) == 1


def test_minifig_fetch_treats_the_word_false_as_not_wanted_and_skips_bad_loose_counts(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas013', 'Knight')
    too_many = _add_minifig(pair, 'cas014', 'Bad range')
    _add_stock(pair, too_many, 2, condition=None)
    not_a_number = _add_minifig(pair, 'cas015', 'Bad text')
    _add_stock(pair, not_a_number, 2, condition=None)
    rows = [
        dict(minifigNumber='cas013', name='Knight', ownedLoose=0, ownedInSets=0, ownedTotal=0, wanted='false'),
        dict(minifigNumber='cas014', name='Bad range', ownedLoose=10000, ownedInSets=0, ownedTotal=10000, wanted=True),
        dict(minifigNumber='cas015', name='Bad text', ownedLoose='lots', ownedInSets=0, ownedTotal=0, wanted=True),
    ]

    def read_minifigs(self, filters):
        return rows if filters.get('owned') else rows[1:]     # the bad counts must stay out even when the wanted pass names them
    monkeypatch.setattr(adapters.BricksetUser, '_minifigs', read_minifigs)

    with db_of(pair) as db:
        figures = adapters.adapter(db, 'brickset', remote).minifig_fetch()['figures']
    assert figures == {'cas013': dict(name='Knight', loose=0, wanted=False)}

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        rows = (plans['fields'] or {}).get('rows') or []
        assert not [r for r in rows if r['item_id'] in (fig_id, too_many, not_a_number)]
    apply_run(client, csrf, run_id, preview_of(client, run_id))
    with db_of(pair) as db:
        assert [r[3] for r in _stock(db, too_many)] == [2]
        assert [r[3] for r in _stock(db, not_a_number)] == [2]
        assert _wishes(db, fig_id) == []


def test_bad_loose_count_with_a_live_wish_is_not_a_remote_only_remove(client, remote, pair):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas017', 'Unlucky Guard')
    _add_wish(pair, fig_id)
    remote.minifigs['cas017'] = dict(name='Unlucky Guard', loose=10000, in_sets=0, wanted=True)

    with db_of(pair) as db:
        read = adapters.adapter(db, 'brickset', remote).minifig_fetch()
    assert read['listed_numbers'] == {'cas017'}
    assert read['figures'] == {}

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        rows = (plans['fields'] or {}).get('rows') or []
        assert not [r for r in rows if r['item_id'] == fig_id and r['kind'] == 'minifig_remove']


def test_a_short_minifig_read_offers_no_remote_only_remove(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    missing_id = _add_minifig(pair, 'cas018', 'Never Sent')
    _add_wish(pair, missing_id)
    seen_id = _add_minifig(pair, 'cas019', 'Seen Guard')
    _add_stock(pair, seen_id, 1, condition=None)
    remote.minifigs['cas019'] = dict(name='Seen Guard', loose=2, in_sets=0, wanted=False)

    real = remote.__call__

    def short_read(request):
        reply = real(request)
        if request.full_url.rsplit('/', 1)[1] == 'getMinifigCollection':
            reply['matches'] = len(reply.get('minifigs') or []) + 1    # one row that never came back
        return reply
    monkeypatch.setattr(adapters, 'transport', short_read)

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        rows = (plans['fields'] or {}).get('rows') or []
        assert not [r for r in rows if r['item_id'] == missing_id]
        assert [r['kind'] for r in rows if r['item_id'] == seen_id] == ['minifig_loose']


def test_two_aliases_of_one_item_aggregate_into_one_loose_row(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    fig_id = _add_minifig(pair, 'cas020a', 'Alias Guard')
    stock_id = _add_stock(pair, fig_id, 1, condition=None)
    remote.minifigs['cas020a'] = dict(name='Alias Guard', loose=3, in_sets=0, wanted=False)
    remote.minifigs['cas020b'] = dict(name='Alias Guard B', loose=5, in_sets=0, wanted=False)

    real_translate = sync.translate

    def translate_with_alias(db, numbers, **kwargs):
        out = real_translate(db, numbers, **kwargs)
        if 'cas020b' in out:
            out['cas020b'] = fig_id
        return out
    monkeypatch.setattr(sync, 'translate', translate_with_alias)

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        item_rows = [r for r in plans['fields']['rows'] if r['item_id'] == fig_id]
        assert len(item_rows) == 1
        row = item_rows[0]
        assert row['key'] == f'minifig:loose:{fig_id}'
        assert row['kind'] == 'minifig_loose'
        assert row['name'] == 'Alias Guard'
        assert row['remote'] == 8 and row['here'] == 1 and row['quantity'] == 7
        assert len([r for r in sync_run.rows(db, run, plans) if r['item_id'] == fig_id]) == 1

    apply_run(client, csrf, run_id, preview_of(client, run_id))
    with db_of(pair) as db:
        rows = _stock(db, fig_id)
        assert len(rows) == 1
        assert rows[0][0] == stock_id and rows[0][3] == 8 and rows[0][4] is None


def test_alias_aggregation_keeps_sum_with_none_loose_and_combines_wanted(pair, monkeypatch):
    fig_id = _add_minifig(pair, 'cas021a', 'First Name')
    _add_stock(pair, fig_id, 10, condition=None)
    real_translate = sync.translate

    def translate_with_alias(db, numbers, **kwargs):
        out = real_translate(db, numbers, **kwargs)
        if 'cas021b' in out:
            out['cas021b'] = fig_id
        return out
    monkeypatch.setattr(sync, 'translate', translate_with_alias)

    figures = {
        'cas021a': dict(name='First Name', loose=None, wanted=False),
        'cas021b': dict(name='Second Name', loose=4, wanted=True),
    }
    with db_of(pair) as db:
        mrows, unmatched = minifig_fields.rows(db, figures)
    assert unmatched == []
    assert [(r['key'], r['kind'], r['name'], r['remote'], r['here']) for r in mrows] == [
        (f'minifig:fewer:{fig_id}', 'minifig_fewer', 'First Name', 4, 10),
        (f'minifig:wish:{fig_id}', 'minifig_wish', 'First Name', 1, None),
    ]


def test_budget_spent_on_minifig_only_run_shows_budget_message(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    real = remote.__call__

    def limit_reached(request):
        if request.full_url.rsplit('/', 1)[1] == 'getMinifigCollection':
            return {'status': 'error', 'message': 'API limit exceeded'}
        return real(request)
    monkeypatch.setattr(adapters, 'transport', limit_reached)

    choose(client, csrf, start='0', fields_posted='1', sets_dir='off', minifigs='both')
    run_id = start(client, csrf, owned_dir='off', wishlist_dir='off')
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        err = plans['fields']['minifig_error']
        assert 'daily budget is used up' in err
        assert 'did not answer' not in err
        assert next(r for r in sync_run.rows(db, run, plans) if r['key'] == 'minifig:error')['reason'] == err

    text = preview_of(client, run_id).get_text()
    assert text.count(err) == 1
    assert 'did not answer' not in text


def test_key_rejected_on_minifig_only_run_shows_key_message(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    real = remote.__call__

    def bad_key(request):
        if request.full_url.rsplit('/', 1)[1] == 'getMinifigCollection':
            return {'status': 'error', 'message': 'Invalid user hash'}
        return real(request)
    monkeypatch.setattr(adapters, 'transport', bad_key)

    choose(client, csrf, start='0', fields_posted='1', sets_dir='off', minifigs='both')
    run_id = start(client, csrf, owned_dir='off', wishlist_dir='off')
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        err = plans['fields']['minifig_error']
        assert 'Brickset rejected the' in err
        assert 'did not answer' not in err
        assert next(r for r in sync_run.rows(db, run, plans) if r['key'] == 'minifig:error')['reason'] == err

    text = preview_of(client, run_id).get_text()
    assert text.count(err) == 1
    assert 'did not answer' not in text


def test_bug_in_minifig_fetch_surfaces_instead_of_minifig_error(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    choose(client, csrf, start='0', fields_posted='1', sets_dir='off', minifigs='both')
    monkeypatch.setattr(adapters.BricksetUser, 'minifig_fetch', lambda self: (_ for _ in ()).throw(ValueError('boom')))
    with db_of(pair) as db:
        with pytest.raises(ValueError, match='boom'):
            sync_run.start(db, source='brickset')


def test_non_empty_minifig_page_without_matches_marks_read_incomplete(client, remote, pair, monkeypatch):
    connected(client, pair)
    remote.minifigs['cas022'] = dict(name='Guard', loose=1, in_sets=0, wanted=False)
    real = remote.__call__

    def without_matches(request):
        reply = real(request)
        if request.full_url.rsplit('/', 1)[1] == 'getMinifigCollection':
            reply.pop('matches', None)
        return reply
    monkeypatch.setattr(adapters, 'transport', without_matches)

    with db_of(pair) as db:
        read = adapters.adapter(db, 'brickset').minifig_fetch()
    assert read['complete'] is False


def test_non_list_minifigs_value_sets_minifig_error_on_plan(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    real = remote.__call__

    def string_minifigs(request):
        if request.full_url.rsplit('/', 1)[1] == 'getMinifigCollection':
            return {'status': 'success', 'matches': 1, 'minifigs': 'not-a-list'}
        return real(request)
    monkeypatch.setattr(adapters, 'transport', string_minifigs)

    choose(client, csrf, start='0', fields_posted='1', sets_dir='off', minifigs='both')
    run_id = start(client, csrf, owned_dir='off', wishlist_dir='off')
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        assert plans['fields']['minifig_error'] == sync_run.MINIFIG_ERROR


def test_short_minifig_read_suppresses_fewer_and_remove_keeps_add_and_shows_partial_line(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    fewer_id = _add_minifig(pair, 'cas023', 'Fewer Guard')
    _add_stock(pair, fewer_id, 5, condition=None)
    remote.minifigs['cas023'] = dict(name='Fewer Guard', loose=2, in_sets=0, wanted=False)

    remove_id = _add_minifig(pair, 'cas024', 'Wanted False Guard')
    _add_wish(pair, remove_id)
    remote.minifigs['cas024'] = dict(name='Wanted False Guard', loose=0, in_sets=1, wanted=False)

    add_id = _add_minifig(pair, 'cas025', 'More Loose Guard')
    _add_stock(pair, add_id, 1, condition=None)
    remote.minifigs['cas025'] = dict(name='More Loose Guard', loose=3, in_sets=0, wanted=False)

    real = remote.__call__

    def short_read(request):
        reply = real(request)
        if request.full_url.rsplit('/', 1)[1] == 'getMinifigCollection':
            reply['matches'] = len(reply.get('minifigs') or []) + 1
        return reply
    monkeypatch.setattr(adapters, 'transport', short_read)

    run_id = _start_minifig_run(client, csrf)
    partial_msg = sync_run.MINIFIG_PARTIAL
    assert partial_msg == 'Minifigures were read only in part: Remove and Fewer are not offered this run'
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        fplan = plans['fields']
        assert fplan['minifig_partial'] == partial_msg
        rows = fplan['rows']
        assert not [r for r in rows if r['kind'] in ('minifig_fewer', 'minifig_remove')]
        assert [(r['item_id'], r['kind'], r['quantity']) for r in rows] == [(add_id, 'minifig_loose', 2)]
        assert next(r for r in sync_run.rows(db, run, plans) if r['key'] == 'minifig:partial')['reason'] == partial_msg

    assert preview_of(client, run_id).get_text().count(partial_msg) == 1


def test_two_unlisted_wishes_mapping_to_same_number_both_get_remove_rows(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    fig1 = _add_minifig(pair, 'cas026a', 'Alias Wish One')
    fig2 = _add_minifig(pair, 'cas026b', 'Alias Wish Two')
    wish1 = _add_wish(pair, fig1)
    wish2 = _add_wish(pair, fig2)

    real_reverse = sync.reverse

    def reverse_to_one_number(db, ids, **kwargs):
        out = real_reverse(db, ids, **kwargs)
        if fig2 in out:
            out[fig2] = 'cas026a'
        return out
    monkeypatch.setattr(sync, 'reverse', reverse_to_one_number)

    run_id = _start_minifig_run(client, csrf)
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        remove_rows = [r for r in plans['fields']['rows'] if r['kind'] == 'minifig_remove']
        assert {(r['item_id'], r['target_id']) for r in remove_rows} == {(fig1, wish1), (fig2, wish2)}
        preview_rows = [r for r in sync_run.rows(db, run, plans) if r['kind'] == 'minifig_remove']
        assert {r['item_id'] for r in preview_rows} == {fig1, fig2}


def test_unreadable_matches_is_a_failed_read_not_a_crash(client, remote, pair, monkeypatch):
    connected(client, pair)
    remote.minifigs['cas022'] = dict(name='Guard', loose=1, in_sets=0, wanted=False)
    real = remote.__call__

    def bad_matches(request):
        reply = real(request)
        if request.full_url.rsplit('/', 1)[1] == 'getMinifigCollection':
            reply['matches'] = 'n/a'
        return reply
    monkeypatch.setattr(adapters, 'transport', bad_matches)

    with db_of(pair) as db:
        with pytest.raises(SourceError):
            adapters.adapter(db, 'brickset').minifig_fetch()


def _last_fields_run(pair):
    """The Last runs wording of the newest Brickset fields receipt, as the sync log builds it."""
    from brickwork.web.sync_views import _log
    with db_of(pair) as db:
        event = db.execute("SELECT max(id) FROM event WHERE entity_kind='sync' AND field='fields_receipt'").fetchone()[0]
        assert event is not None, 'the run wrote no fields receipt'
        return next((r['what'] for r in _log(db, limit=200, source='brickset') if r['id'] == event), None)


def test_condition_only_run_lede_and_last_runs_show_conditions_changed(client, counts_remote, pair):
    csrf = connected(client, pair)
    newer_id, older_id = _prepare_copies(pair, '2070-1', [
        ('used', 'complete', '2026-02-01T10:00:00+00:00'),
        ('used', 'complete', '2026-01-01T10:00:00+00:00'),
    ])
    counts_remote.owned.clear()
    counts_remote.owned['2070-1'] = (1003, 2)
    counts_remote.counts['2070-1'] = (1, 1)

    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'counts'], sets_dir='into')
    run_id = start(client, csrf, owned_dir='into', wishlist_dir='off')
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        row = next(r for r in plans['fields']['rows'] if r['kind'] == 'counts')
        key = row['key']

    apply_run(client, csrf, run_id, preview_of(client, run_id), **{f'choice:{key}': 'take'})
    assert _condition_by_id(pair, older_id) == 'new'
    assert _condition_by_id(pair, newer_id) == 'used'
    with db_of(pair) as db:
        counts = sync_run.load(db, run_id)[0]['stages']['fields']['counts']
        assert counts.get('conditions') == 1 and not any(counts.get(k) for k in (
            'notes', 'flags', 'ratings', 'priorities', 'minifig_loose', 'minifig_wishes_added', 'minifig_wishes_removed'))

    result = soup(client.get(f'{BASE}/run/{run_id}/result'))
    card = result.select_one('[data-rb-here]').get_text(' ', strip=True)
    lede = result.select_one('[data-rb-here] .sr-lede').get_text(' ', strip=True)
    assert '1 condition changed' in card and '0 changed' not in card, card
    assert '1 condition changed' in lede
    assert 'Nothing changed here.' not in lede

    heading = None
    for url in (BASE, BASE.rsplit('/', 1)[0], f'{BASE}/run/{run_id}'):
        page = soup(client.get(url, follow_redirects=True))
        heading = page.find(string=lambda s: s and 'Last runs' in s)
        if heading is not None:
            break
    assert heading is not None

    box = heading
    run_link = None
    after = []
    first_after = None
    while box is not None:
        siblings = box.find_next_siblings()
        if first_after is None and siblings:
            first_after = siblings
        run_link = next(
            (a for el in siblings for a in ([el] if getattr(el, 'name', None) == 'a' and el.has_attr('href') else el.select('a[href]'))
             if f'/run/{run_id}/' in a['href'] or a['href'].endswith(f'/run/{run_id}')),
            None,
        )
        if run_link is not None:
            after = siblings
            break
        box = box.parent

    if run_link is not None:
        entry = run_link.find_parent(['li', 'tr'])
        if entry is None:
            container = next(el for el in after if el is run_link or run_link in el.descendants)
            if container is run_link:
                entry = run_link.parent
            elif sum(1 for a in container.select('a[href]') if '/run/' in a['href']) <= 1:
                entry = container
            else:
                entry = run_link
                while entry.parent is not None and entry.parent is not container:
                    entry = entry.parent
        entry_text = entry.get_text(' ', strip=True)
    else:
        assert first_after
        entry_text = ' '.join(el.get_text(' ', strip=True) for el in first_after)
    assert '1 condition changed' in entry_text
    assert _last_fields_run(pair) == '1 condition changed'      # this run's own entry, not any line in the section


def test_result_page_lede_shows_one_loose_and_one_wish_added_from_brickset(client, remote, pair):
    csrf = connected(client, pair)
    loose_id = _add_minifig(pair, 'cas101', 'Loose Guard')
    _add_stock(pair, loose_id, 1, condition='used')
    remote.minifigs['cas101'] = dict(name='Loose Guard', loose=3, in_sets=0, wanted=False)

    _add_minifig(pair, 'cas102', 'Wanted Guard')
    remote.minifigs['cas102'] = dict(name='Wanted Guard', loose=0, in_sets=0, wanted=True)

    run_id = _start_minifig_run(client, csrf, minifigs='both')
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        keys = [r['key'] for r in plans['fields']['rows'] if r['kind'] in ('minifig_loose', 'minifig_wish', 'minifig_remove')]
        assert len(keys) == 2

    apply_run(client, csrf, run_id, preview_of(client, run_id), **{f'choice:{key}': 'pull' for key in keys})
    result = soup(client.get(f'{BASE}/run/{run_id}/result'))
    lede = result.select_one('[data-rb-here] .sr-lede').get_text(' ', strip=True)
    assert '1 loose minifigure added from Brickset' in lede
    assert '1 minifigure wish added from Brickset' in lede
    assert 'Nothing changed here.' not in lede
    assert _last_fields_run(pair) == '1 loose minifigure added · 1 minifigure wish added'      # Last runs reads the minifig receipt keys


def test_copy_changed_between_preview_and_apply_is_skipped_and_noted_on_result(client, counts_remote, pair):
    csrf = connected(client, pair)
    newer_id, older_id = _prepare_copies(pair, '2070-1', [
        ('used', 'complete', '2026-02-01T10:00:00+00:00'),
        ('used', 'complete', '2026-01-01T10:00:00+00:00'),
    ])
    counts_remote.owned.clear()
    counts_remote.owned['2070-1'] = (1003, 2)
    counts_remote.counts['2070-1'] = (1, 1)

    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'counts'], sets_dir='into')
    run_id = start(client, csrf, owned_dir='into', wishlist_dir='off')
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        row = next(r for r in plans['fields']['rows'] if r['kind'] == 'counts')
        assert row['changes'] == [dict(id=older_id, before='used', after='new')]
        key = row['key']

    page = preview_of(client, run_id)
    with db_of(pair) as db:
        db.execute('UPDATE copy SET condition=NULL WHERE id=?', (older_id,))
        db.commit()

    apply_run(client, csrf, run_id, page, **{f'choice:{key}': 'take'})
    assert _condition_by_id(pair, older_id) is None
    assert _condition_by_id(pair, newer_id) == 'used'

    result = soup(client.get(f'{BASE}/run/{run_id}/result'))
    ledes = [el.get_text(' ', strip=True) for el in result.select('[data-rb-here] .sr-lede')]
    assert len(ledes) >= 2
    assert '1 row changed since the preview, so they were skipped.' in ledes[1]
