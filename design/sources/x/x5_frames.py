"""Milestone X (#1440): the colour the missing pieces are shown in, on the set page and in the Missing parts tab.

    python3 x5_frames.py build [out]     write <out>/<NN-screen>/<theme>-<width>.html and .png (out: design/screens-b)
    python3 x5_frames.py check [out]     rebuild in memory and compare, as b_frames.py does
    python3 x5_frames.py narrow [out]    light at 320 and 375: nothing may run past the right edge

Built on x4_frames.py (the picture row, #1437) and x_frames.py. The model pictures come from model_shots.py. Front and Side are left out of the view's
toolbar, as in the built app.
"""
import importlib.util, pathlib, sys

_s = importlib.util.spec_from_file_location('x4_frames', pathlib.Path(__file__).resolve().parent / 'x4_frames.py')
Z = importlib.util.module_from_spec(_s); _s.loader.exec_module(Z)
X, B, ic = Z.X, Z.B, Z.ic
B.IC |= {'tick': '<path d="M5 12.5l4.500 4.500L19 7.500"/>', 'up': '<path d="M7 14l5-5 5 5"/>'}
SHOWN = {'Part colour': 'conic-gradient(#05131D 0 25%,#C91A09 0 50%,#9BA19D 0 75%,#F2CD37 0)', 'Orange': '#DA4E08', 'Blue': '#0B5FC0', 'Pink': '#B00D6B'}   # as in model_shots.py
X.CSS += '''
.c-box{display:flex;flex-direction:column;gap:8px;min-width:0} .c-head{display:flex;gap:8px 10px;align-items:center;flex-wrap:wrap;font:500 14px/20px var(--tw-font)}
.c-sw{width:20px;height:20px;box-sizing:border-box;flex:none;border:1.5px solid var(--tw-text);border-radius:2px}
.c-btn{display:inline-flex;gap:8px;align-items:center;height:44px;box-sizing:border-box;padding:0 10px;border:1.5px solid var(--tw-text);border-radius:3px;background:var(--tw-bg);color:var(--tw-text);font:600 14px var(--tw-font)}
.c-opts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px} .c-opts.w{grid-template-columns:repeat(4,minmax(0,1fr))}
.c-o{display:flex;gap:8px;align-items:center;height:44px;box-sizing:border-box;padding:0 10px;border:1px solid var(--tw-text-muted);border-radius:3px;background:var(--tw-bg);color:var(--tw-text);font:500 14px var(--tw-font);white-space:nowrap}
.c-o.on{border:3px solid var(--tw-accent);padding:0 8px;font-weight:600} .c-o svg{margin-left:auto;flex:none} .c-o.foc{outline:2px solid var(--tw-text);outline-offset:2px}
'''
sw = lambda c: f'<i class="c-sw" style="background:{SHOWN[c]}"></i>'


def opts(c, wide=False, foc=None):
    return (f'<div class="c-opts{" w" if wide else ""}" role="radiogroup" aria-label="Colour of the missing pieces">' + ''.join(
        f'<span class="c-o{" on" if n == c else ""}{" foc" if n == foc else ""}" role="radio" aria-checked="{"true" if n == c else "false"}">{sw(n)}{n}{ic("tick", 18) if n == c else ""}</span>' for n in SHOWN) + '</div>')


def control(c, open_=False, wide=False, foc=None, after=''):
    btn = f'<span class="c-btn" role="button" aria-expanded="{"true" if open_ else "false"}" aria-label="Missing pieces shown in: {c}">{sw(c)}{c}{ic("up" if open_ else "sel", 18)}</span>'
    return f'<div class="c-box"><div class="c-head"><span>Missing shown in</span>{btn}{after}</div>{opts(c, wide, foc) if open_ else ""}</div>'


name = lambda base, c: base + ('' if c == 'Part colour' else '-' + c.lower())
alt = lambda c: 'The model pale, the 4 missing pieces in ' + ('their own colour' if c == 'Part colour' else c.lower())


def setpage(c, open_):
    def hero(phone, mode='hero'):
        st = f'<div class="x-stage v-stage" style="aspect-ratio:{"5/4" if phone else "16/10"}"><img class="{"fill" if phone else ""}" src="{X.shot(name("hero-missing", c), phone)}" alt="{alt(c)}"></div>'
        return st + Z.strip(['3d', 'set', 1, 2, 3], '3d', phone) + X.acts('on') + control(c, open_, not phone) + X.CREDIT

    def fn(phone):
        was, X.hero_model = X.hero_model, hero
        try:
            return X.setpage(phone)
        finally:
            X.hero_model = was
    return fn


KEY = f'<div class="x-key"><span><i style="background:#C91A09"></i>Missing, in its colour</span><span><i style="background:{X.DOTS}"></i>Damaged</span></div>'


def tab(c, open_):
    def fn(phone):
        panel = X.missing_panel(); assert KEY in panel
        dmg = f'<div class="x-key"><span><i style="background:{X.DOTS}"></i>Damaged</span></div>'
        was, X.toolbar = X.toolbar, lambda *a, **k: was(*a, **k).replace('<span class="">Front</span><span class="">Side</span>', '')
        try:
            return X.view(phone, 'Missing parts', name('view-missing', c), panel.replace(KEY, control(c, open_) + dmg), 'The model pale; every piece of the missing parts marked, the damaged part with dots', copy=2)
        finally:
            X.toolbar = was
    return fn


def states(phone):
    light = lambda c: X.stage(name('hero-light', c), False, 'The model pale, 8 missing light grey pieces in ' + c.lower()) + X.acts('on', n=8) + control(c)
    v = lambda base, c, over='': X.stage(name(base, c), False, 'The model pale, the missing pieces in ' + c.lower(), over, ratio='1040/740')
    cells = [
        ('Light grey pieces, Part colour', light('Part colour') + X.CREDIT, 'The pieces are hard to find in the pale model.'),
        ('The same pieces, Orange', light('Orange') + X.CREDIT, 'The same 8 pieces.'),
        ('The same pieces, Blue', light('Blue') + X.CREDIT, ''),
        ('The same pieces, Pink', light('Pink') + X.CREDIT, ''),
        ('With damaged parts, Blue', v('view-missing', 'Blue') + X.CREDIT, 'Damaged parts keep their white with dots in every colour.'),
        ('With damaged parts, Pink', v('view-missing', 'Pink') + X.CREDIT, ''),
        ('One line tapped, Orange', v('view-missing-line', 'Orange', '<span class="x-chip" style="left:12px;top:12px">Brick Arch 1 × 3 · 1 of 4 missing</span>') + X.CREDIT, 'The chosen colour also applies to a single line.'),
        ('Keyboard', control('Orange', True, foc='Orange'), 'Enter opens the choice, the arrow keys change the colour. The ink line is the focus, the violet frame with the tick is the choice.'),
        ('Missing switched off', X.stage('hero', False, 'The model, 4 missing pieces pale') + X.acts() + X.CREDIT, 'No colour control. The missing pieces are pale, as today.'),
    ]
    return X.sheet(phone, 'The colour of the missing pieces: other states', 'The choice is kept for each set in this browser. Another set starts with Part colour.', cells)


G = ('Collection', 'Sets')
X.FRAMES = [('136-set-missing-colour', *G, setpage('Part colour', False), (1650, 2270), 1), ('137-set-missing-colour-open', *G, setpage('Orange', True), (1700, 2370), 1),
            ('138-3d-missing-colour', *G, tab('Part colour', False), (1010, 1300), 0), ('139-3d-missing-colour-open', *G, tab('Orange', True), (1010, 1400), 0),
            ('140-missing-colour-states', *G, states, (1700, 3940), 1)]

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
