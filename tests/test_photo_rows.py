"""The row and the file an own photo leaves, pinned for the three ways one is kept: `part_inventory.keep_photo` on a stock row and on a
copy, and `collection.photo`. A failing INSERT leaves no file behind. Invented data."""
from io import BytesIO
import sqlite3

from PIL import Image
import pytest

from brickwork.core import collection, part_inventory
from brickwork.core.transaction import transaction
from tests.app4 import app4, client, coll, pair, world  # noqa: F401 (fixtures)


def png(size=(4, 3)):
    out = BytesIO()
    Image.new('RGB', size, 'white').save(out, 'PNG')
    return out.getvalue()


def own_files(root):
    return sorted(p.name for p in (root / 'data/images/own').glob('*')) if (root / 'data/images/own').is_dir() else []


def check(db, root, photo_id, **expected):
    row = dict(db.execute('SELECT * FROM photo WHERE id=?', (photo_id,)).fetchone())
    assert not photo_id.isdigit() and row['local_path'] == f'data/images/own/{photo_id}.jpg'
    assert (row['width'], row['height'], row['taken_at'], row['archived_at']) == (4, 3, None, None)
    assert isinstance(row['created_at'], str) and row['created_at']
    assert {k: row[k] for k in expected} == expected
    with Image.open(root / row['local_path']) as image:
        assert (image.format, image.mode, image.size) == ('JPEG', 'RGB', (4, 3))


def test_keep_photo_writes_the_row_and_the_file_for_a_stock_row_and_for_a_copy(world, coll, pair):
    db, root, w = coll.db, pair.parent, world
    with transaction(db):
        on_stock = part_inventory.keep_photo(db, root, w.brick, w.red, png(), stock_id=w.stock_brick)
        on_copy = part_inventory.keep_photo(db, root, w.keep, None, png(), copy_id=w.copy_a)
    check(db, root, on_stock, item_id=w.brick, color_id=w.red, stock_id=w.stock_brick, copy_id=None, caption=None)
    check(db, root, on_copy, item_id=w.keep, color_id=None, stock_id=None, copy_id=w.copy_a, caption=None)
    assert own_files(root) == sorted([on_stock + '.jpg', on_copy + '.jpg'])


def test_collection_photo_writes_the_row_with_its_caption_or_none(world, coll, pair):
    db, root, w = coll.db, pair.parent, world
    collection.photo(db, root, 'copy', w.copy_a, png(), 'At home')
    collection.photo(db, root, 'stock', w.stock_brick, png(), '')
    rows = {r['caption']: r['id'] for r in db.execute('SELECT id,caption FROM photo')}
    assert set(rows) == {'At home', None}
    check(db, root, rows['At home'], item_id=w.keep, color_id=None, copy_id=w.copy_a, stock_id=None)
    stock = dict(db.execute('SELECT item_id,color_id FROM stock WHERE id=?', (w.stock_brick,)).fetchone())
    check(db, root, rows[None], item_id=stock['item_id'], color_id=stock['color_id'], copy_id=None, stock_id=w.stock_brick)
    assert len(own_files(root)) == 2


def test_a_failing_insert_leaves_no_file(world, coll, pair):
    db, root, w = coll.db, pair.parent, world
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(db):
            part_inventory.keep_photo(db, root, None, None, png(), stock_id=w.stock_brick)        # no item: the row is refused
    assert own_files(root) == []
    with pytest.raises(sqlite3.IntegrityError):
        collection.photo(db, root, 'copy', w.copy_a, png(), b'not text')                           # a STRICT text column takes no bytes
    assert own_files(root) == [] and db.execute('SELECT count(*) FROM photo').fetchone()[0] == 0
