"""The home page (/): builds its markup from scripts/site/landing.html, videos data and the 3D component (scripts/models_site.py).

    load_parts(folder)      the checked list of parts in not-mit/ldraw-parts/parts.json
    credits_text(parts)     the text of out/assets/parts/CREDITS.txt
    header(up, current)     the website's yellow header, built from site_nav.MENU
    body(up, data)          the page body inside <main class="hm-home">
    render(data)            the whole HTML page
    build(out, ...)         writes out/index.html, copies the home assets, the parts and the three.js files
"""
import json
import re
import shutil
from html import escape
from pathlib import Path

from scripts import build_test_site, site_nav, story_site, videos_site

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / 'scripts/site'
TEMPLATE = SITE / 'landing.html'
PARTS_DIR = ROOT / 'not-mit/ldraw-parts'
PARTS_FILE = 'parts.json'
CREDITS_FILE = 'CREDITS.txt'
STYLESHEET, VIEWER_SCRIPT = 'home.css', 'home-viewer.js'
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


def body(up='', data=None):
    """The home page body inside <main class="hm-home">, without building or copying anything."""
    from scripts import build_site, models_site
    if data is None:
        data = videos_site.load()
    cards = ''.join(videos_site.card(video, up, guide=False, length=False) for video in videos_site.home_videos(data))
    values = {
        'up': up,
        'repository': build_site.repository(),
        'videos_sentence': escape(videos_site.sentence(data)),
        'video_cards': cards,
    }
    text = models_site.replace_tokens(build_site.apply_gates(TEMPLATE.read_text(encoding='utf-8')), up)
    # The hero's still is the largest picture above the fold; the still of the part is far below it.
    text = text.replace('-still.webp" ', '-still.webp" fetchpriority="high" ', 1)
    text = text.replace('width="320" height="320" ', 'width="320" height="320" loading="lazy" ', 1)
    return re.sub(r'\{([A-Za-z_]+)\}', lambda match: values.get(match[1], match[0]), text)


def head_markup(up=''):
    """Extra <head> tags for the home page: structured data, stylesheets and the video script (build_site.page adds those of the 3D component)."""
    from scripts import build_site
    return (
        build_site.json_ld()
        + f'<link rel="stylesheet" href="{up}assets/{videos_site.STYLESHEET}">'
        + f'<link rel="stylesheet" href="{up}assets/{STYLESHEET}">'
        + f'<script src="{up}assets/{videos_site.SCRIPT}" defer></script>'
    )


def render(data=None):
    """The whole HTML of the home page."""
    from scripts import build_site
    if data is None:
        data = videos_site.load()
    return build_site.page(
        'Brick Work',
        body('', data=data),
        0,
        current=None,
        main='hm-home',
        path='',
        head=head_markup(''),
        description=build_site.HOME_DESCRIPTION,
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
    for name in (SHELL_STYLESHEET, STYLESHEET, VIEWER_SCRIPT):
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
    (out / 'index.html').write_text(render(data=data), encoding='utf-8')
