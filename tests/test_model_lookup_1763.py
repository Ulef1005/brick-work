"""#1763: a set that comes in through Sync or a complete export asks for its 3D model, as a set added by hand does.

The third import has its test in tests/importer."""
from contextlib import closing
import json

import pytest

from brickwork.core import omr_source, own_export, own_import, sync
from brickwork.core.connect import connect
from tests.app4 import app4, coll, pair, world  # noqa: F401
from tests.test_bw_sync import rebrickable_ready, store  # noqa: F401
from tests.test_own_import_apply import _fresh_db


@pytest.fixture(params=[True, False], ids=['set up', 'not set up'])
def ready(request, monkeypatch):
    """3D models set up, or not. The adapter is never called: queuing a lookup sends no request."""
    monkeypatch.setattr(omr_source, 'ADAPTER', object() if request.param else None)
    return request.param


def lookups(db):
    """The sets with a queued model lookup, one entry per job."""
    jobs = [(row['item_id'], json.loads(row['payload'])) for row in db.execute("SELECT item_id, payload FROM main.job WHERE kind='item' AND item_id IS NOT NULL")]
    return sorted(item for item, payload in jobs if payload.get('steps') == ['omr'] and payload['download'])


def imports(db):
    """The items with a normal import job: a model lookup must never stand in its place."""
    return {row[0] for row in db.execute("SELECT item_id, payload FROM main.job WHERE kind='item'") if json.loads(row['payload']).get('steps') != ['omr']}


def owned(db, ids):
    marks = ','.join('?' * len(ids))
    return sorted({row[0] for row in db.execute(f'SELECT item_id FROM main.copy WHERE id IN ({marks})', ids)})


def receipt(db, event_id):
    return json.loads(db.execute('SELECT new_value FROM main.event WHERE id=?', (event_id,)).fetchone()[0])


def test_a_pull_asks_for_the_models_of_its_new_sets(store, ready):
    remote = rebrickable_ready(store)
    result = sync.apply_pull(store, sync.plan_pull(store, 'rebrickable', http=remote)['id'])
    sets = owned(store, receipt(store, result['event_id'])['copies'])
    assert sets and lookups(store) == (sets if ready else [])
    assert imports(store) >= set(sets)


def test_a_complete_export_asks_for_the_models_of_its_sets(coll, world, tmp_path, ready):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        own_import.apply(db, own_import.plan(db, content)['id'])
        sets = sorted({row[0] for row in db.execute('SELECT item_id FROM main.copy WHERE archived_at IS NULL')})
        wished = {row[0] for row in db.execute("SELECT item_id FROM main.wish WHERE kind='set' AND archived_at IS NULL")}      # all new: the collection was empty (#1859)
        assert sets and lookups(db) == (sorted(wished.union(sets)) if ready else [])
        assert imports(db) >= set(sets)
