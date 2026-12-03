"""#967: what the single-key readers of `setting` return for an absent row, an empty value and a stored value, pinned before they share one reader."""
import json
import sqlite3

import pytest

from brickwork.core import admin, instructions, pictures


@pytest.fixture
def db():
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE main.setting(key TEXT PRIMARY KEY, value TEXT)')
    conn.commit()
    yield conn
    conn.close()


def _put(db, key, value):
    db.execute('INSERT OR REPLACE INTO main.setting(key, value) VALUES(?, ?)', (key, value))


def test_region_for_falls_back_to_de_for_an_absent_row_and_an_empty_value(db):
    assert instructions.region_for(db) == 'DE'
    _put(db, 'retail_country', '')
    assert instructions.region_for(db) == 'DE'
    _put(db, 'retail_country', 'AT')
    assert instructions.region_for(db) == 'AT'


def test_download_limit_defaults_to_500_mb_only_for_an_absent_row(db):
    assert instructions.download_limit(db, 'official') == 500 * 1024 * 1024
    _put(db, 'official_download_limit_mb', '12')
    assert instructions.download_limit(db, 'official') == 12 * 1024 * 1024
    _put(db, 'official_download_limit_mb', '')
    with pytest.raises(ValueError):
        instructions.download_limit(db, 'official')


def test_pictures_order_uses_the_default_for_an_absent_row_an_empty_value_and_bad_json(db):
    default = pictures.order(db, 'part')
    for value in ('', '{not json', 'null'):
        _put(db, 'source_priority', value)
        if value == 'null':
            with pytest.raises(AttributeError):
                pictures.order(db, 'part')
        else:
            assert pictures.order(db, 'part') == default
    _put(db, 'source_priority', json.dumps({'pictures': {'part': [pictures.SOURCES[0]]}}))
    assert pictures.order(db, 'part') == [pictures.SOURCES[0]]


def test_last_check_is_none_for_an_absent_row_an_empty_value_bad_json_and_a_non_dict(db):
    assert admin.last_check(db) is None
    for value in ('', '{not json', '[1, 2]', '{"other": 1}'):
        _put(db, admin.CHECK_KEY, value)
        assert admin.last_check(db) is None
    _put(db, admin.CHECK_KEY, json.dumps({'integrity_check': ['ok']}))
    assert admin.last_check(db) == {'integrity_check': ['ok']}


def test_stored_pair_gives_none_for_each_absent_key_and_the_text_for_each_stored_one(db):
    assert admin._stored_pair(db, ['a', 'b']) == {'a': None, 'b': None}
    _put(db, 'a', 'x')
    _put(db, 'b', '')
    assert admin._stored_pair(db, ['a', 'b', 'c']) == {'a': 'x', 'b': '', 'c': None}
