"""Undo pressed again after a lost reply answers "Undone" on Orders and Storage (#1786, #1792).

Both tests fail without the change in `bw_orders_action` / `bw_storage_action`: the second Undo then answers 400
"This save has already been undone".

The routes and `orders.undo` / `ledger.undo` are the real ones. The saves are rows of an in-memory event table, and the generic
undoer below them (`core/undo.py` `undo_of_kind`) is a stand-in with its contract: one undo row, then `already_undone`.
"""
from contextlib import contextmanager
import sqlite3

import pytest
from flask import Flask

from brickwork.web import views

TOKEN = 'undo-repeat'
SAVES = {'orders': (1, 'orders:9', 'received'), 'storage': (2, 'ledger', 'storage')}      # area: event id, entity, field


@pytest.fixture
def web(monkeypatch):
    """`(post, undo_rows)` over one order save and one storage save."""
    from brickwork.core import ledger
    db = sqlite3.connect(':memory:', isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('CREATE TABLE event(id INTEGER PRIMARY KEY, entity TEXT, field TEXT, undoes INTEGER)')
    db.executemany('INSERT INTO event(id,entity,field) VALUES(?,?,?)', SAVES.values())

    @contextmanager
    def database(read_only=False, **_):
        yield db

    def undo_of_kind(db, event_id, kind, missing):
        event = db.execute('SELECT entity FROM main.event WHERE id=? AND undoes IS NULL', (event_id,)).fetchone()
        if event is None or event['entity'].split(':')[0] != kind:
            raise ValueError(missing)
        undone = db.execute('SELECT 1 FROM main.event WHERE undoes=?', (event_id,)).fetchone() is not None
        if not undone:
            db.execute("INSERT INTO main.event(entity,field,undoes) VALUES(?,'undo',?)", (event['entity'], event_id))
        return dict(already_undone=undone)

    monkeypatch.setattr(views, '_database', database)
    monkeypatch.setattr(ledger.undoing, 'undo_of_kind', undo_of_kind)                      # the module `core/orders.py` uses too
    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY='test', LOGIN_DISABLED=True)
    app.register_blueprint(views.web_page)
    client = app.test_client()
    with client.session_transaction() as session:
        session['bw_add_csrf'] = TOKEN

    def post(url, **data):
        return client.post(url, json=dict(data, csrf_token=TOKEN), headers={'Origin': 'http://localhost'})

    def undo_rows(event_id):
        return db.execute('SELECT count(*) FROM main.event WHERE undoes=?', (event_id,)).fetchone()[0]
    yield post, undo_rows
    db.close()


def undo_twice(web, area):
    post, undo_rows = web
    event_id = SAVES[area][0]
    assert undo_rows(event_id) == 0
    first = post(f'/workbench/{area}/action/undo', event_id=event_id)
    assert (first.status_code, first.get_json()['message']) == (200, 'Undone')
    assert undo_rows(event_id) == 1
    again = post(f'/workbench/{area}/action/undo', event_id=event_id)
    assert (again.status_code, again.get_json()) == (200, first.get_json())
    assert undo_rows(event_id) == 1                        # no second undo row


def test_an_order_save_undone_again_says_undone(web):
    undo_twice(web, 'orders')


def test_a_storage_save_undone_again_says_undone(web):
    undo_twice(web, 'storage')
