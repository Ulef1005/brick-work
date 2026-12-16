"""Milestone 1 · 3D set models (#1586): the page and 3D model of a set I do not own, opened from the search.

    python3 x11_frames.py build [out]     write <out>/<NN-screen>/<theme>-<width>.html and .png (out: design/screens-b)
    python3 x11_frames.py check [out]     rebuild in memory and compare, as b_frames.py does
    python3 x11_frames.py narrow [out]    light at 320 and 375: nothing may run past the right edge

Built on x10_frames.py (Can I build it? below the model, #1581); it changes none of its frames. A search result in Add
(Find and select) opens the set's page with a tap on its picture or name; Select stays its own button, and the Add flow
stays as it is. The page reuses the wish set's page (frame 160): no third page type. What differs from the wish page:
the back link, no wish tag and no Your wish box, and two buttons, Add to wishlist and Add to collection.
"""
import importlib.util, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent


def _load(name):
    s = importlib.util.spec_from_file_location(name, HERE / f'{name}.py')
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m


K = _load('x10_frames')          # the set page without a copy, Can I build it? below the model (frame 160)
X, B, ic, W3, Z = K.X, K.B, K.ic, K.W3, K.Z
X.CSS += '''
.s-row{display:flex;align-items:center;gap:12px;padding:10px 0;border-bottom:1px solid var(--tw-divider)}
.s-open{flex:1;min-width:0;display:flex;align-items:center;gap:12px;min-height:56px;color:var(--tw-text)}
.s-open.foc{outline:2px solid var(--tw-text);outline-offset:2px;border-radius:2px}
.s-pic{flex:none;width:56px;height:56px;background:var(--tw-tile);border-radius:var(--tw-r-1);display:flex;align-items:center;justify-content:center}
.s-id{flex:1;min-width:0;display:flex;flex-direction:column;gap:2px}
.s-id b{font:600 15px/20px var(--tw-font);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.s-id span{font:400 13px var(--tw-mono);color:var(--tw-text-muted)}
.s-open>svg{flex:none;color:var(--tw-text-2)}
.s-sel{flex:none;height:44px;padding:0 14px}
.s-sel[aria-pressed=true]{background:var(--tw-text);color:var(--tw-bg);box-shadow:none}
.k-adds{display:flex;gap:8px;flex-wrap:wrap}
'''
RESULTS = [('6085-1', 'Black Monarch’s Castle', '1988'), ('6086-1', 'Black Knight’s Castle', '1992'), ('10305-1', 'Lion Knights’ Castle', '2022')]


def row(no, name, meta, sel=False, foc=False):
    pressed = 'true' if sel else 'false'
    return (f'<div class="s-row"><div class="s-open{" foc" if foc else ""}" role="link" aria-label="Open {name}"><span class="s-pic">{B.picture(no + ".jpg", "Set picture")}</span>'
            f'<span class="s-id"><span>{no} · {meta}</span><b>{name}</b></span>{ic("chev", 18)}</div>'
            f'<span class="btn sec s-sel" role="button" aria-pressed="{pressed}" aria-label="{"Selected" if sel else "Select"} {name}">{"Selected" if sel else "Select"}</span></div>')


def search(phone):
    what = ''.join(f'<span class="btn sec" style="height:40px;padding:0 12px;font-size:14px{";background:var(--tw-accent-soft);color:var(--tw-accent-text);box-shadow:inset 0 0 0 1.5px var(--tw-accent)" if w == "Set" else ""}">{w}</span>'
                   for w in ['Set', 'Minifigure', 'Part', 'Instruction', 'Box', 'Gear', 'Book', 'Catalog'])
    seg = lambda items, on: '<div class="seg" style="width:100%">' + ''.join(f'<span class="{"on" if i == on else ""}" style="flex:1;display:flex;align-items:center;justify-content:center;height:40px">{i}</span>' for i in items) + '</div>'
    rows = ''.join(row(*r) for r in RESULTS)
    pad = '16px 16px 0' if phone else '26px 32px 0'
    find = (f'<div style="display:flex;flex-direction:column;gap:14px">{seg(["Search", "Paste", "File", "Photo"], "Search")}'
            f'<div class="input">{ic("search", 16)}&nbsp; castle</div><div class="lbl">What</div><div style="display:flex;gap:8px;flex-wrap:wrap">{what}</div>'
            f'<div class="lbl">Where</div>{seg(["Owned", "Loose", "Wishlist"], "Owned")}</div>')
    res = (f'<div style="display:flex;flex-direction:column"><div class="mono" style="font-size:13px;color:var(--tw-text-2);padding-bottom:4px">3 results</div>{rows}'
           '<div class="x-note" style="padding-top:10px">A tap on the picture or the name opens the set’s page. Select puts it on the list to add, as today.</div>'
           '<div style="border:1.5px dashed var(--tw-text-muted);border-radius:var(--tw-r-1);height:44px;display:flex;align-items:center;justify-content:center;font:600 15px var(--tw-font);color:var(--tw-text-2);margin-top:16px">Review 0 items</div></div>')
    head = (f'<div><div class="eyebrow">Manage · Add</div><h1 style="font:600 {28 if phone else 34}px/1.15 var(--tw-font);margin:6px 0 8px">Add</h1>'
            '<p style="font-size:15px;color:var(--tw-text-2)">Find what you have, select it, review the details, then add it. Nothing is saved before the last step, except the pictures fetched to show you.</p></div>')
    if phone:
        return f'<div style="padding:{pad};display:flex;flex-direction:column;gap:18px">{head}{find}{res}</div>'
    return (f'<div style="padding:{pad};display:flex;flex-direction:column;gap:22px;max-width:1120px">{head}<div style="display:grid;grid-template-columns:minmax(0,4fr) minmax(0,6fr);gap:32px;align-items:start">'
            f'{find}{res}</div></div>')


ADDS = f'<div class="k-adds"><span class="btn sec">{ic("plus", 16)}Add to wishlist</span><span class="btn sec">{ic("plus", 16)}Add to collection</span></div>'


def facts(no='6085-1', meta='1988 · Castle', name=None):
    name = name or X.SET
    def fn(phone):
        links = f'<span class="ext" style="height:{44 if phone else 32}px">BrickLink {ic("ext", 14)}</span><span class="ext" style="height:{44 if phone else 32}px">Brickset {ic("ext", 14)}</span>'
        return (f'<div><div class="mono" style="font-size:13px;color:var(--tw-text-muted)">{no} · {meta}</div>'
                f'<h1 style="font:600 {24 if phone else 34}px/1.15 var(--tw-font);letter-spacing:-.015em;margin:3px 0 6px">{name}</h1>'
                f'<div style="font-size:14px;color:var(--tw-text-2);margin-bottom:12px">Not in your collection or on your wishlist</div>{ADDS}'
                f'<div style="display:flex;gap:8px;margin-top:12px">{links}</div></div>')
    return fn


def fox(phone=False):
    """21178-1 has no 3D model: the set picture, no picture row and no switch, the LDraw invitation of frame 133."""
    st = f'<div class="x-stage v-stage" style="aspect-ratio:16/10">{B.picture("21178-1.jpg", "Set picture")}</div>'
    return st + Z.NONE + facts('21178-1', '2021 · Minecraft', 'The Fox Lodge')(phone)


DIFF = ('<ul style="margin:0;padding-left:18px;font-size:14px;line-height:21px;color:var(--tw-text)">'
        '<li>Back link: where the page was opened from (Add), not Wishlist.</li><li>No wish tag such as Wants used, and no Your wish box.</li>'
        '<li>Under the title: Not in your collection or on your wishlist, then Add to wishlist and Add to collection.</li>'
        '<li>Everything else is the wish page: the model, the picture row, Can I build it?, the parts.</li></ul>')


def states(phone):
    s = W3.STEP_STUCK
    v = lambda n, alt, over='': X.stage(n, False, alt, over, '1040/740')
    stuck = (f'<div class="y-box"><b>First missing part, here at step {s}.</b> Up to step {s - 1} your loose parts are enough.</div>'
             + '<div>' + ''.join(X.prow(l, r) for l, r in W3.STEP_ROWS) + '</div>')
    cells = [
        ('The steps tab, Can I build it? on', v('view-need-step', f'The model up to step {s}, the missing pieces as outlines', f'<span class="x-chip" style="left:12px;top:12px">Step {s} of 43</span>') + stuck + X.CREDIT,
         'Open 3D view, Building instructions, with the switch on: the stuck marker of frame 127, unchanged. The step’s parts stand without have or missing.'),
        ('No 3D model: The Fox Lodge, 21178-1', fox(),
         'No picture row, no Play build and no Can I build it?: there is no model to check against. The invitation is frame 133’s.'),
        ('What differs from the wish page', DIFF, 'One page type for a set without a copy, wished or not.'),
        ('Add to wishlist or Add to collection', ADDS, 'Both open Add at Review and add, with this set selected and Where set to Wishlist or Owned. The Add flow stays as it is. Back on the page, it becomes the wish page or the set page.'),
        ('Search result, keyboard', row(*RESULTS[0], foc=True) + row(*RESULTS[1], sel=True), 'Two stops per row: the link to the page, then Select. Selected keeps its look.'),
    ]
    return X.sheet(phone, 'A set you do not own: the other states', 'The page opened from a search result in Add.', cells, cols=3)


X.FRAMES = [('161-add-search-open-set', 'Manage', 'Add', search, (700, 1150), 1),
            ('162-set-not-owned', 'Collection', 'Sets', K.page('Add', facts()), (1400, 1600), 1),
            ('163-set-not-owned-states', 'Collection', 'Sets', states, (1250, 2350), 1)]

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
