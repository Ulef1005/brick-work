"""#1280: an own photo from Part Spotter or Add's photo mode passes the upload guards `collection.photo` applies. #1281: `collection.save`
refuses a malformed purchase date, wish colour or flags entry in its own words, through the core and through the API. Invented data."""
import base64
import io

from PIL import Image
import pytest

from brickwork.core import collection, part_inventory
from tests.api2 import call, v2  # noqa: F401 (fixtures)
from tests.app4 import app4, client, coll, csrf, pair, read, world  # noqa: F401 (fixtures)
from tests.test_bw_identify import brickognize, guess, review  # noqa: F401 (fixtures)
from tests.test_stickers_filing import piece


def png(size=(24, 24)):
    output = io.BytesIO()
    Image.new('RGB', size, 'white').save(output, format='PNG')
    return output.getvalue()


TRUNCATED = png()[:40]
OVERSIZED = png() + b'\0' * (15 * 1024 * 1024)                     # a readable PNG with trailing bytes past 15 MB


def huge():
    """A PNG whose header says 6000 x 6000 (36 M pixels): refused from the header, before decoding."""
    output = io.BytesIO()
    Image.new('1', (6000, 6000)).save(output, format='PNG')
    return output.getvalue()


REFUSALS = [(OVERSIZED, 'Choose a photo up to 15 MB'), (TRUNCATED, 'Choose a readable photo'), (b'not a picture', 'Choose a readable photo'),
            ('huge', 'Choose a smaller photo')]


# ---------- #1280 ----------

@pytest.mark.parametrize('content,message', REFUSALS, ids=['oversized', 'truncated', 'not-an-image', 'too-many-pixels'])
def test_part_spotter_refuses_what_an_upload_refuses_and_files_nothing(world, coll, content, message):
    content = huge() if content == 'huge' else content
    db = coll.db
    stock_before = db.execute('SELECT count(*), coalesce(sum(quantity),0) FROM stock WHERE archived_at IS NULL').fetchone()[:]
    one = dict(piece(world, 'p1'), photo=base64.b64encode(content).decode())
    with pytest.raises(ValueError) as refused:
        part_inventory.save(db, [one], batch='b-1280', keep_photos=True)
    assert str(refused.value) == message
    assert db.execute('SELECT count(*), coalesce(sum(quantity),0) FROM stock WHERE archived_at IS NULL').fetchone()[:] == stock_before
    assert db.execute('SELECT count(*) FROM photo').fetchone()[0] == 0
    with pytest.raises(ValueError, match=f'^{message}$'):                            # the same words as an upload on the item page
        collection.photo(db, '/nonexistent-root', 'stock', world.stock_brick, content, None)


def test_part_spotter_still_keeps_a_valid_photo(world, coll):
    one = dict(piece(world, 'p2'), photo=base64.b64encode(png()).decode())
    part_inventory.save(coll.db, [one], batch='b-1280-ok', keep_photos=True)
    assert coll.db.execute('SELECT count(*) FROM photo WHERE archived_at IS NULL').fetchone()[0] == 1


def test_add_photo_mode_refuses_a_bad_photo_at_confirm_and_adds_nothing(world, client, read, brickognize, monkeypatch):
    # The review re-encodes a photo (brickognize.photo_bytes), so a bad one cannot reach confirm today; with that step bypassed, confirm
    # still refuses it through keep_photo's guard and rolls the row back.
    from brickwork.core.sources import brickognize as source
    monkeypatch.setattr(source, 'photo_bytes', lambda raw: raw)
    token = csrf(client)
    brickognize['items'] = [guess('part', '3001', .9)]
    with read() as db:
        before = db.execute('SELECT count(*) FROM stock').fetchone()[0]
    proposal = review(client, token, type='part', file=(io.BytesIO(TRUNCATED), 'photo.png')).json
    result = client.post('/manage/add/confirm', json=dict(csrf_token=token, token=proposal['token'], candidate=0, keep_photo=True,
                                                          items=[dict(proposal['items'][0], color_id=world.white, decision='another',
                                                                      where='loose', condition='used')]))
    assert result.status_code != 200 and 'Choose a readable photo' in result.get_data(as_text=True)
    with read() as db:
        assert db.execute('SELECT count(*) FROM stock').fetchone()[0] == before
        assert db.execute('SELECT count(*) FROM photo').fetchone()[0] == 0


# ---------- #1281 ----------

CORE = [('copy', 'copy_a', dict(purchase_date=20240501), 'Enter a valid purchase date'),
        ('copy', 'copy_a', dict(purchase_date=['2024-05-01']), 'Enter a valid purchase date'),
        ('copy', 'copy_a', dict(purchase_date=[]), 'Enter a valid purchase date'),
        ('copy', 'copy_a', dict(purchase_date=0), 'Enter a valid purchase date'),
        ('copy', 'copy_a', dict(purchase_date=False), 'Enter a valid purchase date'),
        ('wish', 'wish_part', dict(color_id=float('inf')), 'Choose a colour'),
        ('wish', 'wish_part', dict(color_id=True), 'Choose a colour'),
        ('wish', 'wish_part', dict(color_id=4.7), 'Choose a colour'),
        ('wish', 'wish_part', dict(color_id='abc'), 'Choose a colour'),
        ('wish', 'wish_part', dict(color_id=[4]), 'Choose a colour'),
        ('copy', 'copy_a', dict(flags=[['x']]), 'Unknown flag'),
        ('copy', 'copy_a', dict(flags=[{'id': 'x'}]), 'Unknown flag')]


@pytest.mark.parametrize('entity,name,data,message', CORE, ids=['date-number', 'date-list', 'date-empty-list', 'date-zero', 'date-false', 'colour-inf',
                                                               'colour-true', 'colour-fraction', 'colour-text', 'colour-list', 'flags-list', 'flags-dict'])
def test_a_malformed_value_is_refused_in_the_fields_own_words(world, coll, entity, name, data, message):
    with pytest.raises(ValueError) as refused:
        collection.save(coll.db, entity, [getattr(world, name)], data)
    assert str(refused.value) == message and type(refused.value) is ValueError


def test_the_api_refuses_a_malformed_value_by_its_schema_before_the_core(v2, world):
    for path, method, body, detail in ((f'/copies/{world.copy_a}', 'patch', {'purchase_date': 20240501}, 'purchase_date: expected string or null'),
                                       (f'/copies/{world.copy_a}/flags', 'put', {'flags': [['x']]}, 'flags[0]: expected string'),
                                       (f'/wishes/{world.wish_part}', 'patch', {'color_id': 'abc'}, 'unknown field color_id')):
        answer = call(v2, path, method=method, json=body)
        assert (answer.status_code, answer.json['code'], answer.json['detail']) == (422, 'validation_failed', detail)


def test_the_web_save_answers_a_malformed_value_with_its_refusal(world, client):
    from tests.app4 import post
    token = csrf(client)
    for entity, name, values, message in (('copy', 'copy_a', dict(purchase_date=20240501), 'Enter a valid purchase date'),
                                          ('wish', 'wish_part', dict(color_id='abc'), 'Choose a colour'),
                                          ('copy', 'copy_a', dict(flags=[['x']]), 'Unknown flag')):
        answer = post(client, token, 'save', entity=entity, ids=[getattr(world, name)], values=values)
        assert answer.status_code == 400 and message in answer.get_data(as_text=True), (entity, values, answer.status_code)
