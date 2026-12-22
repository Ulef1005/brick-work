"""Read an uploaded LDraw model into a resolved parts list (#1494, #1496)."""

import json
import logging
from pathlib import Path
import subprocess
import sys
import tempfile

from . import io_file
from .instruction_thumbnails import CHILD_ENV
from ..store4 import ldraw, ldraw_library
from ..store4.cli import Paths

logger = logging.getLogger(__name__)

MAX_MODEL_BYTES = 5 * 1024 * 1024
MAX_WARNINGS = 100   # a 5 MB file of bad lines would otherwise answer with millions of warnings
ALLOWED_EXTENSIONS = ('.ldr', '.mpd', '.io')
CHILD_MEMORY = 1536 * 1024 * 1024   # address space of the parsing child
CHILD_CPU = 60                      # CPU seconds of the parsing child
CHILD_TIMEOUT = 90                  # wall seconds the parent waits for it
TOO_LARGE_MESSAGE = 'The model file is too large to read'


def read(db, text, name) -> dict:
    """Validate an uploaded LDraw model, extract its parts list, and resolve items and colours."""
    db_file = Path(db.execute('PRAGMA database_list').fetchone()[2]).resolve()
    library = ldraw_library.current(Paths(db_file.parent))
    if library is None:
        raise ValueError('The LDraw parts library is not downloaded')
    library_dir = library['dir']

    if not isinstance(name, str) or not name.lower().endswith(ALLOWED_EXTENSIONS):
        raise ValueError('Model file must end in .ldr, .mpd or .io')
    filename = Path(name).name
    if not filename or '\x00' in filename or not filename.lower().endswith(ALLOWED_EXTENSIONS):
        raise ValueError('Model file must end in .ldr, .mpd or .io')

    if filename.lower().endswith('.io'):
        if not isinstance(text, bytes):
            raise ValueError('Studio file must be sent as bytes (text is only for .ldr or .mpd)')
        if len(text) > MAX_MODEL_BYTES:
            raise ValueError('Model file exceeds the 5 MB size limit')
        text = io_file.model_text(text)
        filename = filename[:-3] + '.ldr'

    if isinstance(text, bytes):
        try:
            text = text.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('Model file must be valid UTF-8 text') from None
    elif not isinstance(text, str):
        raise ValueError('Model text must be a string or UTF-8 bytes')
    if '\x00' in text:
        raise ValueError('Model file must not contain NUL bytes')
    encoded = text.encode('utf-8')
    if len(encoded) > MAX_MODEL_BYTES:
        raise ValueError('Model file exceeds the 5 MB size limit')

    with tempfile.TemporaryDirectory() as tmp_dir:
        model_path = Path(tmp_dir) / ('upload' + filename[filename.rfind('.'):].lower())   # a fixed name: the upload's own can be too long for the file system
        model_path.write_bytes(encoded)
        raw_lines, warnings = _parse_in_child(model_path, library_dir)

    resolver = ldraw.Resolver(db)
    lines = []
    counts = {'matched': 0, 'inferred': 0, 'unmatched': 0}
    for line in raw_lines:
        resolved = resolver.resolve(line['part'], line['colour'])
        status = resolved.status
        if status == 'unmatched':
            item_id = None
            color_id = None
        else:
            item_id = resolved.item_id
            color_id = resolved.color_id
        counts[status] += 1
        lines.append({
            'item_id': item_id,
            'color_id': color_id,
            'quantity': line['quantity'],
            'ldraw_part': line['part'],
            'ldraw_colour': line['colour'],
            'status': status,
        })

    return {'lines': lines, 'warnings': warnings, 'counts': counts}


def _parse_in_child(model_path, library_dir):
    """`ldraw3d.parts.parts_list` in a bounded child process: `(lines, warnings)`, the warnings already capped."""
    try:
        proc = subprocess.run(
            [
                sys.executable,
                '-m',
                'brickwork.core.model_parts_child',
                str(model_path),
                str(Path(library_dir).resolve()),
                str(CHILD_MEMORY),
                str(CHILD_CPU),
            ],
            cwd=str(Path(__file__).resolve().parents[2]),
            timeout=CHILD_TIMEOUT,
            env=CHILD_ENV,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ValueError(TOO_LARGE_MESSAGE) from None
    except OSError as error:
        logger.warning('The model parts child could not be started: %s', error)
        raise ValueError(TOO_LARGE_MESSAGE) from None
    if proc.returncode == 0:
        data = json.loads(proc.stdout)
        return data['lines'], data['warnings']
    detail = proc.stderr.decode('utf-8', errors='replace')
    if proc.returncode == 2:                             # the parser refused the model
        raise ValueError(detail)
    if proc.returncode == 3 or proc.returncode < 0:      # out of memory, or killed by a signal
        raise ValueError(TOO_LARGE_MESSAGE)
    logger.warning('The model parts child failed with exit code %s: %s', proc.returncode, detail)
    raise RuntimeError('The model parts child failed')
