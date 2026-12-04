"""P139 #1078: the Sync hub log rows of every kind of stored record, and the write route's refusals, pinned before `_log` and
`bw_sync_write` are split into helpers (synthetic values only).

The golden file holds the rows `_log` builds from a fixed list of stored records, with every timestamp named, as
`test_sync_apply_pull_receipt_1052.py` does. `BW_WRITE_GOLDEN=1` writes it anew (only on the unchanged code)."""
import json
import os
from pathlib import Path

from brickwork.web import views  # noqa: F401 — load the web routes first: views and sync_views import each other
from brickwork.web.sync_views import _log
from tests.app4 import app4, client, coll, csrf, pair  # noqa: F401 (fixtures)
from tests.test_sync_apply_pull_receipt_1052 import shape

GOLDEN = Path(__file__).with_name('golden_sync_log_1078') / 'log.json'
RECORD = 10 ** 6                    # `undoes=RECORD + n` names the n-th record below (0-based) by its stored id
FULL = dict(copies=2, removed=1, stock=3, wishes_added=1, wishes_changed=2, lost_sets=1, lost_added=2, lost_replaced=1)

# (entity id, field, new value): stored oldest first; `_log` reads newest first
RECORDS = [
    ('rebrickable', 'receipt', dict(source='rebrickable', counts=FULL, lists=dict(renamed=[dict(a=['x'], b=['y']), dict(a=['x'], b=['y'])],
                                                                             dropped=[dict(list_key='k1'), dict(list_key='k2')]))),
    ('rebrickable', 'receipt', dict(source='rebrickable', counts={}, lists=dict(dropped=[dict(list_key='k1')]))),
    ('rebrickable', 'receipt', dict(source='rebrickable', counts=dict(copies=1))),
    ('rebrickable', 'receipt', dict(source='brickowl', counts={}, marked=1)),
    ('rebrickable', 'receipt', dict(source='rebrickable', counts={}, marked=1234)),
    ('rebrickable', 'receipt', dict(counts=dict(copies=1))),                                # a receipt that names no site
    ('rebrickable', 'receipt', dict(source='rebrickable', counts={})),
    ('rebrickable', 'parts_receipt', dict(counts=dict(pieces=1, rows=1))),
    ('rebrickable', 'parts_receipt', dict(counts=dict(pieces=12, rows=3))),
    ('brickowl', 'brickowl_lots_receipt', dict(counts=dict(pieces=5, lots=2))),
    ('brickset', 'fields_receipt', dict(counts=dict(notes=1, ratings=2, priorities=2, flags=1, conditions=1, stock_added=1, stock_merged=1,
                                                    wishes_added=2, wishes_archived=1))),
    ('brickset', 'fields_receipt', dict(counts=dict(priorities=1))),
    ('brickset', 'fields_receipt', dict(counts={})),
    ('rebrickable', 'send', dict(counts=dict(sent=3, unchanged=1), plan='p1')),
    ('rebrickable', 'send', dict(counts=dict(sent=1, failed=2, not_found=1), plan='p1')),               # the newest record of plan p1 stands for it
    ('rebrickable', 'send', dict(counts=dict(sent=1), plan='p2', kind='lost_parts', run='r1', pulls=[1, 2], interrupted=True)),
    ('brickset', 'send', dict(counts='bad', plan='p3')),                                                   # skipped
    ('bricklink', 'bricklink_stock_receipt', dict(counts={})),                                             # no log row of its own
    ('rebrickable', 'undo', dict(undoes=1)),                                                               # undoes an event that is no receipt
    ('rebrickable', 'undo', dict(undoes='9' * 30)),                                                         # an id SQLite cannot hold: skipped
    ('rebrickable', 'undo', dict(undoes=RECORD + 3)),                                                       # the Brick Owl receipt: undone
    ('bricklink', 'undo', dict(undoes=RECORD + 17)),                                                        # the BrickLink stock receipt: undone
    ('bricklink', 'run', None),                                                                             # bad JSON: 'Nothing changed'
    ('bricklink', 'run', dict(events=[])),
    ('rebrickable', 'receipt', 'not json'),                                                                 # skipped
    ('rebrickable', 'receipt', dict(source='rebrickable', counts='bad')),                                   # counts of the wrong type read as none: 'Nothing new'
]


def stored(db):
    """Store RECORDS oldest first; an undo of a record is linked in `event_undo`, as `core.undo` links it, so that pull reads as Undone."""
    ids = []
    for entity, field, value in RECORDS:
        if isinstance(value, dict) and isinstance(value.get('undoes'), int) and value['undoes'] >= RECORD:
            value = dict(value, undoes=ids[value['undoes'] - RECORD])
        text = value if isinstance(value, str) else None if value is None else json.dumps(value)
        if field == 'run' and value is None:
            text = '{not json'
        ids.append(db.execute("INSERT INTO event(at,via,entity_kind,entity_id,field,new_value) VALUES('2026-12-04T10:00:00.000Z','app','sync',?,?,?)",
                              (entity, field, text)).lastrowid)
        if field == 'undo' and value['undoes'] in ids:
            db.execute('INSERT INTO event_undo(event_id,undo_event_id) VALUES(?,?)', (value['undoes'], ids[-1]))
    db.commit()


def test_the_sync_log_rows_are_the_ones_before_the_split(coll):
    stored(coll.db)
    seen = dict(all=_log(coll.db, limit=50), limited=_log(coll.db, limit=3),
                **{site: _log(coll.db, limit=50, source=site) for site in ('rebrickable', 'brickset', 'brickowl', 'bricklink', '')})
    seen = shape(json.loads(json.dumps(seen, default=str)), {})
    if os.environ.get('BW_WRITE_GOLDEN') == '1':
        GOLDEN.write_text(json.dumps(seen, indent=1, sort_keys=True) + '\n')
    assert seen == json.loads(GOLDEN.read_text())


def test_the_write_route_refuses_before_it_writes(client):
    token = csrf(client)
    assert client.post('/manage/sync/rebrickable/undo', data=dict(csrf_token=token, event='9' * 30)).status_code == 400
    assert client.post('/manage/sync/rebrickable/undo', data=dict(csrf_token=token, event='')).status_code == 400
    assert client.post('/manage/sync/rebrickable/undo', data=dict(csrf_token=token, event='99999')).status_code == 404   # no receipt of this site
    assert client.post('/manage/sync/rebrickable/nonsense', data=dict(csrf_token=token)).status_code == 404
    assert client.post('/manage/sync/brickowl/connect', data=dict(csrf_token=token)).status_code == 404               # Brick Owl signs in with its API key alone
    assert client.post('/manage/sync/nowhere/pull', data=dict(csrf_token=token)).status_code == 404
    assert client.post('/manage/sync/rebrickable/pull', data={}).status_code == 400                                   # no CSRF token
