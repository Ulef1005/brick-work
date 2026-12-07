"""OMR (LDraw Official Model Repository) HTML lookup and LDraw header reader."""
from html.parser import HTMLParser
import re
from urllib.parse import unquote, urlsplit

PAGE_LIMIT = 2 * 1024 * 1024
MAX_MODELS = 50
MAX_DIV_DEPTH = 200
HEADER_MAX_LINES = 100
HEADER_LINE_LIMIT = 4096
HEADER_VALUE_LIMIT = 120
ERROR_TEXT_LIMIT = 120
OMR_SETS_URL = 'https://library.ldraw.org/omr/sets'

_SET_NO_RE = re.compile(r'[A-Za-z0-9._-]{1,40}')
_TILE_KEY_RE = re.compile(r'model-tile-(\d{1,9})')
_TILE_CLICK_RE = re.compile(r'openModal\((\d{1,9})\)')
_THUMB_PATH_RE = re.compile(r'/media/omr_models/(\d{1,9})/([^/]+)\.png')
_FILE_STEM_RE = re.compile(r'[A-Za-z0-9._()+%-]{1,120}')

_CELL_FLAGS = {
    'Missing Parts': 'missing_parts',
    'Missing Patterns': 'patterns',
    'Missing Stickers': 'stickers',
}
_CCAL_20 = 'Redistributable under CCAL version 2.0 : see CAreadme.txt'


class OmrError(Exception):
    """Raised when an OMR request or response is malformed or unexpected."""


class OmrHttpStatus(Exception):
    """Raised by an OMR transport for a non-200 HTTP response."""

    def __init__(self, status, message=None):
        self.status = status
        super().__init__(message or f'OMR returned HTTP {status}')


def _collapse(chunks):
    return ' '.join(''.join(chunks).split())


def _parse_thumbnail_src(src, expected_id):
    if not src:
        raise OmrError('Model tile thumbnail missing src')
    try:
        parts = urlsplit(src)
    except ValueError as exc:
        raise OmrError(f'Invalid thumbnail URL: {src[:ERROR_TEXT_LIMIT]!r}') from exc
    if parts.scheme != 'https' or parts.netloc != 'library.ldraw.org' or parts.fragment:
        raise OmrError(f'Invalid thumbnail URL: {src[:ERROR_TEXT_LIMIT]!r}')
    match = _THUMB_PATH_RE.fullmatch(parts.path)
    if not match:
        raise OmrError(f'Invalid thumbnail path: {src[:ERROR_TEXT_LIMIT]!r}')
    thumb_id = int(match.group(1))
    stem = match.group(2)
    if thumb_id != expected_id:
        raise OmrError(f'Thumbnail id {thumb_id} does not match tile id {expected_id}')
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
    return f'{stem}.mpd', f'https://library.ldraw.org/media/omr_models/{thumb_id}/{stem}.mpd'


class _OmrPageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tiles = []
        self.details = []
        self.has_no_models_yet = False
        self._seen_ids = set()
        self._seen_files = set()
        self._ignored_depth = 0
        self._button_depth = 0
        self._current_tile = None
        self._in_models = False
        self._pre_div_stack = []
        self._div_stack = []
        self._root_last_leaf = None
        self._in_span = False
        self._span_chunks = []
        self._current_detail = None

    def _finalize_detail(self):
        if self._current_detail is None:
            return
        if set(self._current_detail['cells']) != set(_CELL_FLAGS):
            raise OmrError('Incomplete model detail block')
        self.details.append(self._current_detail)
        self._current_detail = None

    def finish(self):
        self.close()
        if self._current_tile is not None:
            raise OmrError('Unclosed model tile')
        self._finalize_detail()

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self._ignored_depth += 1
            return
        if self._ignored_depth > 0:
            return

        attr_map = dict(attrs)
        if tag == 'button':
            if self._current_tile is not None:
                raise OmrError('Nested button in model tile')
            wire_key = (attr_map.get('wire:key') or '').strip()
            wire_click = (attr_map.get('wire:click') or '').strip()
            if wire_key.startswith('model-tile-') or wire_click.startswith('openModal('):
                m_key = _TILE_KEY_RE.fullmatch(wire_key)
                m_click = _TILE_CLICK_RE.fullmatch(wire_click)
                if not m_key or not m_click or m_key.group(1) != m_click.group(1):
                    raise OmrError('Malformed model tile button')
                omr_id = int(m_key.group(1))
                if omr_id in self._seen_ids:
                    raise OmrError(f'Duplicate OMR model id: {omr_id}')
                self._seen_ids.add(omr_id)
                if len(self._seen_ids) > MAX_MODELS:
                    raise OmrError('More than 50 models on OMR page')
                self._current_tile = {
                    'omr_id': omr_id,
                    'div_depth': 0,
                    'title_chunks': [],
                    'title': None,
                    'img': None,
                }
            else:
                self._button_depth += 1
            return

        if self._current_tile is not None:
            if tag == 'div':
                self._current_tile['div_depth'] += 1
                if self._current_tile['div_depth'] > MAX_DIV_DEPTH:
                    raise OmrError('HTML div nesting exceeds limit')
            elif tag == 'img':
                if self._current_tile['img'] is not None:
                    raise OmrError('Multiple thumbnails in model tile')
                self._current_tile['img'] = _parse_thumbnail_src(
                    attr_map.get('src'), self._current_tile['omr_id']
                )
            return

        if self._button_depth > 0:
            return

        if not self._in_models:
            if tag == 'div':
                if len(self._pre_div_stack) >= MAX_DIV_DEPTH:
                    raise OmrError('HTML div nesting exceeds limit')
                self._pre_div_stack.append({'chunks': [], 'has_child_div': False})
            return

        if tag == 'div':
            if len(self._pre_div_stack) + len(self._div_stack) >= MAX_DIV_DEPTH:
                raise OmrError('HTML div nesting exceeds limit')
            self._div_stack.append({
                'own_chunks': [],
                'all_chunks': [],
                'has_child_div': False,
                'span_label': None,
                'last_leaf': None,
            })
        elif tag == 'span' and self._div_stack:
            self._in_span = True
            self._span_chunks = []

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            if self._ignored_depth > 0:
                self._ignored_depth -= 1
            return
        if self._ignored_depth > 0:
            return

        if tag == 'button':
            if self._current_tile is not None:
                title = self._current_tile['title']
                img = self._current_tile['img']
                if not title:
                    raise OmrError('Model tile missing heading')
                if img is None:
                    raise OmrError('Model tile missing thumbnail')
                file_name, file_url = img
                if file_name in self._seen_files:
                    raise OmrError(f'Duplicate OMR model file: {file_name}')
                self._seen_files.add(file_name)
                self.tiles.append({
                    'omr_id': self._current_tile['omr_id'],
                    'file': file_name,
                    'url': file_url,
                    'title': title,
                })
                self._current_tile = None
            elif self._button_depth > 0:
                self._button_depth -= 1
            return

        if self._current_tile is not None:
            if tag == 'div' and self._current_tile['div_depth'] > 0:
                self._current_tile['div_depth'] -= 1
                if self._current_tile['div_depth'] == 0:
                    title = _collapse(self._current_tile['title_chunks'])
                    self._current_tile['title_chunks'] = []
                    if title:
                        if self._current_tile['title'] is not None:
                            raise OmrError('Multiple headings in model tile')
                        self._current_tile['title'] = title
            return

        if self._button_depth > 0:
            return

        if not self._in_models:
            if tag == 'div' and self._pre_div_stack:
                frame = self._pre_div_stack.pop()
                if self._pre_div_stack:
                    self._pre_div_stack[-1]['has_child_div'] = True
                text = _collapse(frame['chunks'])
                if text == 'Models':
                    self._in_models = True
                elif not frame['has_child_div'] and text == 'No Models Yet':
                    self.has_no_models_yet = True
            return

        if tag == 'span' and self._in_span:
            self._in_span = False
            label = _collapse(self._span_chunks)
            self._span_chunks = []
            if self._div_stack:
                frame = self._div_stack[-1]
                if frame['span_label'] is None:
                    frame['span_label'] = label
                elif frame['span_label'] in _CELL_FLAGS or label in _CELL_FLAGS:
                    raise OmrError('Unexpected span in model cell')
            return

        if tag == 'div' and self._div_stack:
            frame = self._div_stack.pop()
            if self._div_stack:
                self._div_stack[-1]['has_child_div'] = True
            own_text = _collapse(frame['own_chunks'])
            all_text = _collapse(frame['all_chunks'])
            label = frame['span_label']
            if label == 'Author:':
                self._finalize_detail()
                if self._div_stack:
                    heading = self._div_stack[-1]['last_leaf']
                    self._div_stack[-1]['last_leaf'] = None
                else:
                    heading = self._root_last_leaf
                    self._root_last_leaf = None
                if not heading:
                    raise OmrError('Detail block missing heading')
                self._current_detail = {'title': heading, 'cells': {}}
            elif label in _CELL_FLAGS:
                if self._current_detail is None:
                    raise OmrError('Model cell outside detail block')
                if label in self._current_detail['cells']:
                    raise OmrError(f'Duplicate cell {label!r}')
                if own_text not in ('Yes', 'No'):
                    raise OmrError(f'Invalid cell value {own_text[:ERROR_TEXT_LIMIT]!r} for {label!r}')
                self._current_detail['cells'][label] = own_text
            elif not frame['has_child_div']:
                if all_text == 'No Models Yet':
                    self.has_no_models_yet = True
                if all_text:
                    if self._div_stack:
                        self._div_stack[-1]['last_leaf'] = all_text
                    else:
                        self._root_last_leaf = all_text

    def handle_data(self, data):
        if self._ignored_depth > 0:
            return
        if self._current_tile is not None:
            if self._current_tile['div_depth'] > 0:
                self._current_tile['title_chunks'].append(data)
            return
        if self._button_depth > 0:
            return
        if not self._in_models:
            if self._pre_div_stack:
                self._pre_div_stack[-1]['chunks'].append(data)
            return
        if self._in_span:
            self._span_chunks.append(data)
        elif self._div_stack:
            self._div_stack[-1]['own_chunks'].append(data)
        if self._div_stack:
            self._div_stack[-1]['all_chunks'].append(data)


def lookup(number, fetch):
    """Fetch and parse the OMR set page for `number`."""
    if (
        not isinstance(number, str)
        or not _SET_NO_RE.fullmatch(number)
        or '..' in number
        or not any(ch.isalnum() for ch in number)
    ):
        raise OmrError(f'Invalid set number: {number!r}')
    omr_url = f'https://library.ldraw.org/omr/set/{number}'
    try:
        raw = fetch(omr_url, PAGE_LIMIT)
    except OmrHttpStatus as exc:
        if exc.status == 404:
            return {'answer': 'unknown', 'omr_url': OMR_SETS_URL}
        raise OmrError(f'OMR returned HTTP {exc.status}') from exc

    html_text = raw.decode('utf-8', errors='replace')
    parser = _OmrPageParser()
    try:
        parser.feed(html_text)
        parser.finish()
    except ValueError as exc:
        raise OmrError(f'Malformed OMR page: {exc}') from exc

    if len(parser.tiles) != len(parser.details):
        raise OmrError(f'Model tile count ({len(parser.tiles)}) != detail count ({len(parser.details)})')
    if parser.has_no_models_yet:
        if parser.tiles:
            raise OmrError('OMR page has both models and No Models Yet marker')
        return {'answer': 'none', 'omr_url': omr_url}
    if not parser.tiles:
        raise OmrError('OMR page has neither models nor No Models Yet marker')

    models = []
    for tile, detail in zip(parser.tiles, parser.details):
        if detail['title'] != tile['title']:
            raise OmrError(
                f"Detail heading {detail['title'][:ERROR_TEXT_LIMIT]!r} does not match "
                f"tile heading {tile['title'][:ERROR_TEXT_LIMIT]!r}"
            )
        flags = []
        if tile['title'] != 'Main Model':
            flags.append('alternate')
        cells = detail['cells']
        for label, flag in _CELL_FLAGS.items():
            if cells[label] == 'Yes':
                flags.append(flag)
        models.append({
            'omr_id': tile['omr_id'],
            'file': tile['file'],
            'url': tile['url'],
            'title': tile['title'],
            'flags': flags,
        })
    return {'answer': 'models', 'omr_url': omr_url, 'models': models}


def read_header(path):
    """Read author and licence from the first 100 lines of an LDraw model file."""
    author = None
    licence = None
    seen_author = False
    seen_licence = False
    in_long_line = False
    with open(path, 'r', encoding='utf-8-sig', errors='replace') as handle:
        for _ in range(HEADER_MAX_LINES):
            line = handle.readline(HEADER_LINE_LIMIT)
            if not line:
                break
            was_long_line = in_long_line
            in_long_line = not line.endswith('\n')
            if was_long_line:
                continue
            stripped = line.strip()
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
