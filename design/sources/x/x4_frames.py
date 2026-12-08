"""Milestone X (#1437): the row of previews under the set page's picture, to switch between the 3D model, the set picture and own photos.

    python3 x4_frames.py build [out]     write <out>/<NN-screen>/<theme>-<width>.html and .png (out: design/screens-b)
    python3 x4_frames.py check [out]     rebuild in memory and compare, as b_frames.py does
    python3 x4_frames.py narrow [out]    light at 320 and 375: nothing may run past the right edge

Built on x_frames.py, whose approved frames 97 to 108 it does not change. The own photos are stand-ins from photo_shots.py in <out>/photos/:
an invented castle, not the set. Captions are made up. The set picture is an empty tile, as in every committed frame.
"""
import importlib.util, pathlib, re, sys

_s = importlib.util.spec_from_file_location('x_frames', pathlib.Path(__file__).resolve().parent / 'x_frames.py')
X = importlib.util.module_from_spec(_s); _s.loader.exec_module(X)
B, ic = X.B, X.ic
B.IC |= {'left': '<path d="M15 5l-7 7 7 7"/>', 'right': '<path d="M9 5l7 7-7 7"/>'}
X.CSS += '''
.v-row{display:flex;gap:8px;align-items:flex-start;min-width:0} .v-strip{display:flex;gap:8px;min-width:0;overflow:hidden}
.v-t{position:relative;flex:none;width:56px;height:66px}
.v-t>span{width:56px;height:56px;box-sizing:border-box;display:flex;flex-direction:column;align-items:center;justify-content:center;overflow:hidden;border:1px solid var(--tw-text-muted);border-radius:3px;background:var(--tw-tile);color:var(--tw-tile-ink);font:500 11px/13px var(--tw-font);text-align:center}
.v-t>span.d{background:var(--tw-bg);color:var(--tw-text);font:600 13px/15px var(--tw-mono)}
.v-t img{display:block;width:100%;height:100%;object-fit:contain}
.v-t.on>span{border:3px solid var(--tw-accent)} .v-t.on::after{content:"";position:absolute;left:0;right:0;bottom:0;height:5px;background:var(--tw-accent)}
.v-t.foc>span{outline:2px solid var(--tw-text);outline-offset:2px} .v-pad{padding:4px 0 0 4px}
.v-go{flex:none;width:44px;height:56px;display:flex;align-items:center;justify-content:center;border:1.5px solid var(--tw-text);border-radius:3px;background:var(--tw-bg);color:var(--tw-text)}
.v-go.off{border-color:var(--tw-divider);color:var(--tw-text-muted)}
.v-cap{font:500 14px/20px var(--tw-font)} .v-cap span{font:400 12.5px var(--tw-mono);color:var(--tw-text-2)}
.v-stage>img.fill{object-fit:cover;object-position:50% 70%}
'''
WORDS = {1: 'Front, after cleaning', 2: 'With the drawbridge down'}
photo = lambda n: f'../photos/{n:02d}.jpg'


def thumb(kind, on=False, foc=False):
    name = {'3d': '3D model', 'set': 'Set picture'}.get(kind) or f'Photo {kind}' + (f': {WORDS[kind]}' if kind in WORDS else '')
    inner = (f'<span class="d">{ic("cube", 22)}3D</span>' if kind == '3d' else '<span>Set picture</span>' if kind == 'set' else f'<span><img src="{photo(kind)}" alt=""></span>')
    return f'<div class="v-t{" on" if on else ""}{" foc" if foc else ""}" role="radio" aria-checked="{"true" if on else "false"}" aria-label="{name}">{inner}</div>'


def strip(kinds, on, phone, foc=None, arrows=False):
    s = f'<div class="v-strip{" v-pad" if foc else ""}" role="radiogroup" aria-label="Picture">' + ''.join(thumb(k, k == on, k == foc) for k in kinds) + '</div>'
    go = lambda d, l, off: f'<span class="v-go{" off" if off else ""}" role="button" aria-label="{l}"{" aria-disabled=true" if off else ""}>{ic(d, 20)}</span>'
    return f'<div class="v-row">{go("left", "Earlier pictures", True) + s + go("right", "More pictures", False) if arrows and not phone else s}</div>'


def stage(kind, phone, ratio=None):
    ratio = ratio or ('5/4' if phone else '16/10')
    if kind == '3d':
        inner = f'<img class="{"fill" if phone else ""}" src="{X.shot("hero", phone)}" alt="3D model of {X.SET}, 4 missing pieces pale">'
    elif kind == 'set':
        inner = B.picture('6085-1.jpg', 'Set picture')
    elif kind == 'wait':
        inner = '<span style="font:500 14px/20px var(--tw-font);color:var(--tw-tile-ink)">Loading photo</span>'
    elif kind == 'gone':
        inner = f'<span style="font:500 14px/20px var(--tw-font);color:var(--tw-tile-ink);text-align:center;padding:12px">{WORDS[1]}<br>The photo cannot be shown.</span>'
    else:
        inner = f'<img src="{photo(kind)}" alt="{WORDS[kind]}">'
    return f'<div class="x-stage v-stage" style="aspect-ratio:{ratio}">{inner}</div>'


NONE = ('<div style="display:flex;flex-direction:column;gap:8px"><div style="font:600 15px var(--tw-font)">No 3D model of this set yet</div><div style="font-size:14px;color:var(--tw-text-2)">Models come from the LDraw Official Model Repository, where anyone can contribute one.</div>'
        f'<div class="x-acts"><span class="btn sec">Model repository {ic("ext", 14)}</span><span class="btn sec">How to contribute {ic("ext", 14)}</span></div></div>')
cap = lambda n, of, text=True: f'<div class="v-cap">{WORDS[n] + " " if text else ""}<span>{"· photo" if text else "Photo"} {n} of {of}</span></div>'


def hero(kinds, on, of=0, model=True, arrows=False):
    def made(phone, mode='hero'):
        under = X.acts() + X.CREDIT if on == '3d' else cap(on, of) if isinstance(on, int) else '' if model else NONE
        return stage(on, phone) + strip(kinds, on, phone, arrows=arrows) + under
    return made


def page(kinds, on, of=0, model=True, arrows=False):
    def fn(phone):
        was, X.hero_model = X.hero_model, hero(kinds, on, of, model, arrows)
        try:
            html = X.setpage(phone)
        finally:
            X.hero_model = was
        return html if model else re.sub(r'<span class="x-a" role="button" aria-pressed="false"[^>]*>.*?Show in the model</span>', '', html)
    return fn


def states(phone):
    w = lambda k: stage(k, False)
    cells = [
        ('Set picture chosen', w('set') + strip(['3d', 'set', 1, 2, 3], 'set', True), 'Nothing under the row: no controls and no model credit.'),
        ('A photo without a caption', w(1) + strip(['3d', 'set', 1, 2, 3], 1, True) + cap(1, 3, False), 'A tap on the large photo opens it full size, as a tap on the set picture does.'),
        ('A photo that is loading', w('wait') + strip(['3d', 'set', 1, 2, 3], 1, True) + cap(1, 3), 'The choice moves at once. The box keeps its size, so nothing jumps.'),
        ('A photo that cannot be shown', w('gone') + strip(['3d', 'set', 1, 2, 3], 1, True).replace(f'<img src="{photo(1)}" alt="">', 'Photo 1') + cap(1, 3), 'The box and the row stay.'),
        ('Large model', w('set') + strip(['set', 1, 2, 3], 'set', True) + f'<div class="x-acts"><span class="btn sec">{ic("cube", 16)}View in 3D</span></div>' + X.CREDIT, 'No 3D preview in the row: View in 3D opens the full view. It stands with the set picture only.'),
        ('Keyboard', strip(['3d', 'set', 1, 2, 3], '3d', True, foc='3d'), 'One stop for the Tab key. The arrow keys choose the next picture. The ink line is the focus, the violet frame with the bar is the choice.'),
        ('Not checked for a 3D model yet', w('set') + strip(['set', 1, 2, 3], 'set', True), 'The large picture comes with the row. Without photos there is only one picture: no row, and the page keeps its small picture as today.'),
    ]
    return X.sheet(phone, 'The picture row: the other states', 'Under the large picture on the set page.', cells)


MANY = ['3d', 'set'] + list(range(1, 13))
G = ('Collection', 'Sets')
FRAMES = [('130-set-pictures-3d', *G, page(['3d', 'set', 1, 2, 3], '3d'), (1590, 2215), 1), ('131-set-pictures-photo', *G, page(['3d', 'set', 1, 2, 3], 2, 3), (1520, 2130), 1),
          ('132-set-pictures-no-photos', *G, page(['3d', 'set'], '3d'), (1590, 2215), 1), ('133-set-pictures-no-model', *G, page(['set', 1, 2, 3], 'set', model=False), (1640, 2230), 1),
          ('134-set-pictures-many', *G, page(MANY, '3d', arrows=True), (1590, 2215), 1), ('135-set-pictures-states', *G, states, (1710, 3060), 1)]
X.FRAMES = FRAMES

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
