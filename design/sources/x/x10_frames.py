"""Milestone 1 · 3D set models (#1581): Can I build it? below the 3D model on the set page.

    python3 x10_frames.py build [out]     write <out>/<NN-screen>/<theme>-<width>.html and .png (out: design/screens-b)
    python3 x10_frames.py check [out]     rebuild in memory and compare, as b_frames.py does
    python3 x10_frames.py narrow [out]    light at 320 and 375: nothing may run past the right edge

Built on x3_frames.py (Can I build it?, frames 125 to 127) and x4_frames.py (the picture row, frame 130); it changes none of
their frames. On the page of a set without a copy, the switch and its answer move from between the model and its buttons to
below the model, the picture row, the buttons and the model credit, as one block above the next box: the model is what the
page opens on, Can I build it? is the first thing under it. The full 3D view keeps the switch in its header (frame 126).
"""
import importlib.util, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent


def _load(name):
    s = importlib.util.spec_from_file_location(name, HERE / f'{name}.py')
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m


W3 = _load('x3_frames')          # Can I build it? (frames 125 to 127), on x2 and its own copy of x_frames
Z = _load('x4_frames')           # the picture row (frame 130), on its own copy of x_frames
X, B, ic = W3.X, W3.B, W3.ic
X.CSS += Z.X.CSS[len(_load('x_frames').CSS):]      # the v- picture row of x4, nothing else
KINDS = ['3d', 'set', 1, 2, 3]
BACK = lambda t: f'<div style="font:600 13px var(--tw-font);color:var(--tw-accent-text);display:flex;align-items:center;gap:4px">{ic("back", 16)}{t}</div>'


def model(phone, on=True, full=False):
    """The model, its picture row, its buttons and its credit: the block Can I build it? sits under."""
    shot, alt = ('hero-need', '3D model; the 114 pieces loose stock lacks are pale') if on and not full else ('hero-whole', f'3D model of {X.SET}')
    st = f'<div class="x-stage v-stage" style="aspect-ratio:{"5/4" if phone else "16/10"}"><img class="{"fill" if phone else ""}" src="{X.shot(shot, phone)}" alt="{alt}"></div>'
    return st + Z.strip(KINDS, '3d', phone) + X.acts(None) + X.CREDIT


def build(on=True, full=False):
    """Can I build it?: the switch and, when on, its answer; one block with a rule above it."""
    ans = W3.answer(full).replace('border-top:1.5px solid var(--tw-rule);padding-top:12px;', '', 1) if on else ''
    note = '' if on else '<div class="x-note">On, the model shows what your loose parts lack.</div>'
    return f'<div class="k-build" style="border-top:1.5px solid var(--tw-rule);padding-top:4px;display:flex;flex-direction:column;gap:12px">{W3.asksw(on)}{note}{ans}</div>'


def parts():
    tabs = ('<div class="stabs" style="overflow:hidden"><span class="on">Parts <span class="mono" style="font-size:12px;color:var(--tw-text-muted)">631</span></span>'
            '<span>Minifigures <span class="mono" style="font-size:12px;color:var(--tw-text-muted)">12</span></span><span>Instructions &amp; Box</span></div>')
    return f'<div style="display:flex;flex-direction:column;gap:12px">{tabs}<div>' + ''.join(X.prow(l, f'{l[4]} ×') for l in W3.NEED[:4]) + '</div></div>'


def page(back, facts, on=True, full=False, under=''):
    """A set page without a copy: the model first, Can I build it? under it, then the facts and the parts."""
    def fn(phone):
        top = f'<div style="display:flex;flex-direction:column;gap:10px;min-width:0">{model(phone, on, full)}</div>'
        if phone:
            return f'<div style="padding:12px 16px 0;display:flex;flex-direction:column;gap:14px">{BACK(back)}{top}{build(on, full)}{facts(True)}{under}{parts()}</div>'
        return (f'<div style="padding:18px 32px 0;display:flex;flex-direction:column;gap:22px"><div style="display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:32px;align-items:start">'
                f'<div style="display:flex;flex-direction:column;gap:18px">{BACK(back)}{facts(False)}{under}</div><div style="display:flex;flex-direction:column;gap:14px;min-width:0">{top}{build(on, full)}</div></div>{parts()}</div>')
    return fn


G = ('Collection', 'Sets')
X.FRAMES = [('160-set-can-i-build-below', *G, page('Wishlist', W3.nocopy_facts), (1400, 1500), 1)]

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
