"""Models of a set from the user's own files (#1554): the entry in "Other models of this set", adding a file, and what can go wrong.

    python3 x22_frames.py build|check

Built on x13_frames.py (the set page with a copy, frame 166) and the sheet of x16_frames.py. "Watchtower", its builder and all
numbers are made up; the pictures show the castle's main model.

Frames: 222 the list with an own model and the button; 223 the sheet, choose a file; 224 the sheet once the file is read;
225 the other states.
"""
import importlib.util, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent


def _load(name):
    s = importlib.util.spec_from_file_location(name, HERE / f'{name}.py')
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m


P, H = _load('x13_frames'), _load('x16_frames')
M, X, B, ic = P.M, P.X, P.B, P.ic
W2 = M.W2
X.CSS += ''.join(l for l in H.CSS.splitlines(True) if l.startswith(('.s-dim', '.s-sheet', '.s-x', '.s-foot'))) + '''
.o-own{display:flex;align-items:center;gap:8px;border-bottom:1px solid var(--tw-divider)}
.o-own .y-row{flex:1;min-width:0;border-bottom:0}
.o-own .btn{flex:none}
.o-name{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px}
.o-sheet .field{display:flex;flex-direction:column;gap:4px;max-width:none}
.o-sheet .input,.o-sheet .btn{min-height:44px;box-sizing:border-box}
.o-p{margin:0;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.o-p b{font-weight:600;color:var(--tw-text)}
.o-err{margin:0;padding:12px 14px;border-radius:var(--tw-r-1);box-shadow:inset 0 0 0 1.5px var(--tw-text);font:400 15px/22px var(--tw-font);color:var(--tw-text)}
.o-err b{font-weight:600}
.o-facts{display:grid;grid-template-columns:auto 1fr;gap:6px 16px;margin:0;padding:12px 0;border-top:1px solid var(--tw-divider);border-bottom:1px solid var(--tw-divider);font:400 14px/20px var(--tw-font)}
.o-facts dt{color:var(--tw-text-2)}.o-facts dd{margin:0;font-weight:600}
.o-sheet .s-foot .btn{flex:1;justify-content:center}
@media(max-width:600px){.s-dim{align-items:flex-end}.s-sheet{height:auto;max-height:92%;border-radius:16px 16px 0 0;padding:20px 16px 32px}}
'''
SETLINE = f'{X.NO} · {X.SET}'
FILE = 'watchtower.io'
ADD = f'<div style="padding-top:12px"><span class="btn sec">{ic("plus", 16) if "plus" in getattr(B, "ICONS", {}) else ""}Add a model from a file</span></div>'


def own(name='Watchtower', result='4 parts missing', credit='Model: Kim Sample · CC BY 4.0', note='', link=True):
    more = f'<div class="y-s">{note}</div>' if note else ''
    return (f'<div class="o-own"><div class="y-row" role="link"><div><div class="y-t o-name">{name}<span class="tag">My file</span></div><div class="y-r"><span>{result}</span></div>{more}'
            f'<div class="y-c">{credit}</div></div>{ic("chev", 18)}</div><span class="btn sec sm" role="button" aria-label="Edit {name}" style="min-height:44px">Edit</span></div>')


def with_own(fn, body=None):
    was, opened, key = M.others_body, M.START_OPEN, M.KEY['others']
    M.others_body = lambda: (was() + own() if body is None else body) + ADD
    M.START_OPEN, M.KEY['others'] = opened | {'others'}, '3 models'
    try:
        return fn()
    finally:
        M.others_body, M.START_OPEN, M.KEY['others'] = was, opened, key


def setpage(phone):
    return with_own(lambda: P.page_a(phone))


def field(label, value='', hint='', opt=False):
    o = ' <span style="font-weight:400;color:var(--tw-text-2)">(optional)</span>' if opt else ''
    return (f'<div class="field"><span>{label}{o}</span><div class="input">{value}</div>' + (f'<p class="o-p">{hint}</p>' if hint else '') + '</div>')


def sheet(title, body, foot, sub=SETLINE):
    return (f'<section class="s-sheet o-sheet" role="dialog" aria-modal="true" aria-label="{title}"><header><div><h2>{title}</h2><p class="s-sub">{sub}</p></div>'
            f'<button type="button" class="s-x" aria-label="Close">{H.CROSS}</button></header>{body}<div class="s-foot">{foot}</div></section>')


def file_row(name='', size=''):
    if not name:
        return ('<div class="field"><span>File</span><div style="display:flex;align-items:center;gap:12px"><span class="btn sec">Choose file</span><span class="o-p">No file chosen</span></div>'
                '<p class="o-p">LDraw (.ldr, .mpd) or BrickLink Studio (.io), up to 5 MB.</p></div>')
    return (f'<div class="field"><span>File</span><div style="display:flex;align-items:center;gap:12px"><span class="mono" style="flex:1;min-width:0;overflow-wrap:anywhere;font-size:14px">{name} · {size}</span>'
            '<span class="btn sec">Change</span></div></div>')


CANCEL = '<span class="btn sec">Cancel</span>'
GO = '<span class="btn">Add model</span>'
GO_OFF = '<span class="btn" aria-disabled="true" style="background:transparent;color:var(--tw-text-muted);box-shadow:inset 0 0 0 1.5px var(--tw-divider-strong)">Add model</span>'
choose = lambda: sheet('Add a model from a file', '<p class="o-p">Another model you can build from this set. Brick Work shows it in 3D with its building steps and compares its parts with your copy.</p>'
                       + file_row() + '<p class="o-p">The file stays on your own server.</p>', CANCEL + GO_OFF)
FACTS = ('<dl class="o-facts"><dt>Pieces</dt><dd>214</dd><dt>Building steps</dt><dd>23</dd><dt>Matched</dt><dd>212 of 214</dd></dl>'
         '<p class="o-p">The comparison with your copy follows when the 3D model is ready.</p>')
read = lambda: sheet('Add a model from a file', file_row(FILE, '312 KB') + FACTS + field('Name', 'Watchtower') + field('Builder', 'Kim Sample', 'From the file.', True)
                     + field('Licence', 'CC BY 4.0', 'From the file.', True) + field('Link to where you found it', 'https://example.org/watchtower', '', True), CANCEL + GO)
edit = lambda: sheet('Edit model', field('Name', 'Watchtower') + field('Builder', 'Kim Sample', '', True) + field('Licence', '', '', True) + field('Link to where you found it', 'https://example.org/watchtower', '', True)
                     + '<div><span class="btn sec">Remove model</span></div>', CANCEL + '<span class="btn">Save</span>')


def over(part):
    def fn(phone):
        return setpage(phone) + f'<div class="s-dim">{part()}</div>'
    return fn


def states(phone):
    err = lambda t: f'<div class="field" style="max-width:none;display:flex;flex-direction:column;gap:8px">{t}</div>'
    e = lambda name, size, text: err(file_row(name, size) + f'<p class="o-err" role="alert">{text}</p>')
    msg = lambda t, a: f'<div class="card" role="status" style="padding:12px 14px;display:flex;align-items:center;gap:12px"><span style="flex:1;font:400 15px/22px var(--tw-font)">{t}</span><span class="x-a" role="button" style="font-weight:600;min-height:44px;display:flex;align-items:center">{a}</span></div>'
    cells = [
        ('Locked Studio file', e('tower-2021.io', '1.1 MB', '<b>This file is locked.</b> Save it again in a current Studio or export it as LDraw.'), 'The app’s own sentence (io_file.py). Brick Work never works around the password.'),
        ('Another kind of file', e('tower.pdf', '4.0 MB', '<b>This is not a model file.</b> Choose an .ldr, .mpd or .io file.'), ''),
        ('Too large', e('city.mpd', '9.4 MB', '<b>This file is larger than 5 MB.</b> Choose a smaller one.'), ''),
        ('Nothing in it can be read', e('tower.ldr', '2 KB', '<b>No parts were found in this file.</b> Nothing was added.'), ''),
        ('Already here', e(FILE, '312 KB', '<b>This file is already on this set as “Watchtower”.</b> Nothing was added.'), 'The same file on the same set.'),
        ('Just added', own(result='The 3D model is being prepared.', credit='Model: Kim Sample · CC BY 4.0'), 'The parts check follows when the model is ready.'),
        ('3D models are not set up', sheet('Add a model from a file', '<p class="o-p">3D models cannot be shown yet: the LDraw parts library is not on this server. Setting up downloads about 17 MB.</p>'
         '<div><span class="btn sec">Set up 3D models</span></div><p class="o-p">After that you can add your file.</p>', CANCEL + GO_OFF), 'The app’s own hint and button. Without the library a file cannot be read, so nothing could be checked.'),
        ('The file names no builder and has no steps', own(result='Every part is there', credit='Model: builder not stated', note='This file has no building steps.'), 'No licence line when the file has none.'),
        ('Edit', edit(), 'Opens from Edit in the list.'),
        ('Removed', msg('Watchtower was removed.', 'Undo'), 'No question before: Undo brings the file and its details back.'),
        ('A set without other models', ADD.replace('padding-top:12px', ''), 'Under the heading “Other models of this set”. The file stays there. It never becomes the set’s large 3D view, because it can be a different build.'),
    ]
    return X.sheet(phone, 'Models from my files: the other states', 'In the sheet and in the list on the set page.', cells, cols=2)


G = ('Collection', 'Sets')
FRAMES = [('222-own-model-list', *G, setpage, (1680, 3480), 1), ('223-own-model-choose', *G, over(choose), (900, 844), 1), ('224-own-model-read', *G, over(read), (900, 844), 1),
          ('225-own-model-states', *G, states, (2080, 3300), 1)]
X.FRAMES = FRAMES


def sources(widths=None):
    out = {}
    for folder, g, sub, fn, hs, shell in FRAMES:
        for phone, w in (widths or ((False, 1440), (True, 390))):
            h = hs[1 if phone else 0] + (400 if w < 390 and hs[1] > 844 else 0)
            out[f'{folder}/light-{w}.html'] = (X.page((B.phone_shell if phone else B.desk_shell)(g, sub, fn(phone)), w, h), w, h)
    return out


if __name__ == '__main__':
    X.__doc__ = __doc__; X.sources = sources
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
