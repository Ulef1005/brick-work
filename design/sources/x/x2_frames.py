"""Milestone X (#803), the screens after D3: what the 3D model says about a copy on the set page, the
Missing / Damaged switch, Build until stuck, sections, other models, the share picture and Show in the set (#1106, #1107, #1108, #1260, #1262, #1346).

    python3 x2_frames.py build [out]     write <out>/<NN-screen>/<theme>-<width>.html and .png (out: design/screens-b)
    python3 x2_frames.py check [out]     rebuild in memory and compare, as b_frames.py does
    python3 x2_frames.py narrow [out]    light at 320 and 375: nothing may run past the right edge

Built on x_frames.py, whose approved frames 97 to 108 it does not change. Steps and pieces are those of the real 6085-1 model with the made-up gaps of
D3; the other models of the set ("Gate Tower" and so on), their builders and their results are made up.
"""
import importlib.util, pathlib, sys

_s = importlib.util.spec_from_file_location('x_frames', pathlib.Path(__file__).resolve().parent / 'x_frames.py')
X = importlib.util.module_from_spec(_s); _s.loader.exec_module(X)
B, ic, sw = X.B, X.ic, X.sw
B.IC |= {'check': '<path d="M5 12.500l4.500 4.500L19 7.500"/>'}
X.CSS += '''
.y-block{border-top:1.5px solid var(--tw-rule);padding-top:10px}
.y-row{display:flex;gap:12px;align-items:center;min-height:56px;padding:9px 0;border-bottom:1px solid var(--tw-divider)}
.y-row>div{flex:1;min-width:0} .y-row>svg{flex:none;color:var(--tw-text-muted)}
.y-t{font:600 14px/19px var(--tw-font)} .y-s{font-size:13.5px;line-height:19px;color:var(--tw-text-2)}
.y-r{display:flex;gap:6px;align-items:center;font:600 13.5px/19px var(--tw-font)} .y-c{font-size:12.5px;line-height:18px;color:var(--tw-text-2)}
'''

STUCK = 'Step 30 of 43, 402 of the model’s 746 pieces.'
SECTIONS = 'Castle: 3 missing. Horse1: 1 missing.'
OK, MISS, OPEN, FILE = 'ok', 'miss', 'open', 'file'
ALTS = [('Gate Tower', OK, 'Every part is there', ''), ('Siege Camp', MISS, '2 parts missing', '')]
BY = 'Model: builder’s name · CC BY 4.0 · LDraw Official Model Repository'


def row(title, text):
    return f'<div class="y-row" role="link"><div><div class="y-t">{title}</div><div class="y-s">{text}</div></div>{ic("chev", 18)}</div>'


def alt(name, kind, result, more):
    mark = ic('check', 16) if kind == OK else ''
    res = f'<div class="y-r">{mark}<span>{result}</span></div>' if result else ''
    return (f'<div class="y-row" role="link"><div><div class="y-t">{name}</div>{res}' + (f'<div class="y-s">{more}</div>' if more else '')
            + f'<div class="y-c">{BY}</div></div>{ic("chev", 18)}</div>')


def label(t):
    return f'<div class="lbl" style="color:var(--tw-text-2);padding-bottom:6px;border-bottom:1px solid var(--tw-divider)">{t}</div>'


def block(stuck=STUCK, sections=SECTIONS, alts=ALTS, more=0):
    own = (row('Build until stuck', stuck) if stuck else '') + (row('Sections', sections) if sections else '')
    other = ''.join(alt(*a) for a in alts) + (f'<div class="x-a" style="font-size:13px;min-height:44px;display:flex;align-items:center">+ {more} more models</div>' if more else '')
    return ((f'<div class="y-block">{label("In the 3D model")}{own}</div>' if own else '')
            + (f'<div class="y-block">{label("Other models of this set")}{other}</div>' if alts else ''))


_copybar, _acts = X.copybar, X.acts
PICKER = ('<div class="field" style="gap:4px"><span>Model</span><div class="input" style="justify-content:space-between">Main Model' + ic('sel', 18) + '</div></div>')


def status(phone):
    X.copybar = lambda: _copybar() + block()
    X.acts = lambda *a, **k: PICKER + _acts(*a, **k)
    try:
        return X.setpage(phone)
    finally:
        X.copybar, X.acts = _copybar, _acts


def states(phone):
    cells = [
        ('More than three sections incomplete', block(sections='Harbour Wall - box 1: 3 missing. Gate: 2 missing. Tower: 1 damaged. And 2 more incomplete.', alts=[]),
         'The sections with the most missing come first, three at most. Made-up names.'),
        ('The model has no sections', block(sections='', alts=[]), 'The row is left out.'),
        ('Complete copy', block(stuck='', sections='', alts=[('Gate Tower', OK, 'Every part is there', ''), ('Siege Camp', OK, 'Every part is there', '')]), 'Nothing is stuck and no section is open, so only the other models stay.'),
        ('Not certain', block('', '', [('Gate Tower', OPEN, 'Not certain', '3 pieces could not be matched to the set’s part list.')]), 'It never says every part is there while pieces are not matched.'),
        ('Missing and damaged', block('', '', [('Siege Camp', MISS, '2 parts missing · 1 damaged', '')]), 'Counted apart, as in the copy’s head.'),
        ('Missing, and not certain', block('', '', [('Siege Camp', MISS, '2 parts missing, not certain', '3 pieces could not be matched to the set’s part list.')]), ''),
        ('Model file incomplete', block('', '', [('Gate Tower', FILE, 'No missing parts found', 'The model file itself lacks parts.')]), 'The sentence comes from the model file’s own flag.'),
        ('No copy', block('', '', [('Gate Tower', '', '', ''), ('Siege Camp', '', '', '')]), 'The models are listed without a result.'),
        ('Many models', block('', '', ALTS, 3), 'Two show; the rest open below them.'),
    ]
    cells = [(t, c.replace('class="y-block"', 'class="y-block" style="border-top:0;padding-top:0"'), n) for t, c, n in cells]
    return X.sheet(phone, 'What the model says about a copy: states', 'Under the copy’s buttons on the set page. Without a ready 3D model none of it shows.', cells)


# ---- the full 3D view: what the tabs gain --------------------------------------------------------------------------
X.CSS += """
.y-sw{display:flex;gap:12px;align-items:center;min-height:44px;font:500 14px var(--tw-font)}
.y-sec{display:flex;gap:10px;align-items:center;min-height:44px;border-bottom:1px solid var(--tw-divider)} .y-sec .x-nm{flex:1;min-width:0}
.y-sec i{width:16px;height:16px;border:1.5px solid var(--tw-text);border-radius:2px;flex:none} .y-st{font-size:13px;color:var(--tw-text-2)} .y-st.b{font-weight:600;color:var(--tw-text)}
.y-box{border:1.5px solid var(--tw-text);border-radius:3px;padding:10px 12px;font-size:13.5px;line-height:19px} .y-box b{font-weight:600}
.y-menu{position:absolute;z-index:3;background:var(--tw-bg);border:1.5px solid var(--tw-text);border-radius:3px;box-shadow:0 8px 24px rgba(26,30,30,.18);padding:0 14px}
.y-menu .x-line:last-child{border-bottom:0}
.y-show{display:inline-flex;gap:6px;align-items:center;min-height:44px;font-size:13px}
.y-m{display:grid;grid-template-columns:56px minmax(0,1fr) minmax(220px,1fr);gap:14px;padding:14px 0;border-top:1px solid var(--tw-divider)}
@media(max-width:600px){.y-m{grid-template-columns:56px minmax(0,1fr)}.y-m>div:last-child{grid-column:1/-1}}
.y-pic{container-type:inline-size;width:100%} .y-pic>div{display:flex;flex-direction:column;background:#fff;color:#1A1E1E;overflow:hidden;box-shadow:0 0 0 1px #C9CDC8}
"""
HATCH = 'repeating-linear-gradient(45deg,#1A1E1E 0 1.5px,#fff 1.5px 5px)'
MARK = {'missing': HATCH, 'damaged': X.DOTS, 'complete': '#7334CF', 'untied': '#E4E6E2'}
head = lambda t: f'<div class="lbl" style="color:var(--tw-text-2);padding-bottom:6px;border-bottom:1.5px solid var(--tw-rule)">{t}</div>'
tall = lambda html, h: html.replace('height:859px', f'height:{h}px')
SHARE = '<span class="btn sec">' + ic('down', 16) + 'Share picture</span>'
NOTMODEL = ('3665__0.jpg', 'Brick Sloped Inverted 45° 2 × 1', 'Black', '3665')


def kinds(on='Both'):
    return ('<div class="seg x-seg" role="radiogroup" aria-label="Show">' + ''.join(f'<span role="radio" aria-checked="{"true" if n == on else "false"}" class="{"on" if n == on else ""}">{n}</span>' for n in ('Missing', 'Damaged', 'Both')) + '</div>')


def switch_panel(on='Both'):
    """The approved Missing parts panel with the switch above it and one group or both below."""
    key = {'Missing': '<span><i style="background:#C91A09"></i>Missing, in its colour</span>', 'Damaged': f'<span><i style="background:{X.DOTS}"></i>Damaged</span>'}
    miss = '<div>' + head('Missing in copy 2 · 3 lines') + ''.join(X.prow(l, f'{l[5]} of {l[4]}<br>missing') for l in X.LINES) + '</div>'
    dam = '<div>' + head('Damaged in copy 2 · 1 line') + X.prow(X.PANEL, '1 of 9<br>damaged') + '</div>'
    out = '<div>' + head('Not in the model: 1 line') + X.prow(NOTMODEL, '1 of 6<br>missing', tail='<span style="font-family:var(--tw-font)">The model uses another part</span>') + '</div>'
    return (f'<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center" class="x-acts">{kinds(on)}{SHARE}</div><div class="x-key">' + ''.join(v for k, v in key.items() if on in (k, 'Both')) + '</div>'
            '<div class="x-note">Every piece of a part and colour with a gap is marked. Brick Work knows how many are missing, not which ones.</div>'
            + (miss if on != 'Damaged' else '') + (dam if on != 'Missing' else '') + (out if on != 'Damaged' else ''))


def v_switch(phone):
    return tall(X.view(phone, 'Missing parts', 'view-missing', switch_panel(), 'The model pale; every piece of the missing and damaged parts marked', copy=2), 909)


# step 30 and step 9 of the real model; storage is made up
S30 = [('3021__7.jpg', 'Plate 2 × 3', 'Light Gray', '3021', 4, 'S-0001 · drawer 2'), ('2450__7.jpg', 'Wedge Plate 3 × 3 Cut Corner', 'Light Gray', '2450', 2, 'S-0003 · drawer 1'), ('3020__7.jpg', 'Plate 2 × 4', 'Light Gray', '3020', 2, 'S-0001 · drawer 2'),
       ('3460__7.jpg', 'Plate 1 × 8', 'Light Gray', '3460', 1, 'S-0001 · drawer 3'), ('3005__7.jpg', 'Brick 1 × 1', 'Light Gray', '3005', 2, 'S-0002 · drawer 3'), ('3660__7.jpg', 'Brick Sloped Inverted 45° 2 × 2', 'Light Gray', '3660', 2, 'S-0001 · drawer 1'),
       ('3665b__7.jpg', 'Slope, Inverted 45° 2 × 1', 'Light Gray', '3665b', 2, ''), ('3665b__0.jpg', 'Slope, Inverted 45° 2 × 1', 'Black', '3665b', 2, '')]
S9 = [('2345__0.jpg', 'Panel 3 × 3 × 6 Corner Wall', 'Black', '2345', 2, 'S-0002 · drawer 3'), ('3010__7.jpg', 'Brick 1 × 4', 'Light Gray', '3010', 2, 'S-0002 · drawer 3'), ('3009__7.jpg', 'Brick 1 × 6', 'Light Gray', '3009', 1, 'S-0002 · drawer 3'),
      ('3023__0.jpg', 'Plate 1 × 2', 'Black', '3023', 1, 'S-0001 · drawer 2'), ('3024__0.jpg', 'Plate 1 × 1', 'Black', '3024', 1, 'S-0001 · drawer 2'), ('3005__0.jpg', 'Brick 1 × 1', 'Black', '3005', 1, 'S-0002 · drawer 3')]


def nav(n):
    return (f'<div style="display:flex;gap:8px;align-items:center"><span class="btn sec x-btn">{ic("back", 16)}Back</span><div style="flex:1;display:flex;gap:8px;align-items:center;justify-content:center;font-size:14px;white-space:nowrap">Step<span class="input mono" style="width:52px;padding:0;justify-content:center;font-weight:600">{n}</span>of 43</div><span class="btn x-btn">Next{ic("chev", 16)}</span></div>')


def stepbar(n):
    return (f'<div class="x-steps" role="img" aria-label="Step {n} of 43; parts are missing in steps 31, 35 and 43">' + ''.join(
        f'<i class="{"d" if i < n else "c" if i == n else ""}" style="{"background:" + B.HATCH + ";border-color:var(--tw-text)" if i in (31, 35, 43) and i != n else ""}"></i>' for i in range(1, 44)) + '</div>'
        f'<div class="x-key"><span><i style="background:var(--tw-text)"></i>Built</span><span><i style="background:var(--tw-accent);border-color:var(--tw-accent)"></i>This step</span><span><i style="background:{B.HATCH}"></i>Parts missing</span></div>')


def steprows(rows, on=None):
    have = '<span style="color:var(--tw-text-2)">have</span>'
    return f'<div>{head(f"This step · {len(rows)} lines · {sum(r[4] for r in rows)} pieces")}' + ''.join(
        X.prow(r, f'{r[4]} ×<br>{have}' if r[5] else f'{r[4]} ×', r[3] == on, f'<span style="flex-basis:100%">{r[5] or "<span style=font-family:var(--tw-font)>Not on this set’s list</span>"}</span>') for r in rows) + '</div>'


UPTO = '<div class="y-box"><b>You can build up to here.</b><br>Step 30 of 43, 402 of the model’s 746 pieces.</div>'
JUMP = '<div class="x-acts"><span class="btn sec">Build until stuck</span></div>'


def lacks():
    return '<div>' + head('Step 31 lacks · 1 line') + X.prow(X.LINES[1], X.HATCHED % '1 missing', tail='<span style="flex-basis:100%">1 in loose stock · S-0002 · drawer 1</span>') + '</div>'


def v_stuck(phone):
    return tall(X.view(phone, 'Building instructions', 'view-step30', nav(30) + stepbar(30) + UPTO + lacks() + steprows(S30) + '<div class="x-note">The pieces you have go to the earliest steps.</div>',
                       'The model up to step 30, the last step this copy can complete'), 1129)


SECT = [('Castle', 'missing', '3 missing')] + [(n, 'complete', 'complete') for n in ('MiniFig01-02', 'MiniFig03-04', 'MiniFig05-08', 'MiniFig09', 'MiniFig10', 'MiniFig11', 'MiniFig12', 'Horse3')] + [
    ('Horse1', 'missing', '1 missing'), ('Horse2', 'complete', 'complete'), ('Horse4', 'complete', 'complete')]


def seclist(rows, colours=True, on='Whole model', whole=True):
    r = lambda n, k, t: (f'<div class="y-sec" role="radio" aria-checked="{"true" if n == on else "false"}"><span class="x-rad{" on" if n == on else ""}"></span><div class="x-nm">{n}</div>'
                         + (f'<span class="y-st{" b" if k in ("missing", "damaged") else ""}">{t}</span>' if t else '') + (f'<i style="background:{MARK[k]}"></i>' if colours and k else '') + '</div>')
    return (r('Whole model', '', '746 pieces') if whole else '') + ''.join(r(*x) for x in rows)


def secswitch(on):
    return f'<div class="y-sw">{sw(on)}<span>Colour by section</span></div>'


def v_sections(phone, colours=True):
    panel = (f'<div class="x-acts" style="padding-top:4px"><span class="btn sec">{ic("play", 16)}Play build</span></div><div>{head("Sections · 2 of 12 lack parts")}{secswitch(colours)}{seclist(SECT, colours)}</div>'
             '<dl class="kv"><dt>Pieces in the model</dt><dd class="mono">746</dd><dt>Steps</dt><dd class="mono">43</dd><dt>Sub-models</dt><dd class="mono">14</dd></dl>'
             '<div class="x-note">The model counts each piece of the minifigures and horses, so it holds more pieces than the set’s 631 parts.</div>')
    return tall(X.view(phone, 'Model', 'view-sections' if colours else 'view', panel, 'The model coloured by section: the castle and one horse striped, the rest violet' if colours else f'3D model of {X.SET}, 4 missing pieces pale'), 949)


def modelfield(width, name='Main Model'):
    return f'<div class="input" role="combobox" aria-label="Model" aria-expanded="true" style="justify-content:space-between;gap:8px;{width}"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap"><span style="color:var(--tw-text-2)">Model:</span> {name}</span>{ic("sel", 18)}</div>'


def modelmenu(pos):
    opt = lambda n, t, o: (f'<div class="x-line" role="option" aria-selected="{"true" if o else "false"}"><span class="x-rad{" on" if o else ""}"></span><div style="flex:1;min-width:0"><div class="x-nm">{n}</div><div class="y-s">{t}</div></div></div>')
    return f'<div class="y-menu" role="listbox" style="{pos}">' + opt('Main Model', '4 parts missing', True) + opt('Gate Tower', 'Every part is there', False) + opt('Siege Camp', '2 parts missing', False) + '</div>'


def v_models(phone):
    html = v_sections(phone, False)
    if phone:
        mark = '<div style="display:flex;gap:8px;padding:10px 16px">'; assert html.count(mark) == 1
        return html.replace(mark, f'<div style="position:relative;padding:10px 16px 0">{modelfield("")}{modelmenu("left:16px;right:16px;top:58px")}</div>' + mark)
    mark = '<div class="input" role="combobox" aria-label="Sub-model"'; assert html.count(mark) == 1
    return html.replace(mark, f'<div style="position:relative">{modelfield("width:230px")}{modelmenu("left:0;width:300px;top:48px")}</div>' + mark)


def partbox(steps='In steps 9, 10, 21 and 35.', n='9 in the<br>model', line=X.PANEL):
    return f'<div class="y-box" style="padding:0 12px 10px">{X.prow(line, n)}<div style="display:flex;gap:12px;align-items:center;padding-top:10px"><span style="flex:1">{steps}</span><span class="btn sec x-btn">Show all</span></div></div>'


def v_place(phone):
    return tall(X.view(phone, 'Building instructions', 'view-place', partbox() + nav(9) + stepbar(9) + steprows(S9, '2345'), 'The model up to step 9, pale; the 2 corner panels of this step in colour',
                       over='<span class="x-chip" style="left:12px;top:12px;max-width:calc(100% - 24px);white-space:normal">Panel 3 × 3 × 6 Corner Wall · 2 of 9 places</span>'), 949)


def v_more(phone):
    v = lambda n, alt, over='': X.stage(n, False, alt, over, '1040/740')
    few = [('Castle', 'complete', 'complete'), ('Horse1', 'missing', '1 missing'), ('Horse2', 'damaged', '1 damaged'), ('MiniFig05-08', 'untied', 'not on the set’s list')]
    blank = '<div class="x-stage" style="aspect-ratio:1040/740;font-size:14px;color:var(--tw-tile-ink)">Picture of the Siege Camp model</div>'
    cells = [
        ('Missing parts: Missing only', v('view-only-missing', 'The missing parts marked') + f'<div style="display:flex">{kinds("Missing")}</div>' + X.CREDIT, 'The list shows the missing lines and those not in the model.'),
        ('Missing parts: Damaged only', v('view-only-damaged', 'The damaged part marked') + f'<div style="display:flex">{kinds("Damaged")}</div>' + X.CREDIT, 'The list shows the damaged lines. A copy with one kind of gap gets no switch.'),
        ('Sections: the four states', v('view-sections-all', 'Sections coloured by state') + '<div>' + seclist(few, whole=False) + '</div>' + X.CREDIT, 'Made-up states. The word stands beside the mark, so colour is never alone.'),
        ('One part, from a gap', v('view-gap31', 'The model up to step 31, the arch in colour, the missing one as an outline', '<span class="x-chip" style="left:12px;top:12px;max-width:calc(100% - 24px);white-space:normal">Brick Arch 1 × 3 · 4 of 4 places</span>') + partbox('In steps 3 and 31. This copy lacks 1 in step 31.', '4 in the<br>model', X.LINES[1]) + X.CREDIT, 'If this copy lacks the part, it opens at the step where it is missing. If not, at the first step that uses it.'),
        ('Another model opened', blank + modelfield('', 'Siege Camp') + f'<div class="x-credit">{BY}</div>', 'The tabs, the missing parts and the steps are those of the chosen model. With one model the field is not there.'),
        ('One part, at a later step', v('view-place21', 'The model up to step 21, 7 corner panels in colour', '<span class="x-chip" style="left:12px;top:12px;max-width:calc(100% - 24px);white-space:normal">Panel 3 × 3 × 6 Corner Wall · 7 of 9 places</span>') + X.CREDIT, 'Each further place takes its colour at its step.'),
        ('Build until stuck, at any other step', JUMP, 'It stands under the step bar of a copy with gaps and jumps to the last step you can complete.'),
        ('A part missing in step 1', '<div class="y-box"><b>Step 1 already lacks parts.</b></div>' + X.prow(X.LINES[0], X.HATCHED % '2 missing', tail='<span style="flex-basis:100%">2 in loose stock · S-0002 · drawer 1</span>'), 'Made-up example. In place of the button. A complete copy, or no copy, gets neither.'),
        ('The part is not in the model', '<div class="y-box" style="display:flex;gap:12px;align-items:center"><span style="flex:1">This part is not in the model.</span><span class="btn sec x-btn">Show all</span></div>', 'The steps open at step 1, with nothing marked.'),
        ('Sections, colours off', secswitch(False) + '<div>' + seclist(SECT[:3], False) + '</div>', 'The view opens like this. The model keeps its own colours.'),
        ('Sections, without a copy', '<div>' + seclist([(n, '', '') for n, _, _ in SECT[:3]], False) + '</div>', 'Names only, no switch.'),
        ('A model without sections', head('Sections') + '<div style="font-size:14px">This model has no sections.</div>', 'No list and no switch.'),
    ]
    return X.sheet(phone, 'The full 3D view: more states', 'What the tabs gain, in their other states.', cells)


# ---- the share picture: a saved file, the same in light and dark -----------------------------------------------------
u = lambda n: f'calc({n} * 100cqw / 1080)'
MORE = [X.LINES[0], X.PANEL[:6] + (0, ' · 1 damaged')] + X.LINES[1:] + [('3010__0.jpg', 'Brick 1 × 4', 'Black', '3010', 15, 1, 0), ('2462__0.jpg', 'Brick Wedged 3 × 3 Facet', 'Black', '2462', 4, 1, 0), ('3004__0.jpg', 'Brick 1 × 2', 'Black', '3004', 9, 1, 0), ('3021__7.jpg', 'Plate 2 × 3', 'Light Gray', '3021', 9, 1, 0),
                  ('3020__7.jpg', 'Plate 2 × 4', 'Light Gray', '3020', 4, 1, 0), ('3035__7.jpg', 'Plate 4 × 8', 'Light Gray', '3035', 2, 1, 0), ('3460__7.jpg', 'Plate 1 × 8', 'Light Gray', '3460', 5, 1, 0), ('4460a__0.jpg', 'Brick Sloped 75° 2 × 1 × 3', 'Black', '4460a', 8, 1, 0)]


def share(square=True, lines=None, more=0, model=True, count='627 of 631 parts · 4 missing'):
    lines = X.LINES if lines is None else lines
    big = len(lines) <= 4
    p, f1, f2 = (92, 29, 25) if big else (52, 24, 21)
    def row(l):
        return (f'<div style="display:flex;gap:{u(14)};align-items:center;min-width:0"><div style="width:{u(p)};height:{u(p)};flex:none;background:#F0F1EE;display:flex;align-items:center;justify-content:center;font:400 {u(18)} var(--tw-font);color:#4A5150">Part</div>'
                f'<div style="flex:1;min-width:0"><div style="font:600 {u(f1)}/1.2 var(--tw-font);{"" if big else "white-space:nowrap;overflow:hidden;text-overflow:ellipsis"}">{l[1]}</div><div style="font:400 {u(f2)}/1.3 var(--tw-font)">{l[2]} · <span class="mono">{l[3]}</span> · <b style="font-weight:600">{l[5]} missing{l[7] if len(l) > 7 else ""}</b></div></div></div>')
    cells = ''.join(row(l) for l in lines)
    pict = (f'<img src="{X.shot("share-many" if more else "hero-missing" if square else "share-tall", False)}" alt="The model pale, the missing pieces in their colour" style="width:100%;height:100%;object-fit:contain">' if model
            else f'<span style="font:400 {u(26)} var(--tw-font);color:#4A5150">Set picture</span>')
    logo = B.LOCKUP_DARK.replace('<svg ', f'<svg role="img" aria-label="Brick Work" style="height:{u(46)};width:{u(round(46 * B.RATIO))};display:block;flex:none;margin-left:auto" ', 1)
    credit = f'<div style="flex-basis:100%;font:400 {u(20)}/1.35 var(--tw-font);color:#BAC1BD">Model: Stefan Frenz · CC BY 2.0 · LDraw Official Model Repository · parts: LDraw.org</div>' if model else ''
    rest = f'<div style="font:600 {u(23)} var(--tw-font);padding-top:{u(12)}">and {more} more lines</div>' if more else ''
    return (f'<div class="y-pic"><div style="aspect-ratio:1080/{1080 if square else 1350}"><div style="flex:1;min-height:0;display:flex;align-items:center;justify-content:center">{pict}</div>'
            f'<div style="padding:{u(22)} {u(36)} {u(26)};border-top:{u(3)} solid #1A1E1E"><div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:{u(18 if big else 10)} {u(28)}">{cells}</div>{rest}</div>'
            f'<div style="background:#1A1E1E;color:#E3E6E2;padding:{u(24)} {u(36)};display:flex;gap:{u(12)} {u(28)};align-items:center;flex-wrap:wrap"><div style="min-width:0"><div style="font:600 {u(36)}/1.2 var(--tw-font)">{X.SET}</div>'
            f'<div class="mono" style="font-size:{u(25)};margin-top:{u(5)}">{X.NO} · {count}</div></div>{logo}{credit}</div></div></div>')


def shares(phone):
    cells = [('Square, 1080 × 1080', share(), ''), ('Portrait, 1080 × 1350', share(False), ''),
             ('More than 12 lines', share(lines=MORE, more=3, count='614 of 631 parts · 16 missing · 1 damaged'), 'The 12 lines with the most missing, then the count of the rest. Made-up gaps.'),
             ('A set without a 3D model', share(model=False), 'The set’s usual picture and no model credit.')]
    return X.sheet(phone, 'The share picture', 'The saved file. Nothing personal is on it: no copy, storage place, price or note.', cells, cols=2)


def sharing(phone):
    tall_ = lambda verb: ('<div style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px;align-items:start">' + ''.join(
        f'<div style="display:flex;flex-direction:column;gap:10px">{share(sq)}<span class="btn sec" style="height:44px;padding:0 6px;font-size:14px">{verb} {n}</span></div>' for sq, n in ((True, 'square'), (False, 'portrait'))) + '</div>')
    win = lambda verb: (f'<div style="background:var(--tw-bg);border:1.5px solid var(--tw-text);border-radius:6px;padding:16px;display:flex;flex-direction:column;gap:14px;box-shadow:0 8px 24px rgba(26,30,30,.18)"><div style="display:flex;align-items:center"><div style="flex:1;font:600 18px var(--tw-font)">Share picture</div>'
                        f'<span class="x-ib" style="border-color:transparent;background:transparent" role="button" aria-label="Close">{ic("close", 20)}</span></div>{tall_(verb)}<div class="x-note">The picture shows the set and what is missing. No copy name, storage place, price or note is on it.</div></div>')
    hero = X.stage('hero', phone, f'3D model of {X.SET}, 4 missing pieces pale') + X.acts().replace('</div>', SHARE + '</div>') + X.CREDIT
    cells = [('On the set page, for a copy with gaps', hero, 'A complete copy, or no copy, gets no button.'), ('The window it opens', win('Save'), 'Both formats at once, each with its button.'),
             ('A set without a 3D model', X.catalogue() + f'<div class="x-acts">{SHARE}</div>', ''), ('Where the browser can share', win('Share'), 'Mostly phones: the button opens the phone’s own share list.')]
    return X.sheet(phone, 'Share picture', 'From the set page and from the Missing parts tab of the full 3D view.', cells, cols=2)


# ---- Show in the set: the Matchmaker and the part page ---------------------------------------------------------------
SHOWSET = f'<span class="x-a y-show" role="link">{ic("cube", 16)}Show in the set</span>'


def matchmaker(phone):
    keep = B.MATCH
    B.MATCH = [('6085-1', 'Copy 1', X.SET, 'set-6085-1.png', 3, 4, 'covers 3 of 4 missing')] + keep[1:]
    try:
        html = B.match_body(phone)
    finally:
        B.MATCH = keep
    mark = '<div style="display:flex;gap:14px;align-items:center;padding:12px 0;border-bottom:1px solid var(--tw-divider)">'
    assert html.count(mark) >= 2, 'b_frames.match_body changed: the copy rows are not found'
    first, second, *others = html.split(mark)
    second = second.replace('<span class="chev" style="', '<span class="chev" style="display:flex;transform:rotate(90deg);')
    def gap(l):
        n = l[5]
        return (f'<div class="y-m"><div>{B.pic(l[0] if X.XPICS else "part-" + l[0], 56, 3).replace("Part picture", "Part")}</div><div style="min-width:0"><div class="x-meta" style="margin:0 0 3px">{B.colour(l[2])}<span>{l[3]}</span></div><div class="x-nm">{l[1]}</div>{SHOWSET}</div>'
                f'<div style="display:flex;flex-direction:column;gap:8px"><div class="mono" style="font-size:13px">Needs {n} · have {l[6]}</div><label class="field">Transfer count<span class="input" style="width:110px;height:38px">{n}</span></label>'
                f'<div style="display:flex;gap:8px"><span class="btn sm">Give {n}</span><span class="btn sec sm">Take {n}</span></div></div></div>')
    opened = '<div style="border-bottom:1px solid var(--tw-divider)"><div style="display:flex;padding:0 0 10px"><span class="btn sec sm" role="link"' + (' style="height:44px"' if phone else '') + '>Open set 6085-1</span></div><div style="font-size:13px;color:var(--tw-text-muted);padding:0 0 12px">Matches · 2 · Give or take</div>' + ''.join(gap(l) for l in X.LINES[:2]) + '</div>'
    return first + mark.replace('border-bottom:1px solid var(--tw-divider)', '') + second + opened + ''.join(mark + o for o in others)


def partpage(phone):
    img, name, col, num = X.PANEL[:4]
    back = f'<div style="font:600 13px var(--tw-font);color:var(--tw-accent-text);display:flex;align-items:center;gap:4px">{ic("back", 16)}Parts</div>'
    hero = (f'<div style="display:flex;gap:20px;align-items:flex-end"><div style="width:{96 if phone else 160}px;flex:none">{B.pic(img if X.XPICS else "part-" + img, 96 if phone else 160, 6)}</div><div style="min-width:0"><div class="x-meta" style="margin:0 0 4px">{B.colour(col)}<span>{num} · Panels</span></div>'
            f'<h1 style="font:600 {24 if phone else 34}px/1.15 var(--tw-font);letter-spacing:-.015em">{name}</h1><span class="tag" style="margin-top:8px">×3</span></div></div>')
    def used(no, cp, nm, need, have, model):
        return (f'<div style="display:flex;gap:14px;align-items:center;flex-wrap:wrap;padding:10px 0;border-bottom:1px solid var(--tw-divider)"><div style="width:56px;flex:none">{B.pic("set-" + no, 56, 3).replace("Set picture", "Set")}</div><div style="flex:1;min-width:150px">'
                f'<div class="mono" style="font-size:12px;color:var(--tw-text-muted)">{no} · {cp}</div><div class="x-nm" style="font-size:15px">{nm}</div><div class="mono" style="font-size:12px;color:var(--tw-text-muted)">needs {need} · have {have}</div></div>{SHOWSET if model else ""}</div>')
    sets = ('<div>' + head('Used in sets') + used('6085-1', 'Copy 1', X.SET, 9, 9, True) + used('6085-1', 'Copy 2', X.SET, 9, 8, True) + used('10210-1', 'Copy 1', 'Imperial Flagship', 2, 2, False) + '</div>')
    match = B.card('Matching', '<div style="font:600 20px var(--tw-font)">Nothing to complete</div><div style="font-size:14px">No owned copy is missing available stock of this item.</div>')
    side = B.card('Info', '<div style="font-size:13px;color:var(--tw-text-2)">Not recorded: condition, price paid, date, place</div>') + B.card('Prices', '<div style="font-size:14px">€1.20 · used · 12 Oct</div>', 'Update price')
    if phone:
        return f'<div style="padding:12px 16px 0;display:flex;flex-direction:column;gap:16px">{back}{hero}{side}{match}{sets}</div>'
    return (f'<div style="padding:18px 32px 0;display:flex;flex-direction:column;gap:22px">{back}{hero}<div style="display:flex;gap:28px;align-items:flex-start"><div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:22px">{match}{sets}</div>'
            f'<div style="width:400px;flex:none;display:flex;flex-direction:column;gap:10px">{side}</div></div></div>')


X.FRAMES = [('109-set-3d-status', 'Collection', 'Sets', status, (1740, 2680), 1), ('110-set-3d-status-states', 'Collection', 'Sets', states, (1040, 2500), 1),
            ('111-3d-missing-switch', 'Collection', 'Sets', v_switch, (1050, 1300), 0), ('112-3d-build-until-stuck', 'Collection', 'Sets', v_stuck, (1270, 1760), 0),
            ('113-3d-sections', 'Collection', 'Sets', v_sections, (1090, 1560), 0), ('114-3d-model-picker', 'Collection', 'Sets', v_models, (1090, 1615), 0),
            ('115-3d-show-in-the-set', 'Collection', 'Sets', v_place, (1090, 1560), 0), ('116-3d-view-more-states', 'Collection', 'Sets', v_more, (2060, 4500), 1),
            ('117-share-picture', 'Collection', 'Sets', sharing, (1570, 2180), 1), ('118-share-picture-files', 'Collection', 'Sets', shares, (1900, 2100), 1),
            ('119-matchmaker-show-in-the-set', 'Workbench', 'Matchmaker', matchmaker, (1500, 1300), 1), ('120-part-show-in-the-set', 'Collection', 'Parts', partpage, (780, 1150), 1)]

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
