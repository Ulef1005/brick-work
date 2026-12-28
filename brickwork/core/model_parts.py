"""Read an uploaded LDraw model into a resolved parts list (#1494, #1496)."""

import json
import logging
from pathlib import Path
import subprocess
import sys
import tempfile

from . import errors, io_file
from .instruction_thumbnails import CHILD_ENV
from ..store4 import ldraw, ldraw_library, omr
from ..store4.cli import Paths

logger = logging.getLogger(__name__)

MAX_MODEL_BYTES = 5 * 1024 * 1024
MAX_WARNINGS = 100   # a 5 MB file of bad lines would otherwise answer with millions of warnings
ALLOWED_EXTENSIONS = ('.ldr', '.mpd', '.io')
CHILD_MEMORY = 1536 * 1024 * 1024   # address space of the parsing child
CHILD_CPU = 60                      # CPU seconds of the parsing child
CHILD_TIMEOUT = 90                  # wall seconds the parent waits for it
TOO_LARGE_MESSAGE = 'The model file is too large to read'


def require_library(db):
    """The current LDraw parts library of this store; without one it is `errors.PartsLibraryMissing`."""
    db_file = Path(db.execute('PRAGMA database_list').fetchone()[2]).resolve()
    library = ldraw_library.current(Paths(db_file.parent))
    if library is None:
        raise errors.PartsLibraryMissing('The LDraw parts library is not downloaded')
    return library


def read(db, text, name) -> dict:
    """What is in an uploaded LDraw model or Studio file; nothing is stored.

    `lines` is the parts list resolved to items and colours, `warnings` what the parser says, `counts` the LINES per status.
    `pieces` counts the pieces: `total`, `matched` (matched and inferred) and `not_matched`. `steps` is the number of building steps
    the app shows for the model once it is converted, 0 without step markers. `name`, `builder` and `licence` are what the file
    says of itself, each `None` when it does not. A missing parts library is `errors.PartsLibraryMissing`, any other refusal a plain `ValueError`."""
    library_dir = require_library(db)['dir']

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
        raw_lines, warnings, steps = _parse_in_child(model_path, library_dir)

    resolver = ldraw.Resolver(db)
    lines = []
    counts = {'matched': 0, 'inferred': 0, 'unmatched': 0}
    pieces = {'total': 0, 'matched': 0, 'not_matched': 0}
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
        pieces['total'] += line['quantity']
        pieces['not_matched' if status == 'unmatched' else 'matched'] += line['quantity']
        lines.append({
            'item_id': item_id,
            'color_id': color_id,
            'quantity': line['quantity'],
            'ldraw_part': line['part'],
            'ldraw_colour': line['colour'],
            'status': status,
        })

    header = omr.read_header_text(text)
    return {
        'lines': lines,
        'warnings': warnings,
        'counts': counts,
        'pieces': pieces,
        'steps': steps,
        'name': omr.read_title_text(text),
        'builder': omr.clean_value(header['author']),
        'licence': omr.clean_value(header['licence']),
    }


def _parse_in_child(model_path, library_dir):
    """The model loaded once in a bounded child process: `(lines, warnings, steps)`, the warnings already capped."""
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
        return data['lines'], data['warnings'], data['steps']
    detail = proc.stderr.decode('utf-8', errors='replace')
    if proc.returncode == 2:                             # the parser refused the model
        raise ValueError(detail)
    if proc.returncode == 3 or proc.returncode < 0:      # out of memory, or killed by a signal
        raise ValueError(TOO_LARGE_MESSAGE)
    logger.warning('The model parts child failed with exit code %s: %s', proc.returncode, detail)
    raise RuntimeError('The model parts child failed')
