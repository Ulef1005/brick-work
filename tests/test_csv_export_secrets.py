"""CSV exports refuse stored source keys outside notes (#846)."""
from cryptography.fernet import Fernet
import pytest

from brickwork.core import collection_export, errors, keys, list_exports, secrets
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


def test_missing_csv_refuses_key_in_name(coll):
    _store(coll)
    row = dict(item_type='P', item_no='3001', name=KEY, colour='Red', color_id=4,
               condition='new', quantity=1, unresolved=False)
    with pytest.raises(errors.Conflict, match='Export contains credential material'):
        list_exports.to_csv('missing', [row], secrets=known_secrets(coll.db))


def test_picker_csv_refuses_key_in_storage(coll):
    _store(coll)
    row = dict(rank=1, item_type='P', item_no='3001', name='Brick', colour='Red',
               color_id=4, quantity=1, sets='1000-1', storage=KEY)
    with pytest.raises(errors.Conflict, match='Export contains credential material'):
        list_exports.to_csv('picker', [row], secrets=known_secrets(coll.db))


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
    assert got.status_code == 400
    assert 'Export contains credential material' in got.get_data(as_text=True)
