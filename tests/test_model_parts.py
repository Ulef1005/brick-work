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

from brickwork.core import errors, model_parts, models3d
from brickwork.ldraw3d.write import convert
from brickwork.store4 import ldraw_library, omr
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
    assert isinstance(exc_info.value, errors.PartsLibraryMissing)
    assert (exc_info.value.code, exc_info.value.status) == ('parts_library_missing', 422)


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


# ---- what is in the file, before anything is saved (#1864) ----

def _place(x, name='bwt-box.dat', colour=4):
    return f'1 {colour} {x} 0 0 1 0 0 0 1 0 0 0 1 {name}'


def _text(*lines):
    return '\n'.join(lines) + '\n'


WITH_STEPS = _text('0 Castle', _place(0), '0 STEP', _place(100), _place(200), '0 STEP', _place(300), '0 STEP')
WITHOUT_STEPS = _text('0 Castle', _place(0), _place(100))
# two step lines in the text, four steps in the app: the sub-model's own step counts at both of its places
SHARED_SUB = _text(
    '0 FILE main.ldr', '0 Castle', _place(0, 'tower.ldr'), '0 STEP', _place(1000, 'tower.ldr'),
    '0 FILE tower.ldr', '0 Tower', _place(0, colour=16), '0 STEP', _place(100, colour=16),
)


@pytest.mark.parametrize('text, steps', [
    (WITH_STEPS, 3),
    (WITHOUT_STEPS, 0),
    (_text(_place(0), '0 STEP'), 0),                                     # a marker with nothing after it
    (_text(_place(0), '0 STEP', '0 STEP', '0 ROTSTEP 0 45 0 ABS', _place(100)), 2),    # empty steps are not shown
    (SHARED_SUB, 4),
])
def test_steps_are_those_the_app_would_show(world, text, steps):
    assert model_parts.read(world.db, text, 'castle.mpd')['steps'] == steps


@pytest.mark.parametrize('text', [WITH_STEPS, SHARED_SUB])
def test_steps_equal_the_steps_view_after_a_conversion(world, monkeypatch, text):
    source = world.tmp / 'source.mpd'
    source.write_text(text, encoding='utf-8')
    out = world.tmp / 'converted'
    out.mkdir()
    convert(source, FIXTURE_LDRAW, out, '1')
    sidecar = json.loads((out / '1.bw.json').read_text(encoding='utf-8'))
    monkeypatch.setattr(models3d, 'get', lambda _db, _id, **_kw: {'id': 1, 'state': 'ready'})
    monkeypatch.setattr(models3d, 'sidecar', lambda _db, _id: sidecar)
    monkeypatch.setattr(models3d, 'placements', lambda _db, _id: [None] * len(sidecar['inst']))
    shown = models3d.steps(world.db, 1)
    assert shown['kind'] == 'steps'
    assert model_parts.read(world.db, text, 'source.mpd')['steps'] == len(shown['steps'])


def test_pieces_add_up_with_an_inferred_and_an_unmatched_line(world, monkeypatch):
    statuses = {'bwt-box.dat': 'matched', 'bwt-wedge.dat': 'inferred', 'bwt-combo.dat': 'unmatched'}

    class Resolver:
        def __init__(self, _db):
            pass

        def resolve(self, part_id, _colour):
            return SimpleNamespace(status=statuses[part_id], item_id=1, color_id=1)

    monkeypatch.setattr(model_parts.ldraw, 'Resolver', Resolver)
    result = model_parts.read(world.db, FIXTURE_MPD.read_text(encoding='utf-8'), 'fixture.mpd')
    assert result['counts'] == {'matched': 2, 'inferred': 1, 'unmatched': 1}         # lines
    assert result['pieces'] == {'total': 8, 'matched': 7, 'not_matched': 1}          # pieces


def test_a_file_without_parts_is_not_refused(world):
    result = model_parts.read(world.db, '0 Castle\n', 'castle.ldr')
    assert result['lines'] == []
    assert result['pieces'] == {'total': 0, 'matched': 0, 'not_matched': 0}
    assert (result['steps'], result['name']) == (0, 'Castle')


def test_ldr_and_io_give_the_same_answer(world):
    text = _text('0 Castle', '0 Name: castle.ldr', '0 Author: Anna', '0 !LICENSE CC BY 4.0', _place(0), '0 STEP', _place(100))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        zf.writestr('model.ldr', text.encode('utf-8-sig'))
    result = model_parts.read(world.db, buffer.getvalue(), 'other.io')
    assert result == model_parts.read(world.db, text, 'castle.ldr')
    assert (result['steps'], result['name'], result['builder'], result['licence']) == (2, 'Castle', 'Anna', 'CC BY 4.0')


@pytest.mark.parametrize('header, expected', [
    (['0 Castle', '0 Name: castle.ldr', '0 Author: Anna', '0 !LICENSE Own words'], ('Castle', 'Anna', 'Own words')),
    ([], (None, None, None)),
    (['0', '0 Name:', '0 Author:  ', '0 !LICENSE '], (None, None, None)),
    (['0 ' + 'n' * 300, '0 Author: ' + 'a' * 300, '0 !LICENSE ' + 'l' * 300], ('n' * 120, 'a' * 120, 'l' * 120)),
    (['0 Cas\x07tle\x1b', '0 Author: An\x07na\x85', '0 !LICENSE Own\x01 words'], ('Castle', 'Anna', 'Own words')),
    (['0 \x07', '0 Author: \x07', '0 !LICENSE \x07'], (None, None, None)),
])
def test_name_builder_and_licence_of_the_file(world, header, expected):
    result = model_parts.read(world.db, _text(*header, _place(0)), 'upload.ldr')
    assert (result['name'], result['builder'], result['licence']) == expected


@pytest.mark.parametrize('lines, name', [
    (['0 FILE main.ldr', '0 Castle', '0 Name: main.ldr'], 'Castle'),
    (['\ufeff0 Castle'], 'Castle'),
    (['0 Untitled', '0 Name: Castle'], 'Castle'),                        # no title, so the name line
    (['0 Castle', '0 Name: Tower'], 'Castle'),
    (['0 Name: Castle'], 'Castle'),
    (['0 // made by hand', '0 !LDRAW_ORG Model', '0 BFC CERTIFY CCW', '0 Castle'], 'Castle'),
    (['0 FILE model.ldr', '0 Untitled Model', '0 Name:  model.ldr', '0 Author:', '0 CustomBrick'], None),
    (['0 model.ldr'], None),
    (['0 C:\\Users\\anna\\castle.ldr'], None),
    (['0 C:\\' + 'folder\\' * 40 + 'castle.ldr'], None),
    (['0 C:\\' + 'folder\\' * 800 + 'castle.ldr'], None),              # the ending lies beyond the part of the line that is read
    ([_place(0), '0 Castle'], None),                                     # after the first part: not the header
    (['0 STEP', '0 Castle'], None),
    (['0 FILE main.ldr', '0 FILE tower.ldr', '0 Tower'], None),          # the title of a sub-model
])
def test_title_of_the_main_model(lines, name):
    assert omr.read_title_text(_text(*lines)) == name


def test_header_of_a_text_and_of_a_path_are_the_same(tmp_path):
    text = '\ufeff0 Castle\r\n0 Author: Anna\r\n0 !LICENSE Redistributable under CCAL version 2.0 : see CAreadme.txt\r\n'
    path = tmp_path / 'castle.ldr'
    path.write_bytes(text.encode('utf-8'))
    assert omr.read_header_text(text) == omr.read_header(path) == {'author': 'Anna', 'licence': 'CC BY 2.0'}


def test_reading_stores_no_row_and_leaves_no_file(world, monkeypatch):
    temp = world.tmp / 'temporary'
    temp.mkdir()
    monkeypatch.setattr(model_parts.tempfile, 'tempdir', str(temp))
    database = world.tmp / 'collection.db'

    def state():
        tables = [row[0] for row in world.db.execute("SELECT name FROM main.sqlite_master WHERE type='table' ORDER BY name")]
        rows = {name: world.db.execute(f'SELECT count(*) FROM main."{name}"').fetchone()[0] for name in tables}
        files = {path for path in world.tmp.rglob('*') if not path.name.endswith(('-shm', '-wal', '-journal'))}
        return rows, files, database.read_bytes(), world.db.total_changes

    before = state()
    model_parts.read(world.db, WITH_STEPS, 'castle.ldr')
    assert state() == before
    assert list(temp.iterdir()) == []
