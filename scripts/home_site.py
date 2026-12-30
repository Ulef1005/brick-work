"""The home page (/): builds its markup from scripts/site/landing.html, videos data and the 36 LDraw parts wall.

    load_parts(folder)      the checked list of parts in not-mit/ldraw-parts/parts.json
    credits_text(parts)     the text of out/assets/parts/CREDITS.txt
    header(up, current)     the website's yellow header, built from site_nav.MENU
    body(up, data, parts)   the page body inside <main class="hm-home">
    render(data, parts)     the whole HTML page
    build(out, ...)         writes out/index.html, copies the home assets and three.js files
"""
import json
import re
import shutil
from html import escape
from pathlib import Path
from urllib.parse import quote

from scripts import build_test_site, site_nav, story_site, videos_site

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / 'scripts/site'
TEMPLATE = SITE / 'landing.html'
PARTS_DIR = ROOT / 'not-mit/ldraw-parts'
PARTS_FILE = 'parts.json'
CREDITS_FILE = 'CREDITS.txt'
STYLESHEET, SCRIPT, VIEWER_SCRIPT = 'home.css', 'home.js', 'home-viewer.js'
SHELL_STYLESHEET = 'shell.css'   # the header's styles, and the colour areas of the other pages
LOGO_SRC = ROOT / 'static/brickwork/lockup-mono-ink.svg'
LOGO_DEST = 'logo-ink.svg'
YELLOW = '#FFC629'


def load_parts(folder=PARTS_DIR):
    """Read the ordered list of parts from folder/parts.json."""
    path = Path(folder) / PARTS_FILE
    parts = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(parts, list) or not parts:
        raise ValueError(f'{path}: expected a non-empty list of parts')
    for entry in parts:
        if not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) and entry[k] for k in ('number', 'name', 'author')):
            raise ValueError(f'{path}: each part needs non-empty number, name and author')
    return parts


def credits_text(parts):
    """The contents of out/assets/parts/CREDITS.txt."""
    head = (
        'LDraw.org Parts Library\n'
        'Licence: Creative Commons Attribution 4.0 International (CC BY 4.0)\n'
        'https://creativecommons.org/licenses/by/4.0/\n'
        '\n'
        'These part shapes were converted to GLB and rendered for Brick Work.\n'
        '\n'
    )
    lines = [f'{part["number"]}  {part["name"]}  {part["author"]}' for part in parts]
    return head + '\n'.join(lines) + '\n'


def header(up='', current=None):
    """The yellow top header of the website, with desktop nav and a progressive <details> menu. The item labelled `current` is marked."""
    home_href = up or './'
    *items, (button, button_path) = site_nav.MENU
    mark = lambda label: ' aria-current="page"' if label == current else ''
    install_href = f'{up}{button_path}'
    main_links = ''.join(f'<a href="{up}{path}"{mark(label)}>{label}</a>' for label, path in items)   # up is '' on the home page: its #parts stays #parts
    menu_links = main_links + f'<a href="{install_href}"{mark(button)}>{button}</a>'
    return (
        f'<header class="hm-top">'
        f'<a class="hm-logo" href="{home_href}" aria-label="Brick Work home">'
        f'<img src="{up}assets/{LOGO_DEST}" alt="" height="32"></a>'
        f'<details class="hm-menu"><summary>Menu</summary>'
        f'<nav aria-label="Menu">{menu_links}</nav></details>'
        f'<nav aria-label="Main">{main_links}</nav>'
        f'<a class="hm-btn hm-small" href="{install_href}"{mark(button)}>{button}</a>'
        f'</header>'
    )


def credit(up=''):
    """The castle credit from story_site.CREDIT plus the link to CREDITS.txt, without repeating the library line."""
    return story_site.CREDIT.removesuffix('</p>') + f' <a href="{up}assets/parts/{CREDITS_FILE}">Authors of the parts</a>.</p>'


def parts_wall(parts, up=''):
    """The wall of part tiles as plain elements; home.js upgrades them to buttons."""
    items = []
    for part in parts:
        number = escape(part['number'], quote=True)
        name = escape(part['name'], quote=True)
        src = f'{up}assets/parts/{escape(quote(part["number"]), quote=True)}.webp'
        items.append(
            f'<div class="hm-t" data-n="{number}" data-t="{name}">'
            f'<img src="{src}" width="160" height="160" alt="{name}" loading="lazy" decoding="async"></div>'
        )
    return ''.join(items)


def body(up='', data=None, parts=None):
    """The home page body inside <main class="hm-home">, without building or copying anything."""
    from scripts import build_site
    if data is None:
        data = videos_site.load()
    if parts is None:
        parts = load_parts()
    first = parts[0]
    cards = ''.join(videos_site.card(video, up, guide=False, length=False) for video in videos_site.home_videos(data))
    values = {
        'up': up,
        'repository': build_site.repository(),
        'first_part_number': escape(first['number'], quote=True),
        'first_part_name': escape(first['name'], quote=True),
        'parts_wall': parts_wall(parts, up),
        'videos_sentence': escape(videos_site.sentence(data)),
        'video_cards': cards,
    }
    text = build_site.apply_gates(TEMPLATE.read_text(encoding='utf-8'))
    return re.sub(r'\{([A-Za-z_]+)\}', lambda match: values.get(match[1], match[0]), text)


def head_markup(up=''):
    """Extra <head> tags for the home page: structured data, stylesheets, import map and deferred scripts."""
    from scripts import build_site
    prefix = up or './'
    importmap = json.dumps({
        'imports': {
            'three': f'{prefix}build-test/3d/three/build/three.module.min.js',
            'three/addons/': f'{prefix}build-test/3d/three/examples/jsm/',
        }
    }, separators=(',', ':'))
    return (
        build_site.json_ld()
        + f'<link rel="stylesheet" href="{up}assets/{videos_site.STYLESHEET}">'
        + f'<link rel="stylesheet" href="{up}assets/{STYLESHEET}">'
        + f'<script type="importmap">{importmap}</script>'
        + f'<script src="{up}assets/{videos_site.SCRIPT}" defer></script>'
        + f'<script type="module" src="{up}assets/{SCRIPT}"></script>'
    )


def render(data=None, parts=None):
    """The whole HTML of the home page."""
    from scripts import build_site
    if data is None:
        data = videos_site.load()
    if parts is None:
        parts = load_parts()
    return build_site.page(
        'Brick Work',
        body('', data=data, parts=parts),
        0,
        current=None,
        main='hm-home',
        path='',
        head=head_markup(''),
        description=build_site.HOME_DESCRIPTION,
        credit=credit(''),
        light=True,
        bar_color=YELLOW,
        shell=True,
    )


def build(out, parts_folder=PARTS_DIR, videos_folder=videos_site.FOLDER, story_folder=story_site.FOLDER):
    """Write out/index.html and publish the home page's assets and the shared three.js copy."""
    out = Path(out)
    assets = out / 'assets'
    parts_out = assets / 'parts'
    parts_out.mkdir(parents=True, exist_ok=True)
    for name in (SHELL_STYLESHEET, STYLESHEET, SCRIPT, VIEWER_SCRIPT):
        shutil.copy(SITE / name, assets / name)
    shutil.copy(LOGO_SRC, assets / LOGO_DEST)
    parts = load_parts(parts_folder)
    for part in parts:
        number = part['number']
        for ext in ('.glb', '.webp'):
            shutil.copy(Path(parts_folder) / f'{number}{ext}', parts_out / f'{number}{ext}')
    (parts_out / CREDITS_FILE).write_text(credits_text(parts), encoding='utf-8')
    build_test_site.copy_three(out)
    data = videos_site.load(videos_folder, story_folder)
    (out / 'index.html').write_text(render(data=data, parts=parts), encoding='utf-8')
