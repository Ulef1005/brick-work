"""OMR (LDraw Official Model Repository) list parser and LDraw header reader."""
import csv
import io
import re
from urllib.parse import unquote

LIST_URL = 'https://library.ldraw.org/omr.csv'
LIST_LIMIT = 8 * 1024 * 1024
MIN_ROWS = 1000                                 # the real list has about 1,900 rows; far fewer is not the whole list
MIN_SHARE = 0.8                                 # of the rows of the last good list
LIST_HEADER = ['set_number', 'set_name', 'model_name', 'model_url', 'missing_parts', 'missing_patterns', 'missing_stickers']
FILES_URL = 'https://library.ldraw.org/media/omr_models'
FLAGS = ('alternate', 'missing_parts', 'patterns', 'stickers')
MAIN_MODEL = 'Main Model'
HEADER_MAX_LINES = 100
HEADER_LINE_LIMIT = 4096
HEADER_VALUE_LIMIT = 120
ERROR_TEXT_LIMIT = 120
OMR_SETS_URL = 'https://library.ldraw.org/omr/sets'

_MODEL_URL_RE = re.compile(re.escape(FILES_URL) + r'/([0-9]{1,9})/([^/?#]+)\.mpd(?:\?v=[0-9]+)?')
_FILE_STEM_RE = re.compile(r'[A-Za-z0-9._()+%-]{1,120}')
_CCAL_20 = 'Redistributable under CCAL version 2.0 : see CAreadme.txt'
NAME_MAX_LENGTH = 1000      # a longer title line is no name
# Not a name: a file name (`model.ldr`), or what a program writes for a model without a name (`Untitled Model`).
_NO_NAME_RE = re.compile(r'.*\.(?:ldr|mpd|io|dat|l3b|lxf)|(?:untitled|new|unnamed)(?: model| file)?(?: ?\(?[0-9]+\)?)?|model', re.IGNORECASE)


class OmrError(Exception):
    """Raised when an OMR response is malformed or unexpected."""


class OmrHttpStatus(Exception):
    """Raised by an OMR transport for a non-200 HTTP response."""

    def __init__(self, status, message=None):
        self.status = status
        super().__init__(message or f'OMR returned HTTP {status}')


def parse_model_url(url):
    """`(id, file name, url without its version)`; the version is dropped so that the url stays the one already stored."""
    match = _MODEL_URL_RE.fullmatch(url)
    if not match:
        raise OmrError(f'Invalid model URL: {url[:ERROR_TEXT_LIMIT]!r}')
    omr_id = int(match.group(1))
    stem = match.group(2)
    decoded_stem = unquote(stem)
    if (
        not _FILE_STEM_RE.fullmatch(stem)
        or '..' in stem
        or not decoded_stem
        or decoded_stem == '.'
        or '/' in decoded_stem
        or '\\' in decoded_stem
        or '..' in decoded_stem
        or any(ord(ch) < 32 or 0x7F <= ord(ch) <= 0x9F for ch in decoded_stem)
    ):
        raise OmrError(f'Invalid model file stem: {stem[:ERROR_TEXT_LIMIT]!r}')
    return omr_id, f'{stem}.mpd', f'{FILES_URL}/{omr_id}/{stem}.mpd'


def _parse_row(row):
    if len(row) != len(LIST_HEADER):
        raise OmrError(f'{len(row)} columns, not {len(LIST_HEADER)}')
    number, title = row[0].strip(), ' '.join(row[2].split())
    if not number:
        raise OmrError('No set number')
    if not title:
        raise OmrError('No model name')
    omr_id, file_name, url = parse_model_url(row[3])
    flags = [] if title == MAIN_MODEL else ['alternate']
    for flag, value in zip(FLAGS[1:], row[4:]):
        if value not in ('true', 'false'):
            raise OmrError(f'Invalid value {value[:ERROR_TEXT_LIMIT]!r} for {flag}')
        if value == 'true':
            flags.append(flag)
    return number, {'omr_id': omr_id, 'file': file_name, 'url': url, 'title': title, 'flags': flags}


def parse_list(raw, *, previous=0):
    """The models of every set in the OMR's list, `{set_number: [model, ...]}`, the main model first and then by id.

    One bad row refuses the whole list, and so does a list much shorter than the `previous` one: a set that is wrongly
    missing here would be stored as a set without a model."""
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise OmrError('The list is not UTF-8') from exc
    if not text.endswith('\n'):
        raise OmrError('The list is cut off')
    reader = csv.reader(io.StringIO(text, newline=''), strict=True)
    found, rows = {}, 0
    try:
        if next(reader, None) != LIST_HEADER:
            raise OmrError('The list has another header')
        for row in reader:
            rows += 1
            try:
                number, model = _parse_row(row)
            except OmrError as exc:
                raise OmrError(f'Line {reader.line_num}: {exc}') from exc
            files = found.setdefault(number, {})
            known = files.get(model['file'])
            if known is None or model['omr_id'] > known['omr_id']:       # a file name listed twice: the newest upload
                files[model['file']] = model
    except csv.Error as exc:
        raise OmrError(f'Line {reader.line_num}: {exc}') from exc
    if rows < MIN_ROWS or rows < MIN_SHARE * previous:
        raise OmrError(f'The list has only {rows} rows')
    return {
        number: sorted(files.values(), key=lambda model: (model['title'] != MAIN_MODEL, model['omr_id']))
        for number, files in found.items()
    }


def _header_lines(handle):
    """The stripped lines among the first 100 reads of an open LDraw text; the rest of an over-long line is left out."""
    in_long_line = False
    for _ in range(HEADER_MAX_LINES):
        line = handle.readline(HEADER_LINE_LIMIT)
        if not line:
            return
        was_long_line = in_long_line
        in_long_line = not line.endswith('\n')
        if not was_long_line:
            yield line.strip()


def _text_handle(text):
    """An LDraw text as an open file: no byte order mark, every line end read as a newline."""
    return io.StringIO(text.removeprefix('\ufeff'), newline=None)


def _author_and_licence(handle):
    """The author and licence an open LDraw text gives, each `None` when it does not."""
    author = None
    licence = None
    seen_author = False
    seen_licence = False
    for stripped in _header_lines(handle):
        if not seen_author and stripped.startswith('0 Author:'):
            seen_author = True
            value = stripped[len('0 Author:'):].strip()
            if value:
                author = value[:HEADER_VALUE_LIMIT]
        elif not seen_licence and (
            stripped == '0 !LICENSE' or stripped.startswith(('0 !LICENSE ', '0 !LICENSE\t'))
        ):
            seen_licence = True
            raw = stripped[len('0 !LICENSE'):].strip()
            if raw == _CCAL_20:
                licence = 'CC BY 2.0'
            elif 'CC BY 4.0' in raw:
                licence = 'CC BY 4.0'
            elif raw:
                licence = raw[:HEADER_VALUE_LIMIT]
        if seen_author and seen_licence:
            break
    return {'author': author, 'licence': licence}


def read_header(path):
    """Read author and licence from the first 100 lines of an LDraw model file."""
    with open(path, 'r', encoding='utf-8-sig', errors='replace') as handle:
        return _author_and_licence(handle)


def read_header_text(text):
    """The author and licence of an LDraw model given as text, by the rules of `read_header`."""
    return _author_and_licence(_text_handle(text))


def clean_value(value):
    """A header value as one short line: no control characters, trimmed, at most `HEADER_VALUE_LIMIT` long; `None` when nothing is left."""
    if value is None:
        return None
    text = ''.join(ch for ch in value.replace('\t', ' ') if not (ord(ch) < 32 or 0x7F <= ord(ch) <= 0x9F))
    return text.strip()[:HEADER_VALUE_LIMIT].strip() or None


def _model_name(value):
    """`value` as a model's name, or `None` when it is blank, a file name, the stand-in of a program for a model without a name, or
    so long that it is no name (and may be a path whose ending was cut off with the rest of its line)."""
    if len(value) > NAME_MAX_LENGTH:
        return None
    name = clean_value(value)
    if name is None or _NO_NAME_RE.fullmatch(name) or _NO_NAME_RE.fullmatch(value.strip()):     # the whole value too: a cut path has lost its ending
        return None
    return name


def read_title_text(text):
    """The name of the main model of an LDraw text, or `None`.

    It is the first description line (`0 <text>`) that stands before the `0 Name:` and `0 Author:` lines. Without one it is
    the `0 Name:` line. The header of the main model ends at its first part, its first step or the next `0 FILE`."""
    named = None
    title_open = True
    seen_file = False
    for line in _header_lines(_text_handle(text)):
        if not line:
            continue
        kind, _, rest = line.replace('\t', ' ').partition(' ')
        if kind != '0':
            break
        rest = rest.strip()
        word = rest.partition(' ')[0]
        if word == 'FILE':
            if seen_file:
                break
            seen_file = True
        elif rest == 'STEP' or word == 'ROTSTEP':
            break
        elif rest.startswith('Name:'):
            title_open = False
            named = named or _model_name(rest[len('Name:'):])
        elif rest.startswith('Author:'):
            title_open = False
        elif title_open and clean_value(rest) and word != 'BFC' and not rest.startswith(('!', '//')):
            title = _model_name(rest)
            if title is not None:
                return title
            title_open = False
    return named
