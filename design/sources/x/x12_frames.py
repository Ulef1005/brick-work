"""Milestone 1 · 3D set models (#1607): the set page at 1440 with less white space.

    python3 x12_frames.py build|check|narrow [out] [copy|nocopy]   copy: frame 164 (a set copy), nocopy: frame 165 (no copy)

Built on x9_frames.py (a set copy's page, frame 157) and x10_frames.py (a set without a copy, frame 160); it changes none of
their frames. The phone stays as approved. One gap step of 24 px between blocks; every box header left-aligned, as in x9.
Two columns all the way down: the facts, the status, the 3D-model rows, the other models and the parts on the left (7 of 12),
the model with its buttons and the boxes on the right (5 of 12); the 3D box is 560 × 350 at 1440 (16:10). On the page without
a copy the parts move up into the left column. Ulf chose this layout (option A of two), 2026-12-16.
"""
import importlib.util, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent


def _load(name):
    s = importlib.util.spec_from_file_location(name, HERE / f'{name}.py')
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m


which = sys.argv[3] if len(sys.argv) > 3 else 'copy'
GAP = 24


if which == 'copy':
    M = _load('x9_frames'); X = M.X

    def parts_of(phone):
        got, was = {}, X.setpage
        X.setpage = lambda phone, mode='hero': got.setdefault('h', X.hero_model(phone, mode))
        try:
            M.W6.setpage('Orange', 'In colour')(phone)
        finally:
            X.setpage = was
        return got['h']

    def setpage(opt):
        approved = M.setpage('start')

        def fn(phone):
            if phone:
                return approved(True)
            back = f'<div style="font:600 13px var(--tw-font);color:var(--tw-accent-text);display:flex;align-items:center;gap:4px">{M.ic("back", 16)}Sets</div>'
            op = lambda k: k in M.START_OPEN
            left = ''.join(M.box(k, False, op(k)) for k in M.LEFT)
            aside = ''.join(M.box(k, False, op(k)) for k in M.ASIDE)
            consists = M.box('consists', False, op('consists'))
            model = f'<div style="display:flex;flex-direction:column;gap:10px;min-width:0">{parts_of(False)}</div>'
            return (f'<div style="padding:18px 32px 0;display:grid;grid-template-columns:minmax(0,7fr) minmax(0,5fr);gap:32px;align-items:start">'
                    f'<div style="display:flex;flex-direction:column;gap:{GAP}px;min-width:0">{back}{X.facts(False)}<div style="display:flex;flex-direction:column">{left}{consists}</div></div>'
                    f'<div style="display:flex;flex-direction:column;gap:{GAP}px;min-width:0">{model}<div style="display:flex;flex-direction:column;gap:10px">{aside}</div></div></div>')
        return fn

    G = ('Collection', 'Sets')
    X.FRAMES = [('164-set-layout', *G, setpage('A'), (1320, 2620), 1)]
else:
    M = _load('x10_frames'); X = M.X

    def page(opt):
        approved = M.page('Wishlist', M.W3.nocopy_facts)

        def fn(phone):
            if phone:
                return approved(True)
            top = f'<div style="display:flex;flex-direction:column;gap:10px;min-width:0">{M.model(False)}</div>'
            cols = 'minmax(0,7fr) minmax(0,5fr)'
            return (f'<div style="padding:18px 32px 0;display:grid;grid-template-columns:{cols};gap:32px;align-items:start">'
                    f'<div style="display:flex;flex-direction:column;gap:{GAP}px;min-width:0">{M.BACK("Wishlist")}{M.W3.nocopy_facts(False)}{M.parts()}</div>'
                    f'<div style="display:flex;flex-direction:column;gap:{GAP}px;min-width:0">{top}{M.build()}</div></div>')
        return fn

    G = ('Collection', 'Sets')
    X.FRAMES = [('165-set-nocopy-layout', *G, page('A'), (960, 1500), 1)]

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
