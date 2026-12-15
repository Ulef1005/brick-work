"""POST /api/v2/models/parts-list (#1494): parts list equivalence with model_parts.read and 422 refusals."""
from pathlib import Path

import pytest

from brickwork.api2 import database
from brickwork.core import model_parts
from tests.api2 import v2, validate, write  # noqa: F401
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


def test_parts_list_refuses_bad_extension_and_nul_byte(v2, coll, monkeypatch):
    _patch_library(monkeypatch)
    text = (FIXTURES / 'fixture.mpd').read_text(encoding='utf-8')

    bad_name = write(v2, '/models/parts-list?name=fixture.io', 'post', data=text, content_type='text/plain')
    assert bad_name.status_code == 422
    assert bad_name.mimetype == 'application/problem+json'
    assert bad_name.json['code'] == 'validation_failed'
    assert '.ldr' in bad_name.json['detail']

    nul_body = write(v2, '/models/parts-list?name=fixture.mpd', 'post', data=text + '\x00', content_type='text/plain')
    assert nul_body.status_code == 422
    assert nul_body.mimetype == 'application/problem+json'
    assert nul_body.json['code'] == 'validation_failed'
    assert 'NUL' in nul_body.json['detail']
