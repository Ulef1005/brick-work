"""Milestone 1 · 3D set models (#1575): mark pieces of a part damaged in the Set Inspector check.

    python3 x8_frames.py build [out]     write <out>/<NN-screen>/<theme>-<width>.html and .png (out: design/screens-b)
    python3 x8_frames.py check [out]     rebuild in memory and compare, as b_frames.py does
    python3 x8_frames.py narrow [out]    light at 320 and 375: nothing may run past the right edge

Built on x7_frames.py (#1463, By section, frames 148 to 152), so both are built into the same screen. A damaged piece is there,
so it counts as found; the line's damaged count is what the set page shows apart (#1340) and the 3D view dots (#1108).
The write is the core's checker.mark with {'damaged': n}, 0 to the pieces found (#1575, finding at main f41db9c4).
"""
import importlib.util, pathlib, sys

_d = pathlib.Path(__file__).resolve().parent
_s = importlib.util.spec_from_file_location('x7_frames', _d / 'x7_frames.py')
S = importlib.util.module_from_spec(_s); _s.loader.exec_module(S)
X, B = S.X, S.B

CSS = '''
.d-sw{display:inline-block;width:18px;height:18px;flex:none;border:1.5px solid var(--tw-text);border-radius:2px;background:''' + X.DOTS + '''}
.d-open{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:10px;padding:8px 10px;border:1.5px solid var(--tw-text);border-radius:3px}
.d-open .step{height:44px}.d-open .step b{width:44px}.d-open .step span{min-width:52px;font:600 18px var(--tw-mono)}
.d-row .mono b{font-weight:600}
'''
_SPAGE = S.page


def page(body, w, h):
    return _SPAGE(body, w, h).replace('</style>', CSS + '</style>', 1)


# ---- the sample: Castle, step 33; Brick Wedged 3 × 3 Facet, 4 in Castle ------------------------------------------------
PART = ('part-2462-black.png', 'Brick Wedged 3 × 3 Facet', 'Black', '2462')
NEED, DAM = 4, 1
MID = {'Castle': (30, 2)}
MID_PCS = 272


def dam_closed():
    return (f'<span class="btn sec" style="width:100%;height:44px;margin-top:10px;gap:10px;font-size:15px"><i class="d-sw"></i>Some are damaged</span>')


def dam_open(n, found, note=''):
    return (f'<div class="d-open" role="group" aria-label="Damaged"><i class="d-sw"></i><span style="font:600 15px var(--tw-font)">Damaged</span>'
            f'<div class="step" style="margin-left:auto"><b>−</b><span>{n}</span><b>+</b></div>'
            f'<span class="mono" style="font-size:13px;color:var(--tw-text-2)">of {found}</span></div>'
            + (f'<div style="font-size:13px;color:var(--tw-text-2);margin-top:6px">{note}</div>' if note else ''))


def card(phone, dam, found=NEED, n=33, part=PART, need=NEED, where='Castle', total=58, split=None):
    """The #1463 step card with the damaged answer under Missing. dam: None closed, else the count while open."""
    img, name, col, num = part
    c = S.step_card(phone, where, n, total, img, name, col, num, need, split)
    if dam is not None:
        c = c.replace(f'Found ×{need}</span>', f'Found ×{found} · {dam} damaged</span>' if found != need else f'Found ×{need} · {dam} damaged</span>')
        c = c.replace('font-size:15px">Found', 'font-size:14px">Found')
    extra = dam_closed() if dam is None else dam_open(dam, found, 'Damaged pieces are there, so they count as found.')
    return c.replace('>Missing</span>', '>Missing</span>' + extra, 1)


def receipt(text):
    return (f'<div style="display:flex;align-items:center;gap:10px;padding:10px 12px;border:1px solid var(--tw-divider);background:var(--tw-surface);border-radius:3px;font-size:14px">'
            f'<i class="d-sw"></i><span style="flex:1;min-width:0">{text}</span><span style="font:600 14px var(--tw-font);color:var(--tw-accent);padding:12px 4px;margin:-12px 0">Undo</span></div>')


def dam_card(part, sec, need, dam, phone=False):
    """Checked so far: a line with damaged pieces, as large as a missing one, so its count stays editable."""
    img, name, col, num = part
    return (f'<div class="card d-row" style="padding:12px;display:flex;gap:14px;align-items:center;margin-top:8px;flex-wrap:{"wrap" if phone else "nowrap"}"><div style="width:{72 if phone else 96}px;flex:none">{B.pic(img, 72 if phone else 96, 6)}</div>'
            f'<div style="flex:1;min-width:0;align-self:stretch;border-radius:3px;padding:8px 10px;{B.colour_fill(B.COL[col])}"><div style="font:600 15px var(--tw-font)">{name}</div>'
            f'<div style="font-size:13px">{col} · <span class="mono">{num}</span> · {need} found in {sec}</div>'
            f'<div style="margin-top:6px;font:600 12px var(--tw-font);display:flex;gap:6px;align-items:center"><i class="d-sw" style="width:14px;height:14px;border-color:currentColor"></i>{dam} damaged</div></div>'
            f'<div class="step"><b>−</b><span style="flex-direction:column;gap:2px;min-width:64px"><i style="font:600 22px/22px var(--tw-mono);font-style:normal">{dam}</i>'
            f'<i style="font:500 11px/11px var(--tw-font);font-style:normal;color:var(--tw-text-2)">damaged</i></span><b>+</b></div></div>')


def so_far(top):
    return (f'<div style="flex:1;min-width:0"><div style="display:flex;justify-content:space-between"><span class="lbl">Checked so far</span><span style="font-size:12px;color:var(--tw-text-muted)">newest first</span></div>'
            + top
            + f'<div class="lbl" style="margin-top:16px;color:var(--tw-text-2)">Missing · larger, so the count stays editable</div>'
            + S.miss_card('part-4490-black.png', 'Brick Arch 1 × 3', 'Black', '4490', 'Castle', 4, 3)
            + S.miss_card('part-2345-black.png', 'Panel 3 × 3 × 6 Corner Wall', 'Black', '2345', 'Castle', 9, 8)
            + f'<div class="lbl" style="margin-top:16px;color:var(--tw-text-2)">Found</div>'
            + S.done_row('part-3010-black.png', 'Brick 1 × 4', 'Black', '3010', 'Castle', 12)
            + S.done_row('part-3004-black.png', 'Brick 1 × 2', 'Black', '3004', 'Castle', 22) + '</div>')


# ---- 153: the damaged answer, opened, 1 of 4 ---------------------------------------------------------------------------
def marking(phone):
    f, m = MID['Castle']
    c = card(phone, DAM)
    if phone:
        return S.wrap(phone, S.head(phone=True), S.stat(MID_PCS, f, m, True), c)
    return S.wrap(phone, S.head(), S.stat(MID_PCS, f, m, False), S.strip_block(MID, False, 'Castle'), f'<div style="display:flex;gap:28px">{c}{so_far("")}</div>')


# ---- 154: after the answer: the next step, and the damaged line in Checked so far --------------------------------------
AFTER = {'Castle': (31, 2)}


def after(phone):
    f, m = AFTER['Castle']
    nxt = card(phone, None, n=34, part=('part-3009-black.png', 'Brick 1 × 6', 'Black', '3009'), need=6)
    rec = receipt(f'{PART[1]}: {NEED} found, <b>{DAM}&nbsp;damaged</b>')
    if phone:
        return S.wrap(phone, S.head(phone=True), S.stat(MID_PCS + NEED, f, m, True), rec, nxt,
                      f'<div><div class="lbl" style="margin-bottom:6px">All sections</div>{S.sections(AFTER, True, "Castle")}</div>')
    top = (f'<div class="lbl" style="margin-top:12px;color:var(--tw-text-2)">Damaged · there, but damaged</div>' + dam_card(PART, 'Castle', NEED, DAM))
    return S.wrap(phone, S.head(), S.stat(MID_PCS + NEED, f, m, False), S.strip_block(AFTER, False, 'Castle'),
                  f'<div style="display:flex;gap:28px"><div style="display:flex;flex-direction:column;gap:12px;width:430px;flex:none">{rec}{nxt}</div>{so_far(top)}</div>')


# ---- 155: check finished: Missing and Damaged, one row per section -----------------------------------------------------
END_DAMAGED = [(PART, 'Castle', 1, 4), (('part-3622-black.png', 'Brick 1 × 3', 'Black', '3622'), 'Castle', 1, 14)]


def end_row(part, sec, n, need, what, edit=False):
    img, name, col, num = part
    right = (f'<div class="step" style="height:44px"><b style="width:44px">−</b><span style="min-width:44px;font:600 16px var(--tw-mono)">{n}</span><b style="width:44px">+</b></div>' if edit
             else f'<span class="mono" style="font-size:13px;font-weight:600;white-space:nowrap">{n} of {need} {what}</span>')
    sw = '<i class="d-sw" style="width:14px;height:14px"></i>' if what == 'damaged' else ''
    return (f'<div style="display:flex;align-items:center;gap:12px;padding:9px 0;border-bottom:1px solid var(--tw-divider)"><div style="width:44px;flex:none">{B.pic(img, 44, 3)}</div>'
            f'<div style="flex:1;min-width:0"><div style="font:500 14px var(--tw-font)">{name}</div><div style="font-size:12px;color:var(--tw-text-2);display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-top:2px">'
            f'{col} · <span class="mono">{num}</span><span class="s-tag">{sec}</span>{sw}</div></div>{right}</div>')


def end(phone):
    missing_lines = len({r[3] for r in S.END_MISSING})
    dam_pcs = sum(r[2] for r in END_DAMAGED)
    top = S.head('<span class="tag dash">Check finished</span>', phone)
    res = (f'<div style="border-top:1.5px solid var(--tw-rule);padding-top:12px;display:flex;align-items:flex-end;gap:22px;flex-wrap:wrap">'
           f'<div><div class="lbl">Checked</div><div style="font:600 {36 if phone else 44}px/1 var(--tw-mono);letter-spacing:-.03em">{S.PARTS}<span style="color:var(--tw-text-muted);font-size:22px"> of {S.PARTS} parts</span></div></div>'
           f'<div style="display:flex;gap:16px;font:500 13px var(--tw-font);color:var(--tw-text-2);padding-bottom:4px;flex-wrap:wrap">'
           f'<span>{S.LINES - missing_lines} lines found</span><span>{missing_lines} lines missing · {S.MISS_PCS} parts</span><span>{len(END_DAMAGED)} lines damaged · {dam_pcs} parts</span></div></div>')
    miss = ''.join(end_row(p, sec, m, need, 'missing') for i, n, c, num, sec, m, need in S.END_MISSING for p in [(i, n, c, num)])
    dam = ''.join(end_row(p, sec, n, need, 'damaged') for p, sec, n, need in END_DAMAGED)
    lists = (f'<div><div class="lbl" style="color:var(--tw-text)">Missing · one row per section</div>{miss}'
             f'<div class="lbl" style="color:var(--tw-text);margin-top:18px">Damaged · one row per section</div>{dam}'
             '<p class="x-note" style="margin-top:8px">Brick 1 × 3 in Castle: 1 of 14 missing and 1 damaged, so 13 found. The set page reads '
             f'"{S.MISS_PCS} parts missing · {dam_pcs} damaged".</p></div>')
    again = S.start_card(phone, 'Check again', 'Start', note=False)
    if phone:
        return S.wrap(phone, top, res, lists, again)
    return S.wrap(phone, top, res, S.strip_block(S.END, False, None), f'<div style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:28px;align-items:start">{lists}{again}</div>')


# ---- 156: other states -------------------------------------------------------------------------------------------------
def states(phone):
    def part_of(c):
        c = '<div style="margin-top:14px">' + c.split('<div style="margin-top:14px">', 1)[1]
        assert c.endswith('</div></div>')
        return '<div>' + c[:-len('</div>')] + '</div>'
    cells_ = [
        ('Closed, before any answer', part_of(card(phone, None)), 'One more button under Missing. Most parts are fine, so it stays closed.'),
        ('Missing and damaged on one line', part_of(card(phone, 1, found=3)) .replace(f'Found ×{NEED}', 'Found ×3'),
         'Need 4: −1 for the missing one, then 1 damaged of the 3 found.'),
        ('All found pieces damaged', dam_open(4, 4, '+ stops at the pieces found.'), ''),
        ('Missing pass, a damaged line', end_row(PART, 'Castle', 1, 4, 'damaged', edit=True),
         'In the Missing pass the damaged count stays editable, one row per section, like the missing one.'),
        ('Undo', receipt(f'{PART[1]}: {NEED} found, <b>{DAM}&nbsp;damaged</b>'), 'Undo takes back the whole answer, the damaged count with it.'),
        ('A computer', '<div style="font-size:14px;line-height:21px">Keys 1 to 9 count found pieces; <span class="mono" style="font-weight:600">D</span> opens Damaged, then 1 to 9 count damaged ones.</div>', ''),
    ]
    return X.sheet(phone, 'Damaged pieces: other states', f'{S.NO}, copy 2. All counts are samples.', cells_)


G = ('Workbench', 'Set Inspector')
FRAMES = [('153-check-damaged', *G, marking, (1330, 1000), 1), ('154-check-damaged-after', *G, after, (1330, 1400), 1),
          ('155-check-damaged-done', *G, end, (1250, 1350), 1), ('156-damaged-states', *G, states, (780, 1500), 1)]
X.FRAMES, X.page = FRAMES, page

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
