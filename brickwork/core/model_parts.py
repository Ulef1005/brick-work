"""Read an uploaded LDraw model into a resolved parts list (#1494, #1496)."""

from pathlib import Path
import tempfile

from . import io_file
from ..ldraw3d.parts import parts_list
from ..store4 import ldraw, ldraw_library
from ..store4.cli import Paths

MAX_MODEL_BYTES = 5 * 1024 * 1024
MAX_WARNINGS = 100   # a 5 MB file of bad lines would otherwise answer with millions of warnings
ALLOWED_EXTENSIONS = ('.ldr', '.mpd', '.io')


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
        raw_lines, warnings = parts_list(model_path, library_dir)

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

    if len(warnings) > MAX_WARNINGS:
        warnings = warnings[:MAX_WARNINGS] + [f'{len(warnings) - MAX_WARNINGS} more warnings not shown']
    return {'lines': lines, 'warnings': warnings, 'counts': counts}
