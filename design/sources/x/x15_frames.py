"""Complete sets, Orders and the link on the set page (#1783, #1784), proposals A2 and A3 of the whole-app audit (#1779). Round 1.

    python3 x15_frames.py build|check

x15_base_complete.html, x15_base_orders.html and x15_base_set.html are the shipped pages as the app rendered them on main ceeb84cc
(test world `showcase`, after the page's own scripts ran; scripts, icon links, closed dialogs and the CSRF value taken out, the test
world's own drawings embedded). This script swaps the parts that change, with the `n-` classes below, and inlines the app's
stylesheets through x14_frames.inline. Everything else is the page as shipped. Dark is the app's own `tw-dark` class on the root.

Approved by Ulf on 2026-12-23 (round 1), asked "Do you approve screens A (Complete sets), B (Orders with its own Import page) and C
(the "Complete this set" link), so that brick-work can build them as drawn?": "yes".

Frames: 173 Complete sets; 174 More opened; 175 the three other tools opened on the phone (on the desktop they are open in 173);
176 Orders; 177 the Import page; 178 the link on the set page. Sample content: the test world's made-up sets and shops.
"""
import base64, importlib.util, pathlib, re, sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


X14 = _load('x14_frames', HERE / 'x14_frames.py')
B = X14.B

CSS = '''
.n-act{display:flex;gap:8px;margin:12px 0 0;position:relative}
.n-btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:44px;padding:0 16px;border:0;border-radius:var(--tw-r-1);font:600 15px/1.2 var(--tw-font);text-decoration:none!important;cursor:pointer;background:transparent;color:var(--tw-text)!important;box-shadow:inset 0 0 0 1.5px var(--tw-text)}
.n-btn.v{background:var(--tw-accent);color:var(--tw-on-accent)!important;box-shadow:none}
.n-menu{position:absolute;top:calc(100% + 6px);right:0;z-index:30;width:min(320px,100%);padding:6px;box-sizing:border-box;background:var(--tw-surface);border:1.5px solid var(--tw-text);border-radius:var(--tw-r-2)}
.n-menu a{display:block!important;padding:11px 10px;min-height:44px;box-sizing:border-box;font:600 15px/1.3 var(--tw-font);color:var(--tw-text);text-decoration:none}
.n-menu a+a{border-top:1px solid var(--tw-divider)}
.n-menu small,.n-ways small{display:block!important;margin-top:2px;font:400 14px/1.4 var(--tw-font);color:var(--tw-text-2)}
.n-ways{margin:8px 0 0!important}
.n-ways>div{display:grid}
.n-ways a{display:block!important;padding:11px 0;min-height:44px;border-top:1px solid var(--tw-divider);font:600 15px/1.3 var(--tw-font);color:var(--tw-accent-text);text-decoration:none}
.n-orders{margin-top:0!important;padding-top:0!important;border-top:0!important}
.n-head{display:flex;gap:12px 16px;align-items:flex-end;justify-content:space-between;padding:28px 0 12px!important;margin:0 0 16px;border-bottom:1.5px solid var(--tw-rule)}
.n-head h1{margin:0!important}
.n-head p{margin:4px 0 0!important;font:400 15px/1.45 var(--tw-font);color:var(--tw-text-2)}
.n-head .n-btn{flex:none}
.n-link{display:flex;align-items:center;min-height:44px;font:600 14px var(--tw-font);color:var(--tw-accent-text);text-decoration:none}
@media(min-width:900px){.n-act .n-btn.v{min-width:240px}.n-menu{left:248px;right:auto}.n-ways>div{grid-template-columns:repeat(3,1fr);gap:0 32px}}
@media(max-width:600px){.n-act .n-btn.v{flex:1}}
'''


def icon(path):
    return (f'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" '
            f'stroke-linejoin="round" aria-hidden="true"><path d="{path}"/></svg>')


def swap(html, old, new):
    """Replace `old`, which must stand in the page exactly once."""
    assert html.count(old) == 1, (html.count(old), old[:80])
    return html.replace(old, new)


def swap_re(html, pattern, new):
    html, n = re.subn(pattern, lambda _: new, html, flags=re.S)
    assert n == 1, (n, pattern)
    return html


def base(name):
    return swap((HERE / f'x15_base_{name}.html').read_text(), '</head>', f'<style>{CSS}</style></head>')


FIRST = '<small>Tick one or more sets first</small>'
MENU = f'<div class="n-menu"><a href="#">Export selected · BrickLink XML{FIRST}</a><a href="#">Print missing parts{FIRST}</a></div>'
WAYS = (('Part Runner', 'Collect the missing parts of several sets from your storage'),
        ('Matchmaker', 'See which loose parts fill a gap in one of your sets'),
        ('Build Scout', 'Find sets you can build from your loose parts'))


def complete(menu=False, ways=False):
    links = ''.join(f'<a href="#">{name}<small>{why}</small></a>' for name, why in WAYS)
    new = (f'<div class="n-act"><a class="n-btn v" href="#">Order missing parts</a>'
           f'<button class="n-btn" type="button" aria-expanded="{"true" if menu else "false"}">More {icon("M6 9l6 6 6-6")}</button>{MENU if menu else ""}</div>'
           f'<details class="kit-disclosure n-ways"{" open" if ways else ""}><summary>Other ways to complete a set</summary><div>{links}</div></details>')
    return swap_re(base('complete'), r'<div class="actions"><button class="primary bw-primary" data-bp-export="".*?</div>', new)


HEADING = r'<header class="orders-heading">.*?</header>'
EXPORT = r'<details class="kit-disclosure order-export">.*?</details>'


def orders():
    html = base('orders')
    export = re.search(EXPORT, html, re.S).group(0)
    html = swap_re(html, HEADING, '')
    html = swap_re(html, r'<div class="order-import-grid">.*?(?=<section class="order-imported")', '')
    html = swap_re(html, EXPORT, '')
    head = (f'<header class="n-head"><div><h1>Orders</h1><p>3 imported · 1 to count</p></div>'
            f'<a class="n-btn v" href="#">{icon("M12 5v14M5 12h14")}Import</a></header>')
    html = swap(html, '<section class="order-imported" data-list=""><h2>Already imported · 3</h2>',
                f'<section class="order-imported n-orders" data-list="">{head}')
    start = html.index('<section class="order-imported')
    end = html.index('</section>', start)
    return html[:end] + export + html[end:]


def order_import():
    html = swap_re(base('orders'), r'<section class="order-imported".*?</section>', '')
    return swap(html, '<header class="orders-heading">', '<header class="orders-heading"><a class="n-link" href="#">‹ Orders</a>')


def set_link():
    line = '<p class="bc-progress-subline">54 different parts · 52 checked</p>'
    return swap(base('set'), line, line + '<a class="n-link" href="#">Complete this set ›</a>')


def inline(html):
    """x14_frames.inline, and the fold's chevron embedded: its url is relative to the app's stylesheet."""
    svg = base64.b64encode((ROOT / 'static' / 'web' / 'toni' / 'icons' / 'chevron-right.svg').read_bytes()).decode()
    html = X14.inline(html)
    assert "url('icons/chevron-right.svg')" in html
    html = html.replace("url('icons/chevron-right.svg')", f"url('data:image/svg+xml;base64,{svg}')")
    left = set(re.findall(r"""url\((?!['"]?(?:data:|\.\./\.\./fonts/|#))[^)]*""", html))
    assert not left, left
    return html


def frames():
    # folder: ({width: html}, {width: height})
    both = lambda html: {1440: html, 390: html}                                                           # noqa: E731
    return {'173-complete-sets': ({1440: complete(ways=True), 390: complete()}, {1440: 900, 390: 844}),
            '174-complete-sets-more': ({1440: complete(menu=True, ways=True), 390: complete(menu=True)}, {1440: 900, 390: 844}),
            '175-complete-sets-ways': ({390: complete(ways=True)}, {390: 844}),
            '176-orders': (both(orders()), {1440: 900, 390: 844}),
            '177-order-import': (both(order_import()), {1440: 900, 390: 1900}),
            '178-set-complete-link': (both(set_link()), {1440: 900, 390: 1000})}


def sources():
    out = {}
    for folder, (pages, heights) in frames().items():
        for w, html in pages.items():
            h = heights[w]
            sized = inline(html).replace('<head>', f'<head>\n<meta name="frame-size" content="{w} {h}">', 1)
            dark = sized.replace('<html lang="en"', '<html class="tw-dark" lang="en"', 1)
            assert dark != sized
            out[f'{folder}/light-{w}.html'] = (sized, w, h)
            out[f'{folder}/dark-{w}.html'] = (dark, w, h)
    return out


def main(cmd):
    if cmd not in ('build', 'check'):
        print(__doc__); return 0 if cmd in ('-h', '--help') else 2
    B.OUT = ROOT / 'design' / 'screens-b'
    B.all_sources = sources
    return B.main(cmd)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
