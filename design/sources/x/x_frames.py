"""Milestone X (#1097), stage D3: the 3D model on the set page, the build film, the full 3D view and the check for models, in B′ Drawer Tag.

    python3 x_frames.py build [out]     write <out>/<NN-screen>/<theme>-<width>.html and .png (out: design/screens-b)
    python3 x_frames.py check [out]     rebuild in memory and compare, as b_frames.py does
    python3 x_frames.py narrow [out]    light at 320 and 375: nothing may run past the right edge

Built on b_frames.py (tokens, shells, set page cards). The model pictures come from model_shots.py and sit in <out>/model-6085-1/: the real 6085-1
model by Stefan Frenz, CC BY 2.0, LDraw Official Model Repository, parts LDraw.org. Set, parts and counts are the test data; the gaps, prices, stock
and storage are made up. Catalogue pictures are empty tiles with their alt text; XPICS=<folder of part and set pictures> fills them for a private review.
"""
import importlib.util, os, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent
_s = importlib.util.spec_from_file_location('b_frames', HERE.parent / 'b' / 'b_frames.py')
B = importlib.util.module_from_spec(_s); _s.loader.exec_module(B)
OUT = pathlib.Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else B.OUT
ic, sw, card, pic, colour = B.ic, B.sw, B.card, B.pic, B.colour
B.IC |= {'play': '<path d="M7 5l12 7-12 7z"/>', 'stop': '<path d="M6 6h12v12H6z"/>', 'cube': '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9"/>',
         'full': '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>', 'minus': '<path d="M5 12h14"/>', 'reset': '<path d="M5 12a7 7 0 107-7H7M10 2L7 5l3 3"/>',
         'down': '<path d="M12 4v12M7 11l5 5 5-5M4 20h16"/>', 'sel': '<path d="M7 10l5 5 5-5"/>',
         'spin': '<path d="M4 12c0-2.2 3.6-4 8-4s8 1.800 8 4-3.600 4-8 4"/><path d="M15 13l-3 3 3 3"/>', 'pan': '<path d="M12 3v18M3 12h18M9 6l3-3 3 3M9 18l3 3 3-3M6 9l-3 3 3 3M18 9l3 3-3 3"/>',
         'eye': '<path d="M2 12s3.600-6 10-6 10 6 10 6-3.600 6-10 6-10-6-10-6z"/><path d="M12 9a3 3 0 100 6 3 3 0 000-6z"/>'}
B.COL |= {'Black': '#05131D', 'Light Gray': '#9BA19D'}
TINT = B.HATCH.replace('var(--tw-text)', 'rgba(26,30,30,.18)')
DOTS = 'radial-gradient(circle,#1A1E1E 1.3px,transparent 1.6px) 0 0/5px 5px #fff'
XPICS = os.environ.get('XPICS')
if XPICS:
    B.picture = lambda img, alt: (f'<img src="{(pathlib.Path(XPICS) / img).as_uri()}" alt="{alt}">' if (pathlib.Path(XPICS) / img).exists()
                                  else f'<span style="font:400 11px var(--tw-font);color:var(--tw-tile-ink);text-align:center;padding:4px">{alt}</span>')

CSS = '''
.x-stage{position:relative;background:var(--tw-tile);border:1px solid var(--tw-divider);border-radius:var(--tw-r-2);overflow:hidden;display:flex;align-items:center;justify-content:center}
.x-stage>img{display:block;width:100%;height:100%;object-fit:contain}
.x-chip{position:absolute;display:inline-flex;align-items:center;min-height:28px;padding:3px 9px;border:1.5px solid var(--tw-text);border-radius:3px;background:var(--tw-bg);color:var(--tw-text);font:600 13px var(--tw-mono);white-space:nowrap}
.x-acts{display:flex;gap:8px;flex-wrap:wrap}
.x-acts .btn,.x-btn{height:44px;padding:0 14px;font-size:14px}
@media(max-width:600px){.x-acts{gap:6px}.x-acts .btn{padding:0 9px;gap:5px}}
@media(max-width:360px){.x-btn{padding:0 9px}.x-btn svg{display:none}}
.btn.x-on{background:var(--tw-text);color:var(--tw-bg);box-shadow:none}
.x-n{font:600 13px var(--tw-mono)}
.x-credit{font-size:12.5px;line-height:18px;color:var(--tw-text-2)} .x-credit a,.x-a{color:var(--tw-accent-text);font-weight:600}
.x-note{font-size:12.5px;line-height:18px;color:var(--tw-text-2)}
.x-line{display:flex;gap:12px;align-items:center;min-height:60px;padding:8px 0;border-bottom:1px solid var(--tw-divider)}
.x-line.on{background:var(--tw-accent-soft);box-shadow:inset 3px 0 0 var(--tw-accent);padding-left:10px;padding-right:8px}
.x-nm{font:600 14px/18px var(--tw-font)} .x-meta{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:3px;font:400 12px var(--tw-mono);color:var(--tw-text-2)}
.x-rad{width:20px;height:20px;border:1.5px solid var(--tw-text);border-radius:50%;flex:none;display:flex;align-items:center;justify-content:center}
.x-rad.on{border-color:var(--tw-accent)} .x-rad.on::after{content:"";width:10px;height:10px;border-radius:50%;background:var(--tw-accent)}
.x-ib{width:44px;height:44px;display:flex;align-items:center;justify-content:center;background:var(--tw-bg);color:var(--tw-text);border:1.5px solid var(--tw-text);border-radius:3px}
.x-seg span{min-height:44px;display:flex;align-items:center;padding:0 12px}
.x-tools{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.x-tools .btn{height:44px;padding:0 12px;font-size:14px}
@media(max-width:600px){.x-tools{gap:6px}.x-tools .btn{padding:0 9px;gap:5px}.x-tools .x-seg{flex:1}.x-tools .x-seg span{flex:1;justify-content:center;padding:0 4px}}
@media(max-width:360px){.x-tools .x-seg{letter-spacing:.02em}.x-tools .btn{padding:0 7px}}
.x-kb{display:inline-flex;align-items:center;justify-content:center;min-width:26px;height:26px;padding:0 6px;border:1.5px solid var(--tw-text);border-radius:3px;font:600 12px var(--tw-mono)}
.x-key{display:flex;gap:16px;flex-wrap:wrap;font-size:13px;color:var(--tw-text-2)} .x-key span{display:inline-flex;gap:7px;align-items:center} .x-key i{width:16px;height:16px;border:1.5px solid var(--tw-text);border-radius:2px}
.x-steps{display:flex;flex:none;gap:2px;height:16px} .x-steps i{flex:1;min-width:0;border:1px solid var(--tw-text-muted)} .x-steps .d{background:var(--tw-text);border-color:var(--tw-text)}
.x-steps .c{background:var(--tw-accent);border-color:var(--tw-accent)}
.x-card{flex-direction:column}.x-card>img{flex:1;min-height:0;height:auto}
.x-end{align-self:stretch;flex:none;background:#1A1E1E;color:#E3E6E2;padding:14px 18px;display:flex;gap:8px 20px;align-items:center;flex-wrap:wrap}
@media(max-width:600px){.x-end{padding:12px 14px;column-gap:12px}}
.x-end .x-credit{color:#BAC1BD;flex-basis:100%}
'''


def page(body, w, h):
    return B.page6(body, w, h).replace('</style>', CSS + '</style>', 1)


# ---- the sample: 6085-1 of the test data, two copies, made-up gaps ---------------------------------------------------
SET, NO = 'Black Monarch’s Castle', '6085-1'
CREDIT = ('<div class="x-credit">Model: Stefan Frenz · <a>CC BY 2.0</a> · <a>LDraw Official Model Repository</a> · converted 3 Dec 2026 · parts: <a>LDraw.org</a></div>')
CREDIT_PLAIN = '<div class="x-credit">Model: Stefan Frenz · CC BY 2.0 · LDraw Official Model Repository · converted 3 Dec 2026 · parts: LDraw.org</div>'
LINES = [('3622__0.jpg', 'Brick 1 × 3', 'Black', '3622', 16, 2, 2), ('4490__0.jpg', 'Brick Arch 1 × 3', 'Black', '4490', 4, 1, 1),
         ('4495a__4.jpg', 'Flag 4 × 1 Wavy [First Wave Left]', 'Red', '4495a', 6, 1, 0)]
PANEL = ('2345__0.jpg', 'Panel 3 × 3 × 6 Corner Wall', 'Black', '2345', 9, 1, 0)
HATCHED = f'<span class="tag" style="background:{TINT}">%s</span>'


def shot(name, phone):
    return f'../model-6085-1/{name}-{"p" if phone else "d"}.png'


def stage(name, phone, alt, over='', ratio=None):
    ratio = ratio or ('1/1' if phone else '16/10')
    return f'<div class="x-stage{" x-card" if "x-end" in over else ""}" style="aspect-ratio:{ratio}"><img src="{shot(name, phone)}" alt="{alt}">{over}</div>'


def acts(missing='off', play=True, n=4):
    m = '' if missing is None else f'<span class="btn sec{" x-on" if missing == "on" else ""}" role="button" aria-pressed="{"true" if missing == "on" else "false"}">Missing <span class="x-n">{n}</span></span>'
    p = f'<span class="btn sec">{ic("play" if play else "stop", 16)}{"Play build" if play else "Stop"}</span>'
    return f'<div class="x-acts">{p}{m}<span class="btn sec">{ic("cube", 16)}Open 3D view</span></div>'


def hero_model(phone, mode='hero'):
    if mode == 'line':
        chip = f'<span class="x-chip" style="left:12px;top:12px">Brick 1 × 3 · 2 of 16 missing</span>'
        note = '<div class="x-note">Which pieces are shown as missing is Brick Work’s choice: the pieces you have go first.</div>'
        return stage('hero-line', phone, f'3D model of {SET}, the 2 missing Brick 1 × 3 in black shown', chip) + acts('on') + note + CREDIT
    return stage('hero', phone, f'3D model of {SET}, 4 missing pieces pale') + acts() + CREDIT


def facts(phone):
    links = f'<span class="ext" style="height:{44 if phone else 32}px">BrickLink {ic("ext", 14)}</span><span class="ext" style="height:{44 if phone else 32}px">Brickset {ic("ext", 14)}</span>'
    return (f'<div><div class="mono" style="font-size:13px;color:var(--tw-text-muted)">{NO} · 1988 · Castle</div>'
            f'<h1 style="font:600 {24 if phone else 34}px/1.15 var(--tw-font);letter-spacing:-.015em;margin:3px 0 10px">{SET}</h1>'
            f'<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><div class="seg"><span class="on">Copy 1</span><span>Copy 2</span></div>'
            f'{HATCHED % "Incomplete"}<span class="tag">Used</span><span class="tag">Checked</span></div>'
            f'<div style="display:flex;gap:8px;margin-top:12px">{links}</div></div>')


def copybar():
    return (f'<div style="border-top:1.5px solid var(--tw-rule);padding-top:12px"><div style="font:600 18px var(--tw-font);margin-bottom:6px">4 parts missing, 3 in loose stock</div>'
            f'{B.bar(627, 4, 631)}<div style="display:flex;gap:14px;font:400 12px var(--tw-mono);color:var(--tw-text-2)"><span>3 can be taken</span><span>1 to order</span></div>'
            f'<div style="font:400 12px var(--tw-mono);color:var(--tw-text-2);margin-top:4px">120 different parts · all checked</div>'
            f'<div style="display:flex;gap:12px;align-items:center;margin:12px 0 14px">{sw(True)}<div><div style="font:500 14px var(--tw-font)">Set is checked</div>'
            f'<div style="font-size:12.5px;color:var(--tw-text-muted)">Stays Incomplete while 4 parts are missing. Complete needs Set is checked and nothing missing.</div></div></div>'
            f'<div style="display:flex;gap:10px;flex-wrap:wrap"><span class="btn">Check parts</span><span class="btn sec">Edit parts</span><span class="btn sec">Check missing only</span></div></div>')


def miss(line, on, phone):
    img, name, col, num, need, n, stock = line
    show = f'<span class="x-a" role="button" aria-pressed="{"true" if on else "false"}" style="display:inline-flex;gap:6px;align-items:center;min-height:44px;font-size:13px">{ic("cube", 16)}{"Shown in the model" if on else "Show in the model"}</span>'
    take = f'<span class="btn sec sm" style="height:{44 if phone else 34}px">Take {stock}</span>' if stock else ''
    found = f'<span style="font:600 12.5px var(--tw-font);color:var(--tw-text-2)">Found 1</span>' + (f'<span style="font:600 12.5px var(--tw-font);color:var(--tw-text-2)">Found all</span>' if n > 1 else '')
    st = 'border-color:var(--tw-accent);background:var(--tw-accent-soft);' if on else ''
    block = (f'<div style="flex:1;min-width:0;border-radius:3px;padding:6px 9px;{B.colour_fill(B.COL[col])}"><div style="font:600 14px var(--tw-font)">{name}</div>'
             f'<div style="font-size:12.5px">{col} · <span class="mono">{num}</span> · needs {need} · {n} missing</div></div>')
    stocked = f'<span class="mono" style="font-size:12px;color:var(--tw-text-2)">{stock} in loose stock</span>'
    top = f'<div style="display:flex;gap:12px;align-items:center;flex:1;min-width:0"><div style="width:60px;flex:none">{pic(img if XPICS else "part-" + img, 60, 4)}</div>{block}</div>'
    right = (f'<div style="display:flex;gap:4px 12px;align-items:center;flex-wrap:wrap;{"" if phone else "justify-content:flex-end;width:300px;flex:none"}">{show}{stocked}{found}{take}</div>')
    return f'<div class="card" style="padding:10px;display:flex;gap:8px 12px;{"flex-direction:column" if phone else "align-items:center"};{st}">{top}{right}</div>'


def setpage(phone, mode='hero'):
    back = f'<div style="font:600 13px var(--tw-font);color:var(--tw-accent-text);display:flex;align-items:center;gap:4px">{ic("back", 16)}Sets</div>'
    model = f'<div style="display:flex;flex-direction:column;gap:10px;min-width:0">{hero_model(phone, mode)}</div>'
    tabs = ('<div class="stabs" style="overflow:hidden"><span class="on">Parts <span class="mono" style="font-size:12px;color:var(--tw-text-muted)">631</span></span>'
            '<span>Minifigures <span class="mono" style="font-size:12px;color:var(--tw-text-muted)">12</span></span><span>Instructions &amp; Box</span></div>')
    tools = (f'<div style="display:flex;gap:10px;align-items:center"><span class="input" style="flex:1;min-width:0;height:38px;color:var(--tw-text-muted);white-space:nowrap;overflow:hidden">{ic("search", 16)}&nbsp; Name, number or colour</span>'
             '<span class="btn sec sm">Filters</span><span class="btn sec sm">Sort</span></div>')
    lst = ''.join(miss(l, mode == 'line' and i == 0, phone) for i, l in enumerate(LINES))
    consists = f'<div style="display:flex;flex-direction:column;gap:12px">{tabs}{tools}<div class="lbl" style="color:var(--tw-text-2)">Missing parts · 3 lines</div>{lst}</div>'
    cards = []
    for c in B.detail_cards(phone):
        for a, b in (('7213-1', NO), ('131 lines · 4 minifigures · 9 spare', '120 lines · 12 minifigures · 8 spare'), ('117 of 130', '117 of 120'), ('Missing parts · 10 pieces', 'Missing parts · 4 pieces'), ('7 of 7 missing', '3 of 3 missing')):
            c = c.replace(a, b)
        cards.append(c)
    if phone:
        return (f'<div style="padding:12px 16px 0;display:flex;flex-direction:column;gap:14px">{back}{model}{facts(True)}{copybar()}{consists}{cards[3]}</div>')
    return (f'<div style="padding:18px 32px 0;display:flex;flex-direction:column;gap:22px"><div style="display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:32px;align-items:start">'
            f'<div style="display:flex;flex-direction:column;gap:18px">{back}{facts(False)}{copybar()}</div>{model}</div>'
            f'<div style="display:flex;gap:28px"><div style="flex:1;min-width:0">{consists}</div><div style="width:400px;flex:none;display:flex;flex-direction:column;gap:10px">{cards[3]}{cards[4]}{cards[0]}</div></div></div>')


# ---- sheets: states side by side ------------------------------------------------------------------------------------
def sheet(phone, title, lead, cells, cols=3):
    body = ''.join(f'<div style="display:flex;flex-direction:column;gap:10px;min-width:0"><div class="lbl" style="color:var(--tw-text);border-top:1.5px solid var(--tw-rule);padding-top:8px">{t}</div>{c}'
                   + (f'<div class="x-note">{n}</div>' if n else '') + '</div>' for t, c, n in cells)
    return (f'<div style="padding:{"16px 16px 0" if phone else "26px 32px 0"};display:flex;flex-direction:column;gap:20px"><div><h1 style="font:600 {24 if phone else 30}px/1.2 var(--tw-font);letter-spacing:-.015em">{title}</h1>'
            f'<p style="font-size:14px;color:var(--tw-text-2);margin-top:4px">{lead}</p></div><div style="display:grid;grid-template-columns:repeat({1 if phone else cols},minmax(0,1fr));gap:28px 24px;align-items:start">{body}</div></div>')


def catalogue(over=''):
    return f'<div class="x-stage" style="aspect-ratio:16/10;padding:12px">{B.picture("6085-1.jpg", "Set picture") if not XPICS else B.picture("../sets/6085-1.jpg", "Set picture")}{over}</div>'


def states(phone):
    wide = lambda n, alt, over='': stage(n, False, alt, over)
    picker = ('<div class="field" style="gap:4px"><span>Model</span><div class="input" style="justify-content:space-between">Main Model' + ic('sel', 18) + '</div></div>')
    cells = [
        ('Missing switched on', wide('hero-missing', 'The model pale, the 4 missing pieces in their colour') + acts('on') + CREDIT, 'Tap again for the whole model.'),
        ('Complete copy, or no copy', wide('hero-whole', f'3D model of {SET}') + acts(None) + CREDIT, 'No ghosts and no Missing button.'),
        ('Several models', wide('hero-whole', f'3D model of {SET}') + picker + acts(None) + CREDIT, 'The main model shows first. The picker lists each model by its title and shows only when there are two or more.'),
        ('Flagged model', wide('hero-whole', f'3D model of {SET}') + acts(None) + '<div style="display:flex;gap:6px;flex-wrap:wrap"><span class="tag dash">Patterns or stickers missing</span></div>' + CREDIT, 'Also: Model has missing parts, Alternate build.'),
        ('Large model', catalogue() + f'<div class="x-acts"><span class="btn sec">{ic("cube", 16)}View in 3D</span></div>' + CREDIT, 'Nothing loads until it is tapped. It opens the full 3D view.'),
        ('Being prepared', catalogue() + '<div style="font:500 14px var(--tw-font)">3D model is being prepared.</div>', ''),
        ('No model yet', catalogue() + '<div style="display:flex;flex-direction:column;gap:8px"><div style="font:600 15px var(--tw-font)">No 3D model of this set yet</div><div style="font-size:14px;color:var(--tw-text-2)">Models come from the LDraw Official Model Repository, where anyone can contribute one.</div>'
         f'<div class="x-acts"><span class="btn sec">Model repository {ic("ext", 14)}</span><span class="btn sec">How to contribute {ic("ext", 14)}</span></div></div>', ''),
        ('Loading, or the model fails to load', catalogue(), 'The catalogue picture stays. No spinner and no error: the page works without the model.'),
    ]
    return sheet(phone, 'The 3D model on the set page: states', 'What stands in the picture’s place, and the lines under it.', cells)


# ---- the build film --------------------------------------------------------------------------------------------------
def endcard(count='627 of 631 parts · 4 missing', credit=True, small=False):
    logo = B.LOCKUP_DARK.replace('<svg ', f'<svg role="img" aria-label="Brick Work" style="height:{20 if small else 34}px;width:{round((20 if small else 34) * B.RATIO)}px;display:block;flex:none;margin-left:auto" ', 1)
    return (f'<div class="x-end"><div style="min-width:0"><div style="font:600 {16 if small else 20}px/1.25 var(--tw-font)">{SET}</div><div class="mono" style="font-size:{12 if small else 14}px;margin-top:2px">{count}</div></div>{logo}{CREDIT_PLAIN if credit else ""}</div>')


def film(phone):
    track = '<div style="position:absolute;left:0;right:0;bottom:0;height:6px;background:#C9CDC8"><i style="display:block;height:100%;width:55.8%;background:#1A1E1E"></i></div>'
    play = stage('film', phone, 'The model half built, step 24 of 43', f'<span class="x-chip" style="left:12px;top:12px">Step 24 of 43</span>{track}') + f'<div class="x-acts"><span class="btn sec">{ic("stop", 16)}Stop</span></div>' + CREDIT
    save = (f'<div class="x-acts"><span class="btn sec">{ic("play", 16)}Play again</span><span class="btn sec">{ic("down", 16)}Save wide picture</span><span class="btn sec">{ic("down", 16)}Save square picture</span></div>')
    end = stage('end', phone, f'3D model of {SET} with its end card', endcard(small=phone), ratio='1/1.15' if phone else None) + save + CREDIT
    rows = [('Complete copy', '631 of 631 parts · complete'), ('Parts missing', '627 of 631 parts · 4 missing'), ('And one damaged', '626 of 631 parts · 4 missing · 1 damaged'),
            ('A minifigure missing', '631 of 631 parts · 0 missing · 1 minifigure missing'), ('A minifigure lacks a part', '631 of 631 parts · 0 missing · minifigure parts missing'), ('No copy', '631 parts')]
    words = '<div>' + ''.join(f'<div style="display:flex;gap:4px 16px;flex-wrap:wrap;padding:9px 0;border-bottom:1px solid var(--tw-divider);font-size:13.5px"><span style="width:170px;color:var(--tw-text-2)">{a}</span><span class="mono" style="font-size:13px">{b}</span></div>' for a, b in rows) + '</div>'
    square = f'<div style="max-width:420px">{stage("end", True, "The saved square picture", endcard(small=True), "1/1")}</div>'
    return sheet(phone, 'The build film', 'Play build runs the model’s steps in 15 seconds in the picture’s place and ends on the end card.',
                 [('Playing', play, ''), ('End card', end, ''), ('Count line on the end card', words, 'A copy not checked to the end, or sealed, also reads “631 parts”.'), ('Saved square picture, 1080 × 1080', square, 'The wide picture, 1920 × 1080, is the same card in 16:9.')], cols=2)


# ---- the full 3D view -----------------------------------------------------------------------------------------------
SUBS = [('Whole model', '746 pieces'), ('Castle', '560 pieces'), ('Drawbridge', '9 pieces'), ('Sarrasin', '13 pieces'), ('Horse1', '4 pieces')]


def vtabs(on, phone, copy=True):
    names = ['Model', 'Missing parts', 'Building instructions'] if copy else ['Model', 'Building instructions']
    return f'<div class="stabs" style="gap:{16 if phone else 22}px">' + ''.join(f'<span class="{"on" if n == on else ""}" style="padding:13px 0 12px">{n}</span>' for n in names) + '</div>'


def toolbar(phone, on='Angled', through=False):
    ib = lambda i, l: f'<span class="x-ib" role="button" aria-label="{l}">{ic(i, 20)}</span>'
    seg = '<div class="seg x-seg" role="radiogroup" aria-label="View from">' + ''.join(f'<span class="{"on" if n == on else ""}">{n}</span>' for n in ('Front', 'Side', 'Top', 'Angled')) + '</div>'
    tog = lambda i, l, o=False: f'<span class="btn sec{" x-on" if o else ""}" role="button" aria-pressed="{"true" if o else "false"}">{ic(i, 16)}{l}</span>'
    togs = tog('spin', 'Spin') + tog('pan', 'Pan') + tog('eye', 'See through', through)
    if phone:
        return f'<div class="x-tools">{seg}{ib("reset", "Reset the view")}</div><div class="x-tools" style="margin-top:6px">{togs}</div>'
    return f'<div class="x-tools">{ib("plus", "Zoom in")}{ib("minus", "Zoom out")}{seg}{ib("reset", "Reset the view")}{togs}<span class="btn sec" style="margin-left:auto">Keys</span></div>'


def view(phone, tab, name, panel, alt, over='', copy=1, sub='Whole model', cover=''):
    seg = f'<div class="seg x-seg"><span class="{"on" if copy == 1 else ""}">Copy 1</span><span class="{"on" if copy == 2 else ""}">Copy 2</span></div>'
    pick = f'<div class="input" role="combobox" aria-label="Sub-model" style="justify-content:space-between;gap:8px;{"flex:1;min-width:0" if phone else "width:220px"}"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{sub}</span>{ic("sel", 18)}</div>'
    if phone:
        bar = (f'<div class="ptop" style="border-bottom:1.5px solid var(--tw-rule);gap:10px"><span style="width:32px;height:44px;display:flex;align-items:center;color:var(--tw-accent-text)" role="link" aria-label="Back to the set">{ic("back", 22)}</span>'
               f'<div style="min-width:0;flex:1"><div class="mono" style="font-size:12px;color:var(--tw-text-muted)">{NO}</div><div style="font:600 15px/18px var(--tw-font);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{SET}</div></div><span class="x-ib" role="button" aria-label="Full screen">{ic("full", 20)}</span></div>')
        st = (f'<div class="x-stage" style="border-radius:0;border-width:0 0 1px;height:{290 if cover else 360}px"><img src="{shot(name, True)}" alt="{alt}">{over}</div>' + ('' if cover else f'<div style="padding:10px 16px 0">{toolbar(True)}</div>'))
        return (f'<div style="position:relative;height:100%">{bar}<div style="display:flex;gap:8px;padding:10px 16px">{seg}{pick}</div>{st}<div style="padding:8px 16px">{CREDIT}</div>'
                f'<div style="padding:0 16px 20px;display:flex;flex-direction:column;gap:12px">{vtabs(tab, True)}{panel}</div>{cover}</div>')
    top = B.desk_shell('Collection', 'Sets', '').split('<div class="sub">')[0]
    bar = (f'<div style="display:flex;align-items:center;gap:14px;padding:12px 28px;border-bottom:1px solid var(--tw-divider)"><div style="flex:1;min-width:0"><div style="font:600 13px var(--tw-font);color:var(--tw-accent-text);display:flex;align-items:center;gap:4px">{ic("back", 16)}Back to the set</div>'
           f'<h1 style="font:600 22px/28px var(--tw-font);letter-spacing:-.015em;margin-top:2px"><span class="mono" style="font-size:15px;color:var(--tw-text-muted);font-weight:400">{NO}</span> {SET}</h1></div>{seg}{pick}<span class="btn sec">{ic("full", 18)}Full screen</span></div>')
    st = (f'<div class="x-stage" style="flex:1;border-radius:0;border-width:0 0 1px;min-height:0"><img src="{shot(name, False)}" alt="{alt}">{over}</div><div style="padding:10px 28px 0">{toolbar(False)}</div>')
    return (f'{top}{bar}<div style="display:grid;grid-template-columns:minmax(0,1fr) 400px;height:859px"><div style="display:flex;flex-direction:column;border-right:1px solid var(--tw-divider);min-height:0">{st}<div style="padding:10px 28px">{CREDIT}</div></div>'
            f'<div style="padding:6px 24px 20px;display:flex;flex-direction:column;gap:14px;overflow:hidden">{vtabs(tab, False)}{panel}</div></div>')


def sublist(on='Whole model'):
    return ''.join(f'<div class="x-line" role="radio" aria-checked="{"true" if n == on else "false"}" style="min-height:52px"><span class="x-rad{" on" if n == on else ""}"></span><div class="x-nm" style="flex:1;min-width:0">{n}</div><span class="mono" style="font-size:12.5px;color:var(--tw-text-2)">{c}</span></div>' for n, c in SUBS)


def v_model(phone):
    panel = (f'<div class="x-acts" style="padding-top:4px"><span class="btn sec">{ic("play", 16)}Play build</span></div>'
             '<dl class="kv"><dt>Pieces in the model</dt><dd class="mono">746</dd><dt>Steps</dt><dd class="mono">43</dd><dt>Sub-models</dt><dd class="mono">14</dd></dl>'
             '<div class="x-note">The model counts each piece of the minifigures and horses, so it holds more pieces than the set’s 631 parts.</div>'
             f'<div><div class="lbl" style="color:var(--tw-text-2);padding-bottom:6px;border-bottom:1.5px solid var(--tw-rule)">Show</div>{sublist()}<div class="x-a" style="font-size:13px;min-height:44px;display:flex;align-items:center">+ 10 more sub-models</div></div>'
             '<div class="x-note">The choice stays when you change the tab.</div>')
    return view(phone, 'Model', 'view', panel, f'3D model of {SET}, 4 missing pieces pale')


def prow(line, right, on=False, tail=''):
    img, name, col, num = line[:4]
    return (f'<div class="x-line{" on" if on else ""}"><div style="width:44px;flex:none">{pic(img, 44, 3).replace("Set picture", "Part").replace("Part picture", "Part")}</div><div style="flex:1;min-width:0"><div class="x-nm">{name}</div>'
            f'<div class="x-meta">{colour(col)}<span>{num}</span>{tail}</div></div><span class="mono" style="font-size:12.5px;text-align:right;white-space:nowrap">{right}</span></div>')


def missing_panel(on=None):
    head = lambda t: f'<div class="lbl" style="color:var(--tw-text-2);padding-bottom:6px;border-bottom:1.5px solid var(--tw-rule)">{t}</div>'
    key = (f'<div class="x-key"><span><i style="background:#C91A09"></i>Missing, in its colour</span><span><i style="background:{DOTS}"></i>Damaged</span></div>'
           '<div class="x-note">Every piece of a part and colour with a gap is marked. Brick Work knows how many are missing, not which ones.</div>')
    return (key + '<div>' + head('Missing in copy 2 · 3 lines') + ''.join(prow(l, f'{l[5]} of {l[4]}<br>missing', on == i) for i, l in enumerate(LINES)) + '</div>'
            + '<div>' + head('Damaged · 1 line') + prow(PANEL, '1 of 9<br>damaged') + '</div>'
            + '<div>' + head('Not in the model: 1 line') + prow(('3665__0.jpg', 'Brick Sloped Inverted 45° 2 × 1', 'Black', '3665'), '1 of 6<br>missing', tail='<span style="font-family:var(--tw-font)">The model uses another part</span>') + '</div>')


def v_missing(phone):
    return view(phone, 'Missing parts', 'view-missing', missing_panel(), 'The model pale; every piece of the missing and damaged parts marked', copy=2)


def v_missing_line(phone):
    return view(phone, 'Missing parts', 'view-missing-line', missing_panel(1), 'The model pale; the 4 pieces of Brick Arch 1 × 3 in black marked', copy=2,
                over='<span class="x-chip" style="left:12px;top:12px">Brick Arch 1 × 3 · 1 of 4 missing</span>')


def part_body(phone):
    img, name, col, num, need, _, _ = PANEL
    kv = [('In this set', '9'), ('Copy 1', 'has 9 · 0 missing'), ('Loose stock', '3 · S-0002, drawer 3'), ('Price', '€1.20 · used · 12 Oct')]
    return (f'<div style="display:flex;gap:14px;align-items:center"><div style="width:88px;flex:none">{pic(img if XPICS else "part-" + img, 88, 6)}</div><div style="flex:1;min-width:0"><div style="font:600 18px/22px var(--tw-font)">{name}</div>'
            f'<div class="x-meta" style="margin-top:6px">{colour(col)}<span>Part {num}</span><span>Colour 0</span></div></div><span class="x-ib" style="border-color:transparent;align-self:flex-start;background:transparent" role="button" aria-label="Close">{ic("close", 20)}</span></div>'
            '<div>' + ''.join(f'<div style="display:flex;gap:12px;padding:10px 0;border-bottom:1px solid var(--tw-divider);font-size:14px"><span style="flex:1;color:var(--tw-text-2)">{a}</span><span class="mono" style="font-size:13px;font-weight:600;text-align:right">{b}</span></div>' for a, b in kv) + '</div>'
            f'<span class="btn sec" style="align-self:flex-start">Open the part’s page</span>')


def v_part(phone):
    alt = 'The model pale; the 9 corner panels in black outlined in violet'
    if not phone:
        return view(False, 'Model', 'view-part', part_body(False), alt)
    cover = f'<div class="sheet" style="top:474px;bottom:0;display:flex;flex-direction:column;gap:10px"><div style="width:36px;height:4px;border-radius:2px;background:var(--tw-divider);margin:0 auto;flex:none"></div>{part_body(True)}</div>'
    return view(True, 'Model', 'view-part', '', alt, cover=cover)


STEP = [('3010__0.jpg', 'Brick 1 × 4', 'Black', '3010', 4), ('2462__0.jpg', 'Brick Wedged 3 × 3 Facet', 'Black', '2462', 2), ('3004__0.jpg', 'Brick 1 × 2', 'Black', '3004', 2), ('4490__0.jpg', 'Brick Arch 1 × 3', 'Black', '4490', 2),
        ('3660__0.jpg', 'Brick Sloped Inverted 45° 2 × 2', 'Black', '3660', 1), ('3035__7.jpg', 'Plate 4 × 8', 'Light Gray', '3035', 1), ('4460a__0.jpg', 'Brick Sloped 75° 2 × 1 × 3', 'Black', '4460a', 2)]

STORED = {'4490': 'S-0002 · drawer 1', '3010': 'S-0002 · drawer 3', '2462': 'S-0003 · drawer 2', '3004': 'S-0003 · drawer 2', '3660': 'S-0001 · drawer 1', '3035': 'Loose stock', '4460a': 'S-0001 · drawer 4'}


def v_steps(phone):
    bar = '<div class="x-steps" role="img" aria-label="Step 31 of 43; parts are missing in steps 31, 35 and 43">' + ''.join(
        f'<i class="{"d" if i < 31 else "c" if i == 31 else ""}" style="{"background:" + B.HATCH + ";border-color:var(--tw-text)" if i in (35, 43) else ""}"></i>' for i in range(1, 44)) + '</div>'
    nav = (f'<div style="display:flex;gap:8px;align-items:center"><span class="btn sec x-btn">{ic("back", 16)}Back</span><div style="flex:1;display:flex;gap:8px;align-items:center;justify-content:center;font-size:14px;white-space:nowrap">Step<span class="input mono" style="width:52px;padding:0;justify-content:center;font-weight:600">31</span>of 43</div><span class="btn x-btn">Next{ic("chev", 16)}</span></div>')
    stuck = (f'<div style="border:1.5px solid var(--tw-text);border-radius:3px;padding:10px 12px;font-size:13.5px"><b style="font-weight:600">First missing part, here at step 31.</b> Copy 1 has 1 of the 2 Brick Arch 1 × 3 this step needs. 1 is in loose stock, S-0002, drawer 1.</div>')
    key = (f'<div class="x-key"><span><i style="background:var(--tw-text)"></i>Built</span><span><i style="background:var(--tw-accent);border-color:var(--tw-accent)"></i>This step</span><span><i style="background:{B.HATCH}"></i>Parts missing</span></div>')
    first = [STEP[3]] + STEP[:3] + STEP[4:]
    rows = ''.join(prow(s, f'{s[4]} ×<br>' + (HATCHED % '1 missing' if s[3] == '4490' else '<span style="color:var(--tw-text-2)">have</span>'), tail=f'<span style="flex-basis:100%">{STORED[s[3]]}</span>') for s in first)
    return view(phone, 'Building instructions', 'view-step', nav + bar + key + stuck + f'<div><div class="lbl" style="color:var(--tw-text-2);padding-bottom:6px;border-bottom:1.5px solid var(--tw-rule)">This step · 7 lines · 14 pieces</div>{rows}</div>'
                '<div class="x-note">The pieces you have go to the earliest steps.</div>', 'The model up to step 31; this step’s pieces in colour, the missing one as an outline').replace('height:859px', 'height:949px')


def v_states(phone):
    v = lambda n, alt, over='': stage(n, False, alt, over, '1040/740')
    blank = lambda inner: f'<div class="x-stage" style="aspect-ratio:1040/740;background:var(--tw-surface);flex-direction:column;gap:10px;padding:20px;text-align:center">{inner}</div>'
    step = ('<div style="display:flex;flex-direction:column">' + ''.join(prow(s, f'{s[4]} ×') for s in STEP[:3]) + '</div>')
    keys = '<div>' + ''.join(f'<div style="display:flex;gap:12px;align-items:center;padding:6px 0;border-bottom:1px solid var(--tw-divider);font-size:14px"><span style="flex:1">{a}</span><span style="display:flex;gap:4px">' + ''.join(f'<span class="x-kb">{k}</span>' for k in ks.split()) + '</span></div>'
                             for a, ks in (('Turn', '← → ↑ ↓'), ('Move', 'Shift ← → ↑ ↓'), ('Zoom', '+ −'), ('Front, side, top, angled', '1 2 3 4'), ('Reset', '0'), ('Spin', 'S'), ('See through', 'X'), ('Full screen', 'F'))) + '</div>'
    cells = [
        ('One sub-model picked', v('view-sub', 'The drawbridge alone') + '<div class="input" style="justify-content:space-between">Drawbridge' + ic('sel', 18) + '</div>' + CREDIT, 'It stands alone, on every tab, until another is picked.'),
        ('See through, on the Missing parts tab', v('view-through', 'The model nearly clear; the marked pieces inside it show') + '<div class="x-tools">' + f'<span class="btn sec x-on" role="button" aria-pressed="true">{ic("eye", 16)}See through</span></div>' + CREDIT, 'What is not marked turns nearly clear, so hidden pieces show. It works on every tab.'),
        ('Front', v('view-front', 'The model from the front') + CREDIT, ''), ('Side', v('view-side', 'The model from the side') + CREDIT, ''), ('Top', v('view-top', 'The model from above') + CREDIT, 'Angled is the view it opens with.'),
        ('Keys, on the desktop', keys, 'The Keys button or ? opens this list.'),
        ('Nothing missing', v('view', f'3D model of {SET}').replace('view-d', 'hero-whole-d') + '<div style="font:600 15px var(--tw-font)">Nothing missing</div>' + CREDIT, 'The Missing parts tab of a complete copy. Without a copy the tab is not offered.'),
        ('Building instructions without a copy', step, 'Parts and counts only, no have or missing.'),
        ('A file without steps', f'<div style="display:flex;gap:8px;align-items:center"><span class="btn sec x-btn">{ic("back", 16)}Back</span><div style="flex:1;display:flex;gap:8px;align-items:center;justify-content:center;font-size:14px">Layer<span class="input mono" style="width:52px;padding:0;justify-content:center;font-weight:600">6</span>of 18</div><span class="btn x-btn">Next{ic("chev", 16)}</span></div>', 'Slices by height, called layers.'),
        ('Tapped a printed part', '<div style="display:flex;flex-direction:column">' + prow(('2345pr0003__0.jpg', 'Panel 3 × 3 × 6 Corner Wall with Light Grey Stones Print', 'Black', '2345pr0003'), '', tail='<span class="tag" style="height:20px">Printed</span>') + '</div>', 'The panel is the same; the tag says it is printed.'),
        ('Tapped a part the set’s list does not hold', '<div style="display:flex;flex-direction:column">' + prow(('3665b__0.jpg', 'Slope, Inverted 45° 2 × 1', 'Black', '3665b'), '', tail='<span style="font-family:var(--tw-font)">Not on this set’s list</span>') + '</div>', 'No counts, stock or price.'),
        ('Loading', blank('<div style="font:500 15px var(--tw-font)">Loading the model</div><div style="width:200px;height:6px;border:1px solid var(--tw-text)"><i style="display:block;height:100%;width:40%;background:var(--tw-text)"></i></div>'), ''),
        ('The model cannot be shown', blank(f'<div style="font:600 16px var(--tw-font)">The model could not be shown</div><div style="font-size:14px;color:var(--tw-text-2)">It did not load, or this browser cannot draw 3D.</div><div class="x-acts" style="justify-content:center"><span class="btn sec">Try again</span><span class="btn sec">Back to the set</span></div>'), 'Here the model is all there is, so the view says so.'),
    ]
    order = ['Loading', 'The model cannot be shown', 'Building instructions without a copy', 'A file without steps', 'Tapped a printed part', 'Tapped a part the set’s list does not hold']
    cells.sort(key=lambda c: order.index(c[0]) + 1 if c[0] in order else 0)
    return sheet(phone, 'The full 3D view: states', 'What changes in the view and its panel.', cells)


# ---- #1099 slice 6: check for models --------------------------------------------------------------------------------
def tools(phone):
    html = B.tools_body(phone)
    cell = ('<div class="card" style="padding:14px;display:flex;flex-direction:column;gap:10px;flex:1;min-width:0"><div class="lbl" style="color:var(--tw-text-2)">3D models</div>'
            '<div><span class="big">41</span> <span style="font-size:14px;color:var(--tw-text-2)">sets without a 3D model</span></div><span class="btn sec sm" style="align-self:flex-start">Check for 3D models</span></div>')
    mark = 'Refresh pictures</span></div>'
    assert html.count(mark) == 1
    html = html.replace(mark, mark + cell)
    return html


def jobs(phone):
    def job(state, done, extra, act):
        return (f'<div class="card" style="padding:16px;display:flex;flex-direction:column;gap:10px"><div style="font:600 17px var(--tw-font)">Check for 3D models · <span class="mono" style="font-size:15px">41 items</span></div><div style="font-size:14px;color:var(--tw-text-2);display:flex;gap:8px;align-items:center"><span class="tag" style="height:22px{"" if state == "Done" else ";border-style:dashed;border-color:var(--tw-text-muted);color:var(--tw-text-2)"}">{state}</span>· started 07 Dec · 10:12</div>'
                f'<div role="progressbar" aria-valuemin="0" aria-valuemax="41" aria-valuenow="{done}" style="height:6px;border-radius:3px;background:var(--tw-surface-2);overflow:hidden"><i style="display:block;height:100%;width:{done / 41 * 100:.1f}%;background:var(--tw-accent)"></i></div>'
                f'<div class="mono" style="font-size:13px">{extra}</div>{act}</div>')
    found = ('<div style="border-top:1.5px solid var(--tw-rule);padding-top:12px;display:flex;gap:12px;align-items:center;flex-wrap:wrap"><div style="flex:1;min-width:200px;font:600 16px var(--tw-font)">29 models found for 26 sets</div><span class="btn">Download 29 models</span></div>')
    none = '<div style="border-top:1.5px solid var(--tw-rule);padding-top:12px;font:600 16px var(--tw-font)">No new models found</div>'
    head = (f'<div style="display:flex;align-items:center;gap:6px;color:var(--tw-accent-text);font:600 14px var(--tw-font);margin-bottom:10px">{ic("back", 16)}Tools &amp; Admin</div><div class="head"><div><h1>Jobs</h1><div style="font-size:14px;color:var(--tw-text-2);margin-top:2px">Job steps keep completed work. Failed steps can be retried.</div></div></div>')
    lab = lambda t: f'<div class="lbl" style="color:var(--tw-text-2)">{t}</div>'
    return (f'<div style="{"padding:16px 16px 0" if phone else "padding:26px 32px 0;max-width:820px"};display:flex;flex-direction:column;gap:14px"><div>{head}</div>{lab("Bulk actions")}'
            + job('Done', 41, '41 of 41 done', found) + lab('The same card while it runs') + job('Running', 17, '17 of 41 done · 24 to go', '<span class="btn sec sm" style="align-self:flex-start;height:44px">Cancel</span>')
            + lab('The same card when nothing was found') + job('Done', 41, '41 of 41 done', none) + '</div>')


# folder, group, sub, body, (desktop height, phone height), shell: page (app shell) or own (the view draws its own)
FRAMES = [('97-set-3d-hero', 'Collection', 'Sets', setpage, (1520, 2215), 1), ('98-set-3d-missing-line', 'Collection', 'Sets', lambda p: setpage(p, 'line'), (1550, 2260), 1),
          ('99-set-3d-states', 'Collection', 'Sets', states, (1750, 3530), 1), ('100-build-film', 'Collection', 'Sets', film, (1290, 2300), 1),
          ('101-3d-view', 'Collection', 'Sets', v_model, (1000, 1300), 0), ('102-3d-missing-parts', 'Collection', 'Sets', v_missing, (1000, 1225), 0),
          ('103-3d-missing-line', 'Collection', 'Sets', v_missing_line, (1000, 1225), 0), ('104-3d-part', 'Collection', 'Sets', v_part, (1000, 844), 0),
          ('105-3d-building-instructions', 'Collection', 'Sets', v_steps, (1090, 1570), 0), ('106-3d-view-states', 'Collection', 'Sets', v_states, (2100, 4500), 1),
          ('107-check-3d-models', 'Manage', 'Tools & Admin', tools, (1280, 1390), 1), ('108-jobs-3d-models', 'Manage', 'Tools & Admin', jobs, (1000, 1110), 1)]


def sources(widths=((False, 1440), (True, 390))):
    out = {}
    for folder, g, sub, fn, hs, shell in FRAMES:
        for phone, w in widths:
            h = hs[1 if phone else 0] + (500 if w < 390 else 0)
            body = (B.phone_shell if phone else B.desk_shell)(g, sub, fn(phone)) if shell else fn(phone)
            out[f'{folder}/light-{w}.html'] = (page(body, w, h), w, h)
    return out


def all_sources():
    out, light = sources(), B.LOCKUP
    B.LOCKUP = B.LOCKUP_DARK
    try:
        out |= {k.replace('/light-', '/dark-'): (B.darken(h), w, hh) for k, (h, w, hh) in sources().items()}
    finally:
        B.LOCKUP = light
    return out


def main(cmd):
    if cmd not in ('build', 'check', 'narrow'):
        print(__doc__); return 0 if cmd in ('-h', '--help') else 2
    B.OUT, B.all_sources = OUT, all_sources
    if cmd == 'narrow':
        B.OUT = OUT.parent / 'narrow' / 'screens-b'; B.all_sources = lambda: sources(((True, 320), (True, 375)))
    return B.main('check' if cmd == 'check' else 'build')


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
