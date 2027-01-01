"""The approved look of the app after the 1.4 website: direction B, colour fields (round 2, APPROVALS.md).

    python look.py OUT_DIR [MODELS_DIR]

Writes the frames into OUT_DIR (design/screens-c). Committed frames show empty picture tiles; MODELS_DIR (<number>-still.webp) fills them for a review round.
"""
import base64
import sys
from pathlib import Path

DESIGN = Path(__file__).resolve().parents[2]
MODELS = None


def data(path, mime):
    return f'data:{mime};base64,' + base64.b64encode(path.read_bytes()).decode()


FONTS = ''.join(
    f"@font-face{{font-family:'{fam}';font-weight:{w};src:url({data(DESIGN / 'fonts' / f'{file}.woff2', 'font/woff2')})}}"
    for fam, w, file in [('Plex', 400, 'IBMPlexSans-Regular'), ('Plex', 500, 'IBMPlexSans-Medium'), ('Plex', 600, 'IBMPlexSans-SemiBold'),
                         ('Plex', 700, 'IBMPlexSans-Bold'), ('PlexMono', 400, 'IBMPlexMono-Regular'), ('PlexMono', 600, 'IBMPlexMono-SemiBold')])
LOGO = data(DESIGN / 'logo/lockup-mono-ink.svg', 'image/svg+xml')

SETS = [  # number, name, theme and year, found, total, price, note
    ('6085-1', "Black Monarch's Castle", 'Castle · 1988', 686, 698, '€148.20', ''),
    ('10182-1', 'Cafe Corner', 'Modular · 2007', 2056, 2056, '€412.00', ''),
    ('6285-1', 'Black Seas Barracuda', 'Pirates · 1989', 884, 917, '€231.50', ''),
    ('924-1', 'Space Transporter', 'Space · 1979', 170, 170, '€39.80', ''),
    ('5770-1', 'Lighthouse Island', 'Creator · 2011', 0, 522, '€61.40', 'unchecked'),
    ('31028-1', 'Sea Plane', 'Creator · 2015', 49, 53, '€9.10', ''),
    ('21028-1', 'New York City', 'Architecture · 2016', 598, 598, '€53.94', ''),
]

BASE = """
*{box-sizing:border-box;margin:0;padding:0}
body{font:400 16px/1.5 Plex,sans-serif;color:#1A1E1E;background:#F8F8F6;width:var(--w)}
.mono{font-family:PlexMono,monospace}
.top{display:flex;align-items:center;gap:32px;height:68px;padding:0 48px}
.top img{height:28px}
.top nav{display:flex;gap:26px;font-weight:500;align-items:center}
.top nav b{font-weight:700;box-shadow:inset 0 -3px 0 currentColor;line-height:40px}
.top .find{margin-left:auto;width:340px;height:44px;border-radius:6px;background:#fff;color:#59615F;padding:9px 14px;font-size:15px}
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:48px;padding:0 20px;border-radius:6px;box-shadow:inset 0 0 0 1.5px #1A1E1E;font-weight:600;white-space:nowrap}
.btn.main{background:#1A1E1E;color:#fff;box-shadow:none}
.sub{display:flex;gap:28px;padding:0 48px;height:52px;align-items:center;font-size:15px;font-weight:500}
.sub b{font-weight:700;box-shadow:inset 0 -3px 0 currentColor;line-height:44px}
.wrap{padding:0 48px}
h1{font-weight:700;letter-spacing:-.035em;line-height:1.02;font-size:64px}
h2{font-weight:700;letter-spacing:-.02em;line-height:1.1;font-size:30px}
.lead{font-size:19px;color:inherit;margin-top:12px}
.row{display:flex;gap:12px;flex-wrap:wrap;align-items:center}
.head{display:flex;justify-content:space-between;align-items:flex-end;gap:24px;padding-top:44px;padding-bottom:36px}
.tabs{display:flex;gap:24px;font-weight:500;padding:12px 0 20px;white-space:nowrap}
.tabs b{font-weight:700;box-shadow:inset 0 -3px 0 currentColor;padding-bottom:6px}
.pic{display:flex;align-items:center;justify-content:center}
.pic img{max-width:100%;max-height:100%;object-fit:contain}
.num{font:600 18px PlexMono}
.name{font-weight:700;font-size:18px;line-height:1.25;letter-spacing:-.01em;margin-top:2px}
.meta{font-size:14px;color:#434A4A}
.bar{display:flex;height:8px;margin:10px 0 4px}
.bar i{display:block;background:#7334CF}
.bar u{display:block;flex:1;background:repeating-linear-gradient(45deg,#1A1E1E 0 1.5px,#fff 1.5px 5px);box-shadow:inset 0 0 0 1px #1A1E1E}
.bar s{display:block;flex:1;border:1px dashed #1A1E1E;background:#fff}
.count{font:400 13px PlexMono}
.tape span:last-child{white-space:nowrap}
.tag{display:inline-block;font-size:14px;font-weight:600;border-radius:4px;padding:3px 10px;box-shadow:inset 0 0 0 1.5px #1A1E1E}
.tabbar{display:flex;justify-content:space-around;height:72px;background:#fff;border-top:1px solid #C9CDC8;font-size:13px;font-weight:500;align-items:center;margin-top:24px}
.tabbar b{font-weight:700;box-shadow:0 3px 0 #1A1E1E}
.phone .top{height:60px;padding:0 20px;gap:12px}
.phone .top .acts{margin-left:auto;font:500 26px Plex;display:flex;gap:22px}
.phone .sub{padding:0 20px;gap:22px;overflow:hidden;white-space:nowrap}
.phone .wrap{padding:0 20px}
.phone h1{font-size:40px}
.phone h2{font-size:22px}
.phone .head{display:block;padding-top:24px;padding-bottom:22px}
.phone .lead{font-size:16px}
.phone .tabs{gap:14px;font-size:14px}
"""


def bar(found, total):
    if not found:
        return '<div class="bar"><s></s></div><div class="count">Not checked · 0/%s</div>' % f'{total:,}'
    rest = '<u></u>' if found < total else ''
    words = f'{total - found} missing' if found < total else 'complete'
    return f'<div class="bar"><i style="width:{min(found / total * 100, 97 if rest else 100):.1f}%"></i>{rest}</div><div class="count">{found:,}/{total:,} · {words}</div>'


def img(number, h):
    if MODELS:
        return f'<div class="pic" style="height:{h}px"><img src="{data(MODELS / f"{number}-still.webp", "image/webp")}" alt=""></div>'
    return f'<div class="pic" style="height:{h}px;font-size:14px;color:#434A4A">Set picture</div>'


def top(phone):
    logo = f'<img src="{LOGO}" alt="brick work">'
    if phone:
        return f'<header class="top">{logo}<div class="acts"><span>⌕</span><span>+</span></div></header>'
    return (f'<header class="top">{logo}<nav><b>Collection</b><span>Workbench</span><span>Planning</span><span>Manage</span></nav>'
            '<div class="find">Jump to a set, copy, figure or part</div><span class="btn main">+ Add</span></header>')


SUB = '<div class="sub"><b>Sets</b><span>Minifigures</span><span>Parts</span><span>Instructions</span><span>Boxes</span></div>'
TABBAR = '<div class="tabbar"><b>Collection</b><span>Workbench</span><span>Planning</span><span>Manage</span></div>'
TABS = '<div class="tabs"><b>All 7</b><span>Incomplete 3</span><span>Not checked 1</span><span>Complete 3</span></div>'
ACTIONS = '<div class="row"><span class="btn">Drawers · Ledger</span><span class="btn">Filter</span><span class="btn main">+ Add set</span></div>'


def title(phone, extra=''):
    return (f'<div class="head"><div><h1>3 of 7 sets incomplete</h1><p class="lead">7 sets · 49 parts missing · prices are used averages from BrickLink</p></div>'
            f'{"" if phone else ACTIONS}{extra}</div>')


def card(s, h):
    number, name, meta, found, total, price, _ = s
    return (f'<article class="card">{img(number, h)}<div class="body"><div class="row" style="justify-content:space-between"><span class="num">{number}</span>'
            f'<span class="count">{price}</span></div><div class="name">{name}</div><div class="meta">{meta}</div>{bar(found, total)}</div></article>')


def tape(sid, name, n, cls=''):
    return f'<div class="tape {cls}"><span><span class="mono">{sid}</span>&ensp;{name}</span><span>{n} sets</span></div>'


def groups(phone, h):
    cols = 1 if phone else 4
    out = ''
    for sid, name, items in [('S-0002', 'Shelf A2 – Castle and pirates', SETS[:4]), ('S-0001', 'Shelf A1 – Small sets', SETS[4:])]:
        shown = items[:2] if phone else items
        out += tape(sid, name, len(items)) + f'<div class="grid" style="grid-template-columns:repeat({cols},1fr)">' + ''.join(card(s, h) for s in shown) + '</div>'
        if phone:
            break
    return out


# ---- the set page, shared parts

def state_tags():
    return '<div class="row"><span class="btn main" style="min-height:44px">Copy 1</span><span class="btn" style="min-height:44px">Copy 2</span><span class="tag">Incomplete</span><span class="tag">Used</span><span class="tag">Checked</span></div>'


def answer():
    return ('<h2>12 parts missing, 5 in loose stock</h2>' + bar(686, 698) +
            '<p class="count" style="margin-top:6px">5 can be taken · 7 to order · 214 different parts · all checked</p>'
            '<p style="margin:16px 0"><b>Set is checked</b><br><span class="meta">Stays Incomplete while 12 parts are missing.</span></p>'
            '<div class="row"><span class="btn main">Check parts</span><span class="btn">Edit parts</span><span class="btn">Check missing only</span></div>')


def side():
    rows = [('Asking price', '€121.00'), ('Value of the parts present', '€139.40'), ('Price paid', '€95.00'), ('Storage', 'S-0002 · Shelf A2'), ('Instructions', '1 PDF'), ('Box', 'Not kept')]
    return ('<h2>This copy</h2>' + ''.join(f'<div class="line"><span>{k}</span><b class="mono">{v}</b></div>' for k, v in rows) +
            '<div class="row" style="margin-top:16px"><span class="btn">Sell this copy</span><span class="btn">BrickLink ↗</span><span class="btn">Brickset ↗</span></div>')


LINE = ".line{display:flex;justify-content:space-between;gap:16px;padding:12px 0;border-top:1px solid #C9CDC8}.line:first-of-type{margin-top:12px}"

# ---- Direction B: Colour fields. Each area has the website's colour for it; Collection is blue.
CSS_B = """
.top{background:#FFC629;height:52px}
.phone .top{height:52px}
.top img{height:24px}
.sub{height:44px}
.sub b{line-height:36px}
.field h1{font-size:40px}
.phone .field h1{font-size:28px}
.field .lead{font-size:15px;margin-top:4px}
.field .head{padding-top:12px;padding-bottom:14px}
.phone .field .head{padding-top:10px;padding-bottom:10px}
.split{display:grid;grid-template-columns:232px minmax(0,1fr);gap:32px}
.split .grid{grid-template-columns:repeat(3,1fr)!important}
.index h3{font-size:15px;margin:14px 0 4px}
.index div{display:flex;justify-content:space-between;gap:8px;min-height:44px;align-items:center;border-bottom:1px solid #C9CDC8;font-size:14px}
.index div.on{font-weight:700;box-shadow:inset 3px 0 0 #1A1E1E;padding-left:10px}
.field{background:#9CCBF2;padding-bottom:4px}
.field .sub{padding-top:4px}
.tape{display:flex;justify-content:space-between;background:#1A1E1E;color:#fff;border-radius:6px;padding:10px 16px;font-weight:600;margin:24px 0 14px}
.grid{display:grid;gap:20px}
.card{background:#fff;border-radius:8px;overflow:hidden}
.card .pic{background:#EDEEEB;padding:12px}
.card .body{padding:14px 16px 16px}
.hero{display:grid;grid-template-columns:1fr 1fr;gap:40px;align-items:center;padding-bottom:12px}
.phone .hero{display:block}
.cols{display:grid;grid-template-columns:1.3fr 1fr;gap:24px;padding-top:28px}
.phone .cols{display:block;padding-top:8px}
.panel{background:#fff;border-radius:8px;padding:24px;margin-top:0}
.phone .panel{margin-top:16px;padding:20px}
"""


def sets_b(phone):
    listing = f'<div style="padding-top:12px">{TABS}</div>{groups(phone, 170 if phone else 180)}'
    if not phone:
        rows = [('Every storage', 7), ('S-0002 Shelf A2 – Castle and pirates', 4), ('S-0001 Shelf A1 – Small sets', 3), ('No storage', 0)]
        index = '<aside class="index"><h3>Storage</h3>' + ''.join(f'<div class="{"on" if i == 0 else ""}"><span>{n}</span><span class="mono">{c}</span></div>' for i, (n, c) in enumerate(rows)) + '</aside>'
        listing = f'<div class="split">{index}<div>{listing}</div></div>'
    return top(phone) + f'<div class="field">{SUB}<div class="wrap">{title(phone)}</div></div><main class="wrap">{listing}</main>'


def set_b(phone):
    return (top(phone) + f'<div class="field">{SUB}<div class="wrap"><p style="padding-top:12px;font-weight:600">‹ Sets</p><div class="hero"><div><p class="mono">6085-1 · 1988 · Castle</p>'
            f'<h1>Black Monarch\'s Castle</h1><div style="margin-top:12px">{state_tags()}</div></div>{img("6085-1", 150 if phone else 200)}</div></div></div>'
            f'<main class="wrap"><div class="cols"><section class="panel">{answer()}</section><section class="panel">{side()}</section></div></main>')


FOLDERS = {'sets': '00-look-sets', 'set': '00-look-set'}

if __name__ == '__main__':
    OUT = Path(sys.argv[1])
    MODELS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    for screen, fn in (('sets', sets_b), ('set', set_b)):
        folder = OUT / FOLDERS[screen]
        folder.mkdir(parents=True, exist_ok=True)
        for w, h in ((1440, 1000), (390, 844)):
            phone = w == 390
            body = fn(phone) + (TABBAR if phone else '<div style="height:48px"></div>')
            (folder / f'light-{w}.html').write_text(
                f'<!doctype html><meta charset="utf-8"><meta name="frame-size" content="{w} {h}"><style>{FONTS}:root{{--w:{w}px}}{BASE}{LINE}{CSS_B}</style>'
                f'<body class="{"phone" if phone else ""}">{body}</body>')
