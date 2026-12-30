"""One 3D viewer component for set models and parts on any page of the public website.

    load_models(folder)       the checked list of models in not-mit/site-models/models.json
    glb_path(number)          path to a model's GLB in not-mit/site-models/ or not-mit/models/
    credits_text(models)      the text of out/assets/models3d/CREDITS.txt
    markup(token, up)         HTML for model:NUMBER, models:NUMBER, part:NUMBER, parts:NUMBER[:COUNT]; "!" before NUMBER: not lazy
    replace_tokens(html, up)  resolve every 3D token of an HTML template
    replace_paragraph_tokens(html, up)  the same after Markdown conversion, only for a token that stands alone, never in code
    uses(body)                True when HTML contains a 3D component (data-v3=")
    head_markup(up)           stylesheet, three.js import map and viewer3d.js module script
    credit(body, up)          footer credit paragraph(s) for the models and/or parts shown in body
    build(out)                copies model images, GLBs, CREDITS.txt and viewer3d assets to out
"""
import json
import re
import shutil
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / 'scripts/site'
MODELS_DIR = ROOT / 'not-mit/site-models'
EXTRA_GLB_DIR = ROOT / 'not-mit/models'
MODELS_FILE = 'models.json'
CREDITS_FILE = 'CREDITS.txt'
STYLESHEET = 'viewer3d.css'
SCRIPT = 'viewer3d.js'
VIEWER_SCRIPT = 'home-viewer.js'
MODELS_OUT = 'assets/models3d'
PARTS_OUT = 'assets/parts'
OMR_LICENCE_URL = 'https://creativecommons.org/licenses/by/2.0/'
PARTS_LICENCE_URL = 'https://creativecommons.org/licenses/by/4.0/'
COLOURS = (
    ('#C91A09', 'Red'),
    ('#0055BF', 'Blue'),
    ('#F2CD37', 'Yellow'),
    ('#237841', 'Green'),
    ('#FE8A18', 'Orange'),
    ('#C870A0', 'Dark pink'),
    ('#1B2A34', 'Black'),
)
TOKEN_PARA_RE = re.compile(r'<p>\s*\{((?:models?|parts?):[^}]*)\}\s*</p>')
TOKEN_ALONE_RE = re.compile(r'(?<=>)\s*\{((?:models?|parts?):[^}]*)\}\s*(?=<)')
CODE_RE = re.compile(r'(<pre\b.*?</pre>|<code\b.*?</code>)', re.S)
TOKEN_RE = re.compile(r'\{((?:models?|parts?):[^}]*)\}')


def load_models(folder=MODELS_DIR):
    """Read and validate the ordered list of set models from folder/models.json."""
    path = Path(folder) / MODELS_FILE
    models = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(models, list) or not models:
        raise ValueError(f'{path}: expected a non-empty list of models')
    seen = set()
    for entry in models:
        if not isinstance(entry, dict):
            raise ValueError(f'{path}: each model must be an object')
        if not all(isinstance(entry.get(k), str) and entry[k] for k in ('number', 'name', 'author', 'licence')):
            raise ValueError(f'{path}: each model needs non-empty number, name, author and licence')
        if entry['licence'] != 'CC BY 2.0':
            raise ValueError(f'{path}: model {entry["number"]!r} is not CC BY 2.0, the only licence the credits name')
        omr = entry.get('omr')
        if isinstance(omr, bool) or not isinstance(omr, int) or omr <= 0:
            raise ValueError(f'{path}: model {entry["number"]!r} needs a positive integer omr')
        number = entry['number']
        if number in seen:
            raise ValueError(f'{path}: duplicate model number {number!r}')
        seen.add(number)
    return models


def glb_path(number):
    """Locate the GLB file for a model in not-mit/site-models/ or fall back to not-mit/models/."""
    if not isinstance(number, str) or not number:
        raise ValueError(f'Invalid model number {number!r}')
    filename = f'{number}.glb'
    for folder in (MODELS_DIR, EXTRA_GLB_DIR):
        candidate = folder / filename
        if candidate.is_file():
            return candidate
    raise ValueError(f'No GLB file found for model {number!r}')


def credits_text(models):
    """The contents of out/assets/models3d/CREDITS.txt."""
    head = (
        'LDraw Official Model Repository\n'
        'Licence: Creative Commons Attribution 2.0 Generic (CC BY 2.0)\n'
        f'{OMR_LICENCE_URL}\n'
        '\n'
        'These models were converted to GLB and rendered for Brick Work.\n'
        '\n'
    )
    lines = [
        f'{model["number"]}  {model["name"]}  {model["author"]}  '
        f'https://library.ldraw.org/omr/set/{model["number"]}  '
        f'https://library.ldraw.org/media/omr_models/{model["omr"]}/{model["number"]}.mpd'
        for model in models
    ]
    return head + '\n'.join(lines) + '\n'


def _image_size(path):
    """Read the real pixel (width, height) of an image file."""
    from PIL import Image
    with Image.open(path) as image:
        return image.size


def _parse_token(token):
    """Parse a 3D token without its braces into (kind, number, count_or_none)."""
    parts = token.split(':')
    kind = parts[0]
    if kind in ('model', 'models', 'part') and len(parts) == 2 and parts[1]:
        return kind, parts[1], None
    if kind == 'parts' and len(parts) == 2 and parts[1]:
        return kind, parts[1], None
    if kind == 'parts' and len(parts) == 3 and parts[1]:
        raw_count = parts[2]
        if not re.fullmatch(r'[0-9]+', raw_count):
            raise ValueError(f'Bad count in 3D viewer token {{{token}}}')
        count = int(raw_count)
        if count < 1:
            raise ValueError(f'Count must be at least 1 in 3D viewer token {{{token}}}')
        return kind, parts[1], count
    raise ValueError(f'Invalid 3D viewer token {{{token}}}')


def _model_tiles(models, up):
    items = []
    for model in models:
        number = escape(model['number'], quote=True)
        name = escape(model['name'], quote=True)
        src = f'{up}{MODELS_OUT}/{escape(quote(model["number"]), quote=True)}.webp'
        width, height = _image_size(MODELS_DIR / f'{model["number"]}.webp')
        items.append(
            f'<div class="v3-t" data-n="{number}" data-t="{name}">'
            f'<img src="{src}" width="{width}" height="{height}" alt="" loading="lazy" decoding="async">'
            f'<span>{name}</span></div>'
        )
    return f'<div class="v3-mt">{"".join(items)}</div>'


def _part_tiles(parts, up):
    items = []
    for part in parts:
        number = escape(part['number'], quote=True)
        name = escape(part['name'], quote=True)
        src = f'{up}{PARTS_OUT}/{escape(quote(part["number"]), quote=True)}.webp'
        items.append(
            f'<div class="v3-t" data-n="{number}" data-t="{name}">'
            f'<img src="{src}" width="160" height="160" alt="{name}" loading="lazy" decoding="async"></div>'
        )
    return f'<div class="v3-pt">{"".join(items)}</div>'


def _swatches():
    dots = ''.join(
        f'<span class="v3-s" data-c="{hex_code}" data-label="{label}" style="--c:{hex_code}"></span>'
        for hex_code, label in COLOURS
    )
    return f'<div class="v3-sw" role="group" aria-label="Colour" hidden>{dots}</div>'


def markup(token, up=''):
    """Return the progressive HTML markup for one 3D component token (without braces)."""
    kind, number, count = _parse_token(token)
    eager = number.startswith('!')      # {model:!NUMBER}: the stage is above the fold, load its picture first (as {pic:!name|alt})
    number = number.removeprefix('!')
    lazy = '' if eager else ' loading="lazy"'
    if kind in ('model', 'models'):
        models = load_models()
        by_number = {entry['number']: entry for entry in models}
        if number not in by_number:
            raise ValueError(f'Unknown model number in 3D viewer token {{{token}}}')
        entry = by_number[number]
        esc_num = escape(entry['number'], quote=True)
        esc_name = escape(entry['name'], quote=True)
        still_src = f'{up}{MODELS_OUT}/{escape(quote(entry["number"]), quote=True)}-still.webp'
        stage_img = f'<img src="{still_src}" width="900" height="760" alt="{esc_name}, set {esc_num}"{lazy} decoding="async">'
        extras = _model_tiles(models, up) if kind == 'models' else ''
        return (
            f'<div class="v3" data-v3="model" data-n="{esc_num}">'
            f'<div class="v3-main">'
            f'<div class="v3-st">{stage_img}</div>'
            f'<p class="v3-cap"><b>{esc_name}</b> <span>{esc_num}</span></p>'
            f'<p class="v3-sr" aria-live="polite"></p>'
            f'</div>'
            f'{extras}'
            f'</div>'
        )

    from scripts import home_site
    parts = home_site.load_parts()
    by_number = {entry['number']: entry for entry in parts}
    if number not in by_number:
        raise ValueError(f'Unknown part number in 3D viewer token {{{token}}}')
    entry = by_number[number]
    esc_num = escape(entry['number'], quote=True)
    esc_name = escape(entry['name'], quote=True)
    still_src = f'{up}{PARTS_OUT}/{escape(quote(entry["number"]), quote=True)}.webp'
    stage_img = f'<img src="{still_src}" width="320" height="320" alt="{esc_name}"{lazy} decoding="async">'
    shown_parts = parts[:count] if count is not None else parts
    extras = _part_tiles(shown_parts, up) if kind == 'parts' else ''
    return (
        f'<div class="v3" data-v3="part" data-n="{esc_num}">'
        f'<div class="v3-main">'
        f'<div class="v3-st">{stage_img}</div>'
        f'<p class="v3-cap"><b>{esc_name}</b> <span>{esc_num}</span></p>'
        f'{_swatches()}'
        f'<p class="v3-sr" aria-live="polite"></p>'
        f'</div>'
        f'{extras}'
        f'</div>'
    )


def replace_paragraph_tokens(html_text, up=''):
    """Replace the 3D viewer tokens in rendered Markdown that are a paragraph of their own (with its <p>) or the only text of an HTML block, never in code."""
    pieces = CODE_RE.split(html_text)      # the odd ones are code
    for i in range(0, len(pieces), 2):
        for pattern in (TOKEN_PARA_RE, TOKEN_ALONE_RE):
            pieces[i] = pattern.sub(lambda match: markup(match[1], up), pieces[i])
    return ''.join(pieces)


def replace_tokens(html_text, up=''):
    """Replace every 3D viewer token in an HTML template."""
    return TOKEN_RE.sub(lambda match: markup(match[1], up), html_text)


def uses(body):
    """Return True when the HTML body contains at least one 3D viewer component."""
    return 'data-v3="' in body


def head_markup(up=''):
    """Extra <head> markup for any page containing a 3D viewer component."""
    prefix = up or './'
    importmap = json.dumps({
        'imports': {
            'three': f'{prefix}build-test/3d/three/build/three.module.min.js',
            'three/addons/': f'{prefix}build-test/3d/three/examples/jsm/',
        }
    }, separators=(',', ':'))
    return (
        f'<link rel="stylesheet" href="{up}assets/{STYLESHEET}">'
        f'<script type="importmap">{importmap}</script>'
        f'<script type="module" src="{up}assets/{SCRIPT}"></script>'
    )


class _ComponentScanner(HTMLParser):
    """Scan HTML for shown 3D model numbers (stage + model tiles) and whether any part component is present."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.model_numbers = []
        self.has_parts = False
        self._mt_depth = 0
        self._stack = []

    def _add_model(self, number):
        if number and number not in self.model_numbers:
            self.model_numbers.append(number)

    def handle_starttag(self, tag, attrs):
        if tag != 'div':
            return
        attr_map = dict(attrs)
        classes = (attr_map.get('class') or '').split()
        is_mt = 'v3-mt' in classes
        if is_mt:
            self._mt_depth += 1
        self._stack.append(is_mt)
        kind = attr_map.get('data-v3')
        if kind == 'model':
            self._add_model(attr_map.get('data-n'))
        elif kind == 'part':
            self.has_parts = True
        elif self._mt_depth > 0 and 'v3-t' in classes:
            self._add_model(attr_map.get('data-n'))

    def handle_endtag(self, tag):
        if tag == 'div' and self._stack:
            if self._stack.pop():
                self._mt_depth -= 1


def credit(body, up=''):
    """Footer credit paragraph(s) for the models and/or parts shown in body."""
    scanner = _ComponentScanner()
    scanner.feed(body)
    paragraphs = []
    if scanner.model_numbers:
        by_number = {entry['number']: entry for entry in load_models()}
        chosen = [by_number[number] for number in scanner.model_numbers if number in by_number]
        if chosen:
            items = '; '.join(
                f'{escape(entry["name"])} ({escape(entry["number"])}) by {escape(entry["author"])}'
                for entry in chosen
            )
            esc_up = escape(up, quote=True)
            paragraphs.append(
                f'<p class="small muted fine v3-credit">3D models: {items}. '
                f'From the LDraw Official Model Repository, '
                f'<a href="{OMR_LICENCE_URL}">CC BY 2.0</a>, '
                f'converted to GLB for Brick Work. '
                f'Parts: LDraw.org Parts Library, <a href="{PARTS_LICENCE_URL}">CC BY 4.0</a>. '
                f'<a href="{esc_up}{MODELS_OUT}/{CREDITS_FILE}">Model credits</a>.</p>'
            )
    if scanner.has_parts:
        esc_up = escape(up, quote=True)
        paragraphs.append(
            f'<p class="small muted fine v3-credit">3D parts: LDraw.org Parts Library, '
            f'<a href="{PARTS_LICENCE_URL}">CC BY 4.0</a>. '
            f'<a href="{esc_up}{PARTS_OUT}/{CREDITS_FILE}">Authors of the parts</a>.</p>'
        )
    return '\n'.join(paragraphs)


def build(out):
    """Copy model tiles, stills, GLBs, CREDITS.txt and viewer3d scripts/CSS into out."""
    out = Path(out)
    assets = out / 'assets'
    models_out = out / MODELS_OUT
    models_out.mkdir(parents=True, exist_ok=True)
    for name in (SCRIPT, STYLESHEET, VIEWER_SCRIPT):
        shutil.copy(SITE / name, assets / name)
    models = load_models()
    for model in models:
        number = model['number']
        shutil.copy(MODELS_DIR / f'{number}.webp', models_out / f'{number}.webp')
        shutil.copy(MODELS_DIR / f'{number}-still.webp', models_out / f'{number}-still.webp')
        shutil.copy(glb_path(number), models_out / f'{number}.glb')
    (models_out / CREDITS_FILE).write_text(credits_text(models), encoding='utf-8')
