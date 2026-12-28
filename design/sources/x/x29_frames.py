"""Milestones 2 and 3 of 1.4.0: builds of Back of the Box Builds (#1343), bulk edit (#58), a part by its element id (#546).

    python3 x29_frames.py build|check

241 to 243 stand on x22_frames.py (the set page with other models), 244 to 246 and 248 on the shipped Sets list of x16_frames.py,
247 is a sheet of states. The builds and their builders are made up; the logo is the site's own (not-mit/NOTICE.md), on the app's
white picture tile, so one file serves light and dark.
"""
import base64, importlib.util, pathlib, re, sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def _load(name):
    s = importlib.util.spec_from_file_location(name, HERE / f'{name}.py')
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m


O, S = _load('x22_frames'), _load('x16_frames')
X, M, B, ic = O.X, O.M, O.B, O.ic
LOGO = 'data:image/png;base64,' + base64.b64encode((ROOT / 'static' / 'brickwork' / 'backoftheboxbuilds.png').read_bytes()).decode()
OUT = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" style="vertical-align:-1px"><path d="M14 4h6v6M20 4l-9 9M18 14v6H4V6h6"/></svg>'

CSS = '''
.q-band{display:flex;flex-wrap:wrap;align-items:center;gap:12px 16px;padding:20px 0 14px;border-bottom:1px solid var(--tw-divider)}
.q-logo{flex:none;display:inline-grid;place-items:center;padding:8px 14px;border-radius:var(--tw-r-1);background:#fff;box-shadow:inset 0 0 0 1px var(--tw-divider-strong)}
.q-logo img{display:block;width:195px;height:60px}
.q-band p{flex:1 1 240px;margin:0;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.q-band b{display:block;font:600 16px/22px var(--tw-font);color:var(--tw-text)}
.q-row{display:flex;align-items:center;gap:12px;padding:12px 0;border-bottom:1px solid var(--tw-divider)}
.q-row>div{flex:1;min-width:0}
.q-row .btn{flex:none;min-height:44px}
.q-n{font:600 15px/20px var(--tw-font);color:var(--tw-text)}
.q-r{font:600 14px/20px var(--tw-font);color:var(--tw-text)}
.q-r.dim{font-weight:400;color:var(--tw-text-2)}
.q-c{font:400 13px/20px var(--tw-font);color:var(--tw-text-2)}
.q-a{font-weight:600;color:var(--tw-accent-text);text-decoration:none;white-space:nowrap}
.q-bar{position:sticky;bottom:24px;z-index:2;display:flex;flex-wrap:wrap;align-items:center;gap:10px 12px;padding:14px 16px;background:var(--tw-surface);box-shadow:inset 0 0 0 1.5px var(--tw-text);border-radius:var(--tw-r-1)}
.q-bar .q-count{font:500 15px/20px var(--tw-mono),monospace;color:var(--tw-text)}
.q-bar .q-sp{flex:1}.q-acts{display:flex;gap:8px}
.q-bar .q-a,.q-line .q-a{display:inline-flex;align-items:center;min-height:44px;font:600 15px/20px var(--tw-font)}
.q-line{display:flex;flex-wrap:wrap;align-items:center;gap:0 14px;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.q-f{padding:12px 0;border-top:1px solid var(--tw-divider)}
.q-fs{display:grid}.q-fs .q-f:last-child{border-bottom:1px solid var(--tw-divider)}
.q-fh{display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:32px;font:600 16px/22px var(--tw-font);color:var(--tw-text)}
.q-fh.off{font-weight:400}
.q-sw{flex:none;position:relative;width:44px;height:26px;border-radius:13px;box-shadow:inset 0 0 0 1.5px var(--tw-text)}
.q-sw:after{content:"";position:absolute;top:5px;left:5px;width:16px;height:16px;border-radius:50%;background:var(--tw-text)}
.q-sw.on{background:var(--tw-accent);box-shadow:none}.q-sw.on:after{left:23px;background:var(--tw-on-accent)}
.q-in{display:flex;align-items:center;justify-content:space-between;min-height:44px;margin-top:8px;padding:0 12px;border-radius:var(--tw-r-1);box-shadow:inset 0 0 0 1px var(--tw-text-muted);background:var(--tw-field);font:400 16px/22px var(--tw-font);color:var(--tw-text)}
.q-seg{display:flex;margin-top:8px;border-radius:var(--tw-r-1);box-shadow:inset 0 0 0 1.5px var(--tw-text);overflow:hidden}
.q-seg span{flex:1;display:grid;place-items:center;min-height:44px;font:600 14px/18px var(--tw-font);color:var(--tw-text)}
.q-seg .on{background:var(--tw-text);color:var(--tw-bg)}
.q-pre{margin:8px 0 0;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.q-chip{display:inline-flex;align-items:center;gap:8px;min-height:32px;padding:0 10px;border-radius:var(--tw-r-1);box-shadow:inset 0 0 0 1.5px var(--tw-text);font:600 14px/18px var(--tw-font)}
.q-jump{position:fixed;inset:0;z-index:90;background:rgba(26,30,30,.45);display:flex;justify-content:center;align-items:flex-start;padding-top:72px}
.q-jump>div{width:640px;box-sizing:border-box;padding:20px;border-radius:var(--tw-r-2);background:var(--tw-bg);color:var(--tw-text)}
.q-jf{display:flex;align-items:center;gap:12px}
.q-jf .q-in{flex:1;justify-content:flex-start;gap:10px;margin:0;outline:2px solid var(--tw-focus-color);outline-offset:2px}
.q-jr{display:grid;grid-template-columns:56px 1fr;gap:4px 12px;margin-top:10px;padding:14px 0;border-top:1.5px solid var(--tw-rule);border-bottom:1px solid var(--tw-divider)}
.q-jp{grid-row:span 2;display:grid;place-items:center;width:56px;height:56px;border-radius:var(--tw-r-1);background:#fff;font:400 11px/13px var(--tw-font);text-align:center;color:#1a1e1e}
.q-jo{grid-column:1/-1;margin-top:8px;padding:10px 12px;background:var(--tw-accent-soft);box-shadow:inset 3px 0 0 var(--tw-accent);font:600 14px/20px var(--tw-font)}
.q-jo small{display:block;font:400 13px/18px var(--tw-font);color:var(--tw-text-2)}
@media(max-width:600px){.q-acts{flex-basis:100%}.q-acts .s-btn{flex:1}.q-band p{flex-basis:100%}.q-row.wrap{flex-wrap:wrap}.q-bar{bottom:76px}
 .q-jump{padding:0}.q-jump>div{width:100%;height:100%;border-radius:0;padding:12px 16px}}
'''
X.CSS += CSS + ''.join(l for l in S.CSS.splitlines(True) if l.startswith('.s-note'))
S.CSS += CSS

# --- #1343 ------------------------------------------------------------------------------------------------------------------------
SITE = 'Back of the Box Builds'
page_link = f'<a class="q-a" href="#">Its page on {SITE} {OUT}</a>'
logo = f'<a class="q-logo" href="#"><img src="{LOGO}" alt="{SITE}, opens the site"></a>'
band = (f'<div class="q-band">{logo}<p><b>In partnership with {SITE}</b>More models for this set, designed by fans and shown with the site’s permission.</p></div>')


def build(name, line, button='', by='Kim Sample', dim=True, link=page_link):
    act = f'<span class="btn sec sm" role="button">{button}</span>' if button else ''
    return (f'<div class="q-row"><div><div class="q-n">{name}</div><div class="q-r{" dim" if dim else ""}">{line}</div>'
            f'<div class="q-c">Built by {by}<br>{link}</div></div>{act}</div>')


BUILDS = (build('River Gate', '4 parts missing', 'Open in 3D', dim=False) + build('Siege Cart', '3D model with building steps', 'Load in 3D', 'Alex Example')
          + build('Drawbridge Inn', 'Instructions on its page', '', 'Robin Muster')
          + '<div class="q-line"><a class="q-a" href="#">+ 2 more builds</a></div>')


def setpage(phone):
    was, opened, key = M.others_body, M.START_OPEN, M.KEY['others']
    M.others_body = lambda: was() + O.ADD + band + BUILDS
    M.START_OPEN, M.KEY['others'] = opened | {'others'}, '2 models · 5 builds'
    try:
        return O.P.page_a(phone)
    finally:
        M.others_body, M.START_OPEN, M.KEY['others'] = was, opened, key


ask = O.sheet('Load this build in 3D?', f'<div>{logo}</div><p class="o-p"><b>Siege Cart</b>, built by Alex Example. {page_link}</p>'
              '<p class="o-p">Brick Work downloads the Studio file from the site to your own server, makes the 3D model with its steps and compares the parts with your copy.</p>'
              f'<p class="o-p">{SITE} allows this with credit to the builder and the site, and as long as nobody makes money with it.</p>'
              '<p class="o-p">The site sees your server’s address and which build you load, nothing else.</p>', O.CANCEL + '<span class="btn">Load in 3D</span>')


def load_sheet(phone):
    return setpage(phone) + f'<div class="s-dim">{ask}</div>'


def site_states(phone):
    cells = [
        ('Being loaded', build('Siege Cart', 'The 3D model is being prepared.'), 'The comparison with the copy follows when the model is ready.'),
        ('Loaded, every part there', build('Siege Cart', 'Every part is there', 'Open in 3D', dim=False), 'The link to its page stays after loading.'),
        ('Locked Studio file', build('Drawbridge Inn', 'The Studio file is locked. The instructions are on its page.'), 'Never opened around its password; no Load button.'),
        ('A PDF only', build('Drawbridge Inn', 'Instructions on its page'), 'The PDF opens through the page, never as a direct file.'),
        ('No instructions yet', build('Bell Tower', 'No instructions yet', link=f'{page_link}<br><a class="q-a" href="#">Submit instructions there {OUT}</a>'), 'Leads to the site’s own form.'),
        ('The site does not answer', build('Siege Cart', f'{SITE} did not answer. Nothing was loaded.', 'Try again'), ''),
        ('The file is gone', build('Siege Cart', 'The file is no longer on the site.'), ''),
        ('No builds for this set', '<div class="q-c">The logo and its line are not shown.</div>', ''),
    ]
    return X.sheet(phone, f'Builds of {SITE}: the other states', 'Rows under “Other models of this set”.', cells, cols=2)


# --- #58 --------------------------------------------------------------------------------------------------------------------------
BAR = r'<div class="bc-selection-bar" data-bc-selection-bar="" hidden="">.*?Delete selected</button></div>'


def bar(w):
    b = lambda t, v='': f'<button type="button" class="s-btn{v}">{t}</button>'                            # noqa: E731
    more = b('More') if w == 390 else b('New lot') + b('Archive') + b('Delete')
    return ('<div class="q-bar"><span class="q-count">4 copies selected</span><a class="q-a" href="#">Select page</a><span class="q-sp"></span>'
            f'<span class="q-acts">{b("Edit", " v")}{more}{b("Cancel")}</span></div>')


def select(w):
    html = S.select(w, states={})
    html = S.swap_re(html, BAR.replace(' hidden=""', ''), bar(w))
    return html


def fld(name, on=False, body=''):
    return f'<div class="q-f"><div class="q-fh{"" if on else " off"}"><span>{name}</span><span class="q-sw{" on" if on else ""}" role="switch" aria-checked="{"true" if on else "false"}" aria-label="Change {name}"></span></div>{body}</div>'


drop = lambda v: f'<div class="q-in"><span>{v}</span>{S.CHEVRON}</div>'
seg = lambda on: '<div class="q-seg">' + ''.join(f'<span class="{"on" if i == on else ""}">{i}</span>' for i in ('Add', 'Remove', 'Replace')) + '</div>'
pre = lambda t: f'<p class="q-pre">{t}</p>'
FIELDS = (fld('Storage') + fld('Condition', True, drop('Used') + pre('Changes 3 copies. 1 is Used already.')) + fld('Completeness') + fld('Build state')
          + fld('Tags', True, seg('Add') + '<div style="margin-top:10px"><span class="q-chip">Vintage ×</span></div>' + pre('Changes 4 copies.')) + fld('Statuses') + fld('Purchase location'))


def dialog(title, sub, body, foot):
    return (f'<div class="s-dim"><section class="s-sheet" role="dialog" aria-modal="true" aria-label="{title}"><header><div><h2>{title}</h2><p class="s-sub">{sub}</p></div>'
            f'<button type="button" class="s-x" aria-label="Close">{S.CROSS}</button></header>{body}<div class="s-foot">{foot}</div></section></div>')


def edit(w):
    return S.over(select(w), dialog('Edit 4 copies', 'Only what you switch on is changed.', f'<div class="q-fs">{FIELDS}</div>',
                                    '<button type="button" class="s-btn">Cancel</button><button type="button" class="s-btn v">Save changes</button>'))


def saved(w):
    return S.message(S.base(f'sets_{w}'), '<span><b>4 copies changed.</b> Condition: Used. Tag added: Vintage.</span><button type="button">Undo</button>')


def bulk_states(phone):
    note = lambda t, a='': f'<p class="s-note"><span>{t}</span>' + (f'<button type="button">{a}</button>' if a else '') + '</p>'
    line = lambda n, a: f'<div class="q-line"><span class="q-count">{n}</span>' + ''.join(f'<a class="q-a" href="#">{i}</a>' for i in a) + '</div>'
    names = lambda *n: '<div class="q-fs">' + ''.join(fld(i) for i in n) + '</div>'
    cells = [
        ('The page is selected', line('17 copies selected', ('Select all 25 matching the filter',)), ''),
        ('All matching are selected', line('All 25 copies selected', ('Clear',)), 'The selection stays while you page.'),
        ('The filter hides some', line('4 copies selected, 2 hidden by the filter', ('Clear',)), 'Hidden ones are changed too, so the line names them.'),
        ('More than 500', note('<b>One edit changes at most 500 copies.</b> The first 500 are selected.'), ''),
        ('Nothing switched on', note('Switch on what you want to change.'), 'In the sheet, above the buttons. Save changes is off.'),
        ('Could not be saved', note('<b>No copy was changed.</b> Fishing Cutter has lent parts: give them back first.'), 'One copy that cannot be changed stops the whole edit.'),
        ('After Undo', note('<b>4 copies are as they were.</b>'), ''),
        ('Undo is not possible', note('<b>Nothing was undone.</b> 2 of the 4 copies have changed since.'), ''),
        ('Fields for Minifigures and Parts', names('Storage', 'Condition', 'Lot', 'Tags', 'Purchase location'), 'Loose stock has no completeness, build state or statuses.'),
        ('Archive', note('<b>Archive 4 copies?</b> They leave the list. Undo brings them back.', 'Archive'), 'As today, from the bar.'),
    ]
    return X.sheet(phone, 'Editing several copies: the other states', 'In the bar, in the sheet and above the list.', cells, cols=2)


# --- #546 -------------------------------------------------------------------------------------------------------------------------
def jump(w):
    box = (f'<div class="q-jump"><div role="dialog" aria-label="Jump to a set, copy, figure or part"><div class="q-jf"><div class="q-in">{ic("search", 18)}<span>302321</span></div>'
           '<a class="q-a" href="#">Cancel</a></div><p class="q-pre" style="font-family:var(--tw-mono),monospace;font-size:13px">1 result</p>'
           '<div class="q-jr"><div class="q-jp">No image</div><div class="q-c" style="font-family:var(--tw-mono),monospace;font-size:12px">3023 · Part · element 302321</div>'
           '<div class="q-n" style="font-size:16px">Plate 1 × 2</div><div class="q-jo">Open part<small>Red · not in your collection</small></div></div></div></div>')
    return S.over(S.base(f'sets_{w}'), box)


G = ('Collection', 'Sets')
X.FRAMES = [('241-site-builds', *G, setpage, (1700, 4000), 1), ('242-site-build-load', *G, load_sheet, (900, 844), 1), ('243-site-build-states', *G, site_states, (980, 1680), 1),
            ('247-bulk-edit-states', *G, bulk_states, (1130, 1780), 1)]
O.FRAMES = X.FRAMES


def frames():
    h = {1440: 900, 390: 844}
    each = lambda f: {1440: f(1440), 390: f(390)}                                                         # noqa: E731
    return {'244-sets-select': (each(select), h), '245-bulk-edit': (each(edit), {1440: 900, 390: 1000}), '246-bulk-edit-saved': (each(saved), h), '248-jump-element-id': (each(jump), h)}


def main(cmd):
    if cmd not in ('build', 'check'):
        print(__doc__); return 0 if cmd in ('-h', '--help') else 2
    S.X15.frames = frames
    page = S.X15.sources()
    X.sources = O.sources
    own = X.all_sources()
    B.OUT = S.B.OUT = ROOT / 'design' / 'screens-b'
    S.B.all_sources = lambda: {**own, **page}
    return S.B.main(cmd)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
