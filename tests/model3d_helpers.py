"""Test helpers for seeding `set_model` rows and fixture files under `media_root(db)`."""
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile

from brickwork.core import models3d
from brickwork.core.media import media_root
from brickwork.store4 import ldraw
from brickwork.store4.connect import now as utc_now

FIXTURES_ROOT = Path(__file__).resolve().parent / 'fixtures'
FIXTURE_DIR = FIXTURES_ROOT / 'model3d'
_FIXTURE_STEMS = {
    'model3d': 'fixture',
    'model3d_ties': 'model',
}
_READY_SUFFIXES = ('.glb', '.glb.gz', '.bw.json', '.mpd')
_DEFAULT_TIES_PARTS = {
    'bwt-box': '3001',
    'bwt-wedge': '3023',
    'bwt-combo': 'bwt-combo',
    'bwt-split-a': 'bwt-split-a',
    'bwt-split-b': 'bwt-split-b',
    'bwt-fig-torso': 'bwt-fig-torso',
    'bwt-fig-arm': 'bwt-fig-arm',
    'bwt-fig-hand': 'bwt-fig-hand',
    'bwt-fig-hips': 'bwt-fig-hips',
    'bwt-fig-leg': 'bwt-fig-leg',
    'bwt-fig-head': 'bwt-fig-head',
}
_DEFAULT_TIES_COLOURS = {1: '1', 2: '2', 4: '4'}


def _pytest_basetemp():
    tokens = shlex.split(os.environ.get('PYTEST_ADDOPTS', '')) + list(sys.argv[1:])
    basetemp = None
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == '--basetemp' and i + 1 < len(tokens):
            basetemp = tokens[i + 1]
            i += 2
            continue
        if tok.startswith('--basetemp='):
            basetemp = tok.split('=', 1)[1]
        i += 1
    return Path(basetemp).resolve() if basetemp else None


def _require_temp_media_root(root, tmp_path=None):
    resolved = Path(root).resolve()
    allowed = {Path(tempfile.gettempdir()).resolve(), Path('/tmp').resolve()}
    basetemp = _pytest_basetemp()
    if basetemp is not None:
        allowed.add(basetemp)
    if tmp_path is not None:
        allowed.add(Path(tmp_path).resolve().parent)
    if not any(resolved.is_relative_to(base) for base in allowed):
        raise RuntimeError(f'Refusing to write test media outside temp area: {resolved}')


def add_model(db, item_id, state='ready', fixture='model3d', tmp_path=None, **fields):
    """Insert a `set_model` row for `item_id` and copy fixture files into `media_root(db)` as needed.

    Relative `data/models/<id>.*` paths are stored in `source_path`/`glb_path` and resolved against
    `media_root(db)` when writing `<stem>.mpd` (`pending`/`failed`/`ready`) and the converted
    `<stem>.glb`, `<stem>.glb.gz`, `<stem>.bw.json` files (`ready`).
    """
    if fixture not in _FIXTURE_STEMS:
        raise ValueError(f'Unknown model3d fixture {fixture!r}')
    fixture_dir = FIXTURES_ROOT / fixture
    stem = _FIXTURE_STEMS[fixture]
    will_copy = state == 'ready' or (state in ('pending', 'failed') and 'source_path' not in fields)
    root = media_root(db)
    if will_copy:
        _require_temp_media_root(root, tmp_path=tmp_path)

    raw_fetched = fields.get('fetched_at')
    fetched_at = models3d._now_iso(raw_fetched) if raw_fetched is not None else utc_now()
    position = fields.get('position', 0)
    raw_flags = fields.get('flags', [])
    flags_json = None if raw_flags is None else (raw_flags if isinstance(raw_flags, str) else json.dumps(list(raw_flags)))

    if state == 'none':
        omr_file = fields.get('omr_file')
        omr_url = fields.get('omr_url', 'https://library.ldraw.org/omr/set/1000-1')
        title = fields.get('title')
    else:
        if 'omr_file' in fields:
            omr_file = fields['omr_file']
        else:
            existing_count = db.execute(
                "SELECT count(*) FROM set_model WHERE item_id=? AND omr_file IS NOT NULL",
                (item_id,),
            ).fetchone()[0]
            omr_file = f'{stem}.mpd' if existing_count == 0 else f'{stem}-{existing_count}.mpd'
        omr_url = fields.get('omr_url', f'https://library.ldraw.org/omr/download/{omr_file}')
        title = fields.get('title', 'Fixture Model')

    author = fields.get('author', 'Fixture Author' if state in ('pending', 'ready', 'failed') else None)
    licence = fields.get('licence', 'CC-BY-4.0' if state in ('pending', 'ready', 'failed') else None)
    converter_version = fields.get('converter_version', '1.0' if state in ('ready', 'failed') else None)
    library_version = fields.get('library_version', '2025-01' if state in ('ready', 'failed') else None)
    triangles = fields.get('triangles', 12 if state == 'ready' else None)
    if 'converted_at' in fields:
        raw_converted = fields['converted_at']
        converted_at = models3d._now_iso(raw_converted) if raw_converted is not None else None
    else:
        converted_at = fetched_at if state == 'ready' else None

    insert_source = fields['source_path'] if 'source_path' in fields else ('data/models/_placeholder.mpd' if state in ('pending', 'ready') else None)
    insert_glb = fields['glb_path'] if 'glb_path' in fields else ('data/models/_placeholder.glb' if state == 'ready' else None)

    cur = db.execute(
        'INSERT INTO set_model('
        'item_id, position, omr_file, omr_url, title, flags, author, licence, '
        'source_path, glb_path, state, converter_version, library_version, triangles, fetched_at, converted_at'
        ') VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
            item_id, position, omr_file, omr_url, title, flags_json, author, licence,
            insert_source, insert_glb, state,
            converter_version, library_version, triangles, fetched_at, converted_at,
        ),
    )
    model_id = cur.lastrowid

    source_path = fields.get('source_path')
    glb_path = fields.get('glb_path')
    dest_dir = root / 'data' / 'models'

    if state == 'ready':
        dest_dir.mkdir(parents=True, exist_ok=True)
        for suffix in _READY_SUFFIXES:
            shutil.copyfile(fixture_dir / f'{stem}{suffix}', dest_dir / f'{model_id}{suffix}')
        source_path = source_path if 'source_path' in fields else f'data/models/{model_id}.mpd'
        glb_path = glb_path if 'glb_path' in fields else f'data/models/{model_id}.glb'
    elif state in ('pending', 'failed') and 'source_path' not in fields:
        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(fixture_dir / f'{stem}.mpd', dest_dir / f'{model_id}.mpd')
        source_path = f'data/models/{model_id}.mpd'

    if source_path != insert_source or glb_path != insert_glb:
        db.execute('UPDATE set_model SET source_path=?, glb_path=? WHERE id=?', (source_path, glb_path, model_id))

    return models3d.get(db, model_id)


def add_converted_ties_model(db, item_id, mpd_text, tmp_path, *, ldraw_dir=None):
    """Insert a `ready` model row and convert `mpd_text` through `brickwork.ldraw3d` in temp storage."""
    from brickwork.ldraw3d.write import convert

    model = add_model(db, item_id, state='ready', fixture='model3d_ties', tmp_path=tmp_path)
    root = media_root(db)
    _require_temp_media_root(root, tmp_path=tmp_path)
    dest_dir = root / 'data' / 'models'
    mpd_path = Path(tmp_path) / f'{model["id"]}.mpd'
    mpd_path.write_text(mpd_text, encoding='utf-8')
    (dest_dir / f'{model["id"]}.mpd').write_text(mpd_text, encoding='utf-8')
    lib_dir = Path(ldraw_dir) if ldraw_dir is not None else (FIXTURES_ROOT / 'model3d_ties' / 'ldraw')
    convert(mpd_path, lib_dir, dest_dir, str(model['id']))
    return model


def add_ties_mapping(db, parts=None, colours=None, *, build_id=None):
    """Insert `catalogue.ldraw_part` and `catalogue.ldraw_color` rows for `model3d_ties` without creating items."""
    parts_map = _DEFAULT_TIES_PARTS if parts is None else parts
    colours_map = _DEFAULT_TIES_COLOURS if colours is None else colours
    if build_id is None:
        row = db.execute('SELECT max(id) FROM catalogue.build').fetchone()
        build_id = row[0] if row and row[0] is not None else 1

    for raw_ldraw_id, target in parts_map.items():
        ldraw_id, _ = ldraw.normalise(raw_ldraw_id)
        if isinstance(target, int) and not isinstance(target, bool):
            target_item_id = target
        else:
            row = db.execute(
                "SELECT id FROM catalogue.item WHERE born_provider='rebrickable' AND born_namespace='parts' AND born_key=?",
                (str(target),),
            ).fetchone()
            if row is None:
                raise ValueError(f'No catalogue part for {raw_ldraw_id!r} -> {target!r}')
            target_item_id = row[0]
        db.execute('DELETE FROM catalogue.ldraw_part WHERE ldraw_id=?', (ldraw_id,))
        db.execute('INSERT INTO catalogue.ldraw_part(ldraw_id, item_id, is_import, is_export, build_id) VALUES(?, ?, 1, 1, ?)', (ldraw_id, target_item_id, build_id))

    for code, target in colours_map.items():
        ldraw_code = int(code)
        if isinstance(target, int) and not isinstance(target, bool):
            target_color_id = target
        else:
            row = db.execute("SELECT id FROM catalogue.color WHERE born_provider='rebrickable' AND born_key=?", (str(target),)).fetchone()
            if row is None:
                raise ValueError(f'No catalogue colour for {code!r} -> {target!r}')
            target_color_id = row[0]
        db.execute('DELETE FROM catalogue.ldraw_color WHERE ldraw_code=?', (ldraw_code,))
        db.execute(
            "INSERT INTO catalogue.ldraw_color(ldraw_code, color_id, is_import, is_export, status, inverse_preferred, build_id) VALUES(?, ?, 1, 1, 'matched', 1, ?)",
            (ldraw_code, target_color_id, build_id),
        )
