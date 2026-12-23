"""#1778: versioned CSS and script files leave the app gzipped, everything else as it was."""
import gzip
import os
from pathlib import Path
import re

import pytest

from brickwork.web import static_gzip
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401 (fixtures)

ZIP = {'Accept-Encoding': 'gzip, br'}


def versioned(client, ending):
    html = client.get('/collection/sets').get_data(as_text=True)
    return re.search(rf'(/static/[^"\']+\.{ending}\?v=\d+)', html)[1]


@pytest.mark.parametrize('ending', ['css', 'js'])
def test_a_versioned_file_is_gzipped_with_the_same_content(client, ending):
    url = versioned(client, ending)
    plain, packed = client.get(url), client.get(url, headers=ZIP)
    assert 'Content-Encoding' not in plain.headers
    assert packed.headers['Content-Encoding'] == 'gzip' and gzip.decompress(packed.data) == plain.data
    assert int(packed.headers['Content-Length']) == len(packed.data) < len(plain.data)
    assert packed.headers['Cache-Control'] == plain.headers['Cache-Control'] == 'public, max-age=31536000, immutable'
    assert packed.headers['Vary'] == plain.headers['Vary'] == 'Accept-Encoding' and 'Set-Cookie' not in packed.headers
    assert packed.headers['ETag'] != plain.headers['ETag'] and 'Accept-Ranges' not in packed.headers
    assert client.get(url, headers=ZIP).data == packed.data                       # the kept copy
    assert client.get(url, headers={'Accept-Encoding': 'gzip;q=0'}).data == plain.data
    head = client.head(url, headers=ZIP)
    assert head.data == b'' and head.headers['Content-Encoding'] == 'gzip'


def test_pages_api_answers_and_unversioned_files_stay_as_they_are(client):
    url = versioned(client, 'css')
    for path in ('/collection/sets', '/api/v1/health', url.split('?')[0]):
        response = client.get(path, headers=ZIP)
        assert response.status_code == 200 and 'Content-Encoding' not in response.headers, path


def test_a_range_is_answered_from_the_plain_file(client):
    url = versioned(client, 'css')
    part = client.get(url, headers={**ZIP, 'Range': 'bytes=0-9'})
    assert part.status_code == 206 and 'Content-Encoding' not in part.headers and part.data == client.get(url).data[:10]


def test_other_spellings_of_a_name_keep_one_copy(client):
    url = versioned(client, 'css')
    plain = client.get(url, headers=ZIP).data
    kept = set(static_gzip._packed)
    for spelling in ('/static/./', '/static/././', '/static/web/../'):
        assert client.get(url.replace('/static/', spelling, 1), headers=ZIP).data == plain, spelling
    assert set(static_gzip._packed) == kept


def test_a_changed_file_is_packed_again(client, tmp_path):
    app = client.application
    app.static_folder = str(tmp_path)
    file = Path(tmp_path) / 'x.css'
    file.write_text('a{color:red}' * 50)
    first = gzip.decompress(client.get('/static/x.css?v=1', headers=ZIP).data)
    file.write_text('b{color:blue}' * 60)
    os.utime(file, (1, 1))
    second = gzip.decompress(client.get('/static/x.css?v=2', headers=ZIP).data)
    assert first.startswith(b'a{') and second == b'b{color:blue}' * 60
    assert len([n for n in static_gzip._packed if n == 'x.css']) == 1
