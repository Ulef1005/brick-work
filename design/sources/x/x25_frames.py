"""The minifigure page's title on a phone: 22 px beside a 96 px picture, both at the top.

    python3 x25_frames.py build|check

Today the title is 34 px beside a 128 px picture (bw-detail-b.css, bw-collection.css), so long names take five lines and long words break. A set copy's page
already has a 22 px title on phones (bw-setdetail-b.css). Only below 768 px; from 768 px on nothing changes.

Frame: 233 today and new, at 390 and 320.
"""
import importlib.util, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
s = importlib.util.spec_from_file_location('x13_frames', HERE / 'x13_frames.py')
P = importlib.util.module_from_spec(s); s.loader.exec_module(P)
X, B, ic = P.X, P.B, P.ic
X.CSS += '''
.mf{border:1px solid var(--tw-divider);background:var(--tw-bg);padding:14px 20px 20px;box-sizing:border-box;max-width:100%}
.mf .h{display:grid;gap:16px;margin-top:12px}
.mf .p{background:var(--tw-tile);border:1px solid var(--tw-divider);aspect-ratio:4/3;display:flex;align-items:center;justify-content:center;font:400 12px var(--tw-font);color:var(--tw-tile-ink)}
.mf h2{margin:3px 0 0;letter-spacing:-.015em;overflow-wrap:break-word;text-wrap:pretty}
'''
LONG, WORD = ('fig-001714', 'Chewbacca, Dark Brown - Long Lines on Legs on Inside'), ('fig-000000', 'Pirate/Swashbuckler, Blue Jacket')


def hero(fig, w, new, pad=20):
    pw, size, al = (96, 22, 'start') if new else (128, 34, 'end')
    return (f'<div class="mf" style="width:{w}px;padding-inline:{pad}px"><div style="font:600 13px var(--tw-font);color:var(--tw-accent-text);display:flex;align-items:center;gap:4px">{ic("back", 16)}Minifigures</div>'
            f'<div class="h" style="grid-template-columns:{pw}px minmax(0,1fr);align-items:{al}"><div class="p">No image</div><div><div class="mono" style="font-size:13px;color:var(--tw-text-muted)">{fig[0]}</div>'
            f'<h2 style="font:600 {size}px/1.15 var(--tw-font)">{fig[1]}</h2></div></div></div>')


def states(phone):
    w, pad = (358, 3) if phone else (390, 19)   # 350 px inside, as on a 390 px screen
    cells = [('Today, 390 px wide', hero(LONG, w, False, pad), 'Title 34 px, picture 128 px, aligned at the bottom.'),
             ('New, 390 px wide', hero(LONG, w, True, pad), 'Title 22 px as on a set copy’s page, picture 96 px, both at the top.'),
             ('Today, 320 px wide', hero(WORD, 320, False, 19), 'Long words break.'),
             ('New, 320 px wide', hero(WORD, 320, True, 19), 'Only a word that is longer than the line still breaks, so nothing runs out of the page.')]
    return X.sheet(phone, 'Minifigure page: the title on a phone', 'Only on phones. Tablet and desktop stay as they are.', cells, cols=2)


FRAMES = [('233-minifigure-title-phone', 'Collection', 'Minifigures', states, (940, 1640), 1)]
X.FRAMES = FRAMES


def sources(widths=None):
    out = {}
    for folder, g, sub, fn, hs, shell in FRAMES:
        for phone, w in (widths or ((False, 1440), (True, 390))):
            out[f'{folder}/light-{w}.html'] = (X.page((B.phone_shell if phone else B.desk_shell)(g, sub, fn(phone)), w, hs[1 if phone else 0] + (300 if w < 390 else 0)), w, hs[1 if phone else 0] + (300 if w < 390 else 0))
    return out


if __name__ == '__main__':
    X.__doc__ = __doc__; X.sources = sources
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
