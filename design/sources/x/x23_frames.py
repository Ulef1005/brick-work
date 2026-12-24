"""Custom sets (#13): a MOC, own or published, with its parts list and instructions.

    python3 x23_frames.py build|check

The steps, cards and preview rows are those of the import frames (../n/n2_frames.py, frames 34 to 47); the boxes that fold are those of the set
page (x9_frames.py, frame 157). "Harbour Lighthouse", its designer and all numbers are made up.

Ulf's decisions in #13: own and published MOCs; the parts list comes from a file, no fetch by number (22.11.); a custom set takes part everywhere a
set does; its value is the sum of its parts; its instructions never leave the server; a new version shows what changed first.

Frames: 226 details; 227 the parts list's preview; 228 instructions; 229 the custom set's page; 230 a new version; 231 the other states.
"""
import importlib.util, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent


def _load(name, folder=HERE):
    sys.path.insert(0, str(folder))
    s = importlib.util.spec_from_file_location(name, folder / f'{name}.py')
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m


P = _load('x13_frames')
N2 = _load('n2_frames', HERE.parent / 'n')
M, X, B, ic, N = P.M, P.X, P.B, P.ic, N2.N
X.CSS += N.NCSS + '''
.k-wrap{display:flex;flex-direction:column;gap:16px;max-width:1112px;padding:22px 32px 0}
.k-wrap .field{max-width:none}.k-opt{font-weight:400;color:var(--tw-text-2)}
.k-two{display:grid;grid-template-columns:1fr 1fr;gap:16px;align-items:start}
.k-p{margin:0;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.k-err{margin:0;padding:12px 14px;border-radius:var(--tw-r-1);box-shadow:inset 0 0 0 1.5px var(--tw-text);font:400 15px/22px var(--tw-font);color:var(--tw-text)}
.k-photo{display:grid;place-items:center;aspect-ratio:4/3;background:#fff;color:#4b5252;border:1px solid var(--tw-divider);font:400 14px/20px var(--tw-font);text-align:center;padding:12px}
.k-wrap .btn,.k-wrap .input,.k-wrap .select{min-height:44px;box-sizing:border-box}
@media(max-width:600px){.k-wrap{padding:14px 16px 0}.k-two{grid-template-columns:1fr}}
'''
NAME, NO, BY = 'Harbour Lighthouse', 'MOC-12345', 'Kim Sample'
STEPS = ['Details', 'Parts list', 'Instructions']
tag, btn, card, foot = N.tag, N.btn, N2.card, N.foot
wrap = lambda body: f'<div class="k-wrap">{body}</div>'
p = lambda t: f'<p class="k-p">{t}</p>'


def field(label, value='', hint='', opt=False, sel=False):
    o = ' <span class="k-opt">(optional)</span>' if opt else ''
    return (f'<div class="field" style="display:flex;flex-direction:column;gap:4px"><span>{label}{o}</span><div class="{"select" if sel else "input"}">{value}</div>'
            + (p(hint) if hint else '') + '</div>')


def head(title, sub, ph, back='Add', lbl='Manage · Add'):
    h1 = ' style="font:600 26px/32px var(--tw-font)"' if ph else ''
    return (f'<div style="font:600 13px var(--tw-font);color:var(--tw-accent-text);display:flex;align-items:center;gap:4px;min-height:24px">{ic("back", 16)}{back}</div>'
            f'<div class="head"><div style="flex:1;min-width:0"><div class="lbl">{lbl}</div><h1{h1}>{title}</h1><p>{sub}</p></div></div>')


def details(ph, kind='Published'):
    kinds = N.seg(kind, ['My own design', 'Published'])
    left = card('The model', f'<div class="field"><span>Kind</span>{kinds}</div>' + field('Name', NAME)
                + field('Number', NO, 'MOC- and the number at Rebrickable. A design of your own gets the next BW- number.')
                + field('Designer', BY, opt=True) + field('Link to its page', 'https://example.org/lighthouse', opt=True)
                + field('Licence or terms', 'For personal use', opt=True))
    right = card('Photo <span class="k-opt">(optional)</span>', '<div class="k-photo">No photo yet</div><div><span class="btn sec">Choose photo</span></div>' + p('A photo of the model. It stays on your own server.'))
    return wrap(head('Custom set', 'Add a MOC: your own design or a published one. Nothing is saved before the last step.', ph) + N2.steps_n(STEPS, 'Details', ph)
                + f'<div class="k-two">{left}{right}</div>' + foot(btn('Cancel', 'sec'), btn('Next: parts list')))


LINES = [('Brick 1 × 2', 'White', '3004', 96), ('Brick, Round 2 × 2', 'Red', '3941', 64), ('Plate 2 × 4', 'White', '3020', 48), ('Slope 45 2 × 1', 'Dark Bluish Gray', '3040', 40)]
OPEN = [('x-lamp-1.dat', 'colour 14', 2), ('3004p99.dat', 'colour 15', 4)]
HEX = {'White': ('#ffffff', '#1a1e1e'), 'Red': ('#c91a09', '#ffffff'), 'Dark Bluish Gray': ('#6c6e68', '#ffffff'), 'Black': ('#05131d', '#ffffff')}


def chip(c):
    bg, fg = HEX[c]
    return f'<span style="display:inline-block;padding:1px 6px;border-radius:2px;background:{bg};color:{fg};box-shadow:inset 0 0 0 1px rgba(0,0,0,.25);font:500 13px/18px var(--tw-font)">{c}</span>'


def line(name, col, num, n, right=None):
    return (f'<div class="nrow"><div class="ptile">Part</div><div class="id"><b>{name}</b><span style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">{chip(col)}<span class="mono">{num}</span></span></div>'
            f'<span class="mono" style="font-size:14px">{right or f"{n} ×"}</span></div>')


GUESS = [('3004old', 'Brick 1 × 2', 'Red', '3004', 2), ('3040a', 'Slope 45 2 × 1', 'White', '3040', 2)]


def guess(raw, name, col, num, n):
    acts = '<div style="display:flex;gap:10px;flex-wrap:wrap;padding:0 0 12px"><span class="btn sec">Confirm</span><span class="btn sec">Not this part</span></div>'
    return f'<p class="k-p" style="padding-top:8px">In the file: <span class="mono">{raw}</span></p>{line(name, col, num, n)}{acts}'


def preview(ph):
    file = card('The file', '<div class="input" style="justify-content:space-between"><span class="mono">lighthouse.csv</span><span style="font-weight:600;color:var(--tw-accent-text)">Change</span></div>'
                + N.kv([('Format', 'Rebrickable CSV'), ('Lines', '212'), ('Parts', '1,438')]))
    un = card('Not matched · 6 lines · 9 parts', p('The catalogue does not know these. They are kept under Unresolved items and do not count until you match them. Nothing is guessed.')
              + ''.join(f'<div class="nrow"><div class="id"><b class="mono">{a}</b><span>{b}</span></div><span class="mono" style="font-size:14px">{n} ×</span></div>' for a, b, n in OPEN)
              + '<div class="k-p">and 4 more lines</div>')
    chk = card('Check these · 3 lines · 5 parts', p('The number in the file is not in the catalogue, but a similar part is. Lines you do not confirm are kept with the ones that were not matched.')
               + ''.join(guess(*g) for g in GUESS) + '<div class="k-p">and 1 more line</div><div><span class="btn sec">Confirm all 3 lines</span></div>')
    ok = card('Matched · 203 lines · 1,424 parts', ''.join(line(*l) for l in LINES) + '<div><span class="btn sec">Show all 203 lines</span></div>' + p('You can change quantities and lines later on the set’s page.'))
    return wrap(head('Custom set', f'{NAME} · {NO}', ph) + N2.steps_n(STEPS, 'Parts list', ph) + f'<div class="k-two"><div style="display:flex;flex-direction:column;gap:16px">{file}{chk}</div><div style="display:flex;flex-direction:column;gap:16px">{ok}{un}</div></div>'
                + foot(btn('‹ Back', 'sec'), btn('Next: instructions')))


PRIVATE = 'The PDF stays on your own server. It is never part of an export, a sync or the demo. Keep your own copy of the file.'


def pdf(ph):
    body = card('Building instructions <span class="k-opt">(optional)</span>', N.kv([('lighthouse-steps.pdf', '18.2 MB')]) + '<div style="display:flex;gap:10px;flex-wrap:wrap"><span class="btn sec">Add another PDF</span><span class="btn sec">Remove</span></div>' + p(PRIVATE))
    done = card('What is added', N.kv([('Custom set', f'{NAME} · {NO}'), ('Parts list', '206 lines · 1,429 parts'), ('Not matched', '6 lines · 9 parts'), ('Copies', '1 owned')]) + p('One Undo takes everything back.'))
    return wrap(head('Custom set', f'{NAME} · {NO}', ph) + N2.steps_n(STEPS, 'Instructions', ph) + f'<div class="k-two">{body}{done}</div>' + foot(btn('‹ Back', 'sec'), btn('Add custom set')))


def setpage(ph):
    back = f'<div style="font:600 13px var(--tw-font);color:var(--tw-accent-text);display:flex;align-items:center;gap:4px">{ic("back", 16)}Sets</div>'
    size = '26px/32px' if ph else '32px/38px'
    facts = (f'<div style="display:flex;flex-direction:column;gap:8px"><div class="mono" style="font-size:13px;color:var(--tw-text-2)">{NO} · 2026</div><h1 style="font:600 {size} var(--tw-font);margin:0">{NAME}</h1>'
             f'<div style="display:flex;gap:8px;flex-wrap:wrap">{tag("MOC")}{tag("Not checked", "dash")}</div>'
             f'<p class="k-p">Designed by {BY} · <span style="color:var(--tw-accent-text);font-weight:600">Page of the design</span> · For personal use</p></div>')
    status = M.fold('Not checked yet', '0/1,429', '<div class="bar" style="height:8px;border:1px dashed var(--tw-text)"></div><div class="mono" style="font-size:13px;color:var(--tw-text-2);margin:6px 0 12px">0 of 1,429 parts checked</div>'
                    '<div style="display:flex;gap:10px;flex-wrap:wrap"><span class="btn">Check parts</span><span class="btn sec">Edit parts</span></div>', True, flat=True)
    tabs = '<div class="stabs" style="overflow:hidden"><span class="on">Parts <span class="mono" style="font-size:12px">1,429</span></span><span>Instructions</span></div>'
    consists = M.fold('Consists of', '1,429 parts', tabs + ''.join(line(*l) for l in LINES) + '<div style="padding-top:12px"><span class="btn sec">Show all 206 lines</span></div>'
                      + '<p class="k-p" style="padding-top:12px">6 more lines are not matched and do not count. <span style="color:var(--tw-accent-text);font-weight:600">Unresolved items</span></p>', True, flat=True)
    value = M.fold('Value', '€182.40', N.kv([('Sum of its parts', '€182.40'), ('Prices for', '94 % of its parts')]) + p('A custom set has no set price.'), True)
    instr = M.fold('Instructions', '1 PDF', N.kv([('lighthouse-steps.pdf', '18.2 MB')]) + '<div style="display:flex;gap:10px"><span class="btn sec">Open</span><span class="btn sec">Add PDF</span></div>' + p(PRIVATE), True)
    lst = M.fold('Part list', '206 lines', p('From lighthouse.csv, 24 Dec 2026.') + '<div><span class="btn sec">Import a new version</span></div>', True)
    photo = '<div class="k-photo">Your photo</div>'
    left = f'{facts}<div>{status}{consists}</div>'; right = f'{value}{instr}{lst}'
    if ph:
        return wrap(f'{back}{photo}{left}{right}')
    return f'<div class="k-wrap" style="max-width:none">{back}<div style="display:grid;grid-template-columns:minmax(0,7fr) minmax(0,5fr);gap:32px;align-items:start"><div style="display:flex;flex-direction:column;gap:16px">{left}</div><div style="display:flex;flex-direction:column;gap:12px">{photo}{right}</div></div></div>'


def version(ph):
    info = '<div class="ninfo"><b>lighthouse-v2.csv</b> · 214 lines · 1,446 parts. Nothing has been changed yet.</div>'
    row = lambda a, c, num, r, t: line(a, c, num, 0, r).replace('</span></div>', '</span></div>', 1)
    add = card('New · 5 lines', row('Plate 2 × 4', 'Black', '3020', '6 ×', '') + row('Brick 1 × 2', 'Black', '3004', '4 ×', '') + p('and 3 more lines'))
    chg = card('Different quantity · 4 lines', row('Brick 1 × 2', 'White', '3004', '96 → 102', '') + row('Slope 45 2 × 1', 'Dark Bluish Gray', '3040', '40 → 38', '') + p('and 2 more lines'))
    gone = card('No longer in it · 3 lines', row('Brick, Round 2 × 2', 'Black', '3941', '8 ×', '') + p('and 2 more lines'))
    keep = card('What happens to your copy', p('Copy 1 keeps its check marks on the 199 lines that stay the same. The 9 new and different lines need a check again. The parts it no longer needs, from the 3 lines that go and from lines with a smaller quantity, move to your loose stock; 2 of them were never checked.'))
    return wrap(head('New version', f'{NAME} · {NO}. What the new parts list would change.', ph, back=NAME, lbl='Collection · Sets') + info
                + f'<div class="k-two"><div style="display:flex;flex-direction:column;gap:16px">{add}{gone}</div><div style="display:flex;flex-direction:column;gap:16px">{chg}{keep}</div></div>'
                + p('One Undo brings the old parts list back.') + foot(btn('Cancel', 'sec'), btn('Replace parts list')))


def states(ph):
    err = lambda label, value, text: field(label, value) + f'<p class="k-err" role="alert" style="margin-top:8px">{text}</p>'
    f = lambda name, text: err('File', f'<span class="mono">{name}</span>', text)
    go = lambda t, s: (f'<div style="display:flex;align-items:center;justify-content:space-between;gap:16px;min-height:56px;padding:8px 0;border-top:1px solid var(--tw-divider);border-bottom:1px solid var(--tw-divider)">'
                       f'<span style="font:600 15px/20px var(--tw-font)">{t}<small style="display:block;margin-top:2px;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)">{s}</small></span>{ic("chev", 18)}</div>')
    row = lambda n, name, t, m: f'<div class="nrow"><div class="ptile">Photo</div><div class="id"><b>{name}</b><span><span class="mono">{n}</span> · {m}</span></div>{t}</div>'
    cells = [
        ('Add: the way in', go('Not in the catalogue? Add a custom set', 'A MOC, your own design or a published one, with its parts list'), 'Under the four ways of Add: Search, Paste, File and Photo.'),
        ('In a list with sets', row(NO, NAME, tag('MOC'), '1,429 parts') + row('BW-1', 'Market Square', tag('MOC'), '612 parts'), 'The same tag in Sets, Wishlist, Matchmaker, Part Runner and Build Scout.'),
        ('My own design', f'<div class="field"><span>Kind</span>{N.seg("My own design", ["My own design", "Published"])}</div>' + field('Name', 'Market Square') + field('Number', 'BW-1', 'The next free number.'), 'Designer, link and licence stay, all optional.'),
        ('Number of a catalogue set', err('Number', '7286-1', '<b>7286-1 is a set in the catalogue.</b> Use a number that starts with MOC- or BW-.'), ''),
        ('Number taken', err('Number', NO, f'<b>You already have {NO}, {NAME}.</b> To change its parts list, import a new version there.'), ''),
        ('Before a file is chosen', '<div class="field" style="display:flex;flex-direction:column;gap:8px"><span>File</span><div><span class="btn sec">Choose file</span></div>' + p('BrickLink XML, Rebrickable CSV, LDraw (.ldr, .mpd) or BrickLink Studio (.io).') + '</div>' + '<div style="padding-top:12px"><span class="btn sec">Skip, add parts later</span></div>', ''),
        ('Locked Studio file', f('tower-2021.io', '<b>This file is locked.</b> Save it again in a current Studio or export it as LDraw.'), 'The app’s own sentence.'),
        ('Nothing in it can be read', f('notes.csv', '<b>No parts were found in this file.</b> Nothing was added.'), ''),
        ('No line matched', f('parts.csv', '<b>None of the 38 lines is in the catalogue.</b> You can still add the set; the lines are kept under Unresolved items.'), ''),
        ('New version, nothing changed', f('lighthouse.csv', f'<b>This is the parts list {NAME} already has.</b> Nothing was changed.'), ''),
        ('New version, several copies', p('Your 2 copies keep their check marks on the 199 lines that stay the same. The 9 new and different lines need a check again. The parts they no longer need, from the 3 lines that go and from lines with a smaller quantity, move to your loose stock; 5 of them were never checked.'), 'In place of the text for one copy.'),
        ('New version, no copy', p('You have no copy of this set. Only the parts list changes.'), 'For a set on the wishlist.'),
        ('New version, parts are lent', '<p class="k-err" role="alert"><b>Parts of Copy 1 are lent.</b> Return them first, then import the new version.</p>', 'Replace parts list is off until they are back.'),
        ('New version, holds lent parts', '<p class="k-err" role="alert"><b>Copy 1 holds parts lent by a donor.</b> Return them first, then import the new version.</p>', 'Replace parts list is off until they are back.'),
        ('Undo is no longer possible', f'<p class="k-err" role="alert">{"<b>The new version cannot be undone any more.</b> Parts that moved to your loose stock have been used since."}</p>', 'Only when moved parts were used. Nothing is changed.'),
        ('Without a parts list', p('This custom set has no parts list yet.') + '<div style="padding-top:12px"><span class="btn sec">Import a parts list</span></div>', 'On its page, in place of the parts.'),
        ('Just added', f'<div class="card" role="status" style="padding:12px 14px;display:flex;align-items:center;gap:12px"><span style="flex:1;font:400 15px/22px var(--tw-font)">{NAME} was added.</span><span class="x-a" style="font-weight:600;min-height:44px;display:flex;align-items:center">Undo</span></div>', 'On the new set’s page.'),
    ]
    return X.sheet(ph, 'Custom sets: the other states', 'While adding, in lists and on the page.', cells, cols=2)


A, C = ('Manage', 'Add'), ('Collection', 'Sets')
FRAMES = [('226-custom-set-details', *A, details, (1080, 1560), 1), ('227-custom-set-parts', *A, preview, (1180, 2360), 1), ('228-custom-set-instructions', *A, pdf, (900, 1160), 1),
          ('229-custom-set-page', *C, setpage, (1160, 2020), 1), ('230-custom-set-new-version', *C, version, (1020, 1600), 1), ('231-custom-set-states', *C, states, (2080, 3740), 1)]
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
