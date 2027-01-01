"""Build the documentation site for GitHub Pages from the repository.

    python scripts/build_site.py OUT_DIR

Pages: `/` the landing page (scripts/home_site.py), `/features/`, `/use-cases/`, `/workflows/`, `/impressum/`, `/privacy/` and `404.html` (Markdown in scripts/site), `/life-of-a-set/`
one used set from the carton to the shelf, with videos (scripts/story_site.py, data in scripts/site/life-of-a-set), `/videos/` all tutorial videos
by chapter (scripts/videos_site.py, data in scripts/site/videos and life-of-a-set), `/docs/` the user and developer docs, `/demo/` the static demo (scripts/build_demo.py), `/api/` and `/mcp/` stub pages that point
at the generated API v2 and MCP reference pages in the docs' Developers tab (scripts/docs_reference.py), `/api/openapi-v2.yaml` the
contract to download, `/changelog/` CHANGELOG.md and `/llms.txt` the facts for AI assistants (scripts/site/llms.md). The ADRs and the 4.0 data-model
design are read on GitHub; the design pages readers need are in the docs' Developers tab (ADR 0030). The user docs are built by
Zensical from docs/ and mkdocs.yml (App Standard, Maintenance § Rules, User docs); the other pages are
Markdown rendered with Python-Markdown, styled with the app's own design tokens and fonts. Links to files
in the repository point at them on GitHub. The output is static and needs no server.
"""
import argparse
import html
import os
import posixpath
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from urllib.parse import unquote

import markdown

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SITE = ROOT / 'scripts/site'
# The top bar: (label, path from the site root).
NAV_BASE = (('Install', 'install/'), ('Demo', 'demo/'), ('Videos', 'videos/'), ('Use cases', 'use-cases/'), ('AI Build-Off', 'build-test/'),
            ('How it works', 'life-of-a-set/'), ('Docs', 'docs/'), ('Changelog', 'changelog/'), ('About', 'about/'))
BUILD_TEST = ('AI Build-Off', 'build-test/')
# The areas of the website and the colour of each one's field (scripts/site/shell.css holds the same colours, with the text colour on each).
AREAS = {'features': '#9CCBF2', 'workflows': '#C9E265', 'questions': '#F4A9C0', 'install': '#C9BDF2', 'use-cases': '#FF9F5A',
         'coming-from': '#17694F', 'changelog': '#FFC629', 'roadmap': '#FFC629', 'about': '#FFC629', 'privacy': '#FFC629',
         'impressum': '#FFC629', '404': '#FFC629'}
# A <source> for the dark colour scheme: a page with an area is always light, so it shows the light pictures to every visitor.
DARK_SOURCE = re.compile(r'<source\b[^>]*\(prefers-color-scheme:\s*dark\)[^>]*>')


def has_build_test():
    """The one check the Build test page hangs on: its data is in scripts/site/build-test/. Without it the page is not built and nothing links to it."""
    from scripts import site_nav
    return site_nav.has_build_test(SITE)


def nav_items():
    return tuple(item for item in NAV_BASE if item != BUILD_TEST or has_build_test())


NAV = nav_items()
# The pages that moved into the docs (doc-standard-v1 B1b): the old URL keeps a stub page that points at the new one.
MOVED = (('api', 'API reference', 'docs/developer/api-v2-reference/'), ('mcp', 'MCP server', 'docs/brickwork/mcp/'))
USER_DOCS = ('how-to', 'concepts', 'reference', 'tutorials', 'developer')   # the Zensical sections under /docs/


def site_page(resolved):
    """The site path (from the root, with a trailing slash) of a repository file this site renders, or None."""
    if resolved == 'CHANGELOG.md':
        return 'changelog/'
    section, _, name = resolved.removeprefix('docs/').partition('/')
    if resolved.startswith('docs/') and section in USER_DOCS and name.endswith('.md') and '/' not in name:
        return f'docs/{section}/' + ('' if name == 'index.md' else name.removesuffix('.md') + '/')
    return None


def repository():
    """The GitHub repository the links point at: GITHUB_REPOSITORY in Actions, else the project's own."""
    return os.environ.get('GITHUB_REPOSITORY') or 'Ulef1005/brick-work'


def site_base():
    """The deployment prefix, shared by the site, docs and demo."""
    base = os.environ.get('SITE_BASE') or f'/{repository().split("/")[1]}/'
    if not re.fullmatch(r'/(?:(?!\.+/)[A-Za-z0-9_.-]+/)*', base):
        raise ValueError('SITE_BASE must be a path with a leading and trailing slash (for example / or /brick-work/)')
    return base


def blob(path):
    return f'https://github.com/{repository()}/blob/main/{path}'


def rewrite_links(text, base, depth=0):
    """Relative links in a Markdown file: to another page of this site, or to the file on GitHub."""
    def link(match):
        label, target = match.group(1), match.group(2)
        if re.match(r'^[a-z][a-z0-9+.-]*:|^#|^/', target):
            return match.group(0)
        path, _, anchor = target.partition('#')
        resolved = os.path.normpath(os.path.join(base, path)).replace(os.sep, '/')
        up = '../' * depth
        local = {'docs/brickwork/mcp.md': up + 'docs/brickwork/mcp/', 'docs/brickwork/api-v2.md': up + 'docs/brickwork/api-v2/',
                 'docs/brickwork/openapi-v2.yaml': up + 'docs/developer/api-v2-reference/'}
        if resolved in local:
            url = local[resolved]
        elif site_page(resolved):
            url = up + site_page(resolved)
        else:
            url = blob(resolved)
        return f'[{label}]({url}{"#" + anchor if anchor else ""})'
    return re.sub(r'(?<!!)\[([^\]]+)\]\(([^)\s]+)\)', link, text)


def render(text, up=''):
    rendered = markdown.markdown(text, extensions=['fenced_code', 'tables', 'toc', 'sane_lists'],
                                 extension_configs={'toc': {'permalink': False}})
    from scripts import models_site
    return models_site.replace_paragraph_tokens(rendered, up)      # never inside code or a sentence, so a text may name a token


# Cloudflare Web Analytics (cookieless, public site token): on the pages built here and, through `add_top_bar`, on the docs and the demo (Ulf, 07.12.); the privacy page says so.
# Only the site build adds it: the app and its demo export carry no analytics.
ANALYTICS = ('<script defer src="https://static.cloudflareinsights.com/beacon.min.js" '
             'data-cf-beacon=\'{"token": "f09e0d34781b4d658aa5ddd6adce3f44"}\'></script>')   # gitleaks:allow (the site token is public by design: it sits in every page's HTML)
# Microsoft Clarity (sets cookies, records sessions, no consent banner: Ulf's decision, 14.11.): same pages as above, in the head, never on the docs or the demo; the privacy page says so.
CLARITY = """<script>
    (function(c,l,a,r,i,t,y){
        c[a]=c[a]||function(){(c[a].q=c[a].q||[]).push(arguments)};
        t=l.createElement(r);t.async=1;t.src="https://www.clarity.ms/tag/"+i+"?ref=bwt";
        y=l.getElementsByTagName(r)[0];y.parentNode.insertBefore(t,y);
    })(window, document, "clarity", "script", "zdj5z3tzsr");
</script>"""
HOME_TITLE = 'Brick Work: free, self-hosted brick collection workbench'     # the home page's <title> and share title (the other pages end in ' · Brick Work')
HOME_DESCRIPTION = ('Free, open-source, self-hosted workbench for your brick collection, synced with Rebrickable, Brickset and more. '
                    'Check sets and pull parts from loose stock.')
MD_DESCRIPTIONS = {'use-cases': 'Nine moments a collector knows, and how Brick Work helps with each: rebuilding used sets, sorted bulk, minifigures, bought collections and orders.',
                   'impressum': 'Impressum of the Brick Work website: who is responsible for it, in Linz, Austria.', 'privacy': 'What the Brick Work website loads and what it does not: which analytics it uses and which cookies it sets.'}
DEFAULT_DESCRIPTION = 'Brick Work: the workbench for your brick collection: self-hosted, with a REST API and an MCP server.'
DEMO_DESCRIPTION = 'Try the real Brick Work interface in your browser on an invented collection around eight real sets; nothing is saved.'


# The walkthrough video: one source for the home page's tour card and /llms.txt, set when the video is reshot (#526; brick-work-marketing
# sends the length). Filled as {tour_url} and {tour_length}.
TOUR_URL, TOUR_LENGTH = 'https://www.youtube.com/watch?v=tOCzSeVZAlI', '0:59'
# The project's YouTube channel: the footer, the structured data and the AI Build-Off pages use it.
CHANNEL_URL = 'https://www.youtube.com/@brick-work'

# The browser bar's colours: the B′ app bar surface, --tw-surface, in light and dark (#526, W-Q7; design/BRAND.md § 3).
THEME_LIGHT, THEME_DARK = '#F8F8F6', '#1F2322'


def seo_head(title, description, path, canonical=True, image=None):
    """Canonical, Open Graph and Twitter tags for a page at `path` (a folder from the site root, '' for the home page). The apex or the Pages address
    comes from the build's SITE_BASE; a social preview picture is added when scripts/site/social-preview.png exists."""
    url = origin() + site_base() + path
    image = image or (f'{origin()}{site_base()}assets/social-preview.png' if (SITE / 'social-preview.png').exists() else None)
    tags = [('og:type', 'website'), ('og:site_name', 'Brick Work'), ('og:title', title), ('og:description', description), ('og:url', url)]
    if image:
        tags.append(('og:image', image))
    tags += [('twitter:card', 'summary_large_image' if image else 'summary'), ('twitter:title', title), ('twitter:description', description)]
    meta = ''.join(f'<meta {"property" if key.startswith("og:") else "name"}="{key}" content="{html.escape(value, quote=True)}">' for key, value in tags)
    return (f'<link rel="canonical" href="{url}">' if canonical else '') + meta


def page(title, body, depth, *, current, head='', main='doc', absolute=False, path=None, description=None, image=None, dark=False, suffix=True,
         light=False, bar_color=None, credit='', shell=False, area=None):
    """One HTML page of the site. `dark` makes it always dark, whatever the system or the stored theme says, also without JavaScript (site.js leaves a
    page with `data-theme-fixed` alone); `light` makes it always light in the same way, with `bar_color` as the browser bar's colour if given;
    `suffix=False` keeps ' · Brick Work' off the title and the share title. `credit` is the HTML of one more paragraph in the footer, after the
    trademark line. `shell` gives the page the website's yellow header (home_site.header), its footer and shell.css instead of the old top bar. `area`, one of
    AREAS, does the same, makes the page always light and gives it the area's colour field."""
    up = site_base() if absolute else '../' * depth
    from scripts import home_site, models_site
    if area is not None:
        if area not in AREAS:
            raise ValueError(f'unknown area {area!r}; the areas are {", ".join(AREAS)}')
        shell, light, bar_color = True, True, home_site.YELLOW
        body = DARK_SOURCE.sub('', body)   # also the pictures written by hand in a page's source
    if models_site.uses(body):
        head = head + models_site.head_markup(up)
        extra_credit = models_site.credit(body, up)
        if extra_credit:
            credit = f'{credit}\n{extra_credit}' if credit else extra_credit
    repo = repository()
    description = description or DEFAULT_DESCRIPTION
    if suffix:
        shown = title + ' · Brick Work' if title != 'Brick Work' else HOME_TITLE
    else:
        shown = title
    full_title = html.escape(shown)
    if path is not None:
        head = seo_head(shown, description, path, image=image) + head
    head = f'<link rel="alternate" type="application/atom+xml" title="Brick Work releases" href="{up}changelog/feed.xml">' + head   # every page offers the releases feed
    nav = ''.join(f'<a href="{up}{href}"{" aria-current=\"page\"" if name == current else ""}>{name}</a>' for name, href in nav_items())
    menu = nav + f'<a href="https://github.com/{repo}">GitHub</a>'
    col = lambda heading, links: (f'<div><b>{heading}</b><ul>' + ''.join(f'<li><a href="{href}">{label}</a></li>' for label, href in links)
                                  + '</ul></div>')
    channel = CHANNEL_URL.replace('@', '&#64;')   # the same address to a browser; the Impressum's source must hold no literal @ (tests/test_site_pages.py)
    footer_cols = ''.join((
        col('Product', (('Install', f'{up}install/'), ('Features', f'{up}features/'), ('Demo', f'{up}demo/'), ('Videos', f'{up}videos/'), ('Use cases', f'{up}use-cases/'),
                        ('How it works', f'{up}life-of-a-set/'))
            + ((('AI Build-Off', f'{up}build-test/'),) if has_build_test() else ())
            + (('Questions', f'{up}questions/'), ('Workflows', f'{up}workflows/'))),
        col('Learn', (('Docs', f'{up}docs/'), ('Changelog', f'{up}changelog/'), ('API', f'{up}docs/developer/api-v2-reference/'),
                      ('MCP', f'{up}docs/brickwork/mcp/'), ('For AI assistants', f'{up}llms.txt'),
                      ('Agent guide', f'{up}agent-guide.md'))),
        col('Project', (('About', f'{up}about/'), ('GitHub', f'https://github.com/{repo}'), ('YouTube', channel),
                        ('Contact', 'mailto:contact&#64;brick-work.app'),       # #1901; the @ encoded as in `channel`
                        ('Show and tell', f'https://github.com/{repo}/discussions'),
                        ('Roadmap', f'{up}roadmap/'))),   # the roadmap preview page, milestone 2 since 1.3.0 (#1276; Ulf, 2026-12-04: "Point it to /roadmap/"; 2026-12-16: milestone 2), not the GitHub project board
        col('Legal', (('Impressum', f'{up}impressum/'), ('Privacy', f'{up}privacy/'), ('MIT licence', blob('LICENSE')))),
    ))
    root = ' class="tw-dark" data-theme-fixed' if dark else ' class="tw-light" data-theme-fixed' if light else ''
    theme_color = (f'<meta name="theme-color" content="{THEME_DARK}">' if dark else
                   f'<meta name="theme-color" content="{bar_color or THEME_LIGHT}">' if light else
                   f'<meta name="theme-color" content="{THEME_LIGHT}" media="(prefers-color-scheme: light)">\n'
                   f'<meta name="theme-color" content="{THEME_DARK}" media="(prefers-color-scheme: dark)">')
    toggle = '' if dark or light else '<button class="js-only" type="button" data-theme-toggle aria-label="Switch theme">Theme</button>'
    if shell:
        top = home_site.header(up, current=current)
    else:
        top = (f'<div class="site"><header class="top"><a class="brand" href="{up}" aria-label="Brick Work home">{lockup(up, dark=dark, light=light)}</a>\n'
               f'<nav aria-label="Main">{nav}</nav><a class="gh link" href="https://github.com/{repo}">GitHub</a>{toggle}<details class="menu"><summary>Menu</summary><nav class="menu-list" aria-label="Menu">{menu}</nav></details></header></div>')
    shell_css = f'\n<link rel="stylesheet" href="{up}assets/{home_site.SHELL_STYLESHEET}">' if shell else ''
    body_class, area_attr = ('', '') if area is None else (' class="sh-page"', f' data-area="{area}"')
    foot_class = ' sh-foot' if shell else ''
    credit = f'\n{credit}' if credit else ''
    return f'''<!doctype html>
<html lang="en"{root}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{full_title}</title>
<meta name="description" content="{html.escape(description, quote=True)}">
<link rel="icon" href="{up}assets/favicon.svg" type="image/svg+xml">
<link rel="icon" href="{up}assets/favicon-32.png" sizes="32x32" type="image/png">
<link rel="icon" href="{up}assets/favicon-16.png" sizes="16x16" type="image/png">
<link rel="icon" href="{up}assets/favicon.ico" sizes="48x48">
<link rel="apple-touch-icon" href="{up}assets/apple-touch-icon.png">
<link rel="preload" href="{up}assets/fonts/IBMPlexSans-Regular.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="{up}assets/fonts/IBMPlexSans-SemiBold.woff2" as="font" type="font/woff2" crossorigin>
{theme_color}
<link rel="stylesheet" href="{up}assets/tokens-v2.css">
<link rel="stylesheet" href="{up}assets/brick-work.css">
<link rel="stylesheet" href="{up}assets/site.css">
<link rel="stylesheet" href="{up}assets/marketing.css">{shell_css}
<link rel="alternate" type="text/markdown" href="{up}llms.txt" title="Brick Work for AI assistants">
{head}
{CLARITY}
</head>
<body{body_class}>
<a class="skip" href="#main">Skip to content</a>
{top}
<main id="main" class="{main}"{area_attr}>{body}</main>
<div class="site{foot_class}"><footer class="sec foot"><div class="inner"><div class="cols">{footer_cols}</div>
<p class="small muted fine">Brick Work is an independent project and is not affiliated with the LEGO Group, Rebrickable, Brickset or BrickLink. LEGO® is a trademark of the LEGO Group of companies, which does not sponsor, authorize or endorse this project. Brick Work is MIT-licensed and inspired by BrickTracker. Part and set images: Rebrickable.</p>{credit}
<p class="small muted fine">Unraid® is a trademark of Lime Technology, Inc. Not affiliated.<br>Docker, Synology and Portainer are trademarks of their respective owners.</p></div></footer></div>
<script src="{up}assets/site.js" defer></script>
{ANALYTICS}
</body>
</html>
'''


def lockup(up, dark=False, light=False):
    """The logo of the top bar: by the system's theme, or only the one for a page that is always dark or always light."""
    width, height = struct.unpack(
        '>II', (ROOT / 'static/brickwork/lockup-horizontal-light.png').read_bytes()[16:24])
    source = '' if dark or light else f'<source media="(prefers-color-scheme: dark)" srcset="{up}assets/lockup-horizontal-dark.png">'
    return (f'<picture>{source}'
            f'<img src="{up}assets/lockup-horizontal-{"dark" if dark else "light"}.png" alt="Brick Work" width="{width}" height="{height}" '
            'loading="lazy" decoding="async"></picture>')


def picture(name, alt, up, *, phone=None, eager=False, crop=None, dark=False, light=False):
    """A light/dark screenshot of scripts/site/img as one <picture> with its real pixel size (phone captures are drawn at twice the pixels). Each
    comes as AVIF (written beside the PNG at build time, `write_avif`) and PNG; `eager` marks the one above the fold that is the page's largest paint.
    `crop` is x, y, w, h in the PNG's own pixels: the picture is positioned inside a window of that region, so only the region shows.
    `dark` names only the dark capture, for a page that is always dark (`page(dark=True)`); `light` only the light one, for a page that is always light."""
    sizes = {}
    for mode in ('light', 'dark'):          # both themes must exist at the same size: the crop window and the dimensions are shared
        head = (SITE / 'img' / f'{name}-{mode}.png').read_bytes()[:24]
        if len(head) < 24 or head[:8] != b'\x89PNG\r\n\x1a\n':
            raise RuntimeError(f'{name}-{mode}.png is not a PNG')
        sizes[mode] = struct.unpack('>II', head[16:24])
    if sizes['light'] != sizes['dark']:
        raise RuntimeError(f'{name}: the light capture is {sizes["light"]} and the dark one {sizes["dark"]}')
    width, height = sizes['light']
    scale = 2 if (phone if phone is not None else 'phone' in name) else 1
    size = f'width="{width // scale}" height="{height // scale}"'
    src = lambda mode, ext: f'{up}assets/img/{name}-{mode}.{ext}'
    loading = 'fetchpriority="high" decoding="async"' if eager else 'loading="lazy" decoding="async"'
    main = ' class="main"' if crop is not None else ''
    base = 'dark' if dark else 'light'
    themed = '' if dark or light else (f'<source media="(prefers-color-scheme: dark)" srcset="{src("dark", "avif")}" type="image/avif" {size}>'
                              f'<source media="(prefers-color-scheme: dark)" srcset="{src("dark", "png")}" {size}>')
    markup = (f'<picture>{themed}'
              f'<source srcset="{src(base, "avif")}" type="image/avif" {size}>'
              f'<img{main} alt="{html.escape(alt)}" src="{src(base, "png")}" {size} {loading}></picture>')
    if crop is None:
        return markup
    x, y, w, h = (int(v) for v in (crop.split(',') if isinstance(crop, str) else crop))
    if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > width or y + h > height:
        raise RuntimeError(f'{name}: the crop {x},{y},{w},{h} does not fit the {width}x{height} capture')   # a re-shot capture that shrank fails the build
    return f'<div class="crop" style="--x:{x};--y:{y};--w:{w};--h:{h};--full:{width}">{markup}</div>'


def write_avif(folder):
    """An .avif beside every .png of the site's captures: about half the bytes of the palette PNGs at this quality, which keeps the UI text sharp (WebP
    was measured too and saves only a quarter, lossy, and nothing lossless-safe)."""
    from PIL import Image
    for png in sorted(Path(folder).glob('*.png')):
        with Image.open(png) as image:
            image.convert('RGB').save(png.with_suffix('.avif'), 'AVIF', quality=55)


def plain_lead(paragraph):
    """A release's opening paragraph as plain text: links become their text, code loses its backticks, and a release that opens with
    its entries (`- **Title** (#n). …`) gives the first entry's bold title as a sentence."""
    bullet = re.match(r'- \*\*(.+?)\*\*', paragraph)
    text = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', bullet.group(1) if bullet else paragraph).replace('`', '')
    return text if not bullet or text.endswith(('.', '?', '!')) else text + '.'


def opening(body):
    """A release's first paragraph that is not a boxed note (`> …`): the summary says what is new, not what to do after the upgrade."""
    return next((p for p in body.strip().split('\n\n') if not p.startswith('>')), '')


def latest_release():
    """(version, schema, date, summary) of the newest release heading in CHANGELOG.md; the summary is the paragraph under it,
    or the bold title of its first entry when the release has no paragraph of its own."""
    text = (ROOT / 'CHANGELOG.md').read_text()
    match = re.search(r'^## Brick Work (\S+) \(schema ([^)]+)\) · (\d{4}-\d{2}-\d{2})\n\n', text, flags=re.M)
    version, schema, date = match.groups()
    summary = plain_lead(opening(text[match.end():]).split('\n', 1)[0])
    first = re.match(r'(.+?\.)\s(?=[A-Z])', summary + ' X')
    return version, schema, date, (first.group(1) if first else summary).replace('**', '')   # bold goes last: its marks keep a bold title in one sentence with what follows


def docs_count(section):
    return len([p for p in (ROOT / 'docs' / section).glob('*.md') if p.name != 'index.md'])


def fill(text, up, *, light=False):
    """Fill the tokens of a scripts/site HTML template: {up}, {repository}, {version}, the latest release and the docs counts, and {pic:name|alt},
    or {pic:!name@x,y,w,h|alt} for an eager crop of a capture. `light` gives the pictures without their dark captures."""
    from brickwork.version import __version__
    version, schema, date, summary = latest_release()
    values = {'repository': repository(), 'up': up, 'version': __version__, 'release_version': version, 'release_date': date,
              'release_summary': html.escape(summary), 'release_schema': schema, 'tour_url': html.escape(TOUR_URL), 'tour_length': html.escape(TOUR_LENGTH)}
    values['count_adr'] = str(len(list((ROOT / 'docs/adr').glob('[0-9]*.md'))))
    for section in ('tutorials', 'how-to', 'concepts', 'reference'):
        values['count_' + section.replace('-', '_')] = str(docs_count(section))
    # One pass over the template, so a value (a release summary) is never scanned for tokens itself.
    def token(match):
        key = match[1]
        if key.startswith('pic:'):
            name, _, alt = key[4:].partition('|')
            eager = name.startswith('!')      # {pic:!name|alt}: the picture is above the fold, load it first
            name = name.lstrip('!')
            spec, at, crop = name.partition('@')   # {pic:name@x,y,w,h|alt}: a region of the PNG, in its own pixels
            return picture(spec, alt, up, eager=eager, crop=crop if at else None, light=light)
        if key.startswith(('model:', 'models:', 'part:', 'parts:')):
            from scripts import models_site
            return models_site.markup(key, up)
        return values.get(key, match[0])
    return re.sub(r'\{([A-Za-z_]+|pic:[^|}]+\|[^}]+|(?:models?|parts?):[^}]*)\}', token, text)


def home(up):
    """The home page body from scripts/site/landing.html, with the Sync band's gates resolved before the tokens are filled."""
    from scripts import home_site
    return home_site.body(up)


def home_page():
    """The whole home page."""
    from scripts import home_site
    return home_site.render()


def questions_markup(meta, body):
    """The question pages and their hub (#544): the 'Home / Questions' label becomes real links, and the page carries BreadcrumbList structured data
    (the hub also an ItemList of the seven, a question page a HowTo from its numbered steps). Returns the body and the extra head markup."""
    import json
    path = meta['path']

    def swap(text, old, new):
        if old not in text:
            raise RuntimeError(f'{path}: the breadcrumb label {old!r} is missing, so the page would ship without its links')
        return text.replace(old, new, 1)
    section = next((folder for folder in ('questions/', 'coming-from/', 'workflows/') if path.startswith(folder)), None)
    if section is None:
        return body, ''
    root, name = origin() + site_base(), html.unescape(meta['title'])
    if section == 'workflows/':          # #815: a workflow detail page gets the same real breadcrumb links and data as a question page
        if path == section:              # the hub keeps its own label and carries no structured data
            return body, ''
        found = re.search(r'<span class="label">Home / Workflows / ([^<>/]+)</span>', body)
        if not found:
            raise RuntimeError(f'{path}: no breadcrumb label found, so the BreadcrumbList and its links would be wrong')
        label = html.unescape(found[1])
        body = swap(body, found[0], f'<span class="label"><a href="{{up}}">Home</a> / <a href="{{up}}workflows/">Workflows</a> / {label}</span>')
        crumbs = [('Home', root), ('Workflows', root + section), (label, root + path)]
        data = [{'@context': 'https://schema.org', '@type': 'BreadcrumbList', 'itemListElement': [
            {'@type': 'ListItem', 'position': n, 'name': text, 'item': url} for n, (text, url) in enumerate(crumbs, 1)]}]
        return body, ''.join('<script type="application/ld+json">' + json.dumps(item, ensure_ascii=False).replace('</', '<\\/') + '</script>' for item in data)
    if section == 'coming-from/':       # #724: Home, the hub, then the page's own breadcrumb label; no HowTo or ItemList
        found = re.search(r'<span class="label">.*? / ([^<>/]+)</span>', body) if path != section else None
        if path != section and not found:
            raise RuntimeError(f'{path}: no breadcrumb label found, so the BreadcrumbList would be wrong')
        label = found[1] if found else None
        crumbs = [('Home', root), ('Coming from another tool', root + section)] + ([(html.unescape(label), root + path)] if label else [])
        data = [{'@context': 'https://schema.org', '@type': 'BreadcrumbList', 'itemListElement': [
            {'@type': 'ListItem', 'position': n, 'name': text, 'item': url} for n, (text, url) in enumerate(crumbs, 1)]}]
        return body, ''.join('<script type="application/ld+json">' + json.dumps(item, ensure_ascii=False).replace('</', '<\\/') + '</script>' for item in data)
    crumbs = [('Home', root), ('Questions', root + 'questions/')] + ([] if path == 'questions/' else [(name, root + path)])
    data = [{'@context': 'https://schema.org', '@type': 'BreadcrumbList', 'itemListElement': [
        {'@type': 'ListItem', 'position': n, 'name': label, 'item': url} for n, (label, url) in enumerate(crumbs, 1)]}]
    if path == 'questions/':
        links = re.findall(r'<a href="\{up\}(questions/[^"]+)"><span><b>(.+?)</b>', body)
        data.append({'@context': 'https://schema.org', '@type': 'ItemList', 'itemListElement': [
            {'@type': 'ListItem', 'position': n, 'name': html.unescape(label), 'url': root + href} for n, (href, label) in enumerate(links, 1)]})
        body = swap(body, '<span class="label">Home / Questions</span>', '<span class="label"><a href="{up}">Home</a> / Questions</span>')
    else:
        steps = re.findall(r'<li><span class="n">\d+</span><div><b>(.+?)</b><span class="d">(.+?)</span></div></li>', body, re.S)
        strip = lambda text: html.unescape(re.sub(r'<[^>]+>', '', text)).strip()
        items = body.count('<li><span class="n">')
        if len(steps) != items:
            raise RuntimeError(f'{path}: {len(steps)} steps read for {items} step items, so the HowTo data would be wrong')
        if steps:
            data.append({'@context': 'https://schema.org', '@type': 'HowTo', 'name': name, 'step': [
                {'@type': 'HowToStep', 'name': strip(step), 'text': strip(text)} for step, text in steps]})
        body = swap(body, '<span class="label">Home / Questions</span>', '<span class="label"><a href="{up}">Home</a> / <a href="{up}questions/">Questions</a></span>')
    return body, ''.join('<script type="application/ld+json">' + json.dumps(item, ensure_ascii=False).replace('</', '<\\/') + '</script>' for item in data)


def build_pages(out):
    """Every scripts/site/pages/*.html is one page: a header of `key: value` lines (title, path, current), a line `---`, then the body.
    `path` is the folder from the site root (`install/`, `coming-from/rebrickable/`); `current` names the top-bar item to mark;
    a name that is not in the bar (Workflows, which only the footer links) marks nothing. The first folder of `path` is the page's area; a folder that
    is not in AREAS fails the build. An optional `css:` names one more stylesheet in scripts/site, loaded after shell.css."""
    for source in sorted((SITE / 'pages').glob('*.html')):
        text = apply_gates(source.read_text())   # before the header: a title or path may itself be gated
        header, _, body = text.partition('\n---\n')
        meta = dict(line.split(': ', 1) for line in header.strip().splitlines())
        depth = len(Path(meta['path']).parts)
        folder = out / meta['path']
        folder.mkdir(parents=True, exist_ok=True)
        body, head = questions_markup(meta, body)
        css = meta.get('css')
        if css:
            if Path(css).name != css or not (SITE / css).is_file():
                raise RuntimeError(f'{source.name}: the stylesheet {css!r} is not a file in scripts/site')
            (out / 'assets').mkdir(parents=True, exist_ok=True)
            shutil.copy(SITE / css, out / 'assets' / css)
            head = f'<link rel="stylesheet" href="{"../" * depth}assets/{css}">' + head
        (folder / 'index.html').write_text(page(meta['title'], fill(body, '../' * depth, light=True), depth, current=meta.get('current') or None,
                                                main='home', path=meta['path'], description=meta.get('description'), head=head,
                                                area=Path(meta['path']).parts[0]))


def json_ld():
    """SoftwareApplication structured data for the home page."""
    import json
    from brickwork.version import __version__
    data = {'@context': 'https://schema.org', '@type': 'SoftwareApplication', 'name': 'Brick Work', 'url': origin() + site_base(),
            'applicationCategory': 'UtilitiesApplication', 'operatingSystem': 'Docker on Linux, macOS or Windows', 'softwareVersion': __version__,
            'description': HOME_DESCRIPTION, 'license': 'https://opensource.org/licenses/MIT',
            'downloadUrl': f'https://github.com/{repository()}', 'offers': {'@type': 'Offer', 'price': '0', 'priceCurrency': 'EUR'},
            'author': {'@type': 'Person', 'name': 'Ulf Weihbold'}, 'sameAs': [f'https://github.com/{repository()}', CHANNEL_URL],
            'image': f'{origin()}{site_base()}assets/social-preview.png', 'screenshot': f'{origin()}{site_base()}assets/img/1c-sets-desktop-1440-light.png'}
    return '<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False).replace('</', '<\\/') + '</script>'


# The folders whose pages sit one level down (coming-from/<tool>/, questions/<slug>/, workflows/<slug>/) and go into the sitemap.
SECOND_LEVEL = ('coming-from', 'questions', 'workflows', 'build-test')

# Build-time gates for the Sync page's copy (#815): off = shipped-now text, on = the "IF #NNN MERGES" text.
SYNC_SHIPPED = {'brickowl': True,             # #522 (Brick Owl sync)
                'bricklink_sync_page': True,   # #521 (BrickLink orders, loose stock and wanted-file work)
                'brickset_details': True}      # #690 (Brickset notes, ratings, flags and wanted priority)

GATE_START = re.compile(r'^\s*<!--gate (\w+) (on|off)-->\s*$')
GATE_END = re.compile(r'^\s*<!--/gate (\w+)-->\s*$')


def apply_gates(text):
    """Resolve the `<!--gate flag on/off-->` blocks of one page source: keep the chosen branch and drop the markers.
    Markers sit on their own lines; a block with only one branch keeps it only for that flag's value."""
    out = []
    lines = text.splitlines(keepends=True)
    index = 0
    while index < len(lines):
        start = GATE_START.match(lines[index].rstrip())
        if not start:
            out.append(lines[index])
            index += 1
            continue
        flag = start.group(1)
        if flag not in SYNC_SHIPPED:
            raise RuntimeError(f'unknown gate flag {flag!r}')
        branch = start.group(2)
        branches = {branch: []}
        index += 1
        closed = False
        while index < len(lines):
            line = lines[index].rstrip()
            end = GATE_END.match(line)
            if end:
                if end.group(1) != flag:
                    raise RuntimeError(f'gate {flag!r} closed by {end.group(1)!r}')
                closed = True
                index += 1
                break
            marker = GATE_START.match(line)
            if marker:
                if marker.group(1) != flag:
                    raise RuntimeError(f'gate {flag!r} holds a branch for {marker.group(1)!r}')
                branch = marker.group(2)
                if branch in branches:
                    raise RuntimeError(f'gate {flag!r} has two {branch!r} branches')
                branches[branch] = []
                index += 1
                continue
            branches[branch].append(lines[index])
            index += 1
        if not closed:
            raise RuntimeError(f'unclosed gate {flag!r}')
        out.extend(branches.get('on' if SYNC_SHIPPED[flag] else 'off', ()))
    return ''.join(out)


def site_urls(out):
    """The marketing pages that go into sitemap-pages.xml: every folder with an index.html outside docs/ and demo/, plus the demo's entry."""
    folders = sorted(p.parent.relative_to(out).as_posix() for p in out.glob('*/index.html')) + sorted(
        p.parent.relative_to(out).as_posix() for p in out.glob('*/*/index.html') if p.parts[-3] in SECOND_LEVEL)
    return [''] + [f + '/' for f in folders if f.split('/')[0] not in ('docs', 'demo', 'api', 'mcp')] + ['demo/']


def page_source(path):
    """The scripts/site/pages file whose `path:` header is this folder (the question pages are question-<N>-<slug>.html for questions/<slug>/), or None."""
    for source in sorted((SITE / 'pages').glob('*.html')):
        if f'\npath: {path}\n' in '\n' + source.read_text().partition('\n---\n')[0] + '\n':
            return source
    return None


def match_pages(file):
    """The paths of the pages that show the matches of a matches.json: the main page of the AI Build-Off and one per match."""
    import json
    return {'build-test/', *(f'build-test/{match["slug"]}/' for match in json.loads(file.read_text(encoding='utf-8'))['matches'])}


def lastmod(path):
    """The date (YYYY-MM-DD) a marketing page's own source last changed in git, the release date for the changelog, None where there is no honest date
    (the demo, a shallow clone where every file would show the newest commit's date)."""
    if path == 'changelog/':
        return latest_release()[2]
    if path in ('demo/', 'docs/'):
        return None
    if path.startswith('build-test/'):   # the main page, the model pages and the gallery share the data's date
        folder = SITE / 'build-test'
        if not (folder / 'builds.json').exists():
            return None
        watch = [folder / 'builds.json', *sorted((folder / 'runs').glob('*.json'))]
        matches = SITE / 'ai-build-off/matches.json'
        if matches.is_file() and path in match_pages(matches):
            watch.append(matches)
    elif path == 'life-of-a-set/':   # its texts are in the data file and in the module that writes the page
        watch = [SITE / 'life-of-a-set/story.json', ROOT / 'scripts/story_site.py']
    elif path == 'videos/':   # the videos of both data files, and the module that writes the page
        watch = [SITE / 'videos/videos.json', SITE / 'life-of-a-set/story.json', ROOT / 'scripts/videos_site.py']
    elif path == '':   # the home page combines its template, module, both video lists and the part wall
        watch = [SITE / 'landing.html', ROOT / 'scripts/home_site.py', SITE / 'videos/videos.json',
                 SITE / 'life-of-a-set/story.json', ROOT / 'not-mit/ldraw-parts/parts.json']
    else:
        name = path.strip('/').replace('/', '-') if path else 'landing'
        sources = [SITE / f'{name}.md', SITE / f'{name}.html', SITE / 'pages' / f'{name}.html', page_source(path)]
        source = next((f for f in sources if f and f.exists()), None)
        if source is None:
            return None
        watch = [source]
    try:
        if subprocess.run(['git', 'rev-parse', '--is-shallow-repository'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip() != 'false':
            return None
        day = subprocess.run(['git', 'log', '-1', '--format=%cs', '--', *(str(f) for f in watch)], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    if not day:   # only a file not yet committed (an untracked draft) has no git date
        return date.fromtimestamp(max(f.stat().st_mtime for f in watch)).isoformat()
    return day


def build_seo_files(out):
    """robots.txt and the sitemaps: /sitemap.xml is an index of sitemap-pages.xml (the pages of this site) and docs/sitemap.xml (Zensical's)."""
    base = origin() + site_base()
    # Bing reported a limited crawl capacity (2026-12-23), and most of the site's pages are the demo's own, which name the demo's entry as their canonical:
    # Bing skips them and reads the entry. A crawler follows only the group that names it, so this one repeats the lines of the general group.
    demo = f'{site_base()}demo/'
    signals = 'Content-Signal: search=yes, ai-input=yes, ai-train=yes\nAllow: /\n'
    bing = f'User-agent: bingbot\n{signals}Allow: {demo}$\nAllow: {demo}static/\nDisallow: {demo}\n\n'
    (out / 'robots.txt').write_text(f'User-agent: *\n{signals}\n{bing}# For AI assistants: {base}llms.txt (the short facts), {base}llms-full.txt (the key docs in one file) and {base}agent-guide.md (a guide for a person\'s own AI agent)\nSitemap: {base}sitemap.xml\n')
    (out / '.well-known').mkdir(exist_ok=True)   # RFC 9116: crawlers and scanners ask for it; the report channel is the repository's private advisory form, as in SECURITY.md
    (out / '.well-known/security.txt').write_text(f'Contact: https://github.com/{repository()}/security/advisories/new\nExpires: 2027-11-24T00:00:00Z\nPolicy: https://github.com/{repository()}/blob/main/SECURITY.md\nCanonical: {base}.well-known/security.txt\nPreferred-Languages: en, de\n')
    urls = ''.join(f'<url><loc>{base}{path}</loc>' + (f'<lastmod>{day}</lastmod>' if (day := lastmod(path)) else '') + '</url>' for path in site_urls(out))
    (out / 'sitemap-pages.xml').write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + urls + '</urlset>\n')
    (out / 'sitemap.xml').write_text('<?xml version="1.0" encoding="UTF-8"?>\n<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                                     f'<sitemap><loc>{base}sitemap-pages.xml</loc></sitemap><sitemap><loc>{base}docs/sitemap.xml</loc></sitemap></sitemapindex>\n')


def own_address(text):
    """The site's own address instead of the Pages address (an apex build serves from brick-work.app)."""
    owner = repository().split('/')[0].lower()
    return text.replace(f'https://{owner}.github.io/{repository().split("/")[1]}/', origin() + site_base())


def stub(title, target):
    """The page left at a moved page's old URL: a link to the new one, followed at once by the browser. It names the new page as its canonical, so Search Console does not report the stub as a duplicate without a user-selected canonical (16.11.)."""
    return page(title, f'<h1>{html.escape(title)}</h1><p>This page has moved to <a href="../{target}">{html.escape(title)} in the docs</a>.</p>',
                1, current=None, head=f'<link rel="canonical" href="{origin()}{site_base()}{target}"><meta http-equiv="refresh" content="0; url=../{target}">',
                area='about')


MAX_HTML = 2_000_000


def build_docs(out):
    """Zensical takes its output directory only from the config and keeps it inside the project root, and it keeps its cache (`.cache`, cleared
    by `--clean`) beside the config file. So the config goes into a temporary folder of its own in the repo, with a copy of the docs folder, and the site and the cache are built there and the result copied out: builds that run at the same
    time (the tests run in parallel, #254) then never share a cache."""
    import yaml
    zensical = Path(sys.executable).with_name('zensical')
    with tempfile.TemporaryDirectory(prefix='.build-site-', dir=ROOT) as tmp:
        config = yaml.safe_load((ROOT / 'mkdocs.yml').read_text())
        docs = config.get('docs_dir', 'docs')
        shutil.copytree(ROOT / docs, Path(tmp) / docs)   # the docs folder must lie inside the project root (6 MB)
        # The documentation pages make no external requests. In the copy a diagram becomes a link to GitHub, which
        # draws it, as on the other pages (mermaid_to_link); the source file keeps its diagram.
        index = Path(tmp) / docs / 'index.md'    # the docs home in the build copy: its own title (not "Brick Work - Brick Work") and the site's install page
        text = index.read_text().replace('(https://github.com/Ulef1005/brick-work#install)', '(../install/)')
        index.write_text(text.replace('---\n', '---\ntitle: Brick Work documentation\n', 1) if text.startswith('---\n') else text)
        for page in (Path(tmp) / docs).rglob('*.md'):
            text = page.read_text()
            if '```mermaid' in text:
                resolved = (Path(docs) / page.relative_to(Path(tmp) / docs)).as_posix()
                page.write_text(mermaid_to_link(text, resolved))
        owner = repository().split('/')[0].lower()
        origin = 'https://brick-work.app' if site_base() == '/' else f'https://{owner}.github.io'
        config['site_url'] = origin + site_base() + 'docs/'
        config['site_dir'] = str(Path(tmp) / 'site')
        path = Path(tmp) / 'mkdocs.yml'
        path.write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True))
        # The markdown-exec blocks of the reference pages import scripts.docs_reference, so the build runs from the root with it on the path.
        pythonpath = os.pathsep.join(p for p in (str(ROOT), os.environ.get('PYTHONPATH')) if p)
        subprocess.run((str(zensical) if zensical.exists() else 'zensical', 'build', '--strict', '--clean',
                        '--config-file', str(path)), check=True, cwd=ROOT, env={**os.environ, 'PYTHONPATH': pythonpath})
        shutil.copytree(Path(tmp) / 'site', out)


def mermaid_to_link(text, resolved):
    """The documentation pages make no external requests. A diagram links to the file on GitHub,
    which draws it, and keeps its source folded underneath."""
    def figure(match):
        heading = re.findall(r'^#+ (.+)$', text[:match.start()], flags=re.M)
        anchor = '#' + re.sub(r'[^\w\- ]', '', heading[-1].lower()).replace(' ', '-') if heading else ''   # GitHub's heading slug
        return (f'\n<p class="diagram"><a href="{blob(resolved)}{anchor}">This diagram is drawn on GitHub</a>.</p>\n'
                f'<details><summary>Diagram source</summary><pre><code>{html.escape(match.group(1))}</code></pre></details>\n')
    return re.sub(r'^```mermaid\n(.*?)^```$', figure, text, flags=re.M | re.S)


RELEASE = re.compile(r'^## Brick Work (\S+) \(([^)]*)\) · (\d{4}-\d{2}-\d{2})$', re.M)


def releases():
    """Every release of CHANGELOG.md, newest first: (version, schema note, date, Markdown body). The older task entries and Unreleased are not releases."""
    text = (ROOT / 'CHANGELOG.md').read_text()
    out = []
    for mark in RELEASE.finditer(text):
        end = text.find('\n## ', mark.end())
        out.append((mark[1], mark[2], mark[3], text[mark.end():end if end != -1 else len(text)].strip()))
    return out


def origin():
    owner = repository().split('/')[0].lower()
    return 'https://brick-work.app' if site_base() == '/' else f'https://{owner}.github.io'


def build_changelog(out):
    """/changelog/: every release since the first public one, newest open, an anchor per version, and an Atom feed (feed.xml)."""
    target = site_page('CHANGELOG.md')
    (out / target).mkdir(parents=True, exist_ok=True)
    rows = []
    for index, (version, schema, date, body) in enumerate(releases()):
        markdown_body = own_address(mermaid_to_link(rewrite_links(body, '', 1), 'CHANGELOG.md'))
        pill = '<span class="pill">Latest</span>' if index == 0 else '<span></span>'
        rows.append(f'<details class="rel" id="v{version}"{" open" if index == 0 else ""}><summary><span class="v">{version}</span>'
                    f'<span class="dt">{date} · <span class="sch">{html.escape(schema)}</span></span>{pill}</summary>'
                    f'<div class="body">{render(markdown_body, "../")}<a class="link" href="https://github.com/{repository()}/releases/tag/v{version}">Release {version} on GitHub</a></div></details>')
    oldest = releases()[-1]
    body = (f'<div class="site"><div class="sec"><div class="inner"><div class="pagehead"><span class="label">Home / Changelog</span>'
            f'<h1 class="display page">Changelog</h1><p class="lede">Every release since the first public one on {oldest[2]}, newest first.</p>'
            f'<div class="btns"><a class="link" href="feed.xml">Atom feed</a><a class="link" href="https://github.com/{repository()}/releases">Releases on GitHub</a></div></div>'
            f'</div></div><div class="sec"><div class="inner"><div class="rels">{"".join(rows)}</div></div></div></div>')
    (out / target / 'index.html').write_text(page('Changelog: every release, newest first', body, 1, current='Changelog', main='home', path='changelog/',
                                                  description='Every Brick Work release since the first public one, newest first, with an Atom feed.',
                                                  area='changelog'))
    (out / target / 'feed.xml').write_text(atom_feed())


def atom_feed():
    """The Atom feed of the releases (the newest twenty): one entry each, linking its anchor on the changelog page."""
    base = origin() + site_base()
    entries = []
    for version, schema, date, body in releases()[:20]:
        first = plain_lead(opening(body)).replace('**', '')
        entries.append(f'<entry><title>Brick Work {version}</title><id>tag:{origin().removeprefix("https://")},{date}:{version}</id>'
                       f'<link href="{base}changelog/#v{version}"/><updated>{date}T00:00:00Z</updated><summary>{html.escape(first)}</summary></entry>')
    latest = releases()[0][2]
    return ('<?xml version="1.0" encoding="utf-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom"><title>Brick Work releases</title>'
            f'<id>{base}changelog/</id><link rel="self" href="{base}changelog/feed.xml"/><link href="{base}changelog/"/>'
            f'<updated>{latest}T00:00:00Z</updated><author><name>Ulf Weihbold</name></author>{"".join(entries)}</feed>\n')


def llms_txt(data=None):
    """/llms.txt (llmstxt.org) from scripts/site/llms.md: the facts an AI assistant is most often asked, with the release's version
    filled in and every repository link turned into the raw Markdown file on GitHub, which an assistant reads best."""
    from brickwork.version import __version__
    text = apply_gates((SITE / 'llms.md').read_text()).replace('{version}', __version__).replace('{repository}', repository()).replace('{site}', origin() + site_base()).replace('{tour_url}', TOUR_URL).replace('{tour_length}', TOUR_LENGTH)
    raw = f'https://raw.githubusercontent.com/{repository()}/main/'
    text = re.sub(r'\]\((?!https?://|#)([^)\s]+)\)', lambda m: f']({raw}{m[1]})', text)
    return text + build_test_llms_section(data)


def build_test_llms_section(data=None):
    """The "Can AI build sets?" section for llms.txt and llms-full.txt, or '' when there is no data."""
    from scripts import build_test_site
    section = build_test_site.llms_section(data) if data is not None else (build_test_site.llms_section(SITE / 'build-test') if has_build_test() else '')
    return section.replace('{site}', origin() + site_base())


LLMS_FULL_LINKED_ONLY = ('docs/brickwork/api-v2.md',   # about 95 KB: llms-full.txt names it instead of inlining it
                          'docs/tutorials/build-from-what-you-have.md', 'docs/tutorials/value-and-selling.md',   # the two longest of the seven tutorials added on 16.11.
                          'docs/how-to/upgrade.md',   # read when upgrading, about 14 KB
                          'docs/reference/cli.md')   # a reference table an assistant reads on demand: the file stays under 152 KB


def llms_full(data=None):
    """/llms-full.txt (llmstxt.org): llms.txt's facts followed by the full text of every Markdown page it links in its Try-it, Docs and API sections
    (not the Optional ones), so an assistant needs one fetch. A page's front matter is dropped and its relative links become raw GitHub links."""
    raw = f'https://raw.githubusercontent.com/{repository()}/main/'
    source = (SITE / 'llms.md').read_text()
    paths = []
    for link in re.findall(r'\]\((?!https?://|#|\{site\}|\{tour_url\})([^)\s]+)\)', source.split('\n## Optional')[0]):
        if link.endswith('.md') and link not in paths:
            paths.append(link)
    parts = [llms_txt(data).split('\n## Try it')[0].rstrip() + '\n' + build_test_llms_section(data)]
    for path in [p for p in paths if p not in LLMS_FULL_LINKED_ONLY]:
        text = (ROOT / path).read_text()
        text = re.sub(r'\A---\n.*?\n---\n', '', text, flags=re.S).strip()
        text = re.sub(r'^!\[[^\n]*\n', '', text, flags=re.M)   # a picture is no use to a text file
        owner, name = repository().split('/')
        text = text.replace(f'https://{owner.lower()}.github.io/{name}/', origin() + site_base())   # a page that still names the old Pages address (the README) gets this build's
        folder = posixpath.dirname(path)

        def absolute(match, folder=folder):
            target = match[2]
            if re.match(r'(?:[a-z]+:|#|/)', target):
                return match[0]
            file, _, anchor = target.partition('#')
            return f'{match[1]}({raw}{posixpath.normpath(posixpath.join(folder, file))}{"#" + anchor if anchor else ""})'
        parts.append(f'<!-- source: {raw}{path} -->\n' + re.sub(r'(?<!!)(\[[^\]]*\])\(([^)\s]+)\)', absolute, text) + '\n')
    linked = [path for path in paths if path in LLMS_FULL_LINKED_ONLY]
    if linked:
        parts.append('Too long to inline, read them at their address:\n\n' + ''.join(f'- {raw}{path}\n' for path in linked))
    return '\n---\n\n'.join(parts)


def first_paragraph(text, limit=155):
    """The first paragraph of a rendered docs page as a plain-text description of at most `limit` characters, cut at a word."""
    article = text[text.find('<h1'):] if '<h1' in text else text
    for paragraph in re.findall(r'<p>(.*?)</p>', article, flags=re.S):
        plain = html.unescape(re.sub(r'<[^>]+>', '', paragraph))
        plain = re.sub(r'\s+', ' ', plain).strip()
        if len(plain) >= 40:
            if len(plain) <= limit:
                return plain
            cut = plain[:limit - 1].rsplit(' ', 1)[0].rstrip(' ,;:(')
            return cut + '…'
    return None


def add_docs_seo(out):
    """The Zensical pages carry a canonical and a title but no description, Open Graph tags or structured data: add them (a description from the page's first
    paragraph unless its front matter gives one, #348's tags and a TechArticle), on every docs page that has none. A redirect stub and a page without a usable paragraph are left as they are."""
    import json
    base = origin() + site_base()
    for file in sorted((out / 'docs').rglob('*.html')):
        text = file.read_text()
        if 'property="og:description"' in text or '<title>' not in text or 'http-equiv="refresh"' in text and '<body' not in text:
            continue
        given = re.search(r'<meta name="description" content="([^"]*)">', text)      # a page's own `description:` front matter
        description = html.unescape(given.group(1)) if given else first_paragraph(text)
        title = html.unescape(re.search(r'<title>(.*?)</title>', text, flags=re.S).group(1)).strip()
        if not description:
            continue
        folder = file.parent.relative_to(out).as_posix()
        path = folder + '/' if folder != '.' else ''
        data = {'@context': 'https://schema.org', '@type': 'TechArticle', 'headline': title, 'description': description, 'url': base + path,
                'isPartOf': {'@type': 'WebSite', 'name': 'Brick Work', 'url': base}, 'author': {'@type': 'Person', 'name': 'Ulf Weihbold'}}
        tags = (('' if given else f'<meta name="description" content="{html.escape(description, quote=True)}">') + seo_head(title, description, path, canonical=False)
                + '<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False).replace('</', '<\\/') + '</script>')
        file.write_text(text.replace('</head>', tags + '</head>', 1))


def add_top_bar(out):
    """The site's top bar and the Cloudflare counter (ANALYTICS) on every page of /docs/ and /demo/ (#363), so a visitor can get back to the site and the visit is counted. The demo's static/ folder holds the app's
    asset templates (the offline page, head snippets), not pages a visitor opens, and keeps none; a redirect stub gets no bar, and only the demo's entry /demo/ gets the counter (#1352). A page without <head> and <body> fails the build."""
    from scripts import site_nav
    base, repo = site_base(), repository()
    for area, current, extra in (('docs', 'Docs', site_nav.DOCS_OFFSETS), ('demo', 'Demo', site_nav.DEMO_OFFSETS)):
        for file in sorted((out / area).rglob('*.html')):
            if area == 'demo' and file.relative_to(out / 'demo').parts[0] == 'static':
                continue
            text = file.read_text()
            if 'http-equiv="refresh"' in text and '<body' not in text:   # a redirect stub (the demo's /demo/) shows nothing a bar could sit on
                if file == out / 'demo' / 'index.html' and ANALYTICS not in text:   # but the demo's entry counts the visit, so the outside referrer is not lost on the way in (#1352)
                    counted = text.replace('<meta http-equiv="refresh"', ANALYTICS + '<meta http-equiv="refresh"', 1)
                    if counted == text:
                        raise SystemExit(f'{file}: no <meta http-equiv="refresh" to put the counter before (#1352)')
                    file.write_text(counted)
                continue
            text = site_nav.inject(text, base, repo, extra, current=current)
            file.write_text(text if ANALYTICS in text else text.replace('</head>', ANALYTICS + '</head>', 1))


def rewrite_demo_html(text, demo_base):
    """Prefix root paths in copied HTML attributes and CSS URLs with the demo base."""
    paths = {'static': 'static/', 'brand': 'static/brickwork/', 'fonts': 'static/fonts/'}
    text = re.sub(r'''(?<=["'(=])/(static|brand|fonts)/''',
                  lambda m: demo_base + paths[m[1]], text)
    return text.replace('href="/"', f'href="{demo_base}"')


def build(out, preview_matches=False):
    """Build the whole site into `out`. `preview_matches` also shows the AI Build-Off matches without a video address (a local preview)."""
    base = site_base()
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    (out / 'assets' / 'fonts').mkdir(parents=True)
    for sub in ('api', 'use-cases', 'impressum', 'privacy'):
        (out / sub).mkdir()
    (out / 'mcp').mkdir()
    static = ROOT / 'static'
    shutil.copy(static / 'web/toni/tokens-v2.css', out / 'assets/tokens-v2.css')
    for font in (static / 'brickwork/fonts').glob('*'):   # IBM Plex, B′ (#526); generated from design/fonts by scripts/brand_assets.py
        if font.name != 'README.md':
            shutil.copy(font, out / 'assets/fonts' / font.name)
    for name in ('app-icon.svg', 'favicon.svg', 'favicon.ico', 'favicon-16.png', 'favicon-32.png',
                 'lockup-horizontal-light.png', 'lockup-horizontal-dark.png'):
        shutil.copy(static / 'brickwork' / name, out / 'assets' / name)
    shutil.copy(static / 'brickwork/favicon.ico', out / 'favicon.ico')   # browsers and crawlers ask for /favicon.ico whatever the head says (7 404s a day, 2026-11-24)
    shutil.copy(static / 'brickwork/icons/icon-180.png', out / 'assets/apple-touch-icon.png')
    brand_css = (static / 'brickwork/brick-work.css').read_text().replace(
        '/static/fonts/PatrickHand-Regular.woff2', 'fonts/PatrickHand-Regular.woff2')
    (out / 'assets/brick-work.css').write_text(brand_css)
    shutil.copy(static / 'fonts/PatrickHand-Regular.woff2', out / 'assets/fonts/PatrickHand-Regular.woff2')
    shutil.copy(ROOT / 'scripts/site/site.css', out / 'assets/site.css')
    shutil.copy(SITE / 'marketing.css', out / 'assets/marketing.css')
    from scripts import home_site
    shutil.copy(SITE / home_site.SHELL_STYLESHEET, out / 'assets' / home_site.SHELL_STYLESHEET)   # every page's header needs these two
    shutil.copy(home_site.LOGO_SRC, out / 'assets' / home_site.LOGO_DEST)
    if (SITE / 'social-preview.png').exists():
        shutil.copy(SITE / 'social-preview.png', out / 'assets/social-preview.png')
    shutil.copy(SITE / 'site.js', out / 'assets/site.js')
    if any((SITE / 'img').glob('*.png')):   # the site's captures (scripts/site_shots.py, on the real-sets world)
        shutil.copytree(SITE / 'img', out / 'assets/img')
        write_avif(out / 'assets/img')

    build_docs(out / 'docs')

    for name, title, current in (('use-cases', 'Use cases: nine moments a collector knows', 'Use cases'),
                                 ('impressum', 'Impressum', None), ('privacy', 'Privacy', None)):
        text = (SITE / f'{name}.md').read_text().replace('{repository}', repository())
        (out / name / 'index.html').write_text(page(title, render(text, '../'), 1, current=current, main='marketing', path=f'{name}/',
                                                    description=MD_DESCRIPTIONS[name], area=name))

    missing = (SITE / '404.md').read_text().replace('{base}', base)
    (out / '404.html').write_text(page('Page not found', render(missing), 0, current=None, absolute=True, area='404'))

    build_pages(out)
    from scripts import story_site
    story_site.build(out, SITE / 'life-of-a-set')
    from scripts import videos_site
    videos_site.build(out)
    from scripts import home_site
    home_site.build(out)
    from scripts import models_site
    models_site.build(out)
    if has_build_test():
        from scripts import build_test_site
        build_test_site.build_test(out, SITE / 'build-test', SITE / 'ai-build-off', preview=preview_matches)

    for folder, title, target in MOVED:
        (out / folder / 'index.html').write_text(stub(title, target))
    shutil.copy(ROOT / 'docs/brickwork/openapi-v2.yaml', out / 'api/openapi-v2.yaml')
    build_changelog(out)

    from scripts.build_demo import build_demo
    demo_base = base + 'demo/'
    build_demo(out / 'demo', demo_base)
    # The app's absolute font paths need the same deployment prefix as its HTML assets.
    for css in (out / 'demo').rglob('*.css'):
        css.write_text(css.read_text().replace('/static/', demo_base + 'static/'))
    # The copied offline page and brand head snippet are HTML assets too; keep their links local.
    for template in (out / 'demo/static').rglob('*.html'):
        template.write_text(rewrite_demo_html(template.read_text(), demo_base))
    # Static hosts decode URL paths before looking up files (including non-ASCII storage names).
    for directory in sorted((out / 'demo').rglob('*'), key=lambda p: len(p.parts), reverse=True):
        if directory.is_dir() and unquote(directory.name) != directory.name:
            directory.rename(directory.with_name(unquote(directory.name)))
    shim = out / 'demo/demo-shim.js'
    shim.write_text(own_address(shim.read_text()))
    demo_entry = out / 'demo' / 'index.html'
    entry_text = demo_entry.read_text()
    title_tag = '<title>Brick Work demo: try it in your browser</title>'
    if title_tag not in entry_text:
        raise RuntimeError(f'{demo_entry} is missing {title_tag!r}; cannot inject demo SEO tags')
    demo_head = f'<meta name="description" content="{html.escape(DEMO_DESCRIPTION, quote=True)}">' + seo_head('Brick Work demo', DEMO_DESCRIPTION, 'demo/')
    demo_entry.write_text(entry_text.replace(title_tag, title_tag + demo_head, 1))
    demo_canonical = f'<link rel="canonical" href="{origin()}{site_base()}demo/">'      # the entry (in the sitemap) is every demo page's canonical
    for page_file in (out / 'demo').rglob('*.html'):      # the app's own pages (/demo/collection/sets/ ...): Search Console (16.11.) listed them as 'Duplicate without user-selected canonical'
        if page_file != demo_entry and page_file.relative_to(out / 'demo').parts[0] != 'static':
            text = page_file.read_text()
            if 'rel="canonical"' not in text and '</head>' in text:
                page_file.write_text(text.replace('</head>', demo_canonical + '</head>', 1))
    add_docs_seo(out)
    story_site.add_docs_bars(out, SITE / 'life-of-a-set')   # after add_docs_seo: a page's description comes from its own text, never from the bar
    add_top_bar(out)
    (out / 'llms.txt').write_text(llms_txt())
    (out / 'llms-full.txt').write_text(llms_full())
    from scripts import agent_guide
    (out / 'agent-guide.md').write_text(agent_guide.text(), encoding='utf-8')
    build_seo_files(out)
    (out / '.nojekyll').write_text('')
    check_published(out)
    return out


HIDDEN = {'.nojekyll', '.well-known/security.txt'}   # Pages publishes hidden files (include-hidden-files, #786): only these


def check_published(out):
    """The finished site, as Pages uploads it: no HTML page over 2 MB (Googlebot reads only the first 2 MB) and no hidden file but HIDDEN."""
    too_big = [f'{page.relative_to(out)} ({page.stat().st_size:,} bytes)' for page in out.rglob('*.html') if page.stat().st_size > MAX_HTML]
    if too_big:
        raise SystemExit('Pages over 2 MB: ' + ', '.join(too_big))
    hidden = {f.relative_to(out).as_posix() for f in out.rglob('*') if f.is_file() and any(part.startswith('.') for part in f.relative_to(out).parts)}
    if hidden - HIDDEN:
        raise SystemExit('Hidden files the site must not publish: ' + ', '.join(sorted(hidden - HIDDEN)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('out')
    parser.add_argument('--preview-matches', action='store_true',
                        help='show matches without a video address, for a local preview only; never set it in a workflow')
    args = parser.parse_args(argv)
    built = build(args.out, preview_matches=args.preview_matches)
    print(f'Built the documentation site in {built}')


if __name__ == '__main__':
    main()
