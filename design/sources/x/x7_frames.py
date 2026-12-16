"""Milestone 1 · 3D set models (#1463): the Set Inspector's fifth Order choice, By section.

    python3 x7_frames.py build [out]     write <out>/<NN-screen>/<theme>-<width>.html and .png (out: design/screens-b)
    python3 x7_frames.py check [out]     rebuild in memory and compare, as b_frames.py does
    python3 x7_frames.py narrow [out]    light at 320 and 375: nothing may run past the right edge

Built on x_frames.py and the Set Inspector of b_frames.py (frame 06). The sample is 6085-1 with the sections of its 3D model
(#1107, frames 111 to 120); every count below comes from SECT and is checked by the asserts, the gaps are made up.
Rules from #1463 (decided 2026-12-13, product 2026-12-16): a part used in several sections is asked once per section with that
section's quantity; leftover inventory goes to "Not in the model" before the minifigures, and the group is left out when there is
none; checked rows carry their section, one row per section.
"""
import importlib.util, pathlib, sys

_s = importlib.util.spec_from_file_location('x_frames', pathlib.Path(__file__).resolve().parent / 'x_frames.py')
X = importlib.util.module_from_spec(_s); _s.loader.exec_module(X)
B, ic = X.B, X.ic

CSS = '''
.s-sec{display:grid;grid-template-columns:150px minmax(0,1fr) 86px;gap:14px;align-items:center;min-height:30px;padding:3px 0}
.s-sec.on{background:var(--tw-accent-soft);box-shadow:inset 3px 0 0 var(--tw-accent);padding-left:10px;margin-left:-13px}
.s-nm{font:600 14px/18px var(--tw-font);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.s-nm small{display:block;font:400 12px/16px var(--tw-font);color:var(--tw-text-2);white-space:normal}
.s-ct{font:500 12px var(--tw-mono);color:var(--tw-text-2);text-align:right;white-space:nowrap}
.s-bar{display:flex;height:10px;gap:1.5px} .s-bar i{display:block;height:100%}
.s-bar .f{background:var(--tw-accent)} .s-bar .m{background:repeating-linear-gradient(45deg,var(--tw-text) 0 1.5px,transparent 1.5px 4px);box-shadow:inset 0 0 0 1.5px var(--tw-text)}
.s-bar .u{box-shadow:inset 0 0 0 1.5px var(--tw-text-2);background:transparent}
.s-tag{display:inline-flex;align-items:center;height:20px;padding:0 6px;border:1px solid var(--tw-text-2);border-radius:3px;font:500 11.5px var(--tw-font);color:var(--tw-text-2);white-space:nowrap}
.s-ord{display:flex;border:1.5px solid var(--tw-text);border-radius:3px}
.s-ord span{flex:1;min-height:44px;display:flex;align-items:center;justify-content:center;text-align:center;padding:0 12px;font:600 14px var(--tw-font);border-left:1.5px solid var(--tw-text)}
.s-ord span:first-child{border-left:0} .s-ord span.on{background:var(--tw-text);color:var(--tw-bg)}
.s-ord.g{display:grid;grid-template-columns:1fr 1fr}.s-ord.g span{border-left:0;border-top:1.5px solid var(--tw-text)}
.s-ord.g span:nth-child(-n+2){border-top:0}.s-ord.g span:nth-child(even){border-left:1.5px solid var(--tw-text)}.s-ord.g span:last-child{grid-column:1/-1}
@media(max-width:600px){.s-ord{display:grid;grid-template-columns:1fr 1fr}.s-ord span{border-left:0;border-top:1.5px solid var(--tw-text)}
 .s-ord span:nth-child(-n+2){border-top:0}.s-ord span:nth-child(even){border-left:1.5px solid var(--tw-text)}.s-ord span:last-child{grid-column:1/-1}
 .s-sec{grid-template-columns:minmax(0,1fr) 72px;gap:4px 10px}.s-sec .s-bar{grid-column:1/-1;grid-row:2}}
'''


_XPAGE = X.page


def page(body, w, h):
    return _XPAGE(body, w, h).replace('</style>', CSS + '</style>', 1)


# ---- the sample: 6085-1, copy 2, its 3D model's sections -------------------------------------------------------------
SET, NO = X.SET, X.NO
# (section, steps, pieces): a step is one part line in one section
SECT = [('Castle', 58, 560), ('Drawbridge', 4, 9), ('Sarrasin', 6, 13), ('Horse1', 2, 4), ('Horse2', 2, 4), ('Horse3', 2, 4), ('Horse4', 2, 4)]
NOT_IN = (3, 6)                 # lines and pieces of the inventory the model does not use
FIGS = 8
SHARED = 1 + 2                  # Brick 1 × 3 in Castle and Drawbridge; the horse and its saddle in all four horses
STEPS = sum(s for _, s, _ in SECT) + NOT_IN[0]
LINES = STEPS - 1 - 2 * 3       # one line counted twice, two lines counted four times each
PARTS = sum(p for _, _, p in SECT) + NOT_IN[1]
assert (STEPS, LINES, PARTS) == (79, 72, 604)
SPLIT = {'Castle': 14, 'Drawbridge': 2}     # Brick 1 × 3, Black: 16 in the inventory
assert sum(SPLIT.values()) == 16


def bar(f, m, u):
    """A section's progress to scale: violet found, hatched missing, dashed still to check (the Sets bar's shapes)."""
    return '<div class="s-bar">' + ''.join(f'<i class="{k}" style="flex:{n}"></i>' for k, n in (('f', f), ('m', m), ('u', u)) if n) + '</div>'


def cells(f, m, u):
    return '<div class="cells">' + '<i class="f"></i>' * f + '<i class="m"></i>' * m + '<i class="u"></i>' * u + '</div>'


def sections(state, phone, on=None, notin=True, figs=True):
    """state: section -> (found, missing). Phone shows each section as a bar, a computer as one cell per step."""
    rows = []
    groups = SECT + ([('Not in the model', NOT_IN[0], NOT_IN[1])] if notin else [])
    for n, steps, pcs in groups:
        f, m = state.get(n, (0, 0))
        u = steps - f - m
        assert u >= 0
        strip = bar(f, m, u) if phone else cells(f, m, u)
        sub = '<small>In the inventory, not in the 3D model</small>' if n == 'Not in the model' and not phone else ''
        rows.append(f'<div class="s-sec{" on" if n == on else ""}"><div class="s-nm">{n}{sub}</div>{strip}<div class="s-ct">{f + m} of {steps}</div></div>')
    if figs:
        rows.append(f'<div class="s-sec"><div class="s-nm">Minifigures</div>' + (f'<div class="s-ct">{FIGS} figures</div>' if phone else
                    f'<div class="s-ct" style="text-align:left">{FIGS} figures, after the parts</div><div></div>') + '</div>')
    return ''.join(rows)


def head(tag='<span class="tag dash">Check in progress</span>', phone=False):
    return (f'<div class="lbl">Workbench · Set Inspector</div><div style="display:flex;gap:18px;align-items:center;margin-top:6px">'
            f'<div style="width:{96 if phone else 140}px;flex:none">{B.pic("set-6085-1.png", 72 if phone else 104)}</div><div style="min-width:0">'
            f'<div class="mono" style="font-size:13px;color:var(--tw-text-muted)">{NO} · Copy 2 of 2{"" if phone else " · bought used"}</div>'
            f'<h1 style="font:600 {24 if phone else 32}px/1.2 var(--tw-font);letter-spacing:-.015em;margin:2px 0 6px">{SET}</h1>{tag}</div></div>')


def stat(checked, found, missing, phone, saved=True, unit='steps'):
    todo = STEPS - found - missing
    return (f'<div style="border-top:1.5px solid var(--tw-rule);padding-top:12px;display:flex;align-items:flex-end;gap:22px;flex-wrap:wrap">'
            f'<div><div class="lbl">Checked</div><div style="font:600 {36 if phone else 44}px/1 var(--tw-mono);letter-spacing:-.03em">{checked}<span style="color:var(--tw-text-muted);font-size:22px"> of {PARTS} parts</span></div></div>'
            f'<div style="display:flex;gap:16px;font:500 13px var(--tw-font);color:var(--tw-text-2);padding-bottom:4px;flex-wrap:wrap">'
            f'<span>{found} {unit} found</span><span>{missing} missing</span>' + (f'<span>{todo} to check</span>' if todo else '') + '</div>'
            + ('' if phone or not saved else '<div style="margin-left:auto;font-size:13px;color:var(--tw-text-muted);padding-bottom:4px">Saved 14:20 · resume any time</div>') + '</div>')


def step_card(phone, where, n, total, img, name, col, num, need, split):
    hex_ = B.COL[col]
    return (f'<div class="card" style="padding:14px;{"" if phone else "width:430px;flex:none"}"><div style="display:flex;justify-content:space-between;gap:8px">'
            f'<span class="lbl" style="color:var(--tw-text)">{where} · step {n} of {total}</span><span style="font-size:12px;color:var(--tw-text-muted)">{"" if phone else "keys 1 to 9 count"}</span></div>'
            f'<div style="margin-top:10px">{B.pic(img, 150 if phone else 180, 14)}</div>'
            f'<div class="cnt" style="margin-top:12px"><div class="k"><div class="lbl" style="font-size:11px">Need</div><div style="font:600 34px/36px var(--tw-mono)">{need}</div></div>'
            f'<div class="v" style="{B.colour_fill(hex_)}"><div style="font:600 15px/19px var(--tw-font)">{name}</div><div style="display:flex;gap:8px;align-items:center;margin-top:6px">'
            f'<span style="font:600 14px var(--tw-font)">{col}</span><span class="mono" style="margin-left:auto;font-weight:600">{num}</span></div></div></div>'
            + (f'<div style="font-size:13px;color:var(--tw-text-2);margin-top:8px">{split}</div>' if split else '')
            + f'<div style="margin-top:14px">{B.found_row(need, 15)}</div>'
            f'<span class="btn sec" style="width:100%;height:56px;margin-top:10px">Missing</span>'
            f'<div style="display:flex;justify-content:space-between;margin-top:12px;font:500 14px var(--tw-font);color:var(--tw-text-2)"><span>Back</span><span>Skip for later</span><span>Undo</span></div></div>')


def done_row(img, name, col, num, sec, q, of=None):
    return (f'<div style="display:flex;align-items:center;gap:12px;padding:8px 0;border-bottom:1px solid var(--tw-divider)"><div style="width:44px;flex:none">{B.pic(img, 44, 3)}</div>'
            f'<div style="flex:1;min-width:0"><div style="font:500 14px var(--tw-font)">{name}</div><div style="font-size:12px;color:var(--tw-text-2);display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-top:2px">{col} · <span class="mono">{num}</span><span class="s-tag">{sec}</span></div></div>'
            f'<span class="mono" style="font-size:12px;color:var(--tw-text-2)">{q} of {of or q}</span></div>')


def miss_card(img, name, col, num, sec, need, found, phone=False):
    hex_ = B.COL[col]
    return (f'<div class="card" style="padding:12px;display:flex;gap:14px;align-items:center;margin-top:8px;flex-wrap:{"wrap" if phone else "nowrap"}"><div style="width:{72 if phone else 96}px;flex:none">{B.pic(img, 72 if phone else 96, 6)}</div>'
            f'<div style="flex:1;min-width:0;align-self:stretch;border-radius:3px;padding:8px 10px;{B.colour_fill(hex_)}"><div style="font:600 15px var(--tw-font)">{name}</div>'
            f'<div style="font-size:13px">{col} · <span class="mono">{num}</span> · need {need} in {sec}</div>'
            f'<div style="margin-top:6px;font:600 12px var(--tw-font)">{need - found} missing</div></div><div class="step"><b>−</b><span style="flex-direction:column;gap:2px;min-width:64px">'
            f'<i style="font:600 22px/22px var(--tw-mono);font-style:normal">{found}</i><i style="font:500 11px/11px var(--tw-font);font-style:normal;color:var(--tw-text-2)">found</i></span><b>+</b></div></div>')


def wrap(phone, *parts):
    pad = 'padding:14px 16px 0' if phone else 'padding:22px 32px 0;max-width:1240px'
    return f'<div style="{pad};display:flex;flex-direction:column;gap:{14 if phone else 16}px">' + ''.join(parts) + '</div>'


def strip_block(state, phone, on, notin=True, label=None):
    label = label or f'Sections of the 3D model · one cell per step · {STEPS} steps from {LINES} part lines'
    return f'<div><div class="lbl" style="margin-bottom:6px">{"Sections" if phone else label}</div>{sections(state, phone, on, notin)}</div>'


# ---- 148: Start a check, the Order choice with By section ------------------------------------------------------------
ORDERS = ['Inventory order', 'By colour', 'Largest first', 'Category group', 'By section']


def order(on='By section', choices=ORDERS, grid=False):
    return ('<div><div style="font:500 14px var(--tw-font);color:var(--tw-text-2);margin-bottom:6px">Order</div><div class="s-ord' + (' g' if grid else '') + '" role="radiogroup" aria-label="Order">'
            + ''.join(f'<span class="{"on" if c == on else ""}" role="radio" aria-checked="{"true" if c == on else "false"}">{c}</span>' for c in choices) + '</div></div>')


SECT_NOTE = (f'{len(SECT)} sections from the 3D model, then {NOT_IN[0]} lines that are not in it, then the minifigures. '
             'A part used in several sections is asked in each, with that section’s count.')


def start_card(phone, title='Start a check', button='Start', on='By section', note=True, choices=ORDERS):
    return (f'<div class="card" style="padding:{18 if phone else 22}px;{"" if phone else "max-width:760px"};display:flex;flex-direction:column;gap:14px">'
            f'<div><h2 style="font:600 22px/1.2 var(--tw-font)">{title}</h2><div class="mono" style="font-size:14px;margin-top:4px">{LINES} parts · {FIGS} figures</div>'
            '<p style="font-size:14px;margin-top:4px">Minifigures follow the required parts. Spare parts come last, and you choose whether to check them.</p></div>'
            + order(on, choices) + (f'<p class="x-note" style="font-size:13px">{SECT_NOTE}</p>' if note and on == 'By section' else '')
            + f'<span class="btn" style="height:48px;{"" if phone else "max-width:560px"}">{button}</span></div>')


def start(phone):
    side = ('<div style="display:flex;flex-direction:column;gap:18px;width:340px;flex:none"><div style="display:flex;gap:10px;align-items:center;border-bottom:1px solid var(--tw-divider);padding-bottom:12px">'
            f'{ic("chev", 16)}<span>How it works</span></div><span class="x-a">Back to the set</span><span class="x-a">Choose another copy</span></div>')
    top = head(B.xchip(), phone)
    body = start_card(phone)
    st = stat(0, 0, 0, phone, False, 'lines').replace(f'{STEPS} to check', f'{LINES} to check')
    if phone:
        return wrap(phone, top, st, body)
    plain = f'<div><div class="lbl" style="margin-bottom:6px">One cell per part line · {LINES} lines</div>{cells(0, 0, LINES)}</div>'
    return wrap(phone, top, st, plain, f'<div style="display:flex;gap:28px;align-items:flex-start">{body}{side}</div>')


# ---- 149: checking by section, in the middle of Castle ---------------------------------------------------------------
MID = {'Castle': (29, 2)}
MID_PCS = 268


def running(phone):
    f, m = (sum(v[i] for v in MID.values()) for i in (0, 1))
    card = step_card(phone, 'Castle', 32, 58, 'part-3622-black.png', 'Brick 1 × 3', 'Black', '3622', SPLIT['Castle'],
                     f'{SPLIT["Castle"]} in Castle · {SPLIT["Drawbridge"]} more in Drawbridge, asked there')
    if phone:
        rest = f'<div><div class="lbl" style="margin-bottom:6px">All sections</div>{sections(MID, True, "Castle")}</div>'
        return wrap(phone, head(phone=True), stat(MID_PCS, f, m, True), card, rest)
    right = (f'<div style="flex:1;min-width:0"><div style="display:flex;justify-content:space-between"><span class="lbl">Checked so far</span><span style="font-size:12px;color:var(--tw-text-muted)">newest first</span></div>'
             f'<div class="lbl" style="margin-top:12px;color:var(--tw-text-2)">Missing · larger, so the count stays editable</div>'
             + miss_card('part-4490-black.png', 'Brick Arch 1 × 3', 'Black', '4490', 'Castle', 4, 3)
             + miss_card('part-2345-black.png', 'Panel 3 × 3 × 6 Corner Wall', 'Black', '2345', 'Castle', 9, 8)
             + f'<div class="lbl" style="margin-top:16px;color:var(--tw-text-2)">Found</div>'
             + done_row('part-3010-black.png', 'Brick 1 × 4', 'Black', '3010', 'Castle', 12)
             + done_row('part-2462-black.png', 'Brick Wedged 3 × 3 Facet', 'Black', '2462', 'Castle', 4)
             + done_row('part-3004-black.png', 'Brick 1 × 2', 'Black', '3004', 'Castle', 22) + '</div>')
    return wrap(phone, head(), stat(MID_PCS, f, m, False), strip_block(MID, False, 'Castle'), f'<div style="display:flex;gap:28px">{card}{right}</div>')


# ---- 150: the trailing group, Not in the model -----------------------------------------------------------------------
LATE = {n: (s, 0) for n, s, _ in SECT} | {'Castle': (55, 3), 'Drawbridge': (3, 1), 'Not in the model': (1, 0)}
LATE_PCS = 591


def notin(phone):
    f, m = (sum(v[i] for v in LATE.values()) for i in (0, 1))
    card = step_card(phone, 'Not in the model', 2, NOT_IN[0], 'part-3023-black.png', 'Plate 1 × 2', 'Black', '3023', 2,
                     'In the inventory, but the 3D model does not use it.')
    lead = ('<p class="x-note" style="font-size:13px">These lines are in the inventory, but not in the 3D model. They are checked before the minifigures, '
            'so nothing in the inventory is left out.</p>')
    if phone:
        return wrap(phone, head(phone=True), stat(LATE_PCS, f, m, True), lead, card, f'<div><div class="lbl" style="margin-bottom:6px">All sections</div>{sections(LATE, True, "Not in the model")}</div>')
    right = (f'<div style="flex:1;min-width:0"><div style="display:flex;justify-content:space-between"><span class="lbl">Checked so far</span><span style="font-size:12px;color:var(--tw-text-muted)">newest first</span></div>'
             f'<div class="lbl" style="margin-top:12px;color:var(--tw-text-2)">Missing · larger, so the count stays editable</div>'
             + miss_card('part-3622-black.png', 'Brick 1 × 3', 'Black', '3622', 'Drawbridge', 2, 1)
             + miss_card('part-3622-black.png', 'Brick 1 × 3', 'Black', '3622', 'Castle', 14, 13)
             + f'<div class="lbl" style="margin-top:16px;color:var(--tw-text-2)">Found</div>'
             + done_row('part-3069b-black.png', 'Tile 1 × 2', 'Black', '3069b', 'Not in the model', 2)
             + done_row('part-3001-black.png', 'Brick 2 × 4', 'Black', '3001', 'Horse4', 1) + '</div>')
    return wrap(phone, head(), stat(LATE_PCS, f, m, False), lead, strip_block(LATE, False, 'Not in the model'), f'<div style="display:flex;gap:28px">{card}{right}</div>')


# ---- 151: all sections checked: the result is the line's, as in Inventory order --------------------------------------
END = {n: (s, 0) for n, s, _ in SECT} | {'Castle': (55, 3), 'Drawbridge': (3, 1), 'Not in the model': (3, 0)}
END_MISSING = [('part-4490-black.png', 'Brick Arch 1 × 3', 'Black', '4490', 'Castle', 1, 4), ('part-2345-black.png', 'Panel 3 × 3 × 6 Corner Wall', 'Black', '2345', 'Castle', 1, 9),
               ('part-3622-black.png', 'Brick 1 × 3', 'Black', '3622', 'Castle', 1, 14),
               ('part-3622-black.png', 'Brick 1 × 3', 'Black', '3622', 'Drawbridge', 1, 2)]
assert sum(m for _, m in END.values()) == len(END_MISSING) == 4
MISS_PCS = sum(r[5] for r in END_MISSING)
assert PARTS - MISS_PCS == 600


def end(phone):
    missing_lines = len({r[3] for r in END_MISSING})       # 3622 is missing in two sections: one line of the inventory
    assert missing_lines == 3
    top = head('<span class="tag dash">Check finished</span>', phone)
    res = (f'<div style="border-top:1.5px solid var(--tw-rule);padding-top:12px;display:flex;align-items:flex-end;gap:22px;flex-wrap:wrap">'
           f'<div><div class="lbl">Checked</div><div style="font:600 {36 if phone else 44}px/1 var(--tw-mono);letter-spacing:-.03em">{PARTS}<span style="color:var(--tw-text-muted);font-size:22px"> of {PARTS} parts</span></div></div>'
           f'<div style="display:flex;gap:16px;font:500 13px var(--tw-font);color:var(--tw-text-2);padding-bottom:4px;flex-wrap:wrap">'
           f'<span>{LINES - missing_lines} lines found</span><span>{missing_lines} lines missing · {MISS_PCS} parts</span></div></div>')
    rows = ''.join(f'<div style="display:flex;align-items:center;gap:12px;padding:9px 0;border-bottom:1px solid var(--tw-divider)"><div style="width:44px;flex:none">{B.pic(i, 44, 3)}</div>'
                   f'<div style="flex:1;min-width:0"><div style="font:500 14px var(--tw-font)">{n}</div><div style="font-size:12px;color:var(--tw-text-2);display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-top:2px">{c} · <span class="mono">{num}</span><span class="s-tag">{sec}</span></div></div>'
                   f'<span class="mono" style="font-size:13px;font-weight:600">{m} of {need} missing</span></div>' for i, n, c, num, sec, m, need in END_MISSING)
    miss = (f'<div><div class="lbl" style="color:var(--tw-text)">Missing · one row per section</div>{rows}'
            '<p class="x-note" style="margin-top:8px">Brick 1 × 3 is missing once in Castle and once in Drawbridge: the set misses 2 of its 16. '
            'The result is the same as a check in Inventory order.</p></div>')
    again = start_card(phone, 'Check again', 'Start', note=False)
    if phone:
        return wrap(phone, top, res, miss, f'<div><div class="lbl" style="margin-bottom:6px">Sections</div>{sections(END, True)}</div>', again)
    return wrap(phone, top, res, strip_block(END, False, None), f'<div style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:28px;align-items:start">{miss}{again}</div>')


# ---- 152: other states -----------------------------------------------------------------------------------------------
def states(phone):
    covered = {n: (s, 0) for n, s, _ in SECT[:3]}
    horse = step_card(phone, 'Horse2', 1, 2, 'part-4493c01-black.png', 'Horse', 'Black', '4493c01', 1, '1 in each horse · 4 in the set').split('<div style="margin-top:14px">')[0] + '</div>'
    cells_ = [
        ('A set without sections', order('Inventory order', ORDERS[:4]),
         'No By section when the model has no sub-models, or the set has no 3D model yet. Nothing is made up.'),
        ('The model covers the inventory', '<div>' + sections(covered, True, 'Sarrasin', notin=False) + '</div>',
         'No "Not in the model" group: the minifigures follow the last section.'),
        ('One part in four sections', horse, 'Each horse asks for its own horse. The four steps add up to the 4 of the inventory.'),
        ('Resume a check by section', start_card(phone, 'Resume check', 'Resume check', note=False).replace('Start a check', ''),
         'The order a check was started in stays chosen. Start over asks again.'),
        ('Missing pass, one row per section', done_row('part-3622-black.png', 'Brick 1 × 3', 'Black', '3622', 'Castle', 13, 14).replace('13 of 14', '1 missing')
         + done_row('part-3622-black.png', 'Brick 1 × 3', 'Black', '3622', 'Drawbridge', 1, 2).replace('1 of 2', '1 missing'),
         'The line keeps one missing count: the sum of its sections, 2 of 16.'),
        ('The Order on a narrow phone', '<div style="max-width:288px">' + order(grid=True) + '</div>', 'Five choices in two columns; By section takes the full last row.'),
    ]
    return X.sheet(phone, 'Order by section: other states', f'{NO}, copy 2. All counts are samples.', cells_)


G = ('Workbench', 'Set Inspector')
FRAMES = [('148-check-order-by-section', *G, start, (1000, 900), 1), ('149-check-by-section', *G, running, (1260, 1300), 1),
          ('150-check-not-in-model', *G, notin, (1430, 1420), 1), ('151-check-by-section-done', *G, end, (1120, 1700), 1),
          ('152-by-section-states', *G, states, (1050, 2700), 1)]
X.FRAMES, X.page = FRAMES, page

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
