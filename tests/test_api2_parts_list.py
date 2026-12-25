"""POST /api/v2/models/parts-list (#1494): parts list equivalence with model_parts.read and 422 refusals."""
import io
from pathlib import Path
import zipfile

import pytest

from brickwork.api2 import database
from brickwork.core import model_parts
from tests.api2 import CONTRACT, v2, validate, write  # noqa: F401
from tests.app4 import app4, coll, make_pair  # noqa: F401

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'model3d'
PART_MAPPINGS = [['3001', 'LD', '3001', 'True', 'True'], ['3023', 'LD', '3023a', 'True', 'True'], ['3001', 'LD', '3002', 'True', 'False'],
                 ['3023', 'LD', '3002', 'True', 'False']]
COLOUR_MAPPINGS = [['4', 'LD', '4', '["Red"]', 'True', 'True'], ['15', 'LD', '15', '["White"]', 'True', 'True'],
                   ['0', 'LD', '99', '["A"]', 'True', 'False'], ['4', 'LD', '99', '["A"]', 'True', 'False']]


@pytest.fixture
def pair(tmp_path):
    """The rich fixture catalogue, built with the optional LDraw files."""
    return make_pair(tmp_path, rich=True, extra_dump={'part_mappings': PART_MAPPINGS, 'color_mappings': COLOUR_MAPPINGS})


def _patch_library(monkeypatch):
    monkeypatch.setattr(model_parts.ldraw_library, 'current', lambda _paths: {
        'release': 'test',
        'dir': FIXTURES / 'ldraw',
        'downloaded_at': 'test',
    })


def test_parts_list_matches_model_parts_read(v2, app4, coll, monkeypatch):
    _patch_library(monkeypatch)
    text = (FIXTURES / 'fixture.mpd').read_text(encoding='utf-8')
    response = write(v2, '/models/parts-list?name=fixture.mpd', 'post', data=text, content_type='text/plain')
    assert response.status_code == 200, response.get_data(as_text=True)
    validate(response, 'post_models_parts_list')
    with app4.test_request_context('/api/v2/models/parts-list', method='POST'):
        expected = model_parts.read(database(), text, 'fixture.mpd')
    data = response.json['data']
    assert data == expected
    assert sum(data['counts'].values()) == len(data['lines'])


def test_parts_list_says_what_is_in_the_file(v2, coll, monkeypatch):
    _patch_library(monkeypatch)
    place = '0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
    text = f'0 Castle\n0 Author: Anna\n0 !LICENSE CC BY 4.0\n1 4 0 {place}0 STEP\n1 4 100 {place}'
    response = write(v2, '/models/parts-list?name=upload.ldr', 'post', data=text, content_type='text/plain')
    assert response.status_code == 200, response.get_data(as_text=True)
    validate(response, 'post_models_parts_list')
    data = response.json['data']
    assert data['pieces']['total'] == data['pieces']['matched'] + data['pieces']['not_matched'] == 2
    assert (data['steps'], data['name'], data['builder'], data['licence']) == (2, 'Castle', 'Anna', 'CC BY 4.0')

    bare = write(v2, '/models/parts-list?name=upload.ldr', 'post', data=f'1 4 0 {place}', content_type='text/plain')
    validate(bare, 'post_models_parts_list')
    assert [bare.json['data'][key] for key in ('steps', 'name', 'builder', 'licence')] == [0, None, None, None]

    required = CONTRACT['components']['schemas']['ModelPartsAnswer']['required']
    assert {'pieces', 'steps', 'name', 'builder', 'licence'} <= set(required)


def test_a_missing_parts_library_has_its_own_code(v2, coll, monkeypatch):
    monkeypatch.setattr(model_parts.ldraw_library, 'current', lambda _paths: None)
    response = write(v2, '/models/parts-list?name=castle.ldr', 'post', data='0 Castle\n', content_type='text/plain')
    assert response.status_code == 422
    assert response.mimetype == 'application/problem+json'
    assert response.json['code'] == 'parts_library_missing'
    assert response.json['detail'] == 'The LDraw parts library is not downloaded'
    assert CONTRACT['x-error-status']['parts_library_missing'] == 422


def test_parts_list_refuses_bad_extension_and_nul_byte(v2, coll, monkeypatch):
    _patch_library(monkeypatch)
    text = (FIXTURES / 'fixture.mpd').read_text(encoding='utf-8')

    bad_name = write(v2, '/models/parts-list?name=fixture.txt', 'post', data=text, content_type='text/plain')
    assert bad_name.status_code == 422
    assert bad_name.mimetype == 'application/problem+json'
    assert bad_name.json['code'] == 'validation_failed'
    assert '.ldr' in bad_name.json['detail']

    nul_body = write(v2, '/models/parts-list?name=fixture.mpd', 'post', data=text + '\x00', content_type='text/plain')
    assert nul_body.status_code == 422
    assert nul_body.mimetype == 'application/problem+json'
    assert nul_body.json['code'] == 'validation_failed'
    assert 'NUL' in nul_body.json['detail']


def _studio_io_bytes(text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('model.ldr', text)
    return buf.getvalue()


def test_studio_io_upload_matches_model_parts_read(v2, app4, coll, monkeypatch):
    _patch_library(monkeypatch)
    zip_bytes = _studio_io_bytes((FIXTURES / 'fixture.mpd').read_text(encoding='utf-8'))
    response = write(v2, '/models/parts-list?name=fixture.io', 'post', data=zip_bytes, content_type='application/octet-stream')
    assert response.status_code == 200, response.get_data(as_text=True)
    validate(response, 'post_models_parts_list')
    with app4.test_request_context('/api/v2/models/parts-list', method='POST'):
        expected = model_parts.read(database(), zip_bytes, 'fixture.io')
    assert response.json['data'] == expected


def test_locked_studio_upload_refused(v2, coll, monkeypatch):
    _patch_library(monkeypatch)
    raw = bytearray(_studio_io_bytes('0 test\n'))
    local = raw.index(b'PK\x03\x04')
    central = raw.rindex(b'PK\x01\x02')
    raw[local + 6] |= 0x1
    raw[central + 8] |= 0x1
    response = write(v2, '/models/parts-list?name=fixture.io', 'post', data=bytes(raw), content_type='application/octet-stream')
    assert response.status_code == 422
    assert response.mimetype == 'application/problem+json'
    assert response.json['code'] == 'validation_failed'
    assert 'This file is locked. Save it again in a current Studio or export it as LDraw.' in response.json['detail']
