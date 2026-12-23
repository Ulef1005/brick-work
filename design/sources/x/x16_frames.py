"""Build state, group 1: where a copy stands (#14). Round 1.

    python3 x16_frames.py build|check

x16_base_set.html (a set with two copies, its edit sheet open), x16_base_sealed.html (a sealed copy) and x16_base_sets_1440.html and
_390.html (the Sets list) are the shipped pages as the app rendered them on main 1ec5fec0 (test world `showcase`; scripts, icon links,
closed dialogs and CSRF values taken out, the test world's own drawings embedded). This script adds the build state with the `s-`
classes below and inlines the app's stylesheets through x15_frames.inline. The link "Complete this set" is the approved frame 178.
Everything else is the page as shipped. Dark is the app's own `tw-dark` class on the root.

Frames: 179 set page, states set; 180 set page, nothing set; 181 the state sheet; 182 the sheet of a sealed copy; 183 after saving, with
Undo; 184 edit sheet; 185 Sets list; 186 filter; 187 Backlog; 188 several copies selected, Build state in the bar's own Change list;
190 saved, one skipped; 191 nothing could be set. 189, a sheet of its own for several copies, was dropped before the review. Sample content: the test world's made-up sets.
"""
import importlib.util, pathlib, re, sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


X15 = _load('x15_frames', HERE / 'x15_frames.py')
B, swap, swap_re = X15.B, X15.swap, X15.swap_re

CSS = '''
.s-state{display:flex;align-items:center;gap:10px;flex-basis:100%}
.s-state>span{font:400 15px/1.3 var(--tw-font);color:var(--tw-text)}
.s-btn{display:inline-flex!important;align-items:center;justify-content:center;gap:8px;min-height:44px!important;padding:0 14px!important;border:0!important;border-radius:var(--tw-r-1)!important;font:600 15px/1.2 var(--tw-font)!important;background:transparent!important;color:var(--tw-text)!important;box-shadow:inset 0 0 0 1.5px var(--tw-text)!important;cursor:pointer}
.s-btn.v{background:var(--tw-accent)!important;color:var(--tw-on-accent)!important;box-shadow:none!important}
.s-btn[disabled]{opacity:.5}
.s-note{display:flex;align-items:center;flex-wrap:wrap;gap:4px 12px;margin:0;padding:8px 14px;box-sizing:border-box;border-radius:var(--tw-r-1);background:var(--tw-surface);box-shadow:inset 0 0 0 1.5px var(--tw-text);font:400 15px/1.4 var(--tw-font);color:var(--tw-text)}
.s-note b{font-weight:600}
.s-note ul{flex-basis:100%;margin:0;padding:0 0 4px;list-style:none;font-size:14px;color:var(--tw-text-2)}
.s-note button,.s-link{display:inline-flex;align-items:center;min-height:44px;padding:0 4px;border:0;background:transparent;font:600 15px var(--tw-font);color:var(--tw-accent-text);text-decoration:none;cursor:pointer}
.s-top{margin:16px 16px 0}
.s-dim{position:fixed;inset:0;z-index:90;background:rgba(26,30,30,.45);display:flex;justify-content:flex-end}
.s-sheet{display:flex;flex-direction:column;gap:14px;width:min(480px,100%);height:100%;box-sizing:border-box;padding:24px;overflow:auto;background:var(--tw-surface);color:var(--tw-text)}
.s-sheet header{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}
.s-sheet h2{margin:0;font:600 22px/28px var(--tw-font);letter-spacing:0;text-transform:none;color:var(--tw-text)}
.s-sheet .s-sub{margin:2px 0 0;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.s-x{flex:none;width:44px;height:44px;margin:-8px -8px 0 0;border:0;background:transparent;color:var(--tw-text);display:grid;place-items:center}
.s-list{display:grid;border:0;margin:0;padding:0;min-width:0}
.s-list label{display:grid;grid-template-columns:22px 1fr;gap:0 12px;align-items:start;padding:12px 0;min-height:44px;border-top:1px solid var(--tw-divider);cursor:pointer}
.s-list label:last-child{border-bottom:1px solid var(--tw-divider)}
.s-list input{appearance:none;width:22px;height:22px;margin:0;border-radius:50%;border:1.5px solid var(--tw-text);background:transparent}
.s-list input:checked{border:7px solid var(--tw-accent)}
.s-list b{font:600 16px/22px var(--tw-font)}
.s-list small{grid-column:2;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.s-list label.off{cursor:default}
.s-list .off b,.s-list .off small{color:var(--tw-text-muted)}
.s-list .off input{border-color:var(--tw-text-muted)}
.s-why{margin:0;padding:12px 14px;border-radius:var(--tw-r-1);box-shadow:inset 0 0 0 1.5px var(--tw-text);font:400 15px/22px var(--tw-font)}
.s-foot{display:flex;gap:8px;margin-top:4px}
.s-foot .s-btn{flex:1}
.bc-selection-bar .s-bar{margin:0;flex-basis:100%;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
@media(min-width:768px){.bc-selection-bar .s-bar{order:1}}
@media(max-width:767px){.bc-selection-bar [data-bc-selected-count]{flex:1 0 58%}}
#bw-collection .bc-copy-seg{max-width:100%}
#bw-collection dialog.bc-sheet[open]{position:fixed;inset:0 0 0 auto;z-index:90;margin:0;height:100%;max-height:100%;box-sizing:border-box;overflow:auto;box-shadow:0 0 0 100vmax rgba(26,30,30,.45)}
#bw-collection dialog.bc-sheet[open]{animation:none}
#bw-collection .bc-copy-seg .bc-copy-chip.s-two{height:auto;min-height:48px;flex-direction:column;align-items:flex-start;justify-content:center;gap:1px;padding:5px 12px}
.s-two small{font:400 13px/16px var(--tw-font);letter-spacing:0;text-transform:none;color:inherit!important}
.stile .s-tag{margin:4px 0 10px!important}
@media(max-width:600px){
 .s-state{justify-content:space-between}
 .s-dim{align-items:flex-end}
 .s-sheet{height:auto;max-height:92%;border-radius:16px 16px 0 0;padding:20px 16px 32px}
 #bw-collection dialog.bc-sheet[open]{inset:auto 0 0;width:100%;max-width:none;height:92%;border-radius:16px 16px 0 0}
}
'''

CHEVRON = X15.icon('M6 9l6 6 6-6')
CROSS = X15.icon('M6 6l12 12M18 6L6 18')

# value, name in the sheet, what it means
STATES = (('unknown', 'Not set', 'Nothing is recorded'),
          ('built', 'Built', 'Put together'),
          ('in_progress', 'In progress', 'You are building it'),
          ('disassembled', 'Disassembled', 'Taken apart, its parts kept together'),
          ('parted_out', 'Parted out', 'Its parts may go into other builds. You choose next what happens to the copy.'))
WHY = 'This copy is sealed. Open the box first: change completeness.'


def base(name):
    return swap((HERE / f'x16_base_{name}.html').read_text(), '</head>', f'<style>{X15.CSS}{CSS}</style></head>')


# --- the set page -------------------------------------------------------------------------------------------------------------------

SWITCHES = '<div class="bc-copy-switches" data-bc-copy-switches="">'


def no_dialog(html):
    return swap_re(html, r'<dialog id="bc-edit".*?</dialog>', '')


def state_row(html, word):
    return swap(html, SWITCHES, f'<div class="s-state"><span id="s-state-label">Build state</span><button type="button" class="s-btn" '
                                f'aria-haspopup="dialog" aria-label="Build state: {word}. Change">{word} {CHEVRON}</button></div>{SWITCHES}')


PARTED = '<strong>Parted out</strong>'


def found_count(html):
    """One count per copy (#14, group 3): a damaged part is there, so it counts as found, as the Sets list does."""
    html = swap(html, '<span class="bw-fold-key">169/174</span>', '<span class="bw-fold-key">172/174</span>')
    html = swap(html, 'aria-label="169 present, 5 missing or damaged"><i style="flex:169"></i><span class="bc-progress-outline" style="flex:5"></span>',
                'aria-label="172 present, 3 of them damaged, 2 missing"><i style="flex:172"></i><span class="bc-progress-outline" style="flex:2"></span>')
    return swap(html, '<p class="bc-progress-present">169/174</p>', '<p class="bc-progress-present">172/174</p>')


def set_page(states=('Built', 'Disassembled'), saved='', dialog=False):
    html = swap(found_count(base('set')), PARTED, '<strong>Value of its parts</strong>')    # "Parted out" is a build state now
    if not dialog:
        html = no_dialog(html)
    html = state_row(html, states[0] or 'Not set')
    for i, word in enumerate(states, 1):
        if any(states):                                 # with one state set, every copy says where it stands
            html = swap_re(html, rf'class="bc-copy-chip"(?=[^>]*>Copy {i}</a>)', 'class="bc-copy-chip s-two"')
            html = swap(html, f'>Copy {i}</a>', f'>Copy {i}<small>{word or "Not set"}</small></a>')
    line = '<p class="bc-progress-subline">54 different parts · 52 checked</p>'
    html = swap(html, line, line + '<a class="n-link" href="#">Complete this set ›</a>')
    if saved:
        html = swap(html, SWITCHES, f'<p class="s-note" role="status"><span>{saved}</span><button type="button">Undo</button></p>{SWITCHES}')
    return html


def sheet(title, sub, rows, foot, before=''):
    return (f'<div class="s-dim"><section class="s-sheet" role="dialog" aria-modal="true" aria-labelledby="s-title"><header><div>'
            f'<h2 id="s-title">{title}</h2><p class="s-sub">{sub}</p></div><button type="button" class="s-x" aria-label="Close">{CROSS}</button>'
            f'</header>{before}<fieldset class="s-list" aria-labelledby="s-title">{rows}</fieldset><div class="s-foot">{foot}</div></section></div>')


def options(chosen=None, off=(), notes=None):
    out = ''
    for value, name, why in STATES:
        dis = value in off
        out += (f'<label{" class=off" if dis else ""}><input type="radio" name="build_state" value="{value}"{" checked" if value == chosen else ""}'
                f'{" disabled" if dis else ""}><b>{name}</b><small>{(notes or {}).get(value, why)}</small></label>')
    return out


def over(html, part):
    return swap(html, '</main>', '</main>' + part)


SAVE = '<button type="button" class="s-btn">Cancel</button><button type="button" class="s-btn v">Save</button>'


def state_sheet():
    return over(set_page(('', '')), sheet('Build state', '99102-1 · Fishing Cutter · Copy 1', options('built'), SAVE))


def sealed_sheet():
    html = state_row(swap(base('sealed'), PARTED, '<strong>Value of its parts</strong>'), 'Sealed')
    every = [v for v, _, _ in STATES]
    foot = '<button type="button" class="s-btn">Close</button><button type="button" class="s-btn v">Change completeness</button>'
    return over(html, sheet('Build state', '99104-1 · Volcano Survey Camp', options(off=every), foot, f'<p class="s-why">{WHY}</p>'))


def edit_sheet():
    html = set_page(dialog=True)
    names = ''.join(f'<option value="{v}"{" selected" if v == "built" else ""}>{n}</option>' for v, n, _ in STATES)
    field = f'<div class="bc-field"><label for="s-build">Build state</label><select id="s-build" name="build_state">{names}</select></div>'
    return swap_re(html, r'(?=<fieldset class="bc-rating">)', field)


# --- the Sets list ------------------------------------------------------------------------------------------------------------------

# set number: one state per copy, '' = not set (nothing is shown)
SET = {'99101-1': ['Built'], '99102-1': ['Built', 'Disassembled'], '99103-1': ['Built'], '99105-1': ['Disassembled'], '99106-1': ['Build in progress'],
       '99117-1': ['Built'], '99107-1': ['Disassembled'], '99115-1': ['Built', ''], '99110-1': ['Parted out']}
ARTICLE = r'<article class="stile.*?</article>'


def number(tile):
    return re.search(r'data-item-no="([^"]+)"', tile).group(1)


def tag_tile(tile, states):
    """The state as a plain tag, the shape "Sealed" has today, under the line of its own copy."""
    several = len(states) > 1
    ends = [m.end() for m in re.finditer(r'<div class="bartxt.*?</div>', tile, re.S)]
    assert len(ends) == len(states), (number(tile), len(ends))
    for i in reversed(range(len(states))):
        if states[i]:
            tile = f'{tile[:ends[i]]}<span class="tag bp-self s-tag">{f"#{i + 1} " if several else ""}{states[i]}</span>{tile[ends[i]:]}'
    return tile


def tag_list(html, states=None):
    states = SET if states is None else states
    return re.sub(ARTICLE, lambda m: tag_tile(m.group(0), states[number(m.group(0))]) if number(m.group(0)) in states else m.group(0), html, flags=re.S)


def message(html, words):
    return swap_re(html, r'(?=<div class="bp-sets b-prime")', f'<div class="s-note s-top" role="status">{words}</div>')


CHIPS = ('Backlog', 'Built', 'In progress', 'Disassembled', 'Parted out', 'Not set')


def filter_open(w):
    html = tag_list(base(f'sets_{w}'))
    html = html.replace('data-bc-filters="" aria-expanded="false"', 'data-bc-filters="" aria-expanded="true"')
    html = swap(html, 'data-bc-sheet-scrim="" hidden=""', 'data-bc-sheet-scrim=""')
    html = swap(html, 'aria-label="Filters" hidden=""', 'aria-label="Filters" role="dialog" aria-modal="true"')
    chips = ''.join(f'<button type="button" data-bc-pick="build" aria-pressed="{"true" if c == "Backlog" else "false"}">{c}</button>' for c in CHIPS)
    group = (f'<div class="bc-filter-group"><h4>Build state</h4><div class="bc-filter-chips">{chips}</div>'
             '<small class="secondary">Backlog: sealed or disassembled, so not built.</small></div>')
    html = swap_re(html, r'(?=<div class="bc-filter-pair">)', group)
    return swap_re(html, r'Show 22 sets', 'Show 6 sets')


GROUP = r'<section class="bp-group group".*?</section>'


def backlog(w):
    """The filter Backlog: the sets disassembled above, and the three sealed ones (two of them stand on page 2 of the plain list)."""
    keep = ('99102-1', '99105-1', '99107-1')
    groups = {}
    html = tag_list(base(f'sets_{w}'))
    for part in re.findall(GROUP, html, re.S) + re.findall(GROUP, (HERE / 'x16_base_sealed_tiles.html').read_text(), re.S):
        key = re.search(r'data-bp-group="([^"]+)"', part).group(1)
        tiles = [t for t in re.findall(ARTICLE, part, re.S) if number(t) in keep or 'bp-self">Sealed' in t]
        head, seen = groups.setdefault(key, (part[:part.index('<article')], {}))
        seen.update({number(t): t for t in tiles})
    sections, total = '', 0
    for head, seen in groups.values():
        n = len(seen); total += n
        if n:
            sections += re.sub(r'\d+ sets?</span>', f'{n} set{"" if n == 1 else "s"}</span>', head) + ''.join(seen.values()) + '</div></section>'
    assert total == 6, total
    first, last = html.index('<section class="bp-group'), html.rindex('</section>', 0, html.index('data-bc-pager')) + len('</section>')
    html = html[:first] + sections + html[last:]
    html = swap_re(html, r'<nav class="bc-pager".*?</nav>', '')
    html = swap_re(html, r'<span data-bp-view-summary="">.*?</span>', '<span data-bp-view-summary="">7 copies · 10 parts missing in view</span>')
    return swap(html, '<div class="bp-chips" data-bc-chips=""></div>', '<div class="bp-chips" data-bc-chips=""><button type="button" '
                'aria-label="Remove Build state: Backlog">Build state: Backlog ×</button></div>')


BULK = '1 sealed copy will be skipped. Parted out: one copy at a time, on the page of the set.'
PICKED = ('99101-1', '99102-1', '99104-1')


def select(w, bar=True, states=None):
    html = tag_list(base(f'sets_{w}'), states or {})

    def tick(m):
        tile = swap(m.group(0), '<label class="bc-selection bp-select" hidden="">', '<label class="bc-selection bp-select">')
        return re.sub(r'(<input type="checkbox" data-bc-selected=""[^>]*)>', r'\1 checked="">', tile, count=1) if number(tile) in PICKED else tile
    html = re.sub(ARTICLE, tick, html, flags=re.S)
    html = swap(html, 'class="bc-selection-bar" data-bc-selection-bar="" hidden=""', 'class="bc-selection-bar" data-bc-selection-bar=""')
    html = swap_re(html, r'<span data-bc-selected-count="" class="mono">[^<]*</span>', '<span data-bc-selected-count="" class="mono">4 copies selected</span>')
    html = swap(html, '<option value="storage_id" selected="">Storage</option>', '<option value="storage_id">Storage</option>')
    html = swap(html, '<option value="lot_id">Lot</option></select>', '<option value="lot_id">Lot</option><option value="build_state" selected="">Build state</option></select>')
    values = ''.join(f'<option value="{v}"{" selected" if v == "built" else ""}>{n}</option>' for v, n, _ in STATES if v != 'parted_out')
    html = swap_re(html, r'(?<=<select data-bc-bulk-value="">).*?(?=</select>)', values)
    return swap_re(html, r'(?=<button data-bc-bulk-save="">)', f'<p class="s-bar">{BULK}</p>')


def bulk_saved(w):
    html = tag_list(base(f'sets_{w}'), {'99101-1': ['Built'], '99102-1': ['Built', 'Built']})
    return message(html, '<span><b>3 copies set to Built.</b> 1 skipped.</span><button type="button">Undo</button>'
                         '<ul><li>Volcano Survey Camp: sealed. Open the box first: change completeness.</li></ul>')


def bulk_none(w):
    return message(base(f'sets_{w}'), '<span><b>Nothing was changed.</b> All 3 copies are sealed. Open the box first: change completeness.</span>')


def frames():
    # folder: ({width: html}, {width: height})
    both = lambda html: {1440: html, 390: html}                                                           # noqa: E731
    each = lambda f: {1440: f(1440), 390: f(390)}                                                         # noqa: E731
    h = {1440: 900, 390: 844}
    tall = {1440: 900, 390: 1100}
    return {'179-set-build-state': (both(set_page()), tall),
            '180-set-build-state-not-set': (both(set_page(('', ''))), tall),
            '181-build-state-sheet': (both(state_sheet()), h),
            '182-build-state-sealed': (both(sealed_sheet()), h),
            '183-build-state-saved': (both(set_page(('Built', ''), saved='Copy 1 is set to Built.')), tall),
            '184-edit-build-state': (both(edit_sheet()), h),
            '185-sets-build-state': (each(lambda w: tag_list(base(f'sets_{w}'))), {1440: 900, 390: 1400}),
            '186-sets-filter-build-state': (each(filter_open), h),
            '187-sets-backlog': (each(backlog), {1440: 900, 390: 1200}),
            '188-sets-select-build-state': (each(select), h),
            '190-sets-build-state-saved': (each(bulk_saved), {1440: 900, 390: 1000}),
            '191-sets-build-state-none': (each(bulk_none), h)}


def main(cmd):
    if cmd not in ('build', 'check'):
        print(__doc__); return 0 if cmd in ('-h', '--help') else 2
    X15.frames = frames
    B.OUT = ROOT / 'design' / 'screens-b'
    B.all_sources = X15.sources
    return B.main(cmd)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
