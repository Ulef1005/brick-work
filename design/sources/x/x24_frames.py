"""3D models for wished sets (#1672): the picture on the Wishlist and the words of the 3D models card.

    python3 x24_frames.py build|check

A wished set's page with its model and "Can I build it?" is frame 169 and stays as it is. The tile and the row are those of the Wishlist
(../b/wl_frames.py, frames 59 and 60); the card is the shipped one (bw_admin.html). Decided in #1111: the picture made from the 3D model shows only where a
set has no catalogue picture and no photo, with the model's credit as its description. The prices and the wish are made up.

Frame: 232 the states sheet.
"""
import importlib.util, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent


def _load(name, folder=HERE):
    sys.path.insert(0, str(folder))
    s = importlib.util.spec_from_file_location(name, folder / f'{name}.py')
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m


P = _load('x13_frames')
WL = _load('wl_frames', HERE.parent / 'b')
X, B, ic = P.X, P.B, P.ic
X.CSS += WL.WCSS + '''
.s-still{display:flex;align-items:center;justify-content:center;overflow:hidden;padding:0!important}
.s-still img{width:100%;height:100%;object-fit:contain}
.s-cell{display:flex;flex-direction:column;gap:10px;padding:14px}
.s-row{display:flex;gap:12px;align-items:flex-start;padding:12px 0;border-top:1px solid var(--tw-divider);border-bottom:1px solid var(--tw-divider)}
'''
WISH = dict(n=X.NO, name=X.SET, meta='Castle · 1992', img='set.png', want='Used', have='0 of 1', mx='€150.00', price='€139.00', guide='Used avg', src='BrickLink', state='buy',
            gap='€11.00 under your max', lst='Wanted sets')
ALT = '3D model by Stefan Frenz, CC BY 2.0, converted from the LDraw Official Model Repository; parts LDraw.org'


def swap(html, h, pad=6):
    old = WL.pic(WISH['img'], h, pad); assert html.count(old) == 1
    return html.replace(old, f'<div class="tile s-still" style="height:{h}px" title="{ALT}"><img src="{X.shot("hero-whole", False)}" alt="{ALT}"></div>')


tile = lambda still: (lambda t: swap(t, 112) if still else t)(WL.wtile(WISH, width=250, lists=True))


def row():
    w = WISH
    return swap(f'<div class="s-row"><div style="width:56px;flex:none">{WL.pic(w["img"], 56, 3)}</div><div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:3px"><div style="display:flex;justify-content:space-between;gap:8px">'
                f'<span class="mono" style="font-weight:600">{w["n"]}</span>{WL.stag(w["state"])}</div><div style="font:600 14px/18px var(--tw-font)">{w["name"]}</div><div class="mono" style="font-size:12px;color:var(--tw-text-2)">Wants used · 0 of 1</div>'
                f'<div style="font:600 12.5px var(--tw-font)">{w["gap"]}</div></div></div>', 56, 3)


def models(n, wished='', none_yet=''):
    line = lambda t: f'<span style="font:400 14px/20px var(--tw-font);color:var(--tw-text-2)">{t}</span>' if t else ''
    text = 'No sets without a 3D model' if not n else f'set{"" if n == 1 else "s"} without a 3D model'
    return (f'<div class="card s-cell"><div class="lbl" style="color:var(--tw-text-2)">3D models</div><div><span class="big">{n}</span> <span style="font-size:14px;color:var(--tw-text-2)">{text}</span></div>'
            f'{line(wished)}{line(none_yet)}<span class="btn sec" style="align-self:flex-start;min-height:44px">Find and download 3D models</span></div>')


def states(phone):
    note = lambda t: f'<p style="margin:0;font:400 14px/20px var(--tw-font);color:var(--tw-text)">{t}</p>'
    cells = [
        ('Wishlist tile, set without a picture', tile(True) + X.CREDIT_PLAIN, 'The picture made from the 3D model fills the empty tile. In the app the credit is the picture’s description, as on the Sets page; it is written out here for this drawing.'),
        ('Wishlist tile, set with a picture', tile(False), 'The set’s own picture stays. The 3D model never replaces it.'),
        ('Wishlist as a list', row() + X.CREDIT_PLAIN, 'The same rule in the small picture.'),
        ('3D models card, wished sets among them', models(41, '6 of them are only on your wishlist.', '12 have no 3D model in the repository yet.'), 'The number counts wished sets too. A set you own and wish for counts as owned.'),
        ('One wished set among them', models(41, '1 of them is only on your wishlist.'), ''),
        ('Only wished sets', models(3, 'All of them are only on your wishlist.'), 'For one set: “It is only on your wishlist.”'),
        ('Nothing to find', models(0), 'As today.'),
        ('A wished set’s page, model being made', note('This 3D model is still being converted.'), 'The app’s own sentence. When the model is ready, the page shows it with “Can I build it?”, as in frame 169.'),
    ]
    return X.sheet(phone, '3D models for wished sets', 'On the Wishlist and in Tools & Admin.', cells, cols=3)


FRAMES = [('232-wished-set-models', 'Planning', 'Wishlist', states, (1290, 2560), 1)]
X.FRAMES = FRAMES


def sources(widths=None):
    out = {}
    for folder, g, sub, fn, hs, shell in FRAMES:
        for phone, w in (widths or ((False, 1440), (True, 390))):
            h = hs[1 if phone else 0] + (400 if w < 390 else 0)
            out[f'{folder}/light-{w}.html'] = (X.page((B.phone_shell if phone else B.desk_shell)(g, sub, fn(phone)), w, h), w, h)
    return out


if __name__ == '__main__':
    X.__doc__ = __doc__; X.sources = sources
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
