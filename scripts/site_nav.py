"""The site's top bar for the pages the site does not build itself: the Zensical docs under /docs/ and the exported demo under /demo/ (#363).

The website's pages carry their own header (scripts/home_site.py `header`); /docs/ and /demo/ were bare pages with no way back. `bar(base)` is that header
in a sticky form, with the same menu (`MENU`), and `inject(html, base)` puts it into a finished HTML page: the style before `</head>`, the bar right after
`<body>`. The links are absolute from the deployment prefix (`base`, `/` or `/brick-work/`), so one bar fits every depth. The page carries no script, no
analytics tag and no external request; the phone menu is a `<details>`. The bar is yellow in light and dark alike; only the phone menu's list follows the
page's theme. The bar's height is the CSS variable `--bw-topbar-h`, which the docs and demo layouts offset by."""
import re
from pathlib import Path

SITE = Path(__file__).resolve().parent / 'site'
MARKER = 'data-bw-topbar'
HEIGHT = 68   # px, the bar's height on every width (the variable `--bw-topbar-h`), as high as the website's header
# The website's menu: (label, path from the site root). The last entry is the button. `#parts` is a section of the home page.
MENU = (('Videos', 'videos/'), ('Part encyclopedia', '#parts'), ('How it works', 'life-of-a-set/'), ('Demo', 'demo/'), ('Docs', 'docs/'),
        ('Install', 'install/'))


def has_build_test(site=None):
    """The one check the Build test page hangs on: its data is in scripts/site/build-test/. Without it the page is not built and nothing links to it."""
    return ((site or SITE) / 'build-test' / 'builds.json').exists()


# Every rule that lays out the bar starts with `header.bw-topbar`, so the page's own rules for links, navs and focus (the docs' links are violet) do not
# reach into it.
STYLE = f'''<style data-bw-topbar-style>
:root{{--bw-topbar-h:{HEIGHT}px}}
.bw-topbar{{--bw-bg:#F8F8F6;--bw-fg:#1A1E1E;--bw-line:#C9CDC8;}}
/* The pages' own theme switch wins over the system setting: Zensical sets data-md-color-scheme on <body>, the app and the demo set tw-dark / tw-light on <html>. */
@media (prefers-color-scheme:dark){{:root:not(.tw-light) body:not([data-md-color-scheme="default"]) .bw-topbar{{--bw-bg:#1F2322;--bw-fg:#E3E6E2;--bw-line:#3E4442;}}}}
html.tw-dark .bw-topbar,body[data-md-color-scheme="slate"] .bw-topbar{{--bw-bg:#1F2322;--bw-fg:#E3E6E2;--bw-line:#3E4442;}}
header.bw-topbar{{position:sticky;top:0;z-index:2000;box-sizing:border-box;height:var(--bw-topbar-h);display:flex;align-items:center;gap:32px;margin:0;
padding:0 max(24px,calc((100vw - 1240px)/2));background:#FFC629;color:#1A1E1E;border:0;font:500 16px/1.2 "IBM Plex Sans",system-ui,sans-serif}}
header.bw-topbar *{{box-sizing:border-box}}
header.bw-topbar a{{color:#1A1E1E;text-decoration:none;white-space:nowrap}}
header.bw-topbar .bw-brand{{display:inline-flex;align-items:center;min-width:44px;min-height:44px;flex:none}}
header.bw-topbar .bw-brand img{{display:block;height:32px;width:auto}}
header.bw-topbar>nav{{display:flex;gap:26px;margin:0 0 0 auto;padding:0}}
header.bw-topbar>nav a{{display:inline-flex;align-items:center;justify-content:center;min-width:44px;min-height:44px}}
header.bw-topbar>nav a:hover{{text-decoration:underline;text-underline-offset:5px}}
header.bw-topbar nav a[aria-current="page"]{{box-shadow:inset 0 -3px currentColor}}
header.bw-topbar .bw-install{{display:inline-flex;align-items:center;min-height:44px;padding:0 18px;border-radius:6px;background:#1A1E1E;color:#fff;font-size:15px;font-weight:600}}
header.bw-topbar .bw-install[aria-current="page"]{{text-decoration:underline;text-underline-offset:5px}}
header.bw-topbar :focus-visible{{outline:2px solid #1A1E1E;outline-offset:3px}}
header.bw-topbar .bw-menu{{display:none;position:relative;margin:0 0 0 auto}}
header.bw-topbar .bw-menu summary{{list-style:none;min-height:44px;display:flex;align-items:center;margin:0;padding:0 16px;border-radius:6px;box-shadow:inset 0 0 0 1.5px currentColor;font-size:15px;font-weight:600;cursor:pointer}}
header.bw-topbar .bw-menu summary::-webkit-details-marker{{display:none}}
header.bw-topbar .bw-menu-list{{position:absolute;right:0;top:50px;width:220px;display:flex;flex-direction:column;margin:0;padding:0;background:var(--bw-bg);border:1.5px solid var(--bw-line);border-radius:6px}}
header.bw-topbar .bw-menu-list a{{min-height:48px;display:flex;align-items:center;padding:0 18px;color:var(--bw-fg)}}
header.bw-topbar .bw-menu-list a:hover{{text-decoration:underline;text-underline-offset:4px}}
header.bw-topbar .bw-menu-list a:focus-visible{{outline-color:var(--bw-fg);outline-offset:-3px}}
@media (max-width:1030px){{header.bw-topbar>nav,header.bw-topbar>.bw-install{{display:none}}header.bw-topbar .bw-menu{{display:block}}}}
@media print{{header.bw-topbar{{display:none}}}}
</style>'''


# The layouts' own sticky and fixed elements sit at `top: 0` or a few pixels below it; with the bar above them they move down by its height.
DOCS_OFFSETS = (''
                '.md-header{top:var(--bw-topbar-h)}'
                '.md-sidebar{top:calc(var(--bw-topbar-h) + 2.4rem)}')
DEMO_OFFSETS = ('.bs-aside,.bp-aside,.oo-review{top:calc(var(--bw-topbar-h) + 16px)}'
                '.bd-chooser .bd-panel{top:calc(var(--bw-topbar-h) + 72px)}')


def bar(base, repository='Ulef1005/brick-work', current=None):
    """The top bar for a site deployed under `base` (a path with a leading and trailing slash). The item of `MENU` labelled `current` is marked.
    `repository` is taken for the callers; the menu has no GitHub link, as the website's header has none."""
    mark = lambda label: ' aria-current="page"' if label == current else ''
    *items, (button, button_path) = MENU
    links = ''.join(f'<a href="{base}{path}"{mark(label)}>{label}</a>' for label, path in items)
    install = f'href="{base}{button_path}"{mark(button)}>{button}</a>'
    return (f'<header class="bw-topbar" {MARKER}><a class="bw-brand" href="{base}" aria-label="Brick Work home">'
            f'<img src="{base}assets/logo-ink.svg" alt="" height="32"></a>'
            f'<nav aria-label="Site">{links}</nav><a class="bw-install" {install}'
            f'<details class="bw-menu"><summary>Menu</summary><nav class="bw-menu-list" aria-label="Site menu">{links}<a {install}</nav></details></header>')


def inject(page, base, repository='Ulef1005/brick-work', offsets='', current=None):
    """`page` (an HTML document) with the bar in it. A page that already has the bar comes back unchanged, so a second pass is harmless. A page
    without `<head>` and `<body>` is an error: the bar must never silently go missing."""
    if f'<header class="bw-topbar" {MARKER}' in page:
        return page
    head = re.search(r'</head\s*>', page, flags=re.I)
    body = re.search(r'<body\b[^>]*>', page, flags=re.I)
    if not head or not body or head.start() > body.start():
        raise ValueError('cannot add the top bar: the page has no <head> before its <body>')
    style = STYLE.replace('</style>', offsets + '</style>')
    return page[:head.start()] + style + page[head.start():body.end()] + bar(base, repository, current) + page[body.end():]
