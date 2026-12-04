"""P016 #957: "a copy is checked" is the status flag `Set is checked` (live) OR a pull's label `copy.checked_by`; every reader of it answers the same on the same copy.
Four copies (flag only, label only, both, neither) plus one with an archived flag; a sealed copy counts as checked for the deductions only."""
import json

import pytest

from brickwork.core import checker, collection, deductions, sync
from brickwork.store4 import copies as store_copies
from tests.test_bw_sync import pair, store  # noqa: F401
from tests.test_bw_sync_lost_parts import Remote, copy_of, new_copies_of, planned
from tests.test_checked_by import relabel_before_the_label_step

STATES = {'flag': (True, False, True), 'label': (False, True, True), 'both': (True, True, True), 'neither': (False, False, False), 'archived flag': (False, False, False)}


def _put_flag(db, copy_id, archived):
    live = checker.checked_flag(db, create=True)
    flag = live
    if archived:
        flag = 'archived-checked-flag'
        db.execute("INSERT INTO flag(id,name,kind,created_at,archived_at) VALUES(?,'Set is checked','status','2026-01-01T00:00:00Z','2026-01-02T00:00:00Z')", (flag,))
    db.execute('INSERT INTO copy_flag(copy_id,flag_id) VALUES(?,?)', (copy_id, flag))


def _state_copies(db):
    made = {name: copy_of(db, '2070-1') for name in STATES}
    for name, (flagged, labelled, _) in STATES.items():
        copy_id = made[name]
        db.execute("UPDATE copy SET completeness_source='derived', checked_by=? WHERE id=?", ('rebrickable' if labelled else None, copy_id))
        if flagged or name == 'archived flag':
            _put_flag(db, copy_id, name == 'archived flag')
    db.commit()
    return made


def test_every_reader_reads_flag_or_label_the_same_on_the_same_copy(store):
    made = _state_copies(store)
    ids = list(made.values())
    bars = collection._copy_bars(store, ids)
    flagged = deductions.checked(store, [dict(id=i, completeness='complete') for i in ids])
    for name, copy_id in made.items():
        checked = STATES[name][2]
        assert (store_copies.derived_completeness(store, copy_id) == 'complete') is checked
        assert (bars[copy_id][0] == bars[copy_id][2] > 0) is checked and (checked or bars[copy_id][0] == 0)
        assert (copy_id in flagged) is checked
        item = store.execute('SELECT item_id FROM copy WHERE id=?', (copy_id,)).fetchone()[0]
        progress = collection.detail(store, item, copy_id=copy_id)['progress']
        assert (progress['known'], progress['check_recorded']) == (checked, checked)
        assert checker.checked(store, copy_id) is STATES[name][0]                         # the checker reads the flag alone
    assert deductions.checked(store, [dict(id=made['neither'], completeness='sealed')]) == {made['neither']}


@pytest.mark.parametrize('name', ['flag', 'label', 'both', 'neither', 'archived flag'])
def test_a_pull_labels_a_copy_only_when_it_is_not_checked(store, monkeypatch, name):
    flagged, labelled, checked = STATES[name]
    where = "item_id IN (SELECT id FROM item WHERE born_key='1000-2')"
    if flagged or name == 'archived flag':
        flag = checker.checked_flag(store, create=True)
        if name == 'archived flag':
            flag = 'archived-checked-flag'
            store.execute("INSERT INTO flag(id,name,kind,created_at,archived_at) VALUES(?,'Set is checked','status','2026-01-01T00:00:00Z','2026-01-02T00:00:00Z')", (flag,))
        relabel_before_the_label_step(monkeypatch, f"INSERT OR IGNORE INTO copy_flag(copy_id,flag_id) SELECT id,'{flag}' FROM copy WHERE {where}")
        if labelled:                          # 'both': checked_by too, set after the flag in the same step
            relabel_before_the_label_step(monkeypatch, f"UPDATE copy SET checked_by='rebrickable' WHERE {where}")
    else:
        value = "'rebrickable'" if labelled else 'NULL'
        relabel_before_the_label_step(monkeypatch, f'UPDATE copy SET checked_by={value} WHERE {where}')
    store.commit()
    result = sync.apply_pull(store, planned(store, Remote([]))['id'])
    assert new_copies_of(store, '1000-2')
    receipt = json.loads(store.execute('SELECT new_value FROM event WHERE id=?', (result['event_id'],)).fetchone()[0])
    assert ([x['set_no'] for x in receipt['lost']['labelled']] == ['1000-2']) is not checked
