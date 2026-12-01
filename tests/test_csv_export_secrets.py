"""CSV exports refuse stored source keys outside notes (#846)."""
from cryptography.fernet import Fernet
from decimal import Decimal
import pytest

from brickwork.core import collection_export, csv_safe, errors, keys, list_exports, order_exports, secrets, wishlists
from brickwork.core.known_secrets import known_secrets
from tests.api2 import call, v2  # noqa: F401 (fixtures)
from tests.app4 import app4, client, coll, pair  # noqa: F401 (fixtures)

KEY = ''.join(['BW-846-', 'REBRICK-', 'KEY-3f8a21'])


@pytest.fixture(autouse=True)
def isolated_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv('BW_DB_PATH', str(tmp_path / 'brickwork.db'))
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    secrets.forget()
    yield
    secrets.forget()


def _store(coll):
    """Save the key so only the database knows it, like a fresh process."""
    keys.save(coll.db, 'rebrickable', {'key': KEY})
    coll.db.commit()
    secrets.forget()
    assert not secrets.REMEMBERED


def _wish(coll, **fields):
    """A wish for a set (a part wish also needs a colour id)."""
    return coll.add_wish(coll.item('sets', '2070-1'), **fields)


def test_collection_csv_refuses_key_in_storage_name(coll):
    _store(coll)
    storage = coll.storage(KEY)
    coll.add_copy('2070-1', storage=storage)
    with pytest.raises(errors.Conflict, match='Export contains credential material'):
        collection_export.to_csv(coll.db, 'set')


def test_collection_csv_masks_key_in_note(coll):
    _store(coll)
    coll.add_copy('2070-1', note=KEY)
    result = collection_export.to_csv(coll.db, 'set')
    assert result['rows'] == 1
    assert KEY not in result['content']
    assert '[set]' in result['content']


def test_collection_csv_refuses_key_in_unidentified_item_name(coll):
    _store(coll)
    item = coll.local('part', KEY)                              # a local item with no catalogue number
    coll.add_stock('part', item, colour=coll.colour('4'), quantity=1)
    with pytest.raises(errors.Conflict) as caught:
        collection_export.to_csv(coll.db, 'part')
    assert 'Item number' in str(caught.value) and KEY not in str(caught.value)


def test_csv_safe_refuses_key_in_name_cell(coll):
    """A refused Name cell alone is enough: the check is by column, not by the rest of the row."""
    _store(coll)
    name = collection_export.OWN_COLUMNS.index('Name')
    cells = [''] * len(collection_export.OWN_COLUMNS)
    cells[name] = KEY
    with pytest.raises(errors.Conflict, match='Export contains credential material in Name'):
        csv_safe.checked(cells, collection_export.OWN_COLUMNS, known_secrets(coll.db), refuse=(name,))


def test_wishlist_csv_refuses_key_in_list_name(coll):
    _store(coll)
    _wish(coll)
    coll.sql("UPDATE wishlist SET name=? WHERE id='default'", (KEY,))
    rows = list_exports.wishlist(coll.db)
    with pytest.raises(errors.Conflict, match='Export contains credential material'):
        list_exports.to_csv('wishlist', rows, secrets=known_secrets(coll.db))


def test_wishlist_csv_masks_key_in_note(coll):
    _store(coll)
    _wish(coll, note=KEY)
    rows = list_exports.wishlist(coll.db)
    text = list_exports.to_csv('wishlist', rows, secrets=known_secrets(coll.db))
    assert KEY not in text
    assert '[set]' in text


def test_wishlist_xml_masks_key_in_note(coll):
    _store(coll)
    _wish(coll, note=KEY)
    result = wishlists.export(coll.db, format='bricklink')
    assert KEY not in result['content']
    assert '[set]' in result['content']


def test_missing_csv_refuses_key_in_name(coll):
    _store(coll)
    row = dict(item_type='P', item_no='3001', name=KEY, colour='Red', color_id=4,
               condition='new', quantity=1, unresolved=True)
    with pytest.raises(errors.Conflict, match='Export contains credential material in Name'):
        list_exports.to_csv('missing', [row], secrets=known_secrets(coll.db))


def test_confirmed_link_does_not_make_user_name_catalogue_text(coll, monkeypatch):
    _store(coll)
    item = coll.local('part', KEY)                              # no born catalogue number
    coll.link(item, '3001', kind='P', colour=coll.colour('4'), provider='bricklink', status='matched')
    coll.add_stock('part', item, colour=coll.colour('4'), quantity=1)
    with pytest.raises(errors.Conflict) as caught:
        collection_export.to_csv(coll.db, 'part')
    assert ('Item number' in str(caught.value) or 'Name' in str(caught.value)) and KEY not in str(caught.value)
    monkeypatch.setattr(list_exports.gaps, 'copy_gaps',
                        lambda db, copy_ids: [dict(item_id=item, color_id=coll.colour('4'), condition='new', quantity=1)])
    rows = list_exports.missing(coll.db, [1])
    assert rows[0]['user_named'] is True
    with pytest.raises(errors.Conflict, match='Export contains credential material in Name'):
        list_exports.to_csv('missing', rows, secrets=known_secrets(coll.db))


def _saved_order_line(coll, item_id, color_id):
    import re
    stamp = '2026-01-01T00:00:00Z'

    def insert(table, **values):
        cols = coll.db.execute(f'PRAGMA main.table_info("{table}")').fetchall()
        ddl_row = coll.db.execute("SELECT sql FROM main.sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        ddl = ddl_row[0] if ddl_row and ddl_row[0] else ''
        known = {c[1]: c for c in cols}
        row = {k: v for k, v in values.items() if k in known}
        pk_text = None
        for _, name, ctype, notnull, dflt, pk in cols:
            if pk and 'INT' not in (ctype or '').upper() and name not in row:
                pk_text = name
                row[name] = '1'
            elif name not in row and notnull and dflt is None and not pk:
                enum = re.search(rf'["\']?\b{re.escape(name)}\b["\']?\s+IN\s*\(\s*\'([^\']+)\'', ddl, re.IGNORECASE)
                if enum:
                    row[name] = enum.group(1)
                elif name.endswith('_at') or 'date' in name:
                    row[name] = stamp
                elif 'INT' in (ctype or '').upper() or 'REAL' in (ctype or '').upper() or 'NUM' in (ctype or '').upper():
                    row[name] = 1 if re.search(rf'\b{re.escape(name)}\s*>\s*0\b', ddl) else 0
                else:
                    row[name] = ''
        cur = coll.sql(f'INSERT INTO {table}({",".join(row)}) VALUES({",".join("?" * len(row))})', tuple(row.values()))
        return row[pk_text] if pk_text else cur.lastrowid

    order_id = insert('purchase_order', date_ordered='2026-01-01', store='', seller='', status='saved',
                      cost='1.00', currency='EUR', created_at=stamp, updated_at=stamp)
    doc_id = insert('order_document', order_id=order_id, phase='saved', source='xml', digest='syn-1',
                    created_at=stamp, updated_at=stamp, saved_at=stamp)
    insert('order_line', order_id=order_id, document_id=doc_id, line_no=1, item_id=item_id, color_id=color_id,
           raw_item_type='P', raw_item_no='3001', raw_color_id='5', condition='new', qty=1,
           unit_price='1.00', line_total='1.00', currency='EUR', created_at=stamp, updated_at=stamp)


def test_order_csv_refuses_key_in_linked_born_less_item(coll):
    _store(coll)
    colour = coll.colour('4')
    item = coll.local('part', KEY)                              # born-less item, no catalogue number
    coll.link(item, '3001', kind='P', colour=colour, provider='bricklink', status='matched')
    _saved_order_line(coll, item, colour)
    rows = order_exports.rows(coll.db, 'lines')
    assert len(rows) == 1
    assert rows[0]['user_named'] is True
    assert rows[0]['item_no'] == '3001'
    with pytest.raises(errors.Conflict) as caught:
        order_exports.to_csv('lines', rows, secrets=known_secrets(coll.db))
    assert ('Name' in str(caught.value) or 'Item number' in str(caught.value)) and KEY not in str(caught.value)


def test_missing_csv_allows_login_password_in_catalogue_name(coll, monkeypatch):
    value = ''.join(['bw-846-', 'login-', 'pass'])
    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', value)
    secrets.forget()
    row = dict(item_type='P', item_no='3001', name=value, colour='Red', color_id=4,
               condition='new', quantity=1, unresolved=False)
    text = list_exports.to_csv('missing', [row], secrets=known_secrets(coll.db))
    assert value in text


def test_picker_csv_refuses_key_in_storage(coll):
    _store(coll)
    row = dict(rank=1, item_type='P', item_no='3001', name='Brick', colour='Red',
               color_id=4, quantity=1, sets='1000-1', storage=KEY, unresolved=False)
    with pytest.raises(errors.Conflict, match='Export contains credential material in Storage'):
        list_exports.to_csv('picker', [row], secrets=known_secrets(coll.db))


def test_picker_csv_refuses_key_in_unresolved_name(coll):
    _store(coll)
    row = dict(rank=1, item_type='P', item_no='3001', name=KEY, colour='Red',
               color_id=4, quantity=1, sets='1000-1', storage='', unresolved=True)
    with pytest.raises(errors.Conflict, match='Export contains credential material in Name'):
        list_exports.to_csv('picker', [row], secrets=known_secrets(coll.db))


def test_order_csv_refuses_key_in_seller(coll):
    _store(coll)
    lines = [dict(label='O-1', date='2026-01-01', store='', seller=KEY, item_type='P', item_no='3001',
                  name='Brick', colour=None, color_key=None, condition='new', qty=1,
                  unit_price='1.00', line_total='1.00', currency='EUR')]
    summary = [dict(label='O-1', date='2026-01-01', store='', seller=KEY, status='saved', lines=1, items=1,
                    new=Decimal('1.00'), used=Decimal('0'), other=None, grand=Decimal('1.00'), currency='EUR')]
    for kind, rows in (('lines', lines), ('summary', summary)):
        with pytest.raises(errors.Conflict) as caught:
            order_exports.to_csv(kind, rows, secrets=known_secrets(coll.db))
        assert 'Seller' in str(caught.value) and KEY not in str(caught.value)


def test_order_csv_refuses_key_in_user_named_item_name(coll):
    _store(coll)
    linked = dict(label='O-1', date='2026-01-01', store='', seller='', item_type='P', item_no='3001',
                  name=KEY, colour=None, color_key=None, condition='new', qty=1,
                  unit_price='1.00', line_total='1.00', currency='EUR', user_named=True)
    fallback = dict(label='O-1', date='2026-01-01', store='', seller='', item_type='P', item_no='',
                    name=KEY, colour=None, color_key=None, condition='new', qty=1,
                    unit_price='1.00', line_total='1.00', currency='EUR')
    for row in (linked, fallback):
        with pytest.raises(errors.Conflict) as caught:
            order_exports.to_csv('lines', [row], secrets=known_secrets(coll.db))
        assert ('Name' in str(caught.value) or 'Item number' in str(caught.value)) and KEY not in str(caught.value)


def test_web_orders_csv_returns_conflict(client, coll, monkeypatch):
    _store(coll)
    lines = [dict(label='O-1', date='2026-01-01', store='', seller=KEY, item_type='P', item_no='3001',
                  name='Brick', colour=None, color_key=None, condition='new', qty=1,
                  unit_price='1.00', line_total='1.00', currency='EUR')]
    monkeypatch.setattr(order_exports, 'rows', lambda *args, **kwargs: lines)
    got = client.get('/workbench/orders/export.csv?kind=lines')
    assert got.status_code == 409
    assert KEY not in got.get_data(as_text=True)


def test_api_collection_export_returns_conflict(v2, coll):
    _store(coll)
    storage = coll.storage(KEY)
    coll.add_copy('2070-1', storage=storage)
    got = call(v2, '/export/collection.csv?kind=set')
    assert got.status_code == 409
    assert KEY.encode() not in got.data


def test_web_wishlist_csv_returns_conflict(client, coll):
    _store(coll)
    _wish(coll)
    coll.sql("UPDATE wishlist SET name=? WHERE id='default'", (KEY,))
    got = client.get('/lists/wishlist.csv')
    assert got.status_code == 409
    assert 'Export contains credential material' in got.get_data(as_text=True)
