"""Tests for reading an uploaded LDraw model into a resolved parts list (#1494)."""

from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import shutil
import sqlite3
from types import SimpleNamespace
import zipfile

import pytest

from brickwork.core import model_parts
from brickwork.store4 import ldraw_library
from brickwork.store4.builder import build
from brickwork.store4.cli import Paths
from brickwork.store4.connect import _uri
from tests.store4_dump import COLORS, PARTS, write_dump, write_mappings

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests' / 'fixtures' / 'model3d'
FIXTURE_MPD = FIXTURES / 'fixture.mpd'
FIXTURE_LDRAW = FIXTURES / 'ldraw'
STAMP = '2026-12-15T10:00:00.000Z'
RELEASE = '2026-11'
T, F = 'True', 'False'


def part(num, name=None):
    return (num, name or f'Part {num}', '5', 'Plastic')


EXISTING_PARTS = {p[0] for p in PARTS}
EXISTING_COLORS = {c[0] for c in COLORS}
EXTRA_PARTS = [part(n) for n in ('bwt-box', 'bwt-wedge') if n not in EXISTING_PARTS]
EXTRA_COLORS = [(k, f'Colour {k}', '112233', F) for k in ('1', '2', '4') if k not in EXISTING_COLORS]
PART_MAPPINGS = [
    ('bwt-box', 'LD', 'bwt-box', T, T),
    ('bwt-wedge', 'LD', 'bwt-wedge', T, T),
]
COLOUR_MAPPINGS = [
    ('1', 'LD', '1', '["Blue"]', T, T),
    ('2', 'LD', '2', '["Green"]', T, T),
    ('4', 'LD', '4', '["Red"]', T, T),
]


def make(tmp_path, name='d1'):
    dump = write_dump(
        tmp_path / name,
        colors=[*COLORS, *EXTRA_COLORS],
        parts=[*PARTS, *EXTRA_PARTS],
        part_relationships=[],
        part_mappings=PART_MAPPINGS,
        color_mappings=COLOUR_MAPPINGS,
    )
    target = tmp_path / 'catalogue.db'
    maps = write_mappings(tmp_path / 'maps')
    return build(dump, target, app_version='4.0.test', now=STAMP, mappings_dir=maps), target


def attached(cat, main_db):
    db = sqlite3.connect(main_db)
    db.row_factory = sqlite3.Row
    db.execute('ATTACH DATABASE ? AS catalogue', (_uri(cat, 'ro'),))
    return db


def item_ids(cat):
    with closing(sqlite3.connect(cat)) as db:
        return {k: i for i, k in db.execute("SELECT id, born_key FROM item WHERE born_namespace='parts'")}


def colour_ids(cat):
    with closing(sqlite3.connect(cat)) as db:
        return {k: i for i, k in db.execute('SELECT id, born_key FROM color')}


def _library(tmp_path, release=RELEASE):
    copied = tmp_path / 'fixture_ldraw'
    shutil.copytree(FIXTURE_LDRAW, copied)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        for path in sorted(copied.rglob('*')):
            if path.is_file():
                zf.write(path, f'ldraw/{path.relative_to(copied).as_posix()}')
    data = buffer.getvalue()
    md5 = hashlib.md5(data).hexdigest()

    def fetch_text(url):
        if url == ldraw_library.LATEST_URL:
            return json.dumps({'data': {'name': release}})
        return (
            f'COMPLETE\t{release}\t2026-11-30\tZIP\t'
            f'https://library.ldraw.org/library/updates/complete.zip\t{len(data)}\t{md5}\n'
        )

    def fetch_file(url, target, *, limit):
        Path(target).write_bytes(data)

    return ldraw_library.download(Paths(tmp_path), fetch_text=fetch_text, fetch_file=fetch_file)


@pytest.fixture
def world(tmp_path):
    report, cat = make(tmp_path)
    _library(tmp_path)
    with closing(attached(cat, tmp_path / 'collection.db')) as db:
        yield SimpleNamespace(
            report=report,
            cat=cat,
            db=db,
            items=item_ids(cat),
            colours=colour_ids(cat),
            tmp=tmp_path,
        )


def test_fixture_gives_sorted_parts_list(world):
    result = model_parts.read(world.db, FIXTURE_MPD.read_text(encoding='utf-8'), 'fixture.mpd')
    assert [
        (line['ldraw_part'], line['ldraw_colour'], line['quantity'])
        for line in result['lines']
    ] == [
        ('bwt-box.dat', 2, 2),
        ('bwt-box.dat', 4, 3),
        ('bwt-combo.dat', 1, 1),
        ('bwt-wedge.dat', 1, 2),
    ]


def test_mapped_parts_resolve_and_combo_is_unmatched(world):
    result = model_parts.read(world.db, FIXTURE_MPD.read_text(encoding='utf-8'), 'fixture.mpd')
    assert result['lines'] == [
        {
            'item_id': world.items['bwt-box'],
            'color_id': world.colours['2'],
            'quantity': 2,
            'ldraw_part': 'bwt-box.dat',
            'ldraw_colour': 2,
            'status': 'matched',
        },
        {
            'item_id': world.items['bwt-box'],
            'color_id': world.colours['4'],
            'quantity': 3,
            'ldraw_part': 'bwt-box.dat',
            'ldraw_colour': 4,
            'status': 'matched',
        },
        {
            'item_id': None,
            'color_id': None,
            'quantity': 1,
            'ldraw_part': 'bwt-combo.dat',
            'ldraw_colour': 1,
            'status': 'unmatched',
        },
        {
            'item_id': world.items['bwt-wedge'],
            'color_id': world.colours['1'],
            'quantity': 2,
            'ldraw_part': 'bwt-wedge.dat',
            'ldraw_colour': 1,
            'status': 'matched',
        },
    ]
    assert result['counts'] == {'matched': 3, 'inferred': 0, 'unmatched': 1}


def test_missing_part_warns_and_keeps_known_lines(world):
    text = (
        '1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
        '1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-missing.dat\n'
    )
    result = model_parts.read(world.db, text, 'missing.ldr')
    assert any('bwt-missing' in warning for warning in result['warnings'])
    box_lines = [line for line in result['lines'] if line['ldraw_part'] == 'bwt-box.dat']
    assert box_lines == [
        {
            'item_id': world.items['bwt-box'],
            'color_id': world.colours['4'],
            'quantity': 1,
            'ldraw_part': 'bwt-box.dat',
            'ldraw_colour': 4,
            'status': 'matched',
        }
    ]


def test_invalid_inputs_refused_with_value_error(world):
    with pytest.raises(ValueError):
        model_parts.read(world.db, '1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\x00', 'box.ldr')
    with pytest.raises(ValueError):
        model_parts.read(world.db, '1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n', 'fixture.io')
    with pytest.raises(ValueError):
        model_parts.read(world.db, 'x' * (5 * 1024 * 1024 + 1), 'oversize.ldr')
    with pytest.raises(ValueError):
        model_parts.read(world.db, b'\xff\xfe\xfd', 'bad.ldr')


def test_missing_library_raises_before_reading_or_parsing(world, monkeypatch):
    monkeypatch.setattr(ldraw_library, 'current', lambda _paths: None)

    def fail_parse(*_args, **_kwargs):
        raise AssertionError('the parsing child should not be started')

    monkeypatch.setattr(model_parts, '_parse_in_child', fail_parse)
    with pytest.raises(ValueError) as exc_info:
        model_parts.read(world.db, b'\xff\x00\xfe', 'fixture.io')
    assert str(exc_info.value) == 'The LDraw parts library is not downloaded'


def test_long_file_name_is_read_and_many_warnings_are_capped(world):
    text = '1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
    text += ''.join(f'1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-missing-{n}.dat\n' for n in range(300))
    result = model_parts.read(world.db, text, 'ä' * 120 + '.ldr')
    assert len(result['warnings']) == model_parts.MAX_WARNINGS + 1
    assert result['warnings'][-1].endswith('more warnings not shown')
    assert [line['ldraw_part'] for line in result['lines']] == ['bwt-box.dat']


def _set_flag_bit(data: bytes) -> bytes:
    patched = bytearray(data)
    for sig, offset in ((b'PK\x03\x04', 6), (b'PK\x01\x02', 8)):
        pos = patched.find(sig)
        while pos != -1:
            patched[pos + offset] |= 0x01
            pos = patched.find(sig, pos + 4)
    return bytes(patched)


def test_io_name_reads_through_model_parts(world):
    text = FIXTURE_MPD.read_text(encoding='utf-8')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        zf.writestr('model.ldr', text)
    assert model_parts.read(world.db, buffer.getvalue(), 'fixture.io') == model_parts.read(
        world.db, text, 'fixture.ldr'
    )


def test_io_name_with_text_refused(world):
    with pytest.raises(ValueError) as exc_info:
        model_parts.read(world.db, 'text', 'fixture.io')
    assert str(exc_info.value) == 'Studio file must be sent as bytes (text is only for .ldr or .mpd)'


def test_io_locked_refused_through_model_parts(world):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        zf.writestr('model.ldr', '1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n')
    with pytest.raises(ValueError) as exc_info:
        model_parts.read(world.db, _set_flag_bit(buffer.getvalue()), 'fixture.io')
    assert str(exc_info.value) == 'This file is locked. Save it again in a current Studio or export it as LDraw.'
