"""P026 #963: the catalogue-build readers answer the same before and after they were merged: the builds not activated yet, the web
rules of the card and the first-run step, and the add check."""
from contextlib import closing
import sqlite3

import pytest

from brickwork.core import add, errors
from brickwork.store4.activate import activate, apply_activation
from brickwork.store4.connect import connect
from brickwork.store4.errors import NotActivated
from brickwork.store4.reconcile import reconcile
from brickwork.store4.reconcile_job import reconcile_due
from brickwork.web import setup_state
from tests.test_store4_reconcile import STAMP, make


def newer_build(cat):
    with closing(sqlite3.connect(cat)) as c:
        c.execute("INSERT INTO build(id, kind, started_at, app_version, files_json, counts_json) VALUES(2, 'mapping', ?, 't', '[]', '{\"x\": 1}')", (STAMP,))
        c.commit()


def test_a_build_the_collection_has_not_activated_is_due_unreconciled_and_activated_with_reconciled_at_null(tmp_path):
    _, cat = make(tmp_path)
    with closing(connect(tmp_path / 'brickwork.db', cat)) as db:
        activate(db)
        reconcile(db)
    newer_build(cat)
    with closing(connect(tmp_path / 'brickwork.db', cat)) as db:
        assert db.execute('SELECT count(*) FROM main.catalogue_build WHERE reconciled_at IS NULL').fetchone()[0] == 0
        assert reconcile_due(db) is True
        with pytest.raises(NotActivated, match=r'catalogue builds \[2\] are not activated in this collection; activate first'):
            reconcile(db)
        report, changed = apply_activation(db)
        assert report['builds'] == [2] and changed
        assert [tuple(r) for r in db.execute('SELECT id, kind, reconciled_at, counts_json FROM main.catalogue_build WHERE id=2')] == [(2, 'mapping', None, '{"x": 1}')]
        db.rollback()


def test_catalogue_loaded_is_true_only_with_the_file_and_a_build_row(tmp_path, monkeypatch):
    _, cat = make(tmp_path)
    col = tmp_path / 'brickwork.db'
    monkeypatch.setattr(setup_state, '_database', lambda: closing(connect(col, cat)))
    monkeypatch.setattr(setup_state, 'catalogue_file', lambda: False)
    assert setup_state.catalogue_loaded() is False
    monkeypatch.setattr(setup_state, 'catalogue_file', lambda: True)
    assert setup_state.catalogue_loaded() is False                      # attached, but nothing activated
    with closing(connect(col, cat)) as db:
        activate(db)
    assert setup_state.catalogue_loaded() is True

    def broken():
        raise sqlite3.OperationalError('no such table')
    monkeypatch.setattr(setup_state, '_database', broken)
    assert setup_state.catalogue_loaded() is False


def test_add_says_no_catalogue_is_active_when_none_is_activated(tmp_path):
    _, cat = make(tmp_path)
    with closing(connect(tmp_path / 'brickwork.db', cat)) as db:
        with pytest.raises(errors.CatalogueNotLoaded, match='^No catalogue is active in this collection yet. Open the first page'):
            add.require_catalogue(db)
        activate(db)
        add.require_catalogue(db)
