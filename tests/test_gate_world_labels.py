"""The screen gate's `showcase-labels` world: fixed loopback labels_address for screen 34's warning state."""
from contextlib import closing
import sqlite3

from brickwork.core import labels
from scripts import screen_gate as gate


def test_the_labels_world_stores_the_loopback_address(tmp_path):
    store = tmp_path / 'brickwork.db'
    gate.build_store('showcase-labels', store)
    with closing(sqlite3.connect(store)) as db:
        row = db.execute("SELECT value FROM setting WHERE key='labels_address'").fetchone()
    assert row == ('http://127.0.0.1:5000',)


def test_the_labels_world_address_is_the_stored_one_for_any_host(tmp_path):
    store = tmp_path / 'brickwork.db'
    gate.build_store('showcase-labels', store)
    with closing(sqlite3.connect(store)) as db:
        for host in ('localhost:5000', '10.0.0.7:8000', 'bricks.example', '127.0.0.1:41234'):
            assert labels.address(db, host) == {'value': 'http://127.0.0.1:5000', 'warning': True}
