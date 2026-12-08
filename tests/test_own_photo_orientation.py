"""Own photos with an EXIF orientation tag (6, 8, 3) are turned upright before saving so the stored JPEG and the `photo` row hold the
upright dimensions, while a photo without an orientation tag is left unchanged. Invented data."""
from io import BytesIO

from PIL import Image
import pytest

from brickwork.core import collection, part_inventory, thumbnails
from brickwork.core.transaction import transaction
from tests.app4 import app4, client, coll, pair, world  # noqa: F401 (fixtures)
from tests.web_fixtures import logged_in

ORIENTATIONS = [
    (6, (100, 200), (75, 50)),
    (8, (100, 200), (25, 150)),
    (3, (200, 100), (150, 75)),
    (None, (200, 100), (50, 25)),
]


def jpeg(orientation=None):
    image = Image.new('RGB', (200, 100), 'white')
    image.paste((255, 0, 0), (0, 0, 100, 50))
    out = BytesIO()
    if orientation is None:
        image.save(out, 'JPEG', quality=95)
    else:
        exif = Image.Exif()
        exif[0x0112] = orientation
        image.save(out, 'JPEG', quality=95, exif=exif.tobytes())
    return out.getvalue()


def check_stored(db, root, photo_id, expected_size, red_at):
    row = dict(db.execute('SELECT * FROM photo WHERE id=?', (photo_id,)).fetchone())
    assert (row['width'], row['height']) == expected_size
    w, h = expected_size
    centers = [(w // 4, h // 4), (3 * w // 4, h // 4), (w // 4, 3 * h // 4), (3 * w // 4, 3 * h // 4)]
    with Image.open(root / row['local_path']) as stored:
        assert (stored.format, stored.mode, stored.size) == ('JPEG', 'RGB', expected_size)
        assert stored.getexif().get(0x0112) is None
        r, g, b = stored.getpixel(red_at)
        assert r > 200 and g < 50 and b < 50
        for point in centers:
            if point != red_at:
                assert min(stored.getpixel(point)) > 200


@pytest.mark.parametrize('orientation, expected_size, red_at', ORIENTATIONS)
def test_collection_photo_turns_upright(world, coll, pair, orientation, expected_size, red_at):
    db, root, w = coll.db, pair.parent, world
    collection.photo(db, root, 'copy', w.copy_a, jpeg(orientation), '')
    photo_id = db.execute('SELECT id FROM photo WHERE copy_id=?', (w.copy_a,)).fetchone()[0]
    check_stored(db, root, photo_id, expected_size, red_at)


@pytest.mark.parametrize('orientation, expected_size, red_at', ORIENTATIONS)
def test_keep_photo_turns_upright(world, coll, pair, orientation, expected_size, red_at):
    db, root, w = coll.db, pair.parent, world
    with transaction(db):
        photo_id = part_inventory.keep_photo(db, root, w.brick, w.red, jpeg(orientation), stock_id=w.stock_brick)
    check_stored(db, root, photo_id, expected_size, red_at)


@pytest.fixture(autouse=True)
def _clean_thumbnails():
    thumbnails._pending.clear()
    thumbnails._skipped.clear()
    yield
    thumbnails._pending.clear()


def _save_own_photo(db, root, copy_id):
    image = Image.new('RGB', (900, 600), 'white')
    image.paste((255, 0, 0), (0, 0, 450, 300))
    out = BytesIO()
    image.save(out, 'JPEG', quality=95)
    collection.photo(db, root, 'copy', copy_id, out.getvalue(), '')
    row = db.execute('SELECT id, local_path FROM photo WHERE copy_id=?', (copy_id,)).fetchone()
    return row['id'], root / row['local_path']


def test_own_photo_thumbnail_is_generated_and_served(app4, world, coll, pair, monkeypatch):
    db, root = coll.db, pair.parent
    photo_id, original = _save_own_photo(db, root, world.copy_a)
    client = logged_in(app4)
    jobs = []
    monkeypatch.setattr(thumbnails, '_spawn', jobs.append)

    first = client.get(f'/manage/images/{photo_id}?w=320')
    assert first.status_code == 200
    assert first.data == original.read_bytes()
    assert first.cache_control.max_age == 0          # the full photo must not stay cached under the preview's address
    assert len(jobs) == 1

    jobs[0]()
    cached = thumbnails.thumbnail_path(root, photo_id, 320, original)
    assert cached.is_file()
    assert cached.name.startswith(f'own-{photo_id}-320-')
    assert cached.stat().st_size < original.stat().st_size

    second = client.get(f'/manage/images/{photo_id}?w=320')
    assert second.status_code == 200
    assert second.mimetype in ('image/webp', 'image/jpeg')
    assert second.data == cached.read_bytes()
    assert Image.open(BytesIO(second.data)).size == (320, 213)


def test_archived_own_photo_is_404_even_when_cached(app4, world, coll, pair):
    db, root = coll.db, pair.parent
    photo_id, original = _save_own_photo(db, root, world.copy_a)
    cached, mimetype = thumbnails.get(root, photo_id, 320, original)
    assert mimetype is not None and cached.is_file()

    with transaction(db):
        db.execute("UPDATE photo SET archived_at='2099-01-01' WHERE id=?", (photo_id,))

    client = logged_in(app4)
    assert client.get(f'/manage/images/{photo_id}?w=320').status_code == 404
    assert client.get(f'/manage/images/{photo_id}').status_code == 404


def test_own_photo_bad_width_and_without_width(app4, world, coll, pair):
    db, root = coll.db, pair.parent
    photo_id, original = _save_own_photo(db, root, world.copy_a)
    client = logged_in(app4)

    assert client.get(f'/manage/images/{photo_id}?w=100').status_code == 400
    assert client.get(f'/manage/images/{photo_id}?w=abc').status_code == 400

    full = client.get(f'/manage/images/{photo_id}')
    assert full.status_code == 200
    assert full.data == original.read_bytes()


def test_a_photo_with_a_damaged_orientation_note_is_still_stored(monkeypatch):
    from io import BytesIO

    from PIL import Image, ImageOps

    from brickwork.core import collection

    def broken(image):
        raise SyntaxError('damaged note')

    monkeypatch.setattr(ImageOps, 'exif_transpose', broken)
    content = BytesIO()
    Image.new('RGB', (20, 10), 'red').save(content, 'JPEG')
    assert collection.decoded_photo(content.getvalue()).size == (20, 10)
