"""Characterisation of the small sync-page readers: stored timestamps, event ids and the site of a receipt."""
from datetime import datetime, timezone
import json
import sqlite3

import pytest

from brickwork.web import views  # noqa: F401  (loads the web app first; sync_views alone is circular)
from brickwork.web import sync_common, sync_site, sync_views, token_rows


@pytest.fixture
def db():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.execute('CREATE TABLE event (id INTEGER PRIMARY KEY, entity_kind TEXT, entity_id TEXT, field TEXT, new_value TEXT, at TEXT)')
    conn.execute('CREATE TABLE event_undo (event_id INTEGER)')
    yield conn
    conn.close()


def put(db, field, value, entity_id='x', identifier=None):
    db.execute('INSERT INTO event (id, entity_kind, entity_id, field, new_value, at) VALUES (?, ?, ?, ?, ?, ?)',
               (identifier, 'sync', entity_id, field, value if value is None or isinstance(value, str) else json.dumps(value), '2026-10-14T21:10:00Z'))
    return db.execute('SELECT last_insert_rowid()').fetchone()[0]


def test_the_stamp_readers_take_z_offset_naive_and_garbage():
    assert sync_views.stamp('2026-10-14T21:10:33Z') == '14 Oct · 21:10'
    assert sync_views.stamp('2026-10-14T21:10:33+02:00') == '14 Oct · 21:10'
    assert sync_views.stamp('2026-10-14T21:10:33') == '14 Oct · 21:10'
    assert sync_views.stamp('garbage') == 'Not recorded'
    assert sync_common._day('2026-10-04T21:10:33Z') == '4 Oct'
    assert sync_common._day('2026-10-14T23:10:33+02:00') == '14 Oct'
    assert sync_common._day('garbage') is None
    assert sync_common._day(None) is None


def test_the_last_sync_compares_instants_with_and_without_an_offset():
    pull = dict(at='2026-10-14T20:00:00Z')
    assert sync_views._last_sync(dict(last_pull=pull, last_send=dict(at='2026-10-14T21:00:00+02:00'))) == '14 Oct · 20:00'
    assert sync_views._last_sync(dict(last_pull=pull, last_send=dict(at='2026-10-14T20:30:00'))) == '14 Oct · 20:30'
    assert sync_views._last_sync(dict(last_pull=dict(at='garbage'), last_send=dict(at='2026-10-14T20:30:00'))) == '14 Oct · 20:30'
    assert sync_views._last_sync(dict(last_pull=None, last_send=None)) == 'Never'


def test_the_key_day_reads_z_offset_naive_and_garbage_stamps():
    assert sync_common._key_checked_day(None, '2026-10-14T21:10:33Z') == '14 Oct'
    assert sync_common._key_checked_day({'saved_at': '2026-10-14T20:00:00+00:00'}, '2026-10-14T21:10:33Z') == '14 Oct'
    assert sync_common._key_checked_day({'saved_at': '2026-10-14T20:00:00'}, '2026-10-14T21:10:33') == '14 Oct'
    assert sync_common._key_checked_day({'saved_at': '2026-10-14T23:30:00+02:00'}, '2026-10-14T21:10:33Z') is None
    assert sync_common._key_checked_day({'saved_at': 'garbage'}, '2026-10-14T21:10:33Z') is None
    assert sync_common._key_checked_day(None, 'garbage') is None


def test_the_undo_window_reads_z_offset_naive_garbage_and_a_missing_stamp():
    now = datetime(2026, 10, 14, 21, 15, tzinfo=timezone.utc)
    assert token_rows.recent(dict(at='2026-10-14T21:10:00Z'), now)
    assert token_rows.recent(dict(at='2026-10-14T23:10:00+02:00'), now)
    assert token_rows.recent(dict(at='2026-10-14T21:10:00'), now)
    assert not token_rows.recent(dict(at='2026-10-14T21:00:00Z'), now)
    assert not token_rows.recent(dict(at='garbage'), now)
    assert not token_rows.recent({}, now)
    assert not token_rows.recent(None, now)
    assert not token_rows.recent([], now)


def test_event_ids_read_ascii_digits_and_keep_zero():
    for text, want in (('12', 12), ('0', 0), ('9' * 18, 10 ** 18 - 1), ('9' * 19, None), ('', None), ('²', None), ('-1', None), ('1.5', None)):
        assert token_rows.event_id(text) == want
        assert sync_views._event_id(text) == want
    assert token_rows.event_id(12) is None
    assert sync_views._event_id(12) == 12
    assert sync_views._event_id(None) is None
    assert sync_views._event_id(0) is None
    assert sync_site._ids(['3', '0', '²', '', '7', '9' * 19]) == [3, 0, 7]


def test_the_site_of_a_receipt_follows_its_field_then_its_payload(db):
    plain = put(db, 'receipt', dict(source='brickset'))
    bare = put(db, 'receipt', {})
    empty = put(db, 'receipt', None)
    parts = put(db, 'parts_receipt', dict(counts={}))
    fields = put(db, 'fields_receipt', dict(counts={}))
    lots = put(db, 'brickowl_lots_receipt', dict(counts={}))
    stock = put(db, 'bricklink_stock_receipt', dict(counts={}))
    other = put(db, 'send', dict(counts={}))
    assert [sync_views._receipt_source(db, i) for i in (plain, bare, empty, parts, fields, lots, stock)] == \
        ['brickset', 'rebrickable', 'rebrickable', 'rebrickable', 'brickset', 'brickowl', 'bricklink']
    assert sync_views._receipt_source(db, other) == ''
    assert [sync_views._receipt_source(db, i) for i in (9999, None, '²', '7' * 19)] == ['', '', '', '']


def test_the_site_of_a_log_row_follows_its_field_with_the_entity_id_as_fallback(db):
    undone = put(db, 'fields_receipt', dict(counts={}))
    rows = {field: dict(field=field, entity_id='x') for field in ('receipt', 'parts_receipt', 'fields_receipt', 'brickowl_lots_receipt', 'undo', 'send', 'run')}
    site = lambda field, value=None: sync_views._row_source(db, rows[field], value)   # noqa: E731
    assert site('receipt', dict(source='brickowl')) == 'brickowl'
    assert site('receipt', {}) == 'rebrickable'                # #1210: a receipt with no site is Rebrickable's here and in `_receipt_source`
    assert site('receipt') == 'rebrickable'
    assert site('parts_receipt') == 'rebrickable'
    assert site('fields_receipt') == 'brickset'
    assert site('brickowl_lots_receipt') == 'brickowl'
    assert site('undo', dict(undoes=undone)) == 'brickset'
    assert site('undo', dict(undoes=9999)) == ''
    assert site('undo') == ''
    assert site('send') == 'x'
    assert site('run') == 'x'


def test_the_log_names_the_site_of_each_row_and_a_receipt_without_one_is_listed_with_no_site(db):
    receipt = put(db, 'receipt', dict(source='rebrickable', counts={}))
    put(db, 'parts_receipt', dict(counts={}))
    put(db, 'fields_receipt', dict(counts={}))
    put(db, 'brickowl_lots_receipt', dict(counts={}))
    put(db, 'undo', dict(undoes=receipt))
    put(db, 'send', dict(counts={}), entity_id='brickset')
    assert [(r['direction'], r['source']) for r in sync_views._log(db)] == [
        ('Sent', 'brickset'), ('Undone', 'rebrickable'), ('Pulled', 'brickowl'), ('Pulled', 'brickset'), ('Pulled', 'rebrickable'), ('Pulled', 'rebrickable')]
    assert [r['direction'] for r in sync_views._log(db, source='rebrickable')] == ['Undone', 'Pulled', 'Pulled']
    put(db, 'receipt', dict(counts={}))
    assert sync_views._log(db)[0]['source'] == 'rebrickable'          # #1210: no KeyError; a receipt with no site is Rebrickable's, as `_receipt_source` reads it
    assert len(sync_views._log(db, source='brickowl')) == 1
