"""Milestone 1 · 3D set models (#1607, round 2): the set page balanced at 1440 and 1024, with the copy's three switches near the top.

    python3 x13_frames.py build|check|narrow [out]

Built on x9_frames.py (the boxes that fold, frames 157 to 159) and x12_frames.py (two columns, 7 of 12 and 5 of 12, frame 164);
it changes none of their frames. Brief from brick-work-product, 2026-12-20 (#1607):
1. The columns balance at 1440 and 1024 with the default fold states (Consists of starts open, so the left column ran about
   670 px longer on the test instance).
2. Ulf: the copy's controls Set is checked, Box present and Instructions present as three one-tap switches in one row near the
   top, under the copy tabs; on the phone too.
3. The key figures of In the 3D model and Consists of when folded (approved with frame 158): the states the sample left out.
The sample's Consists of now shows what the app shows under the missing lines (Expand all, the folded part groups, Details), so
the balance holds with real content.

166: the model's column holds what is about the model: the 3D box, In the 3D model, Other models of this set, then the six boxes;
the left column holds the facts with the switches, the status with Check parts, and Consists of (option A, chosen by Ulf,
2026-12-20, "As recommended approved"; option B, Consists of across the full width, stays in the review artifact as page_b).
168: the folded figures. 169: the page of a set without a copy with the app's wish answer and cards.
"""
import importlib.util, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent


def _load(name):
    s = importlib.util.spec_from_file_location(name, HERE / f'{name}.py')
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m


M = _load('x9_frames'); X, B, ic = M.X, M.B, M.ic
GAP = 24

X.CSS += '''
.k-sws{display:flex;gap:10px 22px;flex-wrap:wrap;align-items:center}
.k-sw{display:flex;gap:10px;align-items:center;min-height:44px;font:500 14px var(--tw-font);white-space:nowrap}
.k-help{font-size:12.5px;color:var(--tw-text-muted);margin-top:2px}
@media(max-width:600px){.k-sws{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;align-items:start}
 .k-sw{flex-direction:column;align-items:flex-start;gap:6px;white-space:normal;font-size:13px;line-height:16px}}
'''

SWITCHES = (('Set is checked', True), ('Box present', True), ('Instructions present', False))
HELP = 'Stays Incomplete while 4 parts are missing. Complete needs Set is checked and nothing missing.'


def switches():
    """The copy's three controls, one tap each, in one row under the copy tabs. Info keeps showing them, read only."""
    row = ''.join(f'<label class="k-sw">{B.sw(on)}<span>{t}</span></label>' for t, on in SWITCHES)
    return f'<div><div class="k-sws">{row}</div><div class="k-help">{HELP}</div></div>'


def facts(phone):
    """Frame 157's facts with the switches between the copy tabs and the links."""
    h = X.facts(phone)
    mark = '<div style="display:flex;gap:8px;margin-top:12px">'
    assert h.count(mark) == 1
    return h.replace(mark, f'<div style="margin-top:12px">{switches()}</div>' + mark.replace('margin-top:12px', 'margin-top:10px'), 1)


# the status without its switch: the switch moved up to the copy's row
SWITCH_IN_STATUS = (f'<div style="display:flex;gap:12px;align-items:center;margin:12px 0 14px">{B.sw(True)}<div><div style="font:500 14px var(--tw-font)">Set is checked</div>'
                    f'<div style="font-size:12.5px;color:var(--tw-text-muted)">{HELP}</div></div></div>')
_copybar = X.copybar


def copybar():
    h = _copybar()
    assert h.count(SWITCH_IN_STATUS) == 1
    return h.replace(SWITCH_IN_STATUS, '<div style="height:14px"></div>', 1)


X.copybar = copybar


# ---- Consists of with what the app shows under the missing lines ---------------------------------------------------------------
GROUPS = [('Bricks', 17, 241, 3), ('Slopes and curves', 16, 105, 0), ('Plates', 24, 98, 0), ('Technic', 4, 9, 0),
          ('Hinges, bars and connectors', 5, 7, 0), ('Windows, doors and panels', 4, 12, 0), ('Minifigure parts', 7, 29, 0),
          ('Nature and creatures', 5, 6, 0), ('Decoration and extras', 3, 11, 1)]   # 85 rows, 518 pieces of the 631 sample (the rest: minifigures, spares)


def group(name, rows, pieces, miss):
    tag = (M.X.HATCHED % f'{miss} missing') if miss else '<span class="tag">Complete</span>'
    return (f'<div style="display:flex;align-items:center;gap:10px;padding:10px 0;border-bottom:1.5px solid var(--tw-rule);min-height:44px">{ic("chev", 16)}'
            f'<span style="font:600 15px var(--tw-font)">{name}</span><span class="mono" style="font-size:12px;color:var(--tw-text-2)">{rows} rows · {pieces} pieces · {rows} of {rows} checked</span>'
            f'<span style="margin-left:auto">{tag}</span></div>')


_consists = M.consists_body


def consists_body(phone):
    base = _consists()(phone)
    tail = ('<div style="display:flex;justify-content:flex-end;gap:14px;font:600 13px var(--tw-font);color:var(--tw-accent-text)"><span>Expand all</span><span>Collapse all</span></div>'
            '<div>' + ''.join(group(*g) for g in GROUPS) + '</div>'
            f'<div style="display:flex;align-items:center;gap:8px;min-height:44px;font-size:14px;color:var(--tw-text-2)">{ic("chev", 14)}Details · 631 checked</div>')
    return base + tail


M.consists_body = lambda: consists_body


# ---- the page ------------------------------------------------------------------------------------------------------------------
def hero(phone):
    got, was = {}, X.setpage
    X.setpage = lambda phone, mode='hero': got.setdefault('h', X.hero_model(phone, mode))
    try:
        M.W6.setpage('Orange', 'In colour')(phone)
    finally:
        X.setpage = was
    return f'<div style="display:flex;flex-direction:column;gap:10px;min-width:0">{got["h"]}</div>'


BACK = f'<div style="font:600 13px var(--tw-font);color:var(--tw-accent-text);display:flex;align-items:center;gap:4px">{ic("back", 16)}Sets</div>'
op = lambda k: k in M.START_OPEN
col = lambda inner, gap=GAP: f'<div style="display:flex;flex-direction:column;gap:{gap}px;min-width:0">{inner}</div>'
stack = lambda ks, phone: f'<div style="display:flex;flex-direction:column">{"".join(M.box(k, phone, op(k)) for k in ks)}</div>'
cards = lambda phone: f'<div style="display:flex;flex-direction:column;gap:10px">{"".join(M.box(k, phone, op(k)) for k in M.ASIDE)}</div>'
GRID = 'display:grid;grid-template-columns:minmax(0,7fr) minmax(0,5fr);gap:32px;align-items:start'


def phone_page():
    """The phone keeps frame 157's order; the switches sit under the copy tabs (Ulf: "Phone too")."""
    return (f'<div style="padding:12px 16px 0;display:flex;flex-direction:column;gap:14px">{BACK}{hero(True)}{facts(True)}'
            f'{stack(["status", "model", "others", "consists"], True)}{cards(True)}</div>')


def page_a(phone):
    if phone:
        return phone_page()
    left = col(BACK + facts(False) + stack(['status', 'consists'], False))
    right = col(hero(False) + stack(['model', 'others'], False) + cards(False))
    return f'<div style="padding:18px 32px 0;{GRID}">{left}{right}</div>'


def page_b(phone):
    if phone:
        return phone_page()
    left = col(BACK + facts(False) + stack(['status', 'model', 'others'], False))
    right = col(hero(False) + cards(False))
    return (f'<div style="padding:18px 32px 0;display:flex;flex-direction:column;gap:{GAP}px"><div style="{GRID}">{left}{right}</div>'
            f'{stack(["consists"], False)}</div>')


# ---- item 3: the folded figures the sample left out --------------------------------------------------------------------------
def keys(phone):
    f = M.fold
    cells = [('In the 3D model, folded', f('In the 3D model', 'step 30 of 43', '', False, flat=True), 'Approved with frame 158: the step Build until stuck reaches.'),
             ('Stuck at the first step', f('In the 3D model', 'stuck at step 1', '', False, flat=True), 'Step 1 already lacks parts.'),
             ('Nothing missing', f('In the 3D model', 'all 43 steps', '', False, flat=True), 'The whole model can be built.'),
             ('Consists of, folded', f('Consists of', '631 parts · 4 missing', '', False, flat=True), 'Approved with frame 158.'),
             ('Consists of, nothing missing', f('Consists of', '631 parts', '', False, flat=True), 'Nothing missing: the count alone.'),
             ('No 3D model', f('Consists of', '631 parts · 4 missing', '', False, flat=True), 'In the 3D model and Other models of this set are not shown; Consists of is unchanged.')]
    return X.sheet(phone, 'Folded figures of In the 3D model and Consists of', 'The figure shows only while the box is folded, in the text face, at the right of the header.', cells)


# ---- item 4: the page of a set without a copy (frame 165) with the app's two differences ---------------------------------------
N = _load('x10_frames')
X.CSS += ''.join(l for l in N.X.CSS.splitlines(True) if l.strip() and l not in X.CSS)   # x10's own rules (Can I build it?)


def wish_card():
    """The app's Your wish card (templates: wanted()), as the test instance shows it for a wish, 2026-12-20."""
    kv = ''.join(f'<dt>{k}</dt><dd>{v}</dd>' for k, v in (('Wants', 'Used'), ('Filled', '0 of 1'), ('List', 'Wishlist'), ('Your max', 'Not set'), ('Max with box', 'Not set')))
    body = (f'<dl class="kv" style="grid-template-columns:auto 1fr">{kv}</dl>'
            '<div style="font:600 13px var(--tw-font);color:var(--tw-accent-text)">Move or copy to another list</div>'
            f'<div style="font-size:13px;color:var(--tw-text-2);display:flex;gap:6px;align-items:center">{ic("chev", 14)}Wish details</div>')
    return B.card('Your wish', body, 'Edit')


def wish_answer():
    """The app's answer to the wish, under the facts (templates: wish_answer())."""
    return ('<div style="border-top:1.5px solid var(--tw-rule);padding-top:12px"><div style="font:600 18px var(--tw-font)">No max to compare with</div>'
            '<div style="font:400 12px var(--tw-mono);color:var(--tw-text-2);margin-top:4px">Used avg €48.58 · BrickLink · no max set</div></div>')


def nocopy(phone):
    """Frame 165 with what the app shows and design keeps: the answer to the wish, the parts list in its card, the Your wish
    and Prices cards; placed so the columns end together. The phone keeps frame 160's order with the same additions."""
    prices = B.card(*M.cards(False)['prices'])     # x9's sample of 6085-1
    stackc = lambda *cs: f'<div style="display:flex;flex-direction:column;gap:10px">{"".join(cs)}</div>'
    parts = f'<div class="card" style="padding:14px">{N.parts()}</div>'
    if phone:
        h = N.page('Wishlist', N.W3.nocopy_facts)(True)
        facts = N.W3.nocopy_facts(True)
        assert h.count(facts) == 1 and h.count(N.parts()) == 1 and h.endswith('</div>')
        h = h.replace(facts, facts + wish_answer(), 1).replace(N.parts(), parts, 1)
        return h[:-6] + stackc(wish_card(), prices) + '</div>'
    left = col(N.BACK('Wishlist') + N.W3.nocopy_facts(False) + wish_answer() + parts + stackc(prices))
    right = col(f'<div style="display:flex;flex-direction:column;gap:10px;min-width:0">{N.model(False)}</div>' + N.build() + stackc(wish_card()))
    return f'<div style="padding:18px 32px 0;{GRID}">{left}{right}</div>'


G = ('Collection', 'Sets')
X.FRAMES = [('166-set-balance', *G, page_a, (1680, 3260), 1), ('168-set-fold-figures', *G, keys, (520, 1120), 1),
            ('169-set-nocopy-balance', *G, nocopy, (1300, 2100), 1)]
WIDTHS = {'166-set-balance': ((False, 1440), (False, 1024), (True, 390)),
          '168-set-fold-figures': ((False, 1440), (True, 390)), '169-set-nocopy-balance': ((False, 1440), (False, 1024), (True, 390))}


def sources(widths=None):
    out = {}
    for folder, g, sub, fn, hs, shell in X.FRAMES:
        for phone, w in (widths or WIDTHS[folder]):
            h = hs[1 if phone else 0] + (500 if w < 390 else 0)
            body = (B.phone_shell if phone else B.desk_shell)(g, sub, fn(phone))
            out[f'{folder}/light-{w}.html'] = (X.page(body, w, h), w, h)
    return out


X.sources = sources

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
