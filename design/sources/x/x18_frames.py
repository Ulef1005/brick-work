"""Using donors, group 3 of #14: parts from a donor in Matchmaker, Part Runner and Build Scout; lent parts in the part check; build state in
the head of the check and in Storage. Round 1.

    python3 x18_frames.py build [out]     write <out>/<NN-screen>/<theme>-<width>.html and .png (out: design/screens-b)
    python3 x18_frames.py check [out]     rebuild in memory and compare, as b_frames.py does
    python3 x18_frames.py narrow [out]    light at 320 and 375: nothing may run past the right edge

Built on x8_frames.py (the part check) and the b_frames.py helpers (Matchmaker, Part Runner, Build Scout, Storage). The sample goes on
from x17_frames.py: Fishing Cutter, Copy 1, is the donor with 169 parts available; the parts taken here are the ones lent in frame 195.

Frames: 201 Matchmaker with a donor line open; 202 the same after "Lend 4", with Undo; 203 Part Runner naming the donor and its storage;
204 its Found form, "Taken from"; 205 Build Scout, the sources open, copies off; 206 the result with donor and disassembled copies counted;
207 the part check of a donor with lent parts; 208 that check finished; 209 Storage with the build state on each copy; 210 other states.
"""
import importlib.util, pathlib, sys

_d = pathlib.Path(__file__).resolve().parent
_s = importlib.util.spec_from_file_location('x8_frames', _d / 'x8_frames.py')
D = importlib.util.module_from_spec(_s); _s.loader.exec_module(D)
S, X, B = D.S, D.X, D.B

DOTS = 'radial-gradient(circle,var(--tw-text) 0 1.1px,transparent 1.5px) 0 0/4px 4px'       # lent in a bar, as in x17_frames.py
CSS = '''
.g-from{border:1.5px solid var(--tw-text);border-radius:3px;padding:12px 14px;display:flex;flex-direction:column;gap:10px}
.g-from p,.g-p{font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.g-from b,.g-p b,.g-msg b{font-weight:600;color:var(--tw-text)}
.g-line{display:flex;gap:14px;padding:14px 0;border-top:1px solid var(--tw-divider)}
.g-act{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.g-act .btn{height:44px}
.g-msg{display:flex;align-items:center;gap:4px 14px;flex-wrap:wrap;padding:8px 14px;background:var(--tw-surface);box-shadow:inset 0 0 0 1.5px var(--tw-text);border-radius:3px;font:400 15px/21px var(--tw-font)}
.g-link{display:inline-flex;align-items:center;min-height:44px;font:600 15px var(--tw-font);color:var(--tw-accent-text)}
.g-tags{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.g-pop{position:absolute;left:0;top:66px;z-index:3;width:400px;box-sizing:border-box;padding:14px 16px 16px;background:var(--tw-surface);border:1.5px solid var(--tw-text);border-radius:3px}
.g-tick{display:flex;gap:12px;align-items:flex-start;padding:9px 0;font:600 15px/22px var(--tw-font);color:var(--tw-text)}
.g-tick small,.g-where small{display:block;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.g-tick>i{width:20px;height:20px;box-sizing:border-box;border:1.5px solid var(--tw-text);border-radius:3px;flex:none;margin-top:1px}
.g-tick>i.on{background:var(--tw-accent);border-color:var(--tw-accent)}
.g-where{list-style:none;margin:0;padding:0}
.g-where li{display:grid;grid-template-columns:40px minmax(0,1fr);gap:8px;padding:5px 0;font:400 14px/20px var(--tw-font);color:var(--tw-text)}
.g-where b{font-weight:600;text-align:right}
.g-dim{position:fixed;inset:0;z-index:50;background:rgba(11,13,16,.55);display:flex;align-items:center;justify-content:center}
.g-sheet{width:520px;max-height:100%;overflow:auto;box-sizing:border-box;background:var(--tw-bg);border-radius:3px;padding:22px;display:flex;flex-direction:column;gap:14px}
.g-sheet h2{font:600 22px/28px var(--tw-font)}
.g-sheet fieldset{border:0;margin:0;padding:0;min-width:0}
.g-sheet legend{font:600 15px/22px var(--tw-font);padding:0 0 4px}
.g-opt{display:flex;gap:12px;align-items:flex-start;padding:10px 0;border-top:1px solid var(--tw-divider);font:600 15px/22px var(--tw-font)}
.g-opt small{display:block;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.g-opt>i{width:20px;height:20px;border:1.5px solid var(--tw-text);border-radius:50%;flex:none;margin-top:1px;box-sizing:border-box}
.g-opt.on>i{border:6px solid var(--tw-accent)}
.g-foot{display:flex;gap:10px;justify-content:flex-end}
.g-foot .btn{height:48px}
@media(max-width:600px){.bartxt{white-space:normal;flex-wrap:wrap}.bartxt>*{flex:none}.field{max-width:100%}.g-pair{flex-wrap:wrap}.g-pop{position:static;width:100%;margin-top:6px}.g-dim{align-items:flex-end}.g-sheet{width:100%;border-radius:16px 16px 0 0;padding:20px 16px 28px}.g-foot .btn{flex:1}.g-act .step b,.g-act .step span{width:40px!important;min-width:40px!important}.g-act{gap:8px}.g-act .btn{padding-left:12px;padding-right:12px}}
'''
_XPAGE = D.page


def page(body, w, h):
    return _XPAGE(body, w, h).replace('</style>', CSS + '</style>', 1)


B.COL.update({'Reddish Brown': '#582A12', 'Blue': '#0055BF', 'Light Gray': '#9BA19D', 'Lime': '#BBE90B', 'Orange': '#FE8A18'})
DONOR, SHELF, CODE = 'Fishing Cutter · Copy 1', 'Shelf A2 – Town', 'S-0002'
DINER, CRANE = 'Highway Diner · Copy 1', 'Harbour Crane · Copy 1'
PLATE = ('part-3666.png', 'Plate 1 × 6', 'Reddish Brown', '3666')
SLOPE = ('part-3039.png', 'Brick Sloped 45° 2 × 2', 'Blue', '3039')
PLATE23 = ('part-3021.png', 'Plate 2 × 3', 'Light Gray', '3021')
PLATE14 = ('part-3710.png', 'Plate 1 × 4', 'Lime', '3710')
TILE = ('part-3070b.png', 'Tile 1 × 1 with Groove', 'Orange', '3070b')
ROUND = ('part-60474.png', 'Plate Round 4 × 4 with Pin Hole', 'Light Bluish Gray', '60474')
BRICK = ('part-3004.png', 'Brick 1 × 2', 'White', '3004')
TAG = lambda word, extra='': f'<span class="tag"{extra}>{word}</span>'                                        # noqa: E731


def once(text, old, new):
    assert text.count(old) == 1, (text.count(old), old)
    return text.replace(old, new)


def name_of(part):
    _, name, col, num = part
    return (f'<div style="font:600 15px/20px var(--tw-font)">{name}</div><div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:4px">{B.colour(col)}'
            f'<span class="mono" style="font-size:13px;color:var(--tw-text-2)">{num}</span></div>')


def step(n):
    return f'<div class="step" style="height:44px"><b style="width:44px">−</b><span style="min-width:44px;font:600 16px var(--tw-mono)">{n}</span><b style="width:44px">+</b></div>'


# ---- 201, 202: Matchmaker ----------------------------------------------------------------------------------------------
def donor_box(n, dest, donor=DONOR, available=None, shelf=SHELF):
    return (f'<div class="g-from"><p><b>{donor}</b> · donor, {n if available is None else available} available · {shelf}</p>'
            f'<p>Marks {n} part{"" if n == 1 else "s"} as lent to <b>{dest}</b>.</p><div class="g-act">{step(n)}<span class="btn">Lend {n}</span></div></div>')


def match_line(phone, part, need, have, act):
    return (f'<div class="g-line"><div style="width:{56 if phone else 72}px;flex:none">{B.pic(part[0], 56 if phone else 72, 4)}</div><div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:10px">'
            f'<div>{name_of(part)}</div><div class="mono" style="font-size:13px">needs {need} · {have}</div>{act}</div></div>')


def loose_act(n):
    return f'<div class="g-act">{step(n)}<span class="btn">Give {n}</span><span class="btn sec">Take {n}</span></div>'


def match_head(phone, no, copy, name, img, have, need, text, tag='', chev='down'):
    return (f'<div style="display:flex;gap:14px;align-items:center;padding:12px 0"><div style="width:{72 if phone else 96}px;flex:none">{B.pic(img, 54 if phone else 72, 4)}</div><div style="flex:1;min-width:0">'
            f'<div class="mono" style="font:600 {16 if phone else 18}px var(--tw-mono)">{no} <span style="font:400 12px var(--tw-mono);color:var(--tw-text-muted)">· {copy}</span></div>'
            f'<div style="font:500 14px var(--tw-font);margin-bottom:6px">{name}</div>{B.cover(have, need, text)}{tag}</div>'
            f'<span class="chev" style="color:var(--tw-text-muted);{"transform:rotate(90deg)" if chev == "down" else ""}">{B.ic("chev")}</span></div>')


def phone_h(phone):
    return ' style="height:44px"' if phone else ''


def match(phone, lent=False):
    msg = (f'<div class="g-msg" role="status"><span style="flex:1 1 240px"><b>4 × Plate 1 × 6 lent to {DINER}.</b> Taken from {DONOR}.</span><span class="g-link">Undo</span></div>' if lent else '')
    head = ('<div class="head"><div><div class="lbl">Workbench · Matchmaker</div><h1>2 copies can be advanced, 1 can become complete</h1>'
            '<p>Loose stock first, then donor copies</p></div></div>')
    if phone:
        head = head.replace('<h1>', '<h1 style="font:600 24px/1.2 var(--tw-font)">')
    tools = ('<div style="display:flex;gap:10px;align-items:center"><span class="input" style="flex:1;height:38px;color:var(--tw-text-muted)">Name, number or colour</span>'
             '<span class="btn sec sm">Filter</span><span class="btn sec sm">Sort</span></div>')
    done = '<div style="margin-top:6px"><span class="tag">Completes checked copy</span></div>'
    opens = f'<div style="display:flex;padding:0 0 10px"><span class="btn sec sm" role="link"{phone_h(phone)}>Open set 99105-1</span></div>'          # #1774, as in frame 119
    n, donors = (3, 2) if lent else (7, 6)
    lines = ('' if lent else match_line(phone, PLATE, 4, '0 loose · 4 in donors', donor_box(4, DINER)))
    lines += match_line(phone, SLOPE, 2, '0 loose · 2 in donors', donor_box(2, DINER)) + match_line(phone, BRICK, 1, '3 loose', loose_act(1))
    rows = (f'<div style="border-bottom:1px solid var(--tw-divider)">{match_head(phone, "99105-1", "Copy 1", "Highway Diner", "set-99105-1.png", n, n, f"covers {n} of {n} missing · {donors} from donors", done)}'
            f'<div style="padding-left:{0 if phone else 110}px">{opens}{lines}</div></div>'
            + f'<div style="border-bottom:1px solid var(--tw-divider)">{match_head(phone, "MOC", "Copy 1", "Harbour Crane", "set-moc.png", 4, 9, "covers 4 of 9 missing · 4 from donors", chev="right")}</div>')
    lst = f'<div class="group"><div class="tape">Completable first, then coverage<span class="mono">2 copies</span></div>{rows}</div>'
    return f'<div style="padding:{"14px 16px" if phone else "24px 32px"} 0;display:flex;flex-direction:column;gap:{14 if phone else 18}px;max-width:980px">{msg}{head}{tools}{lst}</div>'


# ---- 203, 204: Part Runner ----------------------------------------------------------------------------------------------
def strip(done, total):
    return ('<div style="display:flex;gap:1.5px">' + '<i style="flex:1;height:10px;background:var(--tw-accent)"></i>' * done + '<i style="flex:1;height:10px;background:var(--tw-text)"></i>'
            + '<i style="flex:1;height:10px;border:1px dashed var(--tw-text-muted)"></i>' * (total - done - 1) + '</div>')


def next_row(part, q, where):
    img, name, col, num = part
    return (f'<div style="display:flex;align-items:center;gap:12px;padding:9px 0;border-bottom:1px solid var(--tw-divider)"><div style="width:44px;flex:none">{B.pic(img, 44, 3)}</div>'
            f'<div style="flex:1;min-width:0"><div style="font:500 14px var(--tw-font)">{name}</div><div style="font-size:13px;line-height:18px;color:var(--tw-text-2)">{col} · <span class="mono">{num}</span> · {where}</div></div>'
            f'<span class="mono" style="font-weight:600">{q}×</span></div>')


def runner(phone):
    img, name, col, num = PLATE23
    donor = f'<div class="g-from" style="margin-top:10px;padding:10px 12px;gap:2px"><p>Take from <b>{DONOR}</b></p><p>donor, 3 available · {SHELF}</p></div>'
    card = (f'<div class="card" style="padding:10px">{B.pic(img, 210 if phone else 260, 14)}<div class="cnt" style="margin-top:10px"><div class="k"><div class="lbl" style="font-size:11px">Pick</div>'
            f'<div style="font:600 40px/40px var(--tw-mono)">3</div></div><div class="v" style="{B.colour_fill(B.COL[col])}"><div style="font:600 16px/20px var(--tw-font)">{name}</div>'
            f'<div style="display:flex;align-items:center;gap:8px;margin-top:6px"><span style="font:600 15px var(--tw-font)">{col}</span><span class="mono" style="margin-left:auto;font:600 16px var(--tw-mono)">{num}</span></div></div></div>'
            f'<div class="mono" style="font-size:12px;color:var(--tw-text-2);margin-top:8px">for Harbour Crane · copy 1 · 3 missing</div>{donor}</div>')
    top = (f'<div style="display:flex;align-items:center;gap:10px"><span class="lbl" style="color:var(--tw-text)">Part 3 / 12</span><span style="margin-left:auto;font:600 14px var(--tw-font);color:var(--tw-text-2)">Print list</span>'
           f'<span style="font:600 14px var(--tw-font);display:flex;gap:4px;align-items:center;color:var(--tw-text-2);margin-left:12px">{B.ic("close", 18)}Stop</span></div>')
    found = f'<div style="display:flex;flex-direction:column;gap:10px">{B.found_row(3, 17)}<span class="btn sec" style="width:100%;height:56px">Missing</span></div>'
    if phone:
        return f'<div style="padding:12px 16px 0;display:flex;flex-direction:column;gap:12px"><div class="lbl">Workbench · Part Runner · 2 sets</div>{top}{strip(2, 12)}{card}{found}</div>'
    rows = (next_row(PLATE14, 1, f'from {DONOR}, donor') + next_row(PLATE, 4, f'from {DONOR}, donor') + next_row(SLOPE, 2, f'from {DONOR}, donor'))
    tape = B.tape(CODE, SHELF, 3).replace(' sets</span>', ' parts next</span>')
    return ('<div style="padding:22px 32px 0;display:flex;flex-direction:column;gap:14px;max-width:1240px"><div class="head"><div><div class="lbl">Workbench · Part Runner</div><h1>Collecting for 2 sets</h1>'
            f'<p>Storage order: parts come in the order of your drawers.</p></div></div>{top}{strip(2, 12)}<div style="display:flex;gap:28px"><div style="width:480px;flex:none;display:flex;flex-direction:column;gap:12px">{card}{found}</div>'
            f'<div style="flex:1;min-width:0">{tape}{rows}</div></div></div>')


def opt(title, note='', on=False):
    return f'<div class="g-opt{" on" if on else ""}" role="radio" aria-checked="{"true" if on else "false"}"><i></i><span>{title}{f"<small>{note}</small>" if note else ""}</span></div>'


def found_form(phone):
    _, name, col, num = PLATE23
    sheet = (f'<div class="g-dim"><section class="g-sheet" role="dialog" aria-label="Found 3 × {name}"><div><h2>Found 3 × {name}</h2><p class="mono" style="font-size:13px;color:var(--tw-text-2);margin-top:2px">{num} · {col}</p></div>'
             f'<fieldset><legend>Taken from</legend>{opt(DONOR, f"Donor, 3 available · {SHELF}", True)}{opt("Not from a donor")}</fieldset>'
             f'<fieldset><legend>Goes to</legend>{opt("Add to set", "Harbour Crane · Copy 1 · 3 missing", True)}{opt("Add to loose parts")}{opt("Add to pick list only")}</fieldset>'
             f'<p class="g-p">Marks 3 parts as lent to <b>{CRANE}</b>.</p><div class="g-foot"><span class="btn sec">Close</span><span class="btn">Confirm</span></div></section></div>')
    return runner(phone) + sheet


# ---- 205, 206: Build Scout ---------------------------------------------------------------------------------------------------
FREE = 169 + 353                                             # Fishing Cutter before any lending, and Dragon Keep Gatehouse (354 found, 1 damaged)
APART = 258 + 181                                            # Highway Diner (259 found, 1 damaged) and Lunar Rover Garage (183 found, 2 damaged)
HOUSE = 'Lunar Rover Garage · Copy 1'
# number, name, meta, picture, loose, from donors, in disassembled copies, parts, figures, price
SCOUT = [('21028-1', 'New York City', 'Skylines · 2016 · 598 parts', 'set-21028-1.png', 412, 31, 22, 598, 'no figures', '€4.60 · 10 prices missing'),
         ('31120-1', 'Medieval Castle', 'Creator 3-in-1 · 2021 · 1,426 parts', 'set-31120-1.png', 503, 18, 40, 1426, '4 of 4 figures missing', '€39.10 · 29 prices missing'),
         ('8043-1', 'Motorized Excavator', 'Technic · 2010 · 1,123 parts', 'set-8043-1.png', 97, 0, 0, 1123, '1 of 1 figure missing', 'price missing'),
         ('10254-1', 'Winter Holiday Train', 'Creator · 2016 · 714 parts', 'set-10254-1.png', 30, 6, 9, 714, '5 of 5 figures missing', 'price missing')]


def tick(label, note='', on=False):
    box = '<i class="on"></i>' if on else '<i></i>'
    return f'<div class="g-tick" role="checkbox" aria-checked="{"true" if on else "false"}">{box}<span>{label}{f"<small>{note}</small>" if note else ""}</span></div>'


def sources_box():
    """"Parts from", open, as the page has it today; new is the group "Copies", both off at first."""
    lb = lambda t: f'<div class="lbl" style="margin-top:12px">{t}</div>'                                                                             # noqa: E731
    return (f'<div class="g-pop"><div style="font:600 15px/22px var(--tw-font)">Count the parts in</div>{tick("Loose stock", "not in a lot or storage")}{lb("Storages")}{tick("Parts drawer unit")}'
            f'{lb("Copies, counted on top")}{tick("Donor copies", f"2 copies · {FREE} parts available. Build it marks them as lent.")}'
            f'{tick("Disassembled copies", f"2 copies · {APART} parts. Only counted: Build it does not take from them.")}'
            '<p class="g-p" style="margin:2px 0 0 32px">1 more copy is not checked and does not count.</p>'
            f'<div style="border-top:1px solid var(--tw-divider);margin-top:12px;padding-top:4px">{tick("Count damaged parts too")}</div>'
            '<p class="g-p" style="margin:6px 0 12px">With no loose stock or storage chosen, all loose stock counts.</p><span class="btn sm">Apply</span></div>')


def scout(phone, on=True):
    """on: donor and disassembled copies are counted; else today's result with "Parts from" open."""
    head = ('<div class="head"><div><div class="lbl">Workbench · Build Scout</div><h1>Build Scout</h1><p>Which sets can you build, or nearly build, from the parts you hold</p></div></div>')
    if phone:
        head = once(head, '<h1>', '<h1 style="font:600 26px/1.2 var(--tw-font)">')
    source = 'All loose stock + copies' if on else 'All loose stock'
    field = lambda k, v, w: f'<label class="field" style="width:{w}px">{k}<span class="input" style="height:38px">{v}</span></label>'                 # noqa: E731
    first = f'<div style="position:relative">{field("Parts from", source, 220)}{"" if on else sources_box()}</div>'
    filt = ('<div style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end">' + first + ''.join(field(k, v, w) for k, v, w in
            [('Min', '0 %', 90), ('Max missing', 'any', 110), ('Theme', 'All', 150), ('Years', 'any – any', 130), ('Size', 'any – any', 130), ('Sort', '% available', 140)]) + '<span class="btn sec sm">Apply</span></div>')

    def res(no, name, meta, img, loose, donor, apart, need, figs, price, chosen):
        have = loose + (donor + apart if on else 0)
        st = 'background:var(--tw-accent-soft);box-shadow:inset 3px 0 0 var(--tw-accent);' if chosen else ''
        more = [f'{donor} from donors'] * bool(on and donor) + [f'{apart} in disassembled copies'] * bool(on and apart)
        text = f'<span>{have:,} of {need:,} · {have / need * 100:.0f} %</span>'
        extra = f'<div style="font:400 13px/18px var(--tw-font);color:var(--tw-text-2);margin-top:2px">{" · ".join(more)}</div>' if more else ''
        return (f'<div style="display:flex;gap:14px;align-items:center;padding:12px 10px;border-bottom:1px solid var(--tw-divider);{st}"><div style="width:{64 if phone else 84}px;flex:none">{B.pic(img, 50 if phone else 64, 4)}</div>'
                f'<div style="flex:1;min-width:0"><div style="display:flex;gap:10px;align-items:baseline"><span class="mono" style="font:600 16px var(--tw-mono)">{no}</span><span style="font:600 14px var(--tw-font)">{name}</span></div>'
                f'<div style="font-size:12.5px;color:var(--tw-text-2);margin:2px 0 6px">{meta}</div>{B.cover(have, need, text)}{extra}</div>'
                + ('' if phone else f'<div style="text-align:right;font-size:12.5px;color:var(--tw-text-2);width:230px"><div style="font:600 13px var(--tw-font);color:var(--tw-text)">{need - have:,} parts missing · {figs}</div><div class="mono" style="margin-top:2px">{price}</div></div>') + '</div>')
    today = {'21028-1': '€6.10 · 12 prices missing', '31120-1': '€41.20 · 31 prices missing'}
    rows = ''.join(res(*(s if on else s[:-1] + (today.get(s[0], s[-1]),)), chosen=not i and not phone) for i, s in enumerate(SCOUT))
    counted = f'1,042 loose, {FREE} donor and {APART} disassembled pieces' if on else '1,042 loose pieces'
    summary = f'<p style="font-size:13px;color:var(--tw-text-2)">4 of 7 sets · {counted} counted · figures shown separately · swaps listed in the set, never in the %</p>'
    if phone:
        tools = f'<div><span class="btn sec sm">Filters · 7</span></div>'
        if not on:
            tools += f'<div>{field("Parts from", source, 358)}{sources_box()}</div>'
        return f'<div style="padding:14px 16px 0;display:flex;flex-direction:column;gap:12px">{head}{tools}{(panel(True) + rows) if on else rows}</div>'
    return (f'<div style="padding:22px 32px 0;display:flex;flex-direction:column;gap:14px">{head}{filt}{summary}<div style="display:flex;gap:24px"><div style="flex:1;min-width:0">{rows}</div>{panel(False) if on else B.scout_body(False)[B.scout_body(False).index(PANEL):-len("</div></div>")]}</div></div>')


PANEL = '<div class="card" style="width:400px;'


def panel(phone):
    """The chosen set with both sources on: what is loose, what a donor lends, and what must be parted out first."""
    loose, donor, apart, need = SCOUT[0][4:8]
    have = loose + donor + apart
    lines = [('part-3009.png', 'Brick 1 × 6', 'Light Bluish Gray', '3009', 14), ('part-3010.png', 'Brick 1 × 4', 'Dark Bluish Gray', '3010', 12), ('part-87619.png', 'Slope 45° 2 × 2', 'White', '87619', 11)]
    lr = ''.join(f'<div style="display:flex;gap:12px;align-items:center;padding:8px 0;border-bottom:1px solid var(--tw-divider)"><div style="width:44px;flex:none">{B.pic(i, 44, 3)}</div><div style="flex:1;min-width:0"><div style="font:500 14px var(--tw-font)">{n}</div>'
                 f'<div style="font-size:12px;color:var(--tw-text-2)">{c} · <span class="mono">{num}</span></div></div><span class="mono" style="font:600 13px var(--tw-mono)">{q} missing</span></div>' for i, n, c, num, q in lines)
    where = lambda n, t, note='': f'<li><b class="mono">{n}</b><span>{t}{f"<small>{note}</small>" if note else ""}</span></li>'                        # noqa: E731
    return ((f'<div class="card" style="padding:16px;display:flex;flex-direction:column;gap:12px">' if phone else PANEL + 'flex:none;padding:16px;display:flex;flex-direction:column;gap:12px;align-self:flex-start">')
            + '<div class="lbl">Selected</div><div><span class="mono" style="font:600 18px var(--tw-mono)">21028-1</span> '
            f'<span style="font:600 16px var(--tw-font)">New York City</span><div style="font-size:13px;color:var(--tw-text-2)">Skylines · 2016 · 598 parts</div></div><div class="lbl" style="color:var(--tw-text-2)">Parts you hold</div>'
            f'{B.cover(have, need, f"{have} of {need} · {need - have} missing in 17 lines")}<ul class="g-where">{where(loose, "loose")}{where(donor, f"in {DONOR}", "Donor: Build it marks them as lent")}'
            f'{where(apart, f"in {HOUSE}", "Disassembled: part it out first, then Build it can take them")}</ul>'
            + ('' if phone else f'<div>{lr}<div style="font-size:13px;color:var(--tw-accent-text);padding-top:8px">+ 14 more lines · Show all</div></div><div class="mono" style="font-size:12.5px;color:var(--tw-text-2)">≈ €4.60 · 10 prices missing</div>')
            + f'<p class="g-p">Build it moves {loose} parts out of loose stock and marks {donor} parts of {DONOR} as lent to the new copy. The copy starts with {loose + donor} of {need} parts; the {apart} in {HOUSE} stay there. You can undo it in one step.</p>'
            '<span class="btn" style="height:52px">Build it · make a copy</span><div class="g-pair" style="display:flex;gap:10px"><span class="btn sec sm" style="flex:1">Add to wishlist</span><span class="btn sec sm" style="flex:1">Missing parts · XML</span></div></div>')


# ---- 207, 208: the part check of a donor ----------------------------------------------------------------------------------
LENT = [(PLATE, 4, 'Highway Diner'), (SLOPE, 2, 'Highway Diner'), (PLATE23, 3, 'Harbour Crane'), (PLATE14, 1, 'Harbour Crane'), (TILE, 1, 'loose stock'), (ROUND, 1, 'a deleted copy')]
AWAY = sum(n for _, n, _ in LENT)
PARTS, GONE = 174, 2
ASK = PARTS - AWAY                      # 162 parts are asked for
LINES = 54 - 1                          # Plate 2 × 3 is lent in full, so it gets no step


def check_head(phone, tag):
    h = S.head(f'<div class="g-tags">{tag}{TAG("Parted out")}</div>', phone)
    h = once(h, '6085-1 · Copy 2 of 2', '99102-1 · Copy 1 of 2')
    return once(h, S.SET, 'Fishing Cutter')


def check_stat(phone, big, facts, saved=''):
    return (f'<div style="border-top:1.5px solid var(--tw-rule);padding-top:12px;display:flex;align-items:flex-end;gap:12px 22px;flex-wrap:wrap"><div><div class="lbl">Checked</div><div style="font:600 {36 if phone else 44}px/1 var(--tw-mono);letter-spacing:-.03em">{big}'
            f'<span style="color:var(--tw-text-muted);font-size:22px"> of {ASK} parts</span></div></div><div style="display:flex;gap:4px 16px;font:500 14px/20px var(--tw-font);color:var(--tw-text-2);padding-bottom:4px;flex-wrap:wrap">'
            + ''.join(f'<span>{f}</span>' for f in facts) + '</div>' + (f'<div style="margin-left:auto;font-size:13px;color:var(--tw-text-muted);padding-bottom:4px">{saved}</div>' if saved and not phone else '') + '</div>')


def cells(found, missing, total):
    one = 'height:12px;flex:1 1 12px;max-width:20px;border-radius:2px;box-sizing:border-box;'
    return ('<div style="display:flex;gap:3px;flex-wrap:wrap">' + f'<i style="{one}background:var(--tw-accent)"></i>' * found + f'<i style="{one}background:{B.HATCH};border:1px solid var(--tw-text)"></i>' * missing
            + f'<i style="{one}border:1px dashed var(--tw-text-2)"></i>' * (total - found - missing) + '</div>')


def check(phone):
    c = D.card(phone, None, n=33, part=PLATE, need=4, where='Plates', total=LINES, split='8 in the set · 4 lent to Highway Diner · Copy 1')
    c = once(c, f'Plates · step 33 of {LINES}', f'Part 33 of {LINES}')
    st = check_stat(phone, 118, ('31 lines found', '1 missing', f'{LINES - 32} to check', f'<b style="font-weight:600;color:var(--tw-text)">{AWAY} parts lent, not asked</b>'), 'Saved 14:20 · resume any time')
    grid = f'<div><div class="lbl" style="margin-bottom:6px">One cell per part line · {LINES} lines</div>{cells(31, 1, LINES)}</div>'
    if phone:
        return S.wrap(phone, check_head(phone, '<span class="tag dash">Check in progress</span>'), st, grid, c)
    side = ('<div style="flex:1;min-width:0"><div style="display:flex;justify-content:space-between"><span class="lbl">Checked so far</span><span style="font-size:12px;color:var(--tw-text-muted)">newest first</span></div>'
            '<div class="lbl" style="margin-top:16px;color:var(--tw-text-2)">Missing · larger, so the count stays editable</div>' + once(S.miss_card('part-3005.png', 'Brick 1 × 1', 'Red', '3005', '', 6, 5), 'need 6 in ', 'need 6')
            + '<div class="lbl" style="margin-top:16px;color:var(--tw-text-2)">Found</div>' + plain_row(SLOPE, '2 of 2', '4 in the set · 2 lent') + plain_row(('part-3010.png', 'Brick 1 × 4', 'White', '3010'), '12 of 12') + '</div>')
    return S.wrap(phone, check_head(phone, '<span class="tag dash">Check in progress</span>'), st, grid, f'<div style="display:flex;gap:28px">{c}{side}</div>')


def plain_row(part, right, note=''):
    img, name, col, num = part
    return (f'<div style="display:flex;align-items:center;gap:12px;padding:8px 0;border-bottom:1px solid var(--tw-divider)"><div style="width:44px;flex:none">{B.pic(img, 44, 3)}</div><div style="flex:1;min-width:0"><div style="font:500 14px/20px var(--tw-font)">{name}</div>'
            f'<div style="font-size:13px;line-height:18px;color:var(--tw-text-2)">{col} · <span class="mono">{num}</span>{f" · {note}" if note else ""}</div></div><span class="mono" style="font-size:13px;font-weight:600;white-space:nowrap">{right}</span></div>')


def check_end(phone):
    st = check_stat(phone, ASK, (f'{ASK - GONE} found, 3 of them damaged', f'{GONE} missing', f'<a style="font-weight:600;color:var(--tw-accent-text)">{AWAY} lent ›</a>'))
    miss = plain_row(('part-3005.png', 'Brick 1 × 1', 'Red', '3005'), '1 of 6 missing') + plain_row(('part-3024.png', 'Plate 1 × 1', 'White', '3024'), '1 of 9 missing')
    dam = ''.join(plain_row(p, f'1 of {n} damaged') for p, n in ((('part-3008.png', 'Brick 1 × 8', 'White', '3008'), 4), (('part-3622.png', 'Brick 1 × 3', 'Red', '3622'), 6), (('part-2431.png', 'Tile 1 × 4', 'Black', '2431'), 2)))
    lent = ''.join(plain_row(p, f'{n} lent', f'to {dest}') for p, n, dest in LENT)
    lb = lambda t, top=0: f'<div class="lbl" style="color:var(--tw-text);margin-top:{top}px">{t}</div>'                                                    # noqa: E731
    left = f'<div>{lb(f"Missing · {GONE} parts")}{miss}{lb("Damaged · 3 parts", 18)}{dam}</div>'
    right = f'<div>{lb(f"Lent · {AWAY} parts")}{lent}<span class="g-link">Show lent parts in the copy ›</span></div>'
    acts = '<div class="g-act"><span class="btn">Order missing parts</span><span class="btn sec">Back to the set</span></div>'
    return S.wrap(phone, check_head(phone, '<span class="tag dash">Check finished</span>'), st, acts,
                  f'<div style="display:grid;grid-template-columns:{"minmax(0,1fr)" if phone else "minmax(0,1fr) minmax(0,1fr)"};gap:28px;align-items:start">{left}{right}</div>')


# ---- 209: Storage ---------------------------------------------------------------------------------------------------------
# number, name, meta, price, [(found, lent, missing, total, text, state)]
TILES = [('99102-1', 'Fishing Cutter', 'Harbour · 2012', '€17.41', [(160, 12, 2, 174, '12 lent · 2 missing · 3 damaged', 'Parted out'), (0, 0, 0, 174, '', 'Disassembled')]),
         ('99105-1', 'Highway Diner', 'Roads · 2016', '€34.46', [(266, 0, 0, 266, '1 damaged', 'Disassembled')]),
         ('99117-1', 'Night Express', 'Night Express · 2013', '€58.43', [(437, 0, 14, 451, '14 missing · 1 figure missing · 3 damaged', 'Built')])]


def store_tile(phone, no, name, meta, price, copies):
    out = ''
    for i, (found, lent, missing, total, text, state) in enumerate(copies):
        tag = f'#{i + 1} ' if len(copies) > 1 else ''
        if not found:
            out += B.bar(0, 0, total, tag)
        else:
            seg = lambda n, st: f'<i style="width:{n / total * 100:.2f}%;{st}"></i>' if n else ''                                                       # noqa: E731
            out += (f'<div class="bar">{seg(found, "background:var(--tw-accent)")}{seg(lent, f"background:{DOTS};box-shadow:inset 0 0 0 1px var(--tw-text)")}{seg(missing, f"background:{B.HATCH};box-shadow:inset 0 0 0 1px var(--tw-text)")}</div>'
                    f'<div class="bartxt" style="display:block;white-space:normal;line-height:17px">{tag}{found}/{total} · {text}</div>')
        out += f'<div style="margin:2px 0 8px">{TAG(tag + state)}</div>'
    return (f'<div class="stile" style="{"" if phone else "width:236px;"}min-width:0">{B.pic("set-" + no + ".png", 96)}<div class="num"><span>{no}</span><span style="font:500 12px var(--tw-mono);color:var(--tw-text-2)">{price}</span></div><div class="nm">{name}</div>'
            f'<div class="meta">{meta}{f" · {len(copies)} copies" if len(copies) > 1 else ""}</div>{out}</div>')


def storage(phone):
    tiles = ''.join(store_tile(phone, *t) for t in TILES)
    btn = '<span class="btn sec sm">Print label</span><span class="btn sec sm">Edit</span><span class="btn sec sm">Select</span>'
    if phone:
        return (f'<div style="padding:14px 16px 0;display:flex;flex-direction:column;gap:12px"><span class="g-link" style="min-height:0">‹ Storage</span><h1 style="font:600 26px/1.2 var(--tw-font)">{SHELF}</h1>{B.tape(CODE, SHELF, 3)}'
                f'<div style="font-size:14px;color:var(--tw-text-2)">Shelf · 3 sets · 4 copies · 0 figures · 0 part lots</div><div style="display:flex;gap:8px;flex-wrap:wrap">{btn}</div><div style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px 12px">{tiles}</div></div>')
    base = B.storage_body(False)
    a, b = base.index('<div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:12px"><div class="tape">'), base.rindex('</div></div></div>')
    detail = (f'<div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:12px">{B.tape(CODE, SHELF, 3)}<div style="display:flex;gap:10px;align-items:center;font-size:13px;color:var(--tw-text-2)">Shelf · 3 sets · 4 copies · 0 figures · 0 part lots'
              f'<span style="margin-left:auto;display:flex;gap:8px">{btn}</span></div><div style="display:flex;gap:16px;align-items:flex-start">{tiles}</div>')
    return base[:a] + detail + base[b:]


# ---- 210: other states ------------------------------------------------------------------------------------------------------
def states(phone):
    refused = '<p role="alert" style="font:600 14px/20px var(--tw-font);color:var(--tw-text)">Not lent: only 2 of these parts are left in Fishing Cutter · Copy 1.</p>'
    more = donor_box(2, DINER) + refused
    both = (f'<div class="mono" style="font-size:13px">needs 4 · 1 loose · 6 in donors</div>{loose_act(1)}' + donor_box(3, DINER, available=6))
    two = ('<fieldset style="border:0;padding:0;margin:0"><legend style="font:600 15px/22px var(--tw-font)">Taken from</legend>' + opt(DONOR, f'Donor, 3 available · {SHELF}', True)
           + opt('Dragon Keep Gatehouse · Copy 1', 'Donor, 2 available · Shelf A1 – Castle') + opt('Not from a donor') + '</fieldset>')
    loose = f'<div>{opt("Add to loose parts", on=True)}<p class="g-p" style="margin-top:8px">Marks 3 parts as lent to <b>loose stock</b>.</p></div>'
    msg = lambda b, rest='': f'<div class="g-msg"><span style="flex:1 1 200px"><b>{b}</b>{rest}</span><span class="g-link">Undo</span></div>'              # noqa: E731
    cells_ = [('Matchmaker: loose stock covers a part of it', f'<div style="display:flex;flex-direction:column;gap:10px">{both}</div>', 'Loose stock first; the donor covers only the rest.'),
              ('Matchmaker: the part is gone meanwhile', more, 'Someone took 2 of the 4 in the meantime. Nothing is saved, and the count drops to what is left.'),
              ('Matchmaker: two donors cover one line', f'<div style="display:flex;flex-direction:column;gap:10px"><div class="mono" style="font-size:13px">needs 4 · 0 loose · 5 in donors</div>{donor_box(3, DINER)}{donor_box(1, DINER, "Dragon Keep Gatehouse · Copy 1", 2, "Shelf A1 – Castle")}</div>', 'One box per donor, each with its own count. The donor that covers the most comes first.'),
              ('Matchmaker: no donor has the part', '<div class="mono" style="font-size:13px">needs 4 · 2 loose</div>', 'As today. "in donors" shows only when there is a donor with the part.'),
              ('Part Runner: two donors have the part', two, 'The donor that covers the most comes first.'),
              ('Part Runner: loose stock has the part', '<div class="g-from" style="padding:10px 12px;gap:2px"><p>Take from <b>loose stock</b></p><p>3 loose · Parts drawer unit</p></div>', 'The Found form then opens with "Not from a donor" chosen.'),
              ('Part Runner: into loose stock', loose, 'The sentence follows the choice under "Goes to". With "Add to pick list only" or "Not from a donor" it is gone.'),
              ('Part Runner: saved', msg('3 × Plate 2 × 3 added to Harbour Crane.', f' Lent by {DONOR}.'), ''),
              ('Build Scout: no such copies', '<div class="lbl">Copies</div><p class="g-p">No donor or disassembled copies yet.</p>', 'A copy that is not checked yet does not count. If there is one, the line "1 more copy is not checked and does not count." stands here too.'),
              ('Build Scout: built', msg('New York City, Copy 1 is made.', f' 412 parts from loose stock, 31 lent by {DONOR}.'), ''),
              ('Check: all parts of a line are lent', plain_row(PLATE23, '3 lent', 'to Harbour Crane'), 'No step in the check. It shows in the list at the end.')]
    return X.sheet(phone, 'Using donors: other states', 'Sample data. The grey line under each state explains it and is not in the app.', cells_)


G = 'Workbench'
FRAMES = [('201-matchmaker-donors', G, 'Matchmaker', lambda p: match(p), (1290, 1476), 1), ('202-matchmaker-lent', G, 'Matchmaker', lambda p: match(p, True), (1130, 1276), 1),
          ('203-part-runner-donor', G, 'Part Runner', runner, (960, 844), 1), ('204-part-runner-found', G, 'Part Runner', found_form, (960, 844), 1),
          ('205-build-scout-sources', G, 'Build Scout', lambda p: scout(p, False), (1000, 1100), 1), ('206-build-scout-copies', G, 'Build Scout', scout, (1180, 1250), 1), ('207-check-lent', G, 'Set Inspector', check, (1080, 1120), 1),
          ('208-check-lent-done', G, 'Set Inspector', check_end, (900, 1330), 1), ('209-storage-build-state', G, 'Storage', storage, (900, 1150), 1),
          ('210-using-donors-states', G, 'Matchmaker', states, (1300, 2800), 1)]
X.FRAMES, X.page = FRAMES, page

if __name__ == '__main__':
    X.__doc__ = __doc__
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
