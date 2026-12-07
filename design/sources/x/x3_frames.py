"""Milestone X (#803), alternatives and stand-ins from loose stock, "Can I build it?" and the model pulled apart (#1103, #1110, #1263).

    python3 x3_frames.py build [out]     write <out>/<NN-screen>/<theme>-<width>.html and .png (out: design/screens-b)
    python3 x3_frames.py check [out]     rebuild in memory and compare, as b_frames.py does
    python3 x3_frames.py narrow [out]    light at 320 and 375: nothing may run past the right edge

Built on x2_frames.py, whose approved frames 109 to 120 it does not change. The gaps, loose stock, storage places and prices are made up.
"""
import importlib.util, json, pathlib, sys

_s = importlib.util.spec_from_file_location('x2_frames', pathlib.Path(__file__).resolve().parent / 'x2_frames.py')
Y = importlib.util.module_from_spec(_s); _s.loader.exec_module(Y)
X, B, ic, sw, head, tall = Y.X, Y.B, Y.ic, Y.sw, Y.head, Y.tall
B.COL |= {'Dark Gray': '#6D6E5C'}
X.CSS += '''
.z-open{border:1.5px solid var(--tw-text);border-radius:3px;padding:0 12px 4px;display:flex;flex-direction:column;gap:12px;margin:8px 0}
.z-open>.x-line:first-child{border-bottom:0;padding-bottom:0}
.z-alt{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;padding:10px 0;border-bottom:1px solid var(--tw-divider)} .z-alt:last-child{border-bottom:0}
.z-alt>div:nth-child(2){flex:1;min-width:0} .z-alt .x-acts{flex-basis:100%;flex-wrap:nowrap} .z-alt .x-acts .btn{flex:1}
.z-say{display:flex;gap:10px;align-items:center;min-height:48px;padding:4px 4px 4px 12px;background:var(--tw-text);color:var(--tw-bg);border-radius:3px;font:500 14px/19px var(--tw-font)} .z-say span:first-child{flex:1}
.z-undo{min-height:44px;padding:0 12px;display:flex;align-items:center;font-weight:600;text-decoration:underline;text-underline-offset:3px}
.z-lab{position:absolute;transform:translate(-50%,-100%);padding:2px 7px;border:1px solid var(--tw-text);border-radius:3px;background:var(--tw-bg);color:var(--tw-text);font:500 12.5px/18px var(--tw-font);white-space:nowrap} .z-lab.b{font-weight:600;border-width:1.5px}
.z-range{display:flex;gap:10px;align-items:center;min-height:44px;font:500 14px var(--tw-font)} .z-track{position:relative;margin:0 12px;flex:1;height:4px;background:var(--tw-text-muted);border-radius:2px}
.z-track i{position:absolute;left:0;top:0;bottom:0;background:var(--tw-accent);border-radius:2px} .z-track b{position:absolute;top:50%;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;background:var(--tw-accent);border:2px solid var(--tw-bg);box-shadow:0 0 0 1.5px var(--tw-text)}
'''
DG = '#6D6E5C'
B13 = X.LINES[0]


# ---- #1103: alternatives and stand-ins ------------------------------------------------------------------------------
NOTE = 'The preview moves nothing. It shows the last places in the building order, because the pieces you have go to the first ones.'
ALTS = [('Dark Gray', 4, 'S-0001 · drawer 2'), ('Red', 2, 'S-0002 · drawer 3'), ('Blue', 1, 'no storage place')]
B.COL |= {'Blue': B.COL.get('Blue', '#0055BF')}
tile = lambda: X.pic('part-alt', 44, 3).replace('Set picture', 'Part').replace('Part picture', 'Part')


def altrow(col, have, place, on=False, name='', preview=True):
    p = (f'<span class="btn sec{" x-on" if on else ""}" role="button" aria-pressed="{"true" if on else "false"}">{ic("eye", 16)}{"Preview on" if on else "Preview"}</span>') if preview else ''
    return (f'<div class="z-alt"><div style="width:44px;flex:none">{tile()}</div><div>' + (f'<div class="x-nm">{name}</div>' if name else '') + f'<div class="x-meta" style="margin:0">{X.colour(col)}</div><div class="y-s">{have} in loose stock · {place}</div></div>'
            f'<div class="x-acts">{p}<span class="btn{"" if on else " sec"}">Take 1</span></div>' + (f'<div class="x-note" style="flex-basis:100%">{NOTE}</div>' if on else '') + '</div>')


def stood(col, n=1):
    return f'<div class="z-alt"><div style="width:44px;flex:none">{tile()}</div><div><div class="x-meta" style="margin:0">{X.colour(col)}</div><div class="y-s">{n} taken from loose stock</div></div><span class="btn sec x-btn">Give back 1</span></div>'


say = lambda t, undo=True: f'<div class="z-say" role="status"><span>{t}</span>' + ('<span class="z-undo" role="button">Undo</span>' if undo else '') + '</div>'
grp = lambda t, rows: f'<div>{head(t)}{rows}</div>'
opened = lambda inner: f'<div class="z-open">{inner}</div>'


def altbody(state):
    top = X.prow(B13, '2 of 16 missing,<br>1 of them a stand-in' if state == 'taken' else '2 of 16<br>missing')
    rows = [('Dark Gray', 3, ALTS[0][2])] + ALTS[1:] if state == 'taken' else ALTS
    return (top + (grp('Stand-ins · 1', stood('Dark Gray')) if state == 'taken' else '')
            + grp('Alternatives in loose stock · 3 colours', ''.join(altrow(*r, on=state == 'preview' and i == 0) for i, r in enumerate(rows))))


def v_alt(state):
    name, chip, alt = {'list': ('view-alt', 'Brick 1 × 3 · 2 of 16 missing', 'The model pale; the 16 pieces of Brick 1 × 3 in black marked'),
                       'preview': ('view-alt-preview', 'Preview · Dark Gray in the 2 missing places', 'The model pale; 14 of the 16 pieces in black, the last 2 in dark gray'),
                       'taken': ('view-alt-taken', '2 of 16 missing, 1 of them a stand-in', 'The model pale; 15 of the 16 pieces in black, 1 in dark gray')}[state]
    key = '<div class="x-key"><span><i style="background:#05131D"></i>Missing, in its colour</span>' + ('' if state == 'list' else f'<span><i style="background:{DG};border:2.5px solid #7334CF"></i>{"Preview" if state == "preview" else "Stand-in"}, in its colour</span>') + '</div>'
    msg = say('1 Dark Gray taken as a stand-in') if state == 'taken' else ''
    over = f'<span class="x-chip" style="left:12px;top:12px;max-width:calc(100% - 24px);white-space:normal">{chip}</span>'

    def draw(phone):
        if phone:
            cover = (f'<div class="sheet" style="top:474px;bottom:0;display:flex;flex-direction:column;gap:10px"><div style="width:36px;height:4px;border-radius:2px;background:var(--tw-divider);margin:0 auto;flex:none"></div>'
                     f'<div style="display:flex;align-items:center;gap:8px"><div style="flex:1">{key}</div><span class="x-ib" style="border-color:transparent;background:transparent;margin-right:-10px" role="button" aria-label="Close">{ic("close", 20)}</span></div>{msg}<div style="display:flex;flex-direction:column;gap:12px">{altbody(state)}</div></div>')
            return X.view(True, 'Missing parts', name, '', alt, over=over, copy=2, cover=cover)
        rest = ''.join(X.prow(l, f'{l[5]} of {l[4]}<br>missing') for l in X.LINES[1:])
        panel = f'<div class="x-acts">{Y.kinds()}{Y.SHARE}</div>{key}{msg}<div>{head("Missing in copy 2 · 3 lines")}{opened(altbody(state))}{rest}</div><div>{head("Damaged in copy 2 · 1 line")}{X.prow(X.PANEL, "1 of 9<br>damaged")}</div>'
        return tall(X.view(False, 'Missing parts', name, panel, alt, over=over, copy=2), 1109)
    return draw


def alt_states(phone):
    n = lambda t: f'<div class="x-note" style="padding-bottom:8px">{t}</div>'
    two = X.prow(B13, '2 of 16<br>missing')
    cells = [
        ('Nothing to offer', opened(two + n('No other colour of this part in loose stock.')), ''),
        ('Every gap has a stand-in', opened(X.prow(B13, '2 of 16 missing,<br>2 of them stand-ins') + grp('Stand-ins · 2', stood('Dark Gray') + stood('Red')) + n('Give one back to try another. The copy stays incomplete until the exact parts are there.')), ''),
        ('Another part that fits', opened(two + grp('Other parts in loose stock · 1', altrow('Black', 2, 'S-0003 · drawer 1', name='Brick 1 × 3, other mould')) + n('The preview keeps the shape of the missing part and takes this part’s colour.')), 'Second build. Made-up part. It stands below the colours.'),
        ('A line that is not in the model', opened(X.prow(Y.NOTMODEL, '1 of 6<br>missing') + grp('Alternatives in loose stock · 1 colour', altrow('Red', 3, 'S-0001 · drawer 4', preview=False)) + n('No preview: the model uses another part.')), ''),
        ('A part check found the exact parts', grp('Stand-ins no longer needed · 1 line', X.prow(B13, '0 missing') + stood('Dark Gray')), 'Below the missing lines, until it is given back.'),
        ('On the set page, in the parts list', X.miss(B13[:6] + (0,), False, True).replace('2 missing</div>', '2 missing, 1 of them a stand-in</div>'), 'The line as it is today, with the stand-in named.'),
        ('After Give back', say('1 Dark Gray is back in loose stock, without a storage place'), ''),
        ('The exact part is taken in the Matchmaker', say('2 taken. 1 stand-in went back to loose stock'), 'One Undo reverses both.'),
        ('Somebody took it first', say('That part is no longer in loose stock. Nothing was moved.', False), ''),
    ]
    return X.sheet(phone, 'Stand-ins: the other states', 'In the Missing parts tab, on the set page and in the messages.', cells)


# ---- #1110: Can I build it? -----------------------------------------------------------------------------------------
NEED = [('3004__0.jpg', 'Brick 1 × 2', 'Black', '3004', 69, 28), ('3005__0.jpg', 'Brick 1 × 1', 'Black', '3005', 39, 20), ('3004__7.jpg', 'Brick 1 × 2', 'Light Gray', '3004', 33, 14), ('3005__7.jpg', 'Brick 1 × 1', 'Light Gray', '3005', 24, 10),
        ('2357__0.jpg', 'Brick 2 × 2 Corner', 'Black', '2357', 16, 8), ('3622__0.jpg', 'Brick 1 × 3', 'Black', '3622', 16, 8), ('3010__0.jpg', 'Brick 1 × 4', 'Black', '3010', 15, 6), ('4444__0.jpg', 'Panel 2 × 5 × 6 Wall', 'Black', '4444', 13, 4),
        ('2345__0.jpg', 'Panel 3 × 3 × 6 Corner Wall', 'Black', '2345', 9, 4), ('4495a__4.jpg', 'Flag 4 × 1 Wavy [First Wave Left]', 'Red', '4495a', 6, 4), ('3021__7.jpg', 'Plate 2 × 3', 'Light Gray', '3021', 9, 3), ('4477__0.jpg', 'Plate 1 × 10', 'Black', '4477', 10, 3), ('4490__0.jpg', 'Brick Arch 1 × 3', 'Black', '4490', 4, 2)]
assert sum(l[5] for l in NEED) == 114 and round((631 - 114) / 631 * 100) == 82
CAN = 'I can build 82 % of this from my loose parts'
ALL = 'I can build all of this from my loose parts'
asksw = lambda on: f'<div class="y-sw" role="switch" aria-checked="{"true" if on else "false"}">{sw(on)}<span>Can I build it?</span></div>'
LINK = lambda t: f'<span class="x-a" role="link" style="display:inline-flex;align-items:center;gap:4px;min-height:44px;font-size:14px">{t}{ic("chev", 16)}</span>'


def answer(full=False):
    bar = B.cover(631 if full else 517, 631, '631 of 631 parts' if full else '517 of 631 parts · 114 missing in 13 lines')
    send = '' if full else f'<span class="btn">{ic("down", 16)}Send missing to a wanted list</span>'
    return (f'<div style="border-top:1.5px solid var(--tw-rule);padding-top:12px;display:flex;flex-direction:column;gap:12px"><div style="font:600 18px/24px var(--tw-font)">{ALL if full else CAN}</div><div>{bar}</div>'
            f'<div class="x-acts" style="align-items:center">{send}{Y.SHARE}</div>{LINK("Open in Build Scout")}</div>')


def nocopy_facts(phone):
    html = X_facts(phone)
    a, b = html.index('<div class="seg">'), html.index('</div><div style="display:flex;gap:8px;margin-top:12px">')
    return html[:a] + '<span class="tag">Wants used</span>' + html[b:]


X_facts = X.facts


def hero_ask(phone, on=True, full=False):
    shot, alt = ('hero-need', '3D model; the 114 pieces loose stock lacks are pale') if on and not full else ('hero-whole', f'3D model of {X.SET}')
    return X.stage(shot, phone, alt) + asksw(on) + X.acts(None) + X.CREDIT


def ask(phone):
    back = f'<div style="font:600 13px var(--tw-font);color:var(--tw-accent-text);display:flex;align-items:center;gap:4px">{ic("back", 16)}Wishlist</div>'
    model = f'<div style="display:flex;flex-direction:column;gap:10px;min-width:0">{hero_ask(phone)}</div>'
    tabs = ('<div class="stabs" style="overflow:hidden"><span class="on">Parts <span class="mono" style="font-size:12px;color:var(--tw-text-muted)">631</span></span>'
            '<span>Minifigures <span class="mono" style="font-size:12px;color:var(--tw-text-muted)">12</span></span><span>Instructions &amp; Box</span></div>')
    parts = f'<div style="display:flex;flex-direction:column;gap:12px">{tabs}<div>' + ''.join(X.prow(l, f'{l[4]} ×') for l in NEED[:4]) + '</div></div>'
    if phone:
        return f'<div style="padding:12px 16px 0;display:flex;flex-direction:column;gap:14px">{back}{model}{answer()}{nocopy_facts(True)}{parts}</div>'
    return (f'<div style="padding:18px 32px 0;display:flex;flex-direction:column;gap:22px"><div style="display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:32px;align-items:start">'
            f'<div style="display:flex;flex-direction:column;gap:18px">{back}{nocopy_facts(False)}{answer()}</div>{model}</div>{parts}</div>')


def nocopy_view(phone, tab, shot, panel, alt, over=''):
    """The full view without a copy: the copy choice gives way to the switch."""
    html = X.view(phone, tab, shot, panel, alt, over=over)
    seg = '<div class="seg x-seg"><span class="on">Copy 1</span><span class="">Copy 2</span></div>'; assert html.count(seg) == 1
    return html.replace(seg, asksw(True).replace('class="y-sw"', 'class="y-sw" style="white-space:nowrap;gap:8px"'))


def v_need(phone):
    key = '<div class="x-key"><span><i style="background:#05131D"></i>Still needed, in its colour</span></div>'
    panel = (f'<div style="font:600 16px/22px var(--tw-font)">{CAN}</div>{key}<div class="x-note">The pieces you have go to the first steps. Marked is what is left.</div>'
             f'<div class="x-acts"><span class="btn">{ic("down", 16)}Send missing to a wanted list</span></div><div>{head("Still needed · 13 lines · 114 pieces")}' + ''.join(X.prow(l, f'{l[5]} of {l[4]}<br>missing') for l in NEED) + '</div>')
    return tall(nocopy_view(phone, 'Missing parts', 'view-need', panel, 'The model pale; the 114 pieces still needed marked'), 1119)


def scoutpanel():
    rows = ''.join(X.prow(l, f'{l[5]} missing') for l in NEED[:3])
    return (f'<div class="card" style="padding:16px;display:flex;flex-direction:column;gap:12px"><div class="lbl">Selected</div><div><span class="mono" style="font:600 18px var(--tw-mono)">{X.NO}</span> <span style="font:600 16px var(--tw-font)">{X.SET}</span>'
            f'<div style="font-size:13px;color:var(--tw-text-2)">Castle · 1988 · 631 parts</div></div><span class="btn sec x-btn" style="align-self:flex-start">{ic("cube", 16)}See in 3D</span>'
            f'<div class="lbl" style="color:var(--tw-text-2)">Parts you hold</div>{B.cover(517, 631, "517 of 631 · 114 missing in 13 lines")}<div>{rows}<div style="font-size:13px;color:var(--tw-accent-text);padding-top:8px">+ 10 more lines · Show all</div></div>'
            '<span class="btn" style="height:52px">Build it · make a copy</span><div style="display:flex;flex-wrap:wrap;gap:10px"><span class="btn sec sm" style="flex:1">Add to wishlist</span><span class="btn sec sm" style="flex:1">Missing parts · XML</span></div></div>')


def need_card():
    old = Y.X.shot
    Y.X.shot = lambda name, phone: old('hero-need' if name == 'hero-missing' else name, phone)
    try:
        return Y.share(lines=[l + (0,) for l in NEED[:12]], more=1, count=CAN).replace('and 1 more lines', 'and 1 more line').replace('share-many-d', 'hero-need-d').replace('The model pale, the missing pieces in their colour', 'The model in its colours; the 114 pieces loose stock lacks are pale')
    finally:
        Y.X.shot = old


STEP_STUCK = 10
STEP_ROWS = [(('2357__0.jpg', 'Brick 2 × 2 Corner', 'Black', '2357'), '2 ×'), (('3659__0.jpg', 'Brick Arch 1 × 4', 'Black', '3659'), '4 ×'), (('2345__0.jpg', 'Panel 3 × 3 × 6 Corner Wall', 'Black', '2345'), '3 ×')]


def ask_states(phone):
    v = lambda n, alt, over='': X.stage(n, False, alt, over, '1040/740')
    s = STEP_STUCK
    stuck = (f'<div class="y-box"><b>First missing part, here at step {s}.</b> Up to step {s - 1} your loose parts are enough.</div>' + '<div>' + ''.join(X.prow(l, r) for l, r in STEP_ROWS) + '</div>')
    cells = [
        ('Switched off', hero_ask(False, False), 'The page opens like this: the whole model and no answer beside it.'),
        ('Nothing missing', hero_ask(False, True, True) + answer(True), 'No pale pieces and nothing to send.'),
        ('Building instructions, with the switch on', v('view-need-step', f'The model up to step {s}, the missing pieces as outlines', f'<span class="x-chip" style="left:12px;top:12px">Step {s} of 43</span>') + stuck + X.CREDIT, 'It marks the step where loose parts run out. The step’s parts stand without have or missing.'),
        ('Build Scout, the set’s panel', scoutpanel(), 'See in 3D opens the full view with the switch on. Without a ready model the button is not there.'),
        ('The share picture of this check', need_card(), 'Share picture stands beside the answer. With nothing missing the picture has no lines.'),
        ('You own a copy', X.stage('hero', False, f'3D model of {X.SET}, 4 missing pieces pale') + X.acts() + X.CREDIT, 'No switch. The model shows what your copy lacks, as it does now.'),
    ]
    return X.sheet(phone, 'Can I build it? The other states', 'On the set page, in the full 3D view, in Build Scout and in the share picture.', cells, cols=2)


# ---- #1263: the model pulled apart ----------------------------------------------------------------------------------
SEC = ['Castle', 'MiniFig01-02', 'MiniFig03-04', 'MiniFig05-08', 'MiniFig09', 'MiniFig10', 'MiniFig11', 'MiniFig12', 'Horse3', 'Horse1', 'Horse2', 'Horse4']
LACKS = {'Castle': 3, 'Horse1': 1}


def slider(v):
    return (f'<div class="z-range" role="slider" aria-label="Apart" aria-valuemin="0" aria-valuemax="1" aria-valuenow="{v}"><span>Together</span><div class="z-track"><i style="width:{v * 100:.0f}%"></i><b style="left:{v * 100:.0f}%"></b></div><span>Apart</span></div>')


def labels(shot, w, h, copy=True):
    """The sections' names over them; one that would cover another is left out, sections with gaps first."""
    at, put, out, ph = ANCHORS[shot], [], [], w * (720 / 780 if shot.endswith('-p') else 740 / 1040)
    for i in sorted(range(len(SEC)), key=lambda i: (-LACKS.get(SEC[i], 0) if copy else 0, i)):
        n = SEC[i]; text = f'{n}: {LACKS[n]} missing' if copy and n in LACKS else n
        tw, x, y = len(text) * 7.1 + 18, at[i][0] * w, (h - ph) / 2 + at[i][1] * ph - 6
        x = min(max(x, tw / 2 + 4), w - tw / 2 - 4); y = max(y, 28)
        box = (x - tw / 2 - 6, y - 47, x + tw / 2 + 6, y + 2)
        if any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in put):
            continue
        put.append(box); out.append(f'<span class="z-lab{" b" if copy and n in LACKS else ""}" style="left:{x / w * 100:.2f}%;top:{y / h * 100:.2f}%">{text}</span>')
    return ''.join(out)


def apart_panel(v, rows=None):
    return (f'<div class="x-acts" style="padding-top:4px"><span class="btn sec">{ic("play", 16)}Play build</span></div><div>{head("Sections · 2 of 12 lack parts")}{slider(v)}{Y.secswitch(False)}{Y.seclist(rows or Y.SECT, False)}</div>')


def v_apart(phone):
    w, h = STAGE[phone]
    return tall(X.view(phone, 'Model', 'view-apart', apart_panel(1), 'The model pulled apart: the castle stays, figures and horses stand around it', over=labels('view-apart-p' if phone else 'view-apart-d', w, h)), 899)


def apart_states(phone):
    cw = 358 if phone else 443
    v = lambda n, alt, over='': X.stage(n, False, alt, over, '1040/740')
    cells = [
        ('Together', v('view', f'3D model of {X.SET}') + slider(0) + X.CREDIT, 'The view opens like this, and returns to it when you change the tab or the sub-model.'),
        ('Half way', v('view-half', 'The sections half way apart', labels('view-half-d', cw, cw * 740 / 1040)) + slider(.5) + X.CREDIT, 'From here on the names show. A name that would cover another is left out; sections with gaps come first.'),
        ('Without a copy', v('view-apart', 'The sections apart', labels('view-apart-d', cw, cw * 740 / 1040, False)).replace('view-apart-d', 'view-apart-d') + slider(1) + X.CREDIT, 'Names only.'),
        ('One sub-model picked', '<div class="input" style="justify-content:space-between">Horse1' + ic('sel', 18) + '</div>', 'No slider: one section alone has nothing to pull apart.'),
        ('A model without sections', head('Sections') + '<div style="font-size:14px">This model has no sections.</div>', 'No slider and no switch.'),
    ]
    return X.sheet(phone, 'Apart: the other states', 'In the Model tab of the full 3D view.', cells)


STAGE = {False: (1040, 807), True: (390, 360)}
_a = X.OUT / 'model-6085-1' / 'anchors.json'
ANCHORS = json.loads(_a.read_text())

FRAMES = [('121-3d-alternatives', 'Collection', 'Sets', v_alt('list'), (1250, 1000), 0), ('122-3d-alternative-preview', 'Collection', 'Sets', v_alt('preview'), (1250, 1050), 0),
          ('123-3d-stand-in', 'Collection', 'Sets', v_alt('taken'), (1250, 1160), 0), ('124-3d-stand-ins-states', 'Collection', 'Sets', alt_states, (1110, 2390), 1),
          ('125-can-i-build-it', 'Collection', 'Sets', ask, (1060, 1400), 1), ('126-3d-can-i-build-it', 'Collection', 'Sets', v_need, (1260, 1700), 0),
          ('127-can-i-build-it-states', 'Collection', 'Sets', ask_states, (2680, 3760), 1), ('128-3d-apart', 'Collection', 'Sets', v_apart, (1040, 1500), 0),
          ('129-3d-apart-states', 'Collection', 'Sets', apart_states, (930, 1900), 1)]
X.FRAMES = FRAMES

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
