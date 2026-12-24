"""Another model of a set with pieces the set's part list does not have (#1619): Can I build it? says "at least" and names those pieces.

    python3 x21_frames.py build|check

Built on x13_frames.py (the set page without a copy, frame 169) and x3_frames.py (the full 3D view, frame 126). The other model
"Gate Tower" is made up, and so are its numbers; the pictures show the castle's main model in its place.

Frames: 219 the set page, everything matched is there, 3 pieces not matched; 220 the full view, Missing parts, with parts missing too;
221 the other states.
"""
import importlib.util, pathlib, sys

_s = importlib.util.spec_from_file_location('x13_frames', pathlib.Path(__file__).resolve().parent / 'x13_frames.py')
P = importlib.util.module_from_spec(_s); _s.loader.exec_module(P)
N, W3 = P.N, P.N.W3
X, B, ic = W3.X, W3.B, W3.ic
Y = W3.Y

ALT, TOTAL = 'Gate Tower', 318
OPEN = [('2540__7.jpg', 'Plate 1 × 2 with Handle', 'Light Gray', '2540', 2), ('3298__0.jpg', 'Brick Sloped 33° 3 × 2', 'Black', '3298', 1)]
_need = {3004: (40, 14), 3005: (22, 9), 2357: (8, 5), 3010: (7, 4), 4490: (3, 3), 3021: (6, 2)}
NEED = [l[:4] + _need[int(l[3])] for l in W3.NEED if l[3].isdigit() and int(l[3]) in _need and (l[2] == 'Black' or l[3] == '3021')]
assert sum(l[5] for l in NEED) == 37 and len(NEED) == 6 and sum(l[4] for l in OPEN) == 3
least = lambda have, total=TOTAL: f'I can build at least {have * 100 // total} % of this from my loose parts'
say = lambda n: (f'{n} pieces could not be matched to the set’s part list, so they were not checked. Look for them yourself.' if n > 1
                 else '1 piece could not be matched to the set’s part list, so it was not checked. Look for it yourself.')


def bar(have, missing, lines, open_, total=TOTAL):
    """Filled: there. Hatched: missing. Dashed: not matched, as "not checked" in BRAND.md."""
    pct = lambda n: f'{n * 100 / total:.1f}%'
    text = f'{have} of {total} parts' + (f' · {missing} missing in {lines} line{"" if lines == 1 else "s"}' if missing else '') + f' · {open_} not matched'
    return (f'<div><div class="bar" aria-hidden="true" style="height:8px"><i style="width:{pct(have)};background:var(--tw-accent)"></i><i style="width:{pct(missing)};background:{B.HATCH};box-shadow:inset 0 0 0 1px var(--tw-text)"></i><i style="flex:1;min-width:6px;border:1px dashed var(--tw-text)"></i></div>'
            f'<div class="bartxt" style="white-space:normal">{text}</div></div>')


def unmatched(rows=OPEN):
    n = sum(l[4] for l in rows)
    head = f'<div class="lbl" style="color:var(--tw-text-2);padding-bottom:6px;border-bottom:1.5px solid var(--tw-rule)">Not matched · {len(rows)} line{"" if len(rows) == 1 else "s"} · {n} piece{"" if n == 1 else "s"}</div>'
    return f'<div>{head}' + ''.join(X.prow(l, f'{l[4]} ×') for l in rows) + '</div>'


def answer(have=315, missing=0, lines=0, rows=OPEN, listed=True):
    n = sum(l[4] for l in rows)
    return (f'<div style="display:flex;flex-direction:column;gap:12px"><div style="font:600 18px/24px var(--tw-font)">{least(have)}</div>{bar(have, missing, lines, n)}'
            f'<p style="font:400 14px/20px var(--tw-font);color:var(--tw-text)">{say(n)}</p>' + (unmatched(rows) if listed else '')
            + f'<div class="x-acts" style="align-items:center">{Y.SHARE}</div></div>')


def picker():
    return f'<div class="field" style="gap:4px"><span>Model</span><div class="input" role="combobox" style="justify-content:space-between">{ALT}{ic("sel", 18)}</div></div>'


def setpage(phone):
    h = P.nocopy(phone)
    old = N.build(); assert h.count(old) == 1
    new = f'<div class="k-build" style="border-top:1.5px solid var(--tw-rule);padding-top:4px;display:flex;flex-direction:column;gap:12px">{W3.asksw(True)}{answer()}</div>'
    acts = X.acts(None); assert h.count(acts) == 1
    a, b = f'src="{X.shot("hero-need", phone)}" alt="3D model; the 114 pieces loose stock lacks are pale"', f'src="{X.shot("hero-whole", phone)}" alt="3D model of {ALT}"'
    assert h.count(a) == 1
    return h.replace(old, new).replace(acts, picker() + acts).replace(a, b)


def view(phone):
    key = '<div class="x-key"><span><i style="background:#05131D"></i>Still needed, in its colour</span></div>'
    head = lambda t: f'<div class="lbl" style="color:var(--tw-text-2);padding-bottom:6px;border-bottom:1.5px solid var(--tw-rule)">{t}</div>'
    panel = (f'<div style="font:600 16px/22px var(--tw-font)">{least(278)}</div><p style="font:400 14px/20px var(--tw-font)">{say(3)}</p>{key}'
             f'<div class="x-acts"><span class="btn">{ic("down", 16)}Send missing to a wanted list</span></div><div>{head("Still needed · 6 lines · 37 pieces")}' + ''.join(X.prow(l, f'{l[5]} of {l[4]}<br>missing') for l in NEED) + f'</div>{unmatched()}')
    h = W3.nocopy_view(phone, 'Missing parts', 'view-need', panel, f'3D model of {ALT}, pale; the 37 pieces still needed marked')
    assert h.count('Whole model') == 1
    return W3.tall(h.replace('Whole model', ALT), 1119)


def states(phone):
    cells = [
        ('Parts missing too', answer(278, 37, 6), 'The percentage counts unmatched pieces as not there, so it can only be better. It is rounded down.'),
        ('One piece not matched', answer(317, 0, 0, [OPEN[1]]), 'The words for one.'),
        ('Everything matched and there', f'<div style="font:600 18px/24px var(--tw-font)">{W3.ALL}</div>{B.cover(318, 318, "318 of 318 parts")}', 'Only then. As it is today.'),
        ('The share picture’s line', f'<div class="card" style="padding:16px;font:600 18px/24px var(--tw-font)">{least(315)}<div class="mono" style="font:400 13px var(--tw-mono);margin-top:6px">315 of 318 parts · 3 not matched</div></div>', 'The picture never says “all” while a piece is not matched.'),
    ]
    return X.sheet(phone, 'Can I build it? Pieces not matched', 'For another model of a set. The pieces keep their own colour in the 3D model.', cells, cols=2)


G = ('Collection', 'Sets')
FRAMES = [('219-other-model-not-matched', *G, setpage, (1420, 2560), 1), ('220-other-model-view-not-matched', *G, view, (1260, 1500), 0), ('221-other-model-not-matched-states', *G, states, (880, 1700), 1)]
X.FRAMES = FRAMES


def sources(widths=None):
    out = {}
    for folder, g, sub, fn, hs, shell in FRAMES:
        for phone, w in (widths or ((False, 1440), (True, 390))):
            h = hs[1 if phone else 0] + (400 if w < 390 else 0)
            body = (B.phone_shell if phone else B.desk_shell)(g, sub, fn(phone)) if shell else fn(phone)
            out[f'{folder}/light-{w}.html'] = (X.page(body, w, h), w, h)
    return out


if __name__ == '__main__':
    X.__doc__ = __doc__; X.sources = sources
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
