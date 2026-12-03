"""#1022 own import: every zip refusal with its message, and the undo guard per kind of row. Invented data."""
from contextlib import closing
import io
import json
import os
import zipfile

import pytest

from brickwork.core import errors, own_export, own_import
from brickwork.core.connect import connect
from tests.app4 import coll, make_pair, pair, world  # noqa: F401

NOT_EXPORT = 'This is not a Brick Work export file'


def _manifest(**over):
    manifest = {'format': own_export.FORMAT, 'format_version': 1, 'sections': ['places']}
    manifest.update(over)
    return manifest


def _zip(members, compression=zipfile.ZIP_DEFLATED):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=compression) as zf:
        for name, data in members.items():
            zf.writestr(name, json.dumps(data) if isinstance(data, dict) else data)
    return buf.getvalue()


def _refused(content, message):
    with pytest.raises(errors.ValidationFailed) as caught:
        own_import.read_zip(content)
    assert str(caught.value) == message


def test_read_zip_reads_a_small_valid_file():
    content = _zip({'manifest.json': _manifest(), 'data/place.jsonl': b'{"id": "p1"}\n\n{"id": "p2"}\n'})
    parsed = own_import.read_zip(content)
    assert parsed == {'manifest': _manifest(), 'tables': {'place': [{'id': 'p1'}, {'id': 'p2'}]}}


def test_read_zip_refuses_with_its_message_in_today_order(monkeypatch):
    manifest = _manifest()
    _refused('text', NOT_EXPORT)
    _refused(b'not a zip', NOT_EXPORT)
    monkeypatch.setattr(own_import, 'MAX_ZIP_BYTES', 10)
    _refused(_zip({'manifest.json': manifest}), 'Export file is larger than 50 MB')
    monkeypatch.undo()

    _refused(_zip({f'x{i}': b'' for i in range(own_import.MAX_MEMBERS + 1)}), 'Export file has too many members')
    for name in ('extra.txt', '/data/place.jsonl', 'data\\place.jsonl', '../manifest.json', 'data/../manifest.json'):
        _refused(_zip({name: b'x', 'manifest.json': manifest}), 'Unexpected file in export archive: ' + name)
    _refused(_zip({'data/place.jsonl': b'{}\n'}), NOT_EXPORT)

    _refused(_zip({'data/place.jsonl': b'0' * 100_000, 'manifest.json': manifest}), 'Export file compression ratio is too high')
    monkeypatch.setattr(own_import, 'MAX_UNCOMPRESSED_BYTES', 1000)
    big = {'data/place.jsonl': os.urandom(600), 'data/flag.jsonl': os.urandom(600), 'manifest.json': manifest}
    _refused(_zip(big, zipfile.ZIP_STORED), 'Export file is larger than 250 MB uncompressed')
    monkeypatch.undo()
    # the name check is before the size checks, and the ratio check of a member before the next member's name
    _refused(_zip({'data/place.jsonl': b'0' * 100_000, 'extra.txt': b'x', 'manifest.json': manifest}),
             'Export file compression ratio is too high')


def test_read_zip_refuses_a_manifest_that_is_not_one():
    for raw in (b'\xff\xfe', b'{not json', b'[]', b'"text"'):
        _refused(_zip({'manifest.json': raw}), NOT_EXPORT)
    _refused(_zip({'manifest.json': _manifest(format='other')}), NOT_EXPORT)
    for version in ('1', True, 0, -1, 1.5, None):
        _refused(_zip({'manifest.json': _manifest(format_version=version)}), NOT_EXPORT)
    _refused(_zip({'manifest.json': _manifest(format_version=own_export.FORMAT_VERSION + 1)}),
             'This file is from a newer Brick Work · update first')
    for sections in ('places', [], ['bogus'], ['places', 'bogus'], [1], None):
        _refused(_zip({'manifest.json': _manifest(sections=sections)}), 'Export manifest has unknown sections')
    missing = _manifest()
    del missing['sections']
    _refused(_zip({'manifest.json': missing}), 'Export manifest has unknown sections')


def test_read_zip_refuses_a_data_member_that_is_not_text_rows():
    manifest = _manifest()
    _refused(_zip({'manifest.json': manifest, 'data/place.jsonl': b'\xff\n'}), 'data/place.jsonl: not valid UTF-8')
    _refused(_zip({'manifest.json': manifest, 'data/place.jsonl': b'{}\n\n{oops\n'}), 'data/place.jsonl line 3: not a JSON object')
    _refused(_zip({'manifest.json': manifest, 'data/place.jsonl': b'{}\n"text"\n'}), 'data/place.jsonl line 2: not a JSON object')
    # a bad manifest is named before a bad data member, and the data members go in the order of the zip
    _refused(_zip({'data/place.jsonl': b'\xff\n', 'manifest.json': _manifest(sections=[])}), 'Export manifest has unknown sections')
    _refused(_zip({'data/place.jsonl': b'{oops\n', 'data/flag.jsonl': b'\xff\n', 'manifest.json': manifest}),
             'data/place.jsonl line 1: not a JSON object')


def _fresh_db(tmp_path):
    empty_dir = tmp_path / 'empty'
    empty_dir.mkdir()
    return make_pair(empty_dir, rich=True)


def _insert_work_record(db, kind, copy_id, item_id):
    db.commit()
    db.execute('PRAGMA foreign_keys=OFF')
    if kind == 'part_check':
        db.execute("INSERT INTO main.part_check(copy_id, session_id, order_mode, session_json, started_at, updated_at) "
                   "VALUES(?, 's', 'inventory', '{}', '2026-10-26T12:00:00Z', '2026-10-26T12:00:00Z')", (copy_id,))
    elif kind == 'stock_transfer':
        db.execute("INSERT INTO main.stock_transfer(at, kind, stock_id, copy_id, item_id, quantity, source_snapshot, event_id) "
                   "VALUES('2026-10-26T12:00:00Z', 'part', 'nobody', ?, ?, 1, '{}', 1)", (copy_id, item_id))
    elif kind == 'photo':
        db.execute("INSERT INTO main.photo(id, item_id, copy_id, local_path, created_at) "
                   "VALUES('ph', ?, ?, 'data/images/own/ph.jpg', '2026-10-26T12:00:00Z')", (item_id, copy_id))
    else:
        db.execute("INSERT INTO main.allocation(confirm_id, order_id, line_id, qty, state, target_kind, kind, copy_id, item_id, created_at) "
                   "VALUES('c', 1, 1, 1, 'applied', 'copy', 'box', ?, ?, '2026-10-26T12:00:00Z')", (copy_id, item_id))
    db.commit()
    db.execute('PRAGMA foreign_keys=ON')


def _applied_receipt(coll, tmp_path):
    content = own_export.build(coll.db)['content']
    db = connect(_fresh_db(tmp_path))
    applied = own_import.apply(db, own_import.plan(db, content)['id'], queue=False)
    row = db.execute('SELECT new_value FROM main.event WHERE id=?', (applied['event_id'],)).fetchone()
    return db, json.loads(row[0])


def _guard_refuses(db, receipt):
    with pytest.raises(ValueError) as caught:
        own_import._check_undo_guards(db, receipt)
    assert str(caught.value) == own_import.CHANGED_ERROR


def test_undo_guard_passes_a_receipt_nothing_changed_since(coll, world, tmp_path):
    db, receipt = _applied_receipt(coll, tmp_path)
    with closing(db):
        assert len(receipt['wishes']) == 2 and len(receipt['stock']) == 4 and len(receipt['copies']) == 3
        assert receipt['rows']['storage'] and receipt['rows']['place'] and receipt['rows']['lot']
        assert own_import._check_undo_guards(db, receipt) is None


@pytest.mark.parametrize('kind', ['wish', 'stock'])
def test_undo_guard_refuses_a_changed_wish_or_stock_row(coll, world, tmp_path, kind):
    db, receipt = _applied_receipt(coll, tmp_path)
    with closing(db):
        entry = receipt['wishes' if kind == 'wish' else 'stock'][0]
        db.execute(f"UPDATE main.{kind} SET note='Edited later' WHERE id=?", (entry['id'],))
        db.commit()
        _guard_refuses(db, receipt)


def test_undo_guard_refuses_a_stock_row_with_dependents_or_a_changed_part_digest(coll, world, tmp_path):
    db, receipt = _applied_receipt(coll, tmp_path)
    with closing(db):
        created = next(c for c in receipt['stock'] if c['created'])
        receipt['stock'] = [created]
        own_import._check_undo_guards(db, receipt)
        receipt['stock'][0]['parts'] = 'not the digest'
        _guard_refuses(db, receipt)
        del receipt['stock'][0]['parts']
        db.commit()
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute("INSERT INTO main.stock_transfer(at, kind, stock_id, item_id, quantity, source_snapshot, event_id) "
                   "VALUES('2026-10-26T12:00:00Z', 'part', ?, ?, 1, '{}', 1)", (created['id'], created['after']['item_id']))
        db.commit()
        _guard_refuses(db, receipt)


@pytest.mark.parametrize('kind', ['part_check', 'stock_transfer', 'photo', 'allocation'])
def test_undo_guard_refuses_a_copy_with_later_work_on_it(coll, world, tmp_path, kind):
    db, receipt = _applied_receipt(coll, tmp_path)
    with closing(db):
        copy_id = receipt['copies'][0]
        item_id = receipt['guards'][copy_id]['row']['item_id']
        _insert_work_record(db, kind, copy_id, item_id)
        _guard_refuses(db, receipt)
        db.execute('UPDATE main.copy SET archived_at=? WHERE id=?', ('2026-10-27T12:00:00Z', copy_id))
        db.commit()
        receipt['copies'] = [copy_id]
        assert own_import._check_undo_guards(db, receipt) is None   # an archived copy is not compared


def test_undo_guard_refuses_a_changed_copy_line_flag_or_gone_copy(coll, world, tmp_path):
    db, receipt = _applied_receipt(coll, tmp_path)
    with closing(db):
        copy_id = receipt['copies'][0]
        receipt['guards'][copy_id]['lines'] = 'other lines'
        _guard_refuses(db, receipt)
        receipt['guards'][copy_id]['lines'] = own_import.shared.line_digest(db, copy_id)
        receipt['guards'][copy_id]['flags'] = ['other flag']
        _guard_refuses(db, receipt)
        receipt['copies'] = ['no-such-copy']
        receipt['guards']['no-such-copy'] = receipt['guards'][copy_id]
        _guard_refuses(db, receipt)


def test_undo_guard_for_a_plain_row_compares_an_archived_one_without_its_stamps(coll, world, tmp_path):
    db, receipt = _applied_receipt(coll, tmp_path)
    with closing(db):
        recorded = receipt['rows']['storage'][0]
        db.execute('UPDATE main.storage SET archived_at=? WHERE id=?', ('2026-10-27T12:00:00Z', recorded['id']))
        db.commit()
        assert own_import._check_undo_guards(db, receipt) is None
        db.execute("UPDATE main.storage SET name='Renamed' WHERE id=?", (recorded['id'],))
        db.commit()
        _guard_refuses(db, receipt)
        db.execute('UPDATE main.storage SET name=?, archived_at=NULL WHERE id=?', (recorded['name'], recorded['id']))
        db.commit()
        assert own_import._check_undo_guards(db, receipt) is None
        db.execute("UPDATE main.place SET name='Renamed' WHERE id=?", (receipt['rows']['place'][0]['id'],))
        db.commit()
        _guard_refuses(db, receipt)
        receipt['rows']['place'][0]['id'] = 'no-such-place'
        _guard_refuses(db, receipt)


def test_a_member_name_is_checked_before_its_own_size():
    _refused(_zip({'extra.txt': b'0' * 100_000, 'manifest.json': _manifest()}), 'Unexpected file in export archive: extra.txt')


class _Forged:
    """A zip whose members hand back other bytes than their headers declare, or fail to read."""
    def __init__(self, data):
        self.data = data

    def open(self, info):
        if isinstance(self.data, BaseException):
            raise self.data
        return io.BytesIO(self.data[info.filename])


def test_reading_a_member_is_capped_at_its_declared_size():
    small, empty = zipfile.ZipInfo('data/place.jsonl'), zipfile.ZipInfo('data/flag.jsonl')
    small.file_size, empty.file_size = 3, 0
    assert own_import._read_members(_Forged({'data/place.jsonl': b'abc'}), [small]) == {'data/place.jsonl': b'abc'}
    for info, data in ((small, b'abcd'), (empty, b'x')):
        with pytest.raises(errors.ValidationFailed) as caught:
            own_import._read_members(_Forged({info.filename: data}), [info])
        assert str(caught.value) == 'Export file exceeds uncompressed size limit'
    for failure in (zipfile.BadZipFile('bad'), OSError('io'), EOFError(), RuntimeError('encrypted')):
        with pytest.raises(errors.ValidationFailed) as caught:
            own_import._read_members(_Forged(failure), [small])
        assert str(caught.value) == NOT_EXPORT
