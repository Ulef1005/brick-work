from email.message import Message
import io
from pathlib import Path
from urllib.error import HTTPError

import pytest

from brickwork.core import omr_source
from brickwork.core.instruction_sources import RetryAfter
from brickwork.core.sources.base import USER_AGENT
from brickwork.store4.omr import OmrError, OmrHttpStatus, PAGE_LIMIT, lookup, read_header

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'omr'


def _fixture(name):
    return (FIXTURES / name).read_bytes()


def _make_page(tiles, details):
    tile_html = []
    detail_html = []
    for omr_id, title, img_src in tiles:
        img_tag = f'<img src="{img_src}">' if img_src is not None else ''
        tile_html.append(
            f'<button type="button" wire:click="openModal({omr_id})" wire:key="model-tile-{omr_id}">'
            f'<div>{title}</div>{img_tag}</button>'
        )
    for title, parts, patterns, stickers in details:
        detail_html.append(
            f'<div><div>{title}</div>'
            f'<div><span>Author:</span>Tester</div>'
            f'<div>'
            f'<div><span>Missing Parts</span><br>{parts}</div>'
            f'<div><span>Missing Patterns</span><br>{patterns}</div>'
            f'<div><span>Missing Stickers</span><br>{stickers}</div>'
            f'</div></div>'
        )
    return (
        '<html><body>'
        + ''.join(tile_html)
        + '<div><div>Models</div>'
        + ''.join(detail_html)
        + '</div></body></html>'
    ).encode('utf-8')


def test_lookup_single_model_fixture():
    calls = []

    def fetch(url, limit):
        calls.append((url, limit))
        return _fixture('6085-1.html')

    assert lookup('6085-1', fetch) == {
        'answer': 'models',
        'omr_url': 'https://library.ldraw.org/omr/set/6085-1',
        'models': [{
            'omr_id': 1619,
            'file': '6085-1.mpd',
            'url': 'https://library.ldraw.org/media/omr_models/1619/6085-1.mpd',
            'title': 'Main Model',
            'flags': [],
        }],
    }
    assert calls == [('https://library.ldraw.org/omr/set/6085-1', PAGE_LIMIT)]


def test_lookup_multi_model_fixture():
    assert lookup('164-1', lambda url, limit: _fixture('164-1.html')) == {
        'answer': 'models',
        'omr_url': 'https://library.ldraw.org/omr/set/164-1',
        'models': [
            {
                'omr_id': 1303,
                'file': '164-1.mpd',
                'url': 'https://library.ldraw.org/media/omr_models/1303/164-1.mpd',
                'title': 'Main Model',
                'flags': ['stickers'],
            },
            {
                'omr_id': 1304,
                'file': '164-1_Coach.mpd',
                'url': 'https://library.ldraw.org/media/omr_models/1304/164-1_Coach.mpd',
                'title': 'Coach',
                'flags': ['alternate', 'stickers'],
            },
            {
                'omr_id': 1305,
                'file': '164-1_Excursion-Car.mpd',
                'url': 'https://library.ldraw.org/media/omr_models/1305/164-1_Excursion-Car.mpd',
                'title': 'Excursion Car',
                'flags': ['alternate'],
            },
        ],
    }


def test_lookup_none_fixture():
    assert lookup('21265-1', lambda url, limit: _fixture('21265-1.html')) == {
        'answer': 'none',
        'omr_url': 'https://library.ldraw.org/omr/set/21265-1',
    }


def test_lookup_404_and_passthrough_errors():
    def fetch_404(url, limit):
        raise OmrHttpStatus(404)

    assert lookup('99999-1', fetch_404) == {
        'answer': 'unknown',
        'omr_url': 'https://library.ldraw.org/omr/sets',
    }
    with pytest.raises(RetryAfter):
        lookup('99999-1', lambda u, l: (_ for _ in ()).throw(RetryAfter('10')))
    with pytest.raises(OSError):
        lookup('99999-1', lambda u, l: (_ for _ in ()).throw(OSError('network down')))
    with pytest.raises(ValueError):
        lookup('99999-1', lambda u, l: (_ for _ in ()).throw(ValueError('bad response')))


def test_lookup_flags_entities_and_bad_utf8():
    html = _make_page(
        [(10, 'Main &amp;\n  Model', 'https://library.ldraw.org/media/omr_models/10/a(1)+%20.png?v=1')],
        [('Main &amp; Model', 'Yes', 'Yes', 'Yes')],
    ) + b'<!-- \xff\xfe -->'
    result = lookup('10-1', lambda url, limit: html)
    assert result['models'] == [{
        'omr_id': 10,
        'file': 'a(1)+%20.mpd',
        'url': 'https://library.ldraw.org/media/omr_models/10/a(1)+%20.mpd',
        'title': 'Main & Model',
        'flags': ['alternate', 'missing_parts', 'patterns', 'stickers'],
    }]


@pytest.mark.parametrize('status', [500, 503, 403])
def test_lookup_non_404_http_status_raises_omr_error(status):
    def fetch(url, limit):
        raise OmrHttpStatus(status)

    with pytest.raises(OmrError):
        lookup('164-1', fetch)


@pytest.mark.parametrize(
    'bad_number',
    ['', '../etc', '164..1', '164/1', '164 1', 'a' * 41, '164-1\n', '.', '-', '_._'],
)
def test_lookup_bad_number_makes_no_request(bad_number):
    calls = []
    with pytest.raises(OmrError):
        lookup(bad_number, lambda url, limit: calls.append(url))
    assert calls == []


def test_lookup_omr_error_page_shapes():
    # Missing both models and No Models Yet marker
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: b'<html><body><div>Empty</div></body></html>')

    # Tile without thumbnail
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page([(1, 'Main Model', None)], [('Main Model', 'No', 'No', 'No')]))

    # Invalid thumbnail host
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page([(1, 'Main Model', 'https://evil.test/media/omr_models/1/a.png')], [('Main Model', 'No', 'No', 'No')]))

    # Thumbnail id != tile id
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page([(1, 'Main Model', 'https://library.ldraw.org/media/omr_models/2/a.png')], [('Main Model', 'No', 'No', 'No')]))

    # '..' in file stem
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page([(1, 'Main Model', 'https://library.ldraw.org/media/omr_models/1/a..b.png')], [('Main Model', 'No', 'No', 'No')]))

    # Disallowed character in file stem
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page([(1, 'Main Model', 'https://library.ldraw.org/media/omr_models/1/a b.png')], [('Main Model', 'No', 'No', 'No')]))

    # File stem > 120 characters
    long_stem = 'a' * 121
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page([(1, 'Main Model', f'https://library.ldraw.org/media/omr_models/1/{long_stem}.png')], [('Main Model', 'No', 'No', 'No')]))

    # Detail count mismatch (too few, too many)
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page(
            [(1, 'Main Model', 'https://library.ldraw.org/media/omr_models/1/a.png'),
             (2, 'Alt', 'https://library.ldraw.org/media/omr_models/2/b.png')],
            [('Main Model', 'No', 'No', 'No')],
        ))
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page(
            [(1, 'Main Model', 'https://library.ldraw.org/media/omr_models/1/a.png')],
            [('Main Model', 'No', 'No', 'No'), ('Alt', 'No', 'No', 'No')],
        ))

    # Detail heading differs from tile heading
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page(
            [(1, 'Main Model', 'https://library.ldraw.org/media/omr_models/1/a.png')],
            [('Other', 'No', 'No', 'No')],
        ))

    # Cell neither Yes nor No
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page(
            [(1, 'Main Model', 'https://library.ldraw.org/media/omr_models/1/a.png')],
            [('Main Model', 'Maybe', 'No', 'No')],
        ))

    # Duplicate model id
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page(
            [(1, 'Main Model', 'https://library.ldraw.org/media/omr_models/1/a.png'),
             (1, 'Main Model', 'https://library.ldraw.org/media/omr_models/1/a.png')],
            [('Main Model', 'No', 'No', 'No'), ('Main Model', 'No', 'No', 'No')],
        ))

    # Duplicate model file name with different ids
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page(
            [(1, 'Main Model', 'https://library.ldraw.org/media/omr_models/1/same.png'),
             (2, 'Alt', 'https://library.ldraw.org/media/omr_models/2/same.png')],
            [('Main Model', 'No', 'No', 'No'), ('Alt', 'No', 'No', 'No')],
        ))

    # Invalid thumbnail URL causing urlsplit ValueError
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page(
            [(1, 'Main Model', 'https://[x/media/omr_models/1/a.png')],
            [('Main Model', 'No', 'No', 'No')],
        ))

    # Id exceeding 9 digits or thousands of digits
    for huge_id in ('1' * 10, '1' * 5000):
        huge_html = (
            f'<html><body>'
            f'<button type="button" wire:click="openModal({huge_id})" wire:key="model-tile-{huge_id}">'
            f'<div>Main Model</div><img src="https://library.ldraw.org/media/omr_models/{huge_id}/a.png"></button>'
            f'<div><div>Models</div><div><div>Main Model</div><div><span>Author:</span>Tester</div>'
            f'<div><div><span>Missing Parts</span><br>No</div><div><span>Missing Patterns</span><br>No</div>'
            f'<div><span>Missing Stickers</span><br>No</div></div></div></div></body></html>'
        ).encode('utf-8')
        with pytest.raises(OmrError):
            lookup('1-1', lambda u, l, page=huge_html: page)

    # Percent-decoded stem checks
    for bad_stem in ('a%2fb', 'a%5cb', '%2e%2e', 'a%2e%2eb', '%2e', '.', 'a%00b', 'a%0ab', 'a%7fb'):
        with pytest.raises(OmrError):
            lookup('1-1', lambda u, l, stem=bad_stem: _make_page(
                [(1, 'Main Model', f'https://library.ldraw.org/media/omr_models/1/{stem}.png')],
                [('Main Model', 'No', 'No', 'No')],
            ))

    # Div nesting deeper than 200 (pre-models, in-models, and inside tile)
    deep_pre = b'<html><body>' + b'<div>' * 201 + b'<div>No Models Yet</div>' + b'</div>' * 201 + b'</body></html>'
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: deep_pre)

    deep_in = b'<html><body><div><div>Models</div>' + b'<div>' * 201 + b'<div>No Models Yet</div>' + b'</div>' * 201 + b'</div></body></html>'
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: deep_in)

    deep_tile = (
        b'<html><body><button type="button" wire:click="openModal(1)" wire:key="model-tile-1">'
        + b'<div>' * 201 + b'Main Model' + b'</div>' * 201
        + b'<img src="https://library.ldraw.org/media/omr_models/1/a.png"></button>'
        + b'<div><div>Models</div><div><div>Main Model</div><div><span>Author:</span>Tester</div>'
        + b'<div><div><span>Missing Parts</span><br>No</div><div><span>Missing Patterns</span><br>No</div>'
        + b'<div><span>Missing Stickers</span><br>No</div></div></div></div></body></html>'
    )
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: deep_tile)

    # More than 50 models
    tiles_51 = [(i, f'M{i}', f'https://library.ldraw.org/media/omr_models/{i}/m{i}.png') for i in range(1, 52)]
    details_51 = [(f'M{i}', 'No', 'No', 'No') for i in range(1, 52)]
    with pytest.raises(OmrError):
        lookup('1-1', lambda u, l: _make_page(tiles_51, details_51))

    ok_depth_200 = b'<html><body>' + b'<div>' * 199 + b'<div>No Models Yet</div>' + b'</div>' * 200 + b'</body></html>'
    assert lookup('1-1', lambda u, l: ok_depth_200)['answer'] == 'none'

    # Oversized src and heading are truncated in OmrError messages
    for huge_src in (
        'https://evil.test/' + ('a' * (1024 * 1024)),
        'https://library.ldraw.org/media/omr_models/1/' + ('a' * (1024 * 1024)) + '.png',
    ):
        with pytest.raises(OmrError) as exc_info:
            lookup('1-1', lambda u, l, src=huge_src: _make_page([(1, 'Main Model', src)], [('Main Model', 'No', 'No', 'No')]))
        assert len(str(exc_info.value)) < 300

    with pytest.raises(OmrError) as exc_info:
        lookup('1-1', lambda u, l: _make_page([(1, 'H' * 1000, 'https://library.ldraw.org/media/omr_models/1/a.png')], [('Other', 'No', 'No', 'No')]))
    assert len(str(exc_info.value)) < 300


def test_read_header(tmp_path):
    ccal = tmp_path / 'ccal.mpd'
    ccal.write_bytes(
        b'\xef\xbb\xbf0 Author: Stefan Frenz [smf]\n'
        b'0 !LICENSE Redistributable under CCAL version 2.0 : see CAreadme.txt\n'
    )
    assert read_header(ccal) == {'author': 'Stefan Frenz [smf]', 'licence': 'CC BY 2.0'}

    ccby4 = tmp_path / 'ccby4.mpd'
    ccby4.write_text(
        '0 Author: Alice\n'
        '0 !LICENSE Redistributable under CC BY 4.0 : see CAreadme.txt\n',
        encoding='utf-8',
    )
    assert read_header(ccby4) == {'author': 'Alice', 'licence': 'CC BY 4.0'}

    custom = tmp_path / 'custom.mpd'
    long_author = 'A' * 150
    long_licence = 'L' * 150
    custom.write_text(f'0 Author: {long_author}\n0 !LICENSE {long_licence}\n', encoding='utf-8')
    assert read_header(custom) == {'author': 'A' * 120, 'licence': 'L' * 120}

    none_file = tmp_path / 'empty.mpd'
    none_file.write_bytes(b'0 // comment \xff\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n')
    assert read_header(none_file) == {'author': None, 'licence': None}

    blank_file = tmp_path / 'blank.mpd'
    blank_file.write_text('0 Author:   \n0 !LICENSE   \n0 Author: Later\n', encoding='utf-8')
    assert read_header(blank_file) == {'author': None, 'licence': None}

    late_file = tmp_path / 'late.mpd'
    late_file.write_text(('0 // pad\n' * 100) + '0 Author: Too Late\n', encoding='utf-8')
    assert read_header(late_file) == {'author': None, 'licence': None}

    long_line = tmp_path / 'long_line.mpd'
    long_line.write_text('0 // ' + ('x' * (100 * 4096)) + '0 Author: Too Far\n', encoding='utf-8')
    assert read_header(long_line) == {'author': None, 'licence': None}

    long_line_mid = tmp_path / 'long_line_mid.mpd'
    long_line_mid.write_text('0 // ' + ('x' * 4096) + '0 Author: Same Line\n', encoding='utf-8')
    assert read_header(long_line_mid) == {'author': None, 'licence': None}


class _FakeResponse(io.BytesIO):
    def __init__(self, data, headers=None, status=200):
        super().__init__(data)
        self.headers = headers or {}
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def _http_error(code, headers=None):
    msg = Message()
    for key, value in (headers or {}).items():
        msg[key] = value
    return HTTPError('https://library.ldraw.org/omr/set/164-1', code, 'err', msg, None)


def test_omr_source_fetch():
    seen_headers = []

    def ok_opener(request, timeout=20):
        seen_headers.append(request.get_header('User-agent'))
        return _FakeResponse(b'<html>ok</html>')

    src = omr_source.OmrSource()
    assert src.fetch('https://library.ldraw.org/omr/set/164-1', 1024, opener=ok_opener) == b'<html>ok</html>'
    assert src.fetch('https://library.ldraw.org:443/omr/set/164-1', 1024, opener=ok_opener) == b'<html>ok</html>'
    assert seen_headers == [USER_AGENT, USER_AGENT]

    for bad_url in (
        'http://library.ldraw.org/omr/set/164-1',
        'https://example.com/omr/set/164-1',
        'https://user@library.ldraw.org/omr/set/164-1',
        'https://library.ldraw.org:8443/omr/set/164-1',
    ):
        with pytest.raises(ValueError):
            src.fetch(bad_url, 1024, opener=ok_opener)

    def raise_opener(err):
        def _open(request, timeout=20):
            raise err

        return _open

    with pytest.raises(RetryAfter) as exc_429:
        src.fetch('https://library.ldraw.org/omr/set/164-1', 1024, opener=raise_opener(_http_error(429, {'Retry-After': '15'})))
    assert exc_429.value.value == '15'

    with pytest.raises(RetryAfter):
        src.fetch('https://library.ldraw.org/omr/set/164-1', 1024, opener=raise_opener(_http_error(429)))

    with pytest.raises(RetryAfter) as exc_503:
        src.fetch('https://library.ldraw.org/omr/set/164-1', 1024, opener=raise_opener(_http_error(503, {'Retry-After': '30'})))
    assert exc_503.value.value == '30'

    with pytest.raises(OmrHttpStatus) as exc_503_plain:
        src.fetch('https://library.ldraw.org/omr/set/164-1', 1024, opener=raise_opener(_http_error(503)))
    assert exc_503_plain.value.status == 503

    with pytest.raises(OmrHttpStatus) as exc_404:
        src.fetch('https://library.ldraw.org/omr/set/164-1', 1024, opener=raise_opener(_http_error(404)))
    assert exc_404.value.status == 404

    # Body over limit (via Content-Length and streamed bytes)
    with pytest.raises(ValueError):
        src.fetch('https://library.ldraw.org/omr/set/164-1', 10, opener=lambda r, timeout=20: _FakeResponse(b'x', {'Content-Length': '11'}))
    with pytest.raises(ValueError):
        src.fetch('https://library.ldraw.org/omr/set/164-1', 10, opener=lambda r, timeout=20: _FakeResponse(b'x' * 11))

    # Total timeout exceeded
    ticks = iter([0.0, 400.0])
    with pytest.raises(ValueError):
        src.fetch('https://library.ldraw.org/omr/set/164-1', 1024, opener=ok_opener, monotonic=lambda: next(ticks))


def test_adapter_selection(monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', None)
    monkeypatch.delenv('BW_OMR_FETCH', raising=False)
    assert omr_source.adapter() is None

    monkeypatch.setenv('BW_OMR_FETCH', '1')
    assert isinstance(omr_source.adapter(), omr_source.OmrSource)

    sentinel = object()
    monkeypatch.setattr(omr_source, 'ADAPTER', sentinel)
    assert omr_source.adapter() is sentinel
