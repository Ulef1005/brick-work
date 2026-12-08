"""Milestone X (#1449): Missing in the full view's Model tab, and the rest of the model pale or in colour.

    python3 x6_frames.py build [out]     write <out>/<NN-screen>/<theme>-<width>.html and .png (out: design/screens-b)
    python3 x6_frames.py check [out]     rebuild in memory and compare, as b_frames.py does
    python3 x6_frames.py narrow [out]    light at 320 and 375: nothing may run past the right edge

Built on x5_frames.py (the colour of the missing pieces, #1440). The model pictures come from model_shots.py.
"""
import importlib.util, pathlib, sys

_s = importlib.util.spec_from_file_location('x5_frames', pathlib.Path(__file__).resolve().parent / 'x5_frames.py')
Y = importlib.util.module_from_spec(_s); _s.loader.exec_module(Y)
X, Z, ic = Y.X, Y.Z, Y.ic
Y.SHOWN['Pale'] = '#E4E6E2'     # what Part colour is called while the rest is in colour: the same choice, named for what it shows
X.CSS += '.c-rest{flex:none} .c-rest.foc{outline:2px solid var(--tw-text);outline-offset:2px;border-radius:3px}\n'


def options(c, rest, wide, foc=None):
    all_, drop = dict(Y.SHOWN), 'Part colour' if rest == 'In colour' else 'Pale'
    order = (['Pale'] if rest == 'In colour' else ['Part colour']) + ['Orange', 'Blue', 'Pink']
    assert drop not in order
    Y.SHOWN.clear(); Y.SHOWN.update({n: all_[n] for n in order})
    try:
        return Y.opts(c, wide, foc)
    finally:
        Y.SHOWN.clear(); Y.SHOWN.update(all_)


def control(c, rest='Pale', open_=False, wide=False, foc=None):
    """The two lines under Missing: the colour of the missing pieces (#1440) and the rest of the model (#1449)."""
    btn = f'<span class="c-btn" role="button" aria-expanded="{"true" if open_ else "false"}" aria-label="Missing pieces shown in: {c}">{Y.sw(c)}{c}{ic("up" if open_ else "sel", 18)}</span>'
    seg = (f'<div class="seg x-seg c-rest{" foc" if foc == "rest" else ""}" role="radiogroup" aria-label="Rest of the model">'
           + ''.join(f'<span class="{"on" if n == rest else ""}" role="radio" aria-checked="{"true" if n == rest else "false"}">{n}</span>' for n in ('Pale', 'In colour')) + '</div>')
    one, two, o = f'<span>Missing shown in</span>{btn}', f'<span>Rest of the model</span>{seg}', options(c, rest, wide, foc) if open_ else ''
    if wide:
        return f'<div class="c-box"><div class="c-head">{one}<span style="width:14px"></span>{two}</div>{o}</div>'
    return f'<div class="c-box"><div class="c-head">{one}</div>{o}<div class="c-head">{two}</div></div>'


def pic(base, c, rest):
    """The picture: base is hero, view-gaps or view-missing."""
    if rest == 'In colour':
        return f'{base}-in-{c.lower()}'
    return Y.name('hero-missing' if base == 'hero' else base, c)


def alt(c, rest):
    what = 'in their own colour' if c == 'Part colour' else 'in ' + c.lower() if c != 'Pale' else 'pale'
    return f'The model {"pale" if rest == "Pale" else "in its part colours"}, the missing pieces {what}' + (', each with a white and an ink outline' if rest == 'In colour' else '')


def with_view(fn):
    def run(phone):
        was, X.toolbar = X.toolbar, lambda *a, **k: was(*a, **k).replace('<span class="">Front</span><span class="">Side</span>', '')
        try:
            return fn(phone)
        finally:
            X.toolbar = was
    return run


def miss_btn(on, n=4):
    return f'<span class="btn sec{" x-on" if on else ""}" role="button" aria-pressed="{"true" if on else "false"}">Missing <span class="x-n">{n}</span></span>'


def model_tab(c=None, rest='Pale', open_=False):
    """c None: Missing is off and the model is complete (#1444)."""
    def fn(phone):
        got, was = {}, X.view
        X.view = lambda phone, tab, name, panel, alt, **k: got.setdefault('panel', panel)
        try:
            X.v_model(phone)
        finally:
            X.view = was
        play = f'<span class="btn sec">{ic("play", 16)}Play build</span></div>'; assert got['panel'].count(play) == 1
        panel = got['panel'].replace(play, play[:-6] + miss_btn(c is not None) + '</div>' + (control(c, rest, open_) if c else ''))
        return X.view(phone, 'Model', pic('view-gaps', c, rest) if c else 'view-whole', panel, alt(c, rest) if c else f'3D model of {X.SET}, complete')
    return with_view(fn)


def missing_tab(c, rest, open_=False):
    def fn(phone):
        panel = X.missing_panel(); assert Y.KEY in panel
        dmg = f'<div class="x-key"><span><i style="background:{X.DOTS}"></i>Damaged</span></div>'
        return X.view(phone, 'Missing parts', pic('view-missing', c, rest), panel.replace(Y.KEY, control(c, rest, open_) + dmg), alt(c, rest) + ', the damaged part with dots', copy=2)
    return with_view(fn)


def setpage(c, rest, open_=False):
    def hero(phone, mode='hero'):
        st = f'<div class="x-stage v-stage" style="aspect-ratio:{"5/4" if phone else "16/10"}"><img class="{"fill" if phone else ""}" src="{X.shot(pic("hero", c, rest), phone)}" alt="{alt(c, rest)}"></div>'
        return st + Z.strip(['3d', 'set', 1, 2, 3], '3d', phone) + X.acts('on') + control(c, rest, open_, not phone) + X.CREDIT

    def fn(phone):
        was, X.hero_model = X.hero_model, hero
        try:
            return X.setpage(phone)
        finally:
            X.hero_model = was
    return fn


def states(phone):
    h = lambda base, c, rest, n=4: X.stage(base, False, alt(c, rest)) + X.acts('on', n=n) + control(c, rest) + X.CREDIT
    v = lambda base, c, rest, over='', tail='': X.stage(base, False, alt(c, rest), over, ratio='1040/740') + tail + control(c, rest) + X.CREDIT
    tab = f'<div class="x-acts"><span class="btn sec">{ic("play", 16)}Play build</span>{miss_btn(True)}</div>'
    cells = [
        ('Set page, part colour, rest pale', h('hero-missing', 'Part colour', 'Pale'), 'How it starts.'),
        ('Set page, rest in colour', h('hero-in-pale', 'Pale', 'In colour'), 'The same choice: Part colour is now called Pale, because the missing pieces are pale.'),
        ('Light grey pieces, rest in colour', h('hero-light-in-orange', 'Orange', 'In colour', 8), 'The outline helps where the colours are close.'),
        ('Set page, Blue', h('hero-in-blue', 'Blue', 'In colour'), ''),
        ('Set page, Pink', h('hero-in-pink', 'Pink', 'In colour'), ''),
        ('Light grey pieces, Pale', h('hero-light-in-pale', 'Pale', 'In colour', 8), 'Pale pieces are hard to see among light grey ones. A colour is better here.'),
        ('Model tab, part colour, rest pale', v('view-gaps', 'Part colour', 'Pale', tail=tab), ''),
        ('Model tab, rest in colour', v('view-gaps-in-pale', 'Pale', 'In colour', tail=tab), ''),
        ('Missing parts tab, rest in colour', v('view-missing-in-pale', 'Pale', 'In colour'), 'Damaged parts keep their white with dots.'),
        ('One line tapped', v('view-missing-line-in-orange', 'Orange', 'In colour', '<span class="x-chip" style="left:12px;top:12px">Brick Arch 1 × 3 · 1 of 4 missing</span>'), 'A single line follows the same look.'),
        ('Keyboard', control('Orange', 'In colour', foc='rest'), 'Rest of the model is one Tab stop. The arrow keys change it at once.'),
        ('Model tab, nothing missing', X.stage('view-whole', False, 'The complete model', ratio='1040/740') + f'<div class="x-acts"><span class="btn sec">{ic("play", 16)}Play build</span></div>' + X.CREDIT, 'No Missing button and no choices.'),
    ]
    return X.sheet(phone, 'Rest of the model: other states', 'Kept for each set in this browser, together with the colour. Another set starts with Part colour and Pale.', cells)


G = ('Collection', 'Sets')
X.FRAMES = [('141-3d-model-missing-off', *G, model_tab(), (1010, 1300), 0), ('142-3d-model-missing-on', *G, model_tab('Orange'), (1010, 1400), 0),
            ('143-3d-model-rest-in-colour', *G, model_tab('Orange', 'In colour'), (1010, 1400), 0), ('144-set-rest-in-colour', *G, setpage('Orange', 'In colour'), (1650, 2330), 1),
            ('145-3d-missing-rest-in-colour', *G, missing_tab('Orange', 'In colour'), (1010, 1360), 0), ('146-set-rest-in-colour-open', *G, setpage('Pale', 'In colour', True), (1700, 2430), 1),
            ('147-rest-in-colour-states', *G, states, (2530, 6100), 1)]

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
