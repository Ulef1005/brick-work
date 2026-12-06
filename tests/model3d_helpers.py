"""Test helpers for seeding `set_model` rows and fixture files under `media_root(db)`."""
import json
from pathlib import Path
import shutil
import tempfile

from brickwork.core import models3d
from brickwork.core.media import media_root
from brickwork.store4.connect import now as utc_now

FIXTURE_DIR = Path(__file__).resolve().parent / 'fixtures' / 'model3d'
_READY_FIXTURES = (
    ('fixture.glb', '.glb'),
    ('fixture.glb.gz', '.glb.gz'),
    ('fixture.bw.json', '.bw.json'),
    ('fixture.mpd', '.mpd'),
)


def _require_temp_media_root(root):
    resolved = root.resolve()
    allowed = {Path(tempfile.gettempdir()).resolve(), Path('/tmp').resolve()}
    if not any(resolved.is_relative_to(base) for base in allowed):
        raise RuntimeError(f'Refusing to write test media outside temp area: {resolved}')


def add_model(db, item_id, state='ready', **fields):
    """Insert a `set_model` row for `item_id` and copy fixture files into `media_root(db)` as needed.

    Relative `data/models/<id>.*` paths are stored in `source_path`/`glb_path` and resolved against
    `media_root(db)` when writing `fixture.mpd` (`pending`/`failed`/`ready`) and the converted
    `fixture.glb`, `fixture.glb.gz`, `fixture.bw.json` files (`ready`).
    """
    will_copy = state == 'ready' or (state in ('pending', 'failed') and 'source_path' not in fields)
    root = media_root(db)
    if will_copy:
        _require_temp_media_root(root)

    raw_fetched = fields.get('fetched_at')
    fetched_at = models3d._now_iso(raw_fetched) if raw_fetched is not None else utc_now()
    position = fields.get('position', 0)
    raw_flags = fields.get('flags', [])
    flags_json = raw_flags if isinstance(raw_flags, str) else json.dumps(list(raw_flags))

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
            omr_file = 'fixture.mpd' if existing_count == 0 else f'fixture-{existing_count}.mpd'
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

    cur = db.execute(
        'INSERT INTO set_model('
        'item_id, position, omr_file, omr_url, title, flags, author, licence, '
        'source_path, glb_path, state, converter_version, library_version, triangles, fetched_at, converted_at'
        ') VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
            item_id, position, omr_file, omr_url, title, flags_json, author, licence,
            fields.get('source_path'), fields.get('glb_path'), state,
            converter_version, library_version, triangles, fetched_at, converted_at,
        ),
    )
    model_id = cur.lastrowid

    source_path = fields.get('source_path')
    glb_path = fields.get('glb_path')
    dest_dir = root / 'data' / 'models'

    if state == 'ready':
        dest_dir.mkdir(parents=True, exist_ok=True)
        for src_name, suffix in _READY_FIXTURES:
            shutil.copyfile(FIXTURE_DIR / src_name, dest_dir / f'{model_id}{suffix}')
        source_path = source_path if 'source_path' in fields else f'data/models/{model_id}.mpd'
        glb_path = glb_path if 'glb_path' in fields else f'data/models/{model_id}.glb'
    elif state in ('pending', 'failed') and 'source_path' not in fields:
        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIXTURE_DIR / 'fixture.mpd', dest_dir / f'{model_id}.mpd')
        source_path = f'data/models/{model_id}.mpd'

    if source_path != fields.get('source_path') or glb_path != fields.get('glb_path'):
        db.execute('UPDATE set_model SET source_path=?, glb_path=? WHERE id=?', (source_path, glb_path, model_id))

    return models3d.get(db, model_id)
