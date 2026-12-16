"""Milestone 1 · 3D set models (#1577): the boxes of the set page fold and open.

    python3 x9_frames.py build [out]     write <out>/<NN-screen>/<theme>-<width>.html and .png (out: design/screens-b)
    python3 x9_frames.py check [out]     rebuild in memory and compare, as b_frames.py does
    python3 x9_frames.py narrow [out]    light at 320 and 375: nothing may run past the right edge

Built on x6_frames.py (the set page of frame 144) and x2_frames.py (what the 3D model says about a copy, frame 109); it changes none
of their frames. Every box of a set copy's page gets one header: the chevron of the part groups (chevron-down, turned when folded),
the box's title and, when folded, its key figure. The pictures and the 3D model above the facts are not a box and do not fold.
The state is kept per box on the device, for every set.
"""
import importlib.util, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent


def _load(name):
    s = importlib.util.spec_from_file_location(name, HERE / f'{name}.py')
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m


W6 = _load('x6_frames')          # its own chain: x5, x4, x_frames
W2 = _load('x2_frames')          # the status block's rows (frame 109), on its own copy of x_frames
X, ic = W6.X, W6.ic
B = X.B
B.IC |= {'check': '<path d="M5 12.500l4.500 4.500L19 7.500"/>'}
X.CSS += W2.X.CSS[len(_load('x_frames').CSS):]      # the y- rows of x2, nothing else
X.CSS += '''
.f-box{display:flex;flex-direction:column;min-width:0}
.f-box.card{padding:0 14px}
.f-box.flat{border-top:1.5px solid var(--tw-rule)}
.f-top{display:flex;align-items:center;gap:10px}
.f-head{flex:1;min-width:0;display:flex;align-items:center;gap:8px;min-height:48px;color:var(--tw-text);cursor:pointer}
.f-head>svg{flex:none}
.f-box.shut .f-head>svg{transform:rotate(-90deg)}
.f-head.foc{outline:2px solid var(--tw-text);outline-offset:2px;border-radius:2px}
.f-t{font:600 12px/16px var(--tw-font-label);letter-spacing:.14em;text-transform:uppercase;min-width:0}
.f-t.big{font:600 18px/24px var(--tw-font);letter-spacing:0;text-transform:none}
.f-key{margin-left:auto;padding-left:6px;font:500 14px var(--tw-font);font-variant-numeric:tabular-nums;color:var(--tw-text-2);white-space:nowrap}
.f-body{display:flex;flex-direction:column;gap:10px;padding:2px 0 14px}
.f-box.flat>.f-body{padding-bottom:6px}
.f-act{flex:none;height:32px}
'''

STATUS = '4 parts missing, 3 in loose stock'


def fold(title, key, body, open_, action='', flat=False, big=False, foc=False):
    """One box. The header is one button (aria-expanded); the box's own action sits beside it and only shows while it is open."""
    head = (f'<div class="f-head{" foc" if foc else ""}" role="button" aria-expanded="{"true" if open_ else "false"}">{ic("sel", 18)}'
            f'<span class="f-t{" big" if big else ""}">{title}</span>' + ('' if open_ else f'<span class="f-key">{key}</span>') + '</div>')
    act = f'<span class="btn sec sm f-act">{action}</span>' if action and open_ else ''
    return (f'<section class="f-box {"flat" if flat else "card"}{"" if open_ else " shut"}"><div class="f-top">{head}{act}</div>'
            + (f'<div class="f-body">{body}</div>' if open_ else '') + '</section>')


# ---- the boxes ---------------------------------------------------------------------------------------------------------------
def status_body():
    h = X.copybar()
    pre = ('<div style="border-top:1.5px solid var(--tw-rule);padding-top:12px">'
           f'<div style="font:600 18px var(--tw-font);margin-bottom:6px">{STATUS}</div>')
    assert h.startswith(pre) and h.endswith('</div>')
    return '<div>' + h[len(pre):]


def model_body():
    return W2.row('Build until stuck', W2.STUCK) + W2.row('Sections', W2.SECTIONS)


def others_body():
    return ''.join(W2.alt(*a) for a in W2.ALTS)


def consists_body():
    tabs = ('<div class="stabs" style="overflow:hidden"><span class="on">Parts <span class="mono" style="font-size:12px;color:var(--tw-text-muted)">631</span></span>'
            '<span>Minifigures <span class="mono" style="font-size:12px;color:var(--tw-text-muted)">12</span></span><span>Instructions &amp; Box</span></div>')
    tools = (f'<div style="display:flex;gap:10px;align-items:center"><span class="input" style="flex:1;min-width:0;height:38px;color:var(--tw-text-muted);white-space:nowrap;overflow:hidden">{ic("search", 16)}&nbsp; Name, number or colour</span>'
             '<span class="btn sec sm">Filters</span><span class="btn sec sm">Sort</span></div>')
    return lambda phone: (f'{tabs}{tools}<div class="lbl" style="color:var(--tw-text-2)">Missing parts · 3 lines</div>'
                          + ''.join(X.miss(l, False, phone) for l in X.LINES))


def cards(phone):
    """The six boxes of the aside as (title, body, action), with the sample of X.setpage."""
    was = B.card
    B.card = lambda title, body, action='', pad=14: (title, body, action)
    try:
        got = B.detail_cards(phone)
    finally:
        B.card = was
    out = []
    for t, b, a in got:
        for x, y in (('7213-1', X.NO), ('131 lines · 4 minifigures · 9 spare', '120 lines · 12 minifigures · 8 spare'), ('117 of 130', '117 of 120'),
                     ('Missing parts · 10 pieces', 'Missing parts · 4 pieces'), ('7 of 7 missing', '3 of 3 missing')):
            b = b.replace(x, y)
        out.append((t, b, a))
    info, plist, prices, sell, value, links = out
    return {'sell': sell, 'value': value, 'info': info, 'prices': prices, 'plist': plist, 'links': links}


# key figure of each box when folded, and whether it starts open
KEY = {'status': '627/631', 'model': 'step 30 of 43', 'others': '2 models', 'consists': '631 parts · 4 missing',
       'sell': '€46.18', 'value': '+€11.18', 'info': 'Used · checked', 'prices': 'Used €48.58', 'plist': '120 lines', 'links': 'BrickLink · Brickset'}
START_OPEN = {'status', 'model', 'consists'}


def box(k, phone, open_, foc=False):
    if k == 'status':
        return fold(STATUS, KEY[k], status_body(), open_, flat=True, foc=foc)     # one size for every header: Ulf, review comment 2026-12-16
    if k == 'model':
        return fold('In the 3D model', KEY[k], model_body(), open_, flat=True, foc=foc)
    if k == 'others':
        return fold('Other models of this set', KEY[k], others_body(), open_, flat=True, foc=foc)
    if k == 'consists':
        return fold('Consists of', KEY[k], consists_body()(phone), open_, flat=True, foc=foc)
    t, b, a = cards(phone)[k]
    return fold(t, KEY[k], b, open_, action=a, foc=foc)


LEFT, ASIDE = ['status', 'model', 'others'], ['info', 'plist', 'links', 'prices', 'value', 'sell']     # order: Ulf, review comment 2026-12-16


def setpage(state):
    """state: 'start' (first visit) or 'shut' (every box folded)."""
    is_open = (lambda k: k in START_OPEN) if state == 'start' else (lambda k: False)
    hero_fn = W6.setpage('Orange', 'In colour')

    def fn(phone):
        got, was = {}, X.setpage
        X.setpage = lambda phone, mode='hero': got.setdefault('h', X.hero_model(phone, mode))
        try:
            hero_fn(phone)     # sets X.hero_model to the 144 hero for the call, then restores it
        finally:
            X.setpage = was
        back = f'<div style="font:600 13px var(--tw-font);color:var(--tw-accent-text);display:flex;align-items:center;gap:4px">{ic("back", 16)}Sets</div>'
        model = f'<div style="display:flex;flex-direction:column;gap:10px;min-width:0">{got["h"]}</div>'
        left = ''.join(box(k, phone, is_open(k)) for k in LEFT)
        aside = ''.join(box(k, phone, is_open(k)) for k in ASIDE)
        consists = box('consists', phone, is_open('consists'))
        if phone:
            return (f'<div style="padding:12px 16px 0;display:flex;flex-direction:column;gap:14px">{back}{model}{X.facts(True)}'
                    f'<div style="display:flex;flex-direction:column">{left}{consists}</div><div style="display:flex;flex-direction:column;gap:10px">{aside}</div></div>')
        return (f'<div style="padding:18px 32px 0;display:flex;flex-direction:column;gap:22px"><div style="display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:32px;align-items:start">'
                f'<div style="display:flex;flex-direction:column;gap:18px">{back}{X.facts(False)}<div style="display:flex;flex-direction:column">{left}</div></div>{model}</div>'
                f'<div style="display:flex;gap:28px;align-items:start"><div style="flex:1;min-width:0">{consists}</div><div style="width:400px;flex:none;display:flex;flex-direction:column;gap:10px">{aside}</div></div></div>')
    return fn


# ---- states: every box folded and open ----------------------------------------------------------------------------------------
def states(phone):
    names = {'status': 'Status', 'model': 'In the 3D model', 'others': 'Other models of this set', 'consists': 'Consists of', 'sell': 'Sell this copy',
             'value': 'Value', 'info': 'Info', 'prices': 'Prices', 'plist': 'Part list', 'links': 'Links'}
    note = {'status': 'Starts open. Folded, the count of parts present stays.',
            'model': 'Starts open.',
            'others': 'Starts folded. Open, each row still goes to its model.',
            'consists': 'Starts open. Folded, the tabs, search and list go with it.',
            'sell': 'Starts folded. Preview shows only while the box is open.',
            'value': 'Starts folded.',
            'info': 'Starts folded. Edit shows only while the box is open.',
            'prices': 'Starts folded. Update price shows only while the box is open.',
            'plist': 'Starts folded.',
            'links': 'Starts folded.'}
    cells = []
    for k in ('status', 'model', 'others', 'consists', *ASIDE):
        start = k in START_OPEN
        other = box(k, phone, not start)
        cells.append((f'{names[k]}, {"folded" if start else "open"}', other, note[k]))
    cells += [('Keyboard', box('value', phone, False, foc=True) + box('info', phone, False),
               'Each header is one Tab stop. Enter or Space folds and opens it; the ink line is the focus.'),
              ('Folded at 320 px', '<div style="max-width:288px">' + box('sell', phone, False) + box('status', phone, False) + '</div>',
               'The longest box title keeps its figure on the same line. The status heading wraps to two lines; its figure stays at the right.')]
    return X.sheet(phone, 'Boxes that fold: every box', 'Kept for each box on this device, for every set: a box folded on one set is folded on the next. The pictures and the 3D model do not fold.', cells)


G = ('Collection', 'Sets')
X.FRAMES = [('157-set-boxes-start', *G, setpage('start'), (1360, 2620), 1), ('158-set-boxes-folded', *G, setpage('shut'), (1220, 1560), 1),
            ('159-set-boxes-states', *G, states, (1500, 3200), 1)]

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
