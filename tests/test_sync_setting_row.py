"""#966: the sync wizards' setting reads and writes, pinned before the copies of `_setting_row` / `_put_setting` become one."""
import json
import sqlite3

import pytest

from brickwork.core import sync
from brickwork.core.sync import bricklink_run, brickset_fields
from brickwork.core.sync import run as sync_run


@pytest.fixture
def db():
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE main.setting(key TEXT PRIMARY KEY, value TEXT)')
    conn.commit()
    yield conn
    conn.close()


def _value(db, key):
    row = db.execute('SELECT value FROM main.setting WHERE key=?', (key,)).fetchone()
    return row[0] if row else 'ABSENT'


def test_the_account_name_reads_none_for_a_missing_row_and_an_empty_string(db):
    assert sync.account_name(db, 'brickset') is None
    db.execute("INSERT INTO main.setting(key, value) VALUES('brickset_account_name', '')")
    assert sync.account_name(db, 'brickset') is None
    db.execute("UPDATE main.setting SET value='x' WHERE key='brickset_account_name'")
    assert sync.account_name(db, 'brickset') == 'x'


def test_the_account_name_setter_deletes_on_none_and_replaces_on_a_value_in_one_transaction(db):
    sync._set_account_name(db, 'brickset', 'fan')
    assert _value(db, 'brickset_account_name') == 'fan'
    sync._set_account_name(db, 'brickset', 'other')
    assert _value(db, 'brickset_account_name') == 'other'
    sync._set_account_name(db, 'brickset', None)
    assert _value(db, 'brickset_account_name') == 'ABSENT'
    assert not db.in_transaction
    db.execute('BEGIN')
    with pytest.raises(RuntimeError):
        from brickwork.core.transaction import transaction
        with transaction(db):
            sync._set_account_name(db, 'brickset', 'kept')
            raise RuntimeError('roll back the outer scope')
    assert _value(db, 'brickset_account_name') == 'ABSENT'


@pytest.mark.parametrize('module', [sync_run, bricklink_run])
def test_the_run_and_bricklink_setters_delete_on_none_and_replace_on_a_value(db, module):
    assert module._setting_row(db, 'k') is None
    module._put_setting(db, 'k', 'a')
    assert module._setting_row(db, 'k') == 'a'
    module._put_setting(db, 'k', 'b')
    assert _value(db, 'k') == 'b'
    module._put_setting(db, 'k', '')
    assert module._setting_row(db, 'k') == ''
    module._put_setting(db, 'k', None)
    assert _value(db, 'k') == 'ABSENT'
    module._put_setting(db, 'k', None)
    assert _value(db, 'k') == 'ABSENT'


def test_brickset_fields_save_and_store_labels_still_write_the_json_text(db):
    values = dict(fields={'owned': True}, flags=[2], minifigs='off', differ='ask')
    brickset_fields.save(db, values)
    assert _value(db, brickset_fields.KEY) == json.dumps(values, sort_keys=True)
    brickset_fields.store_labels(db, {2: 'Gift', 'x': 'bad', 3: ''})
    stored = json.loads(_value(db, brickset_fields.LABELS_KEY))
    assert stored['labels'] == {'2': 'Gift'}
    assert brickset_fields.labels(db) == {2: 'Gift'}
    assert brickset_fields._setting_row(db, brickset_fields.KEY) == json.dumps(values, sort_keys=True)
