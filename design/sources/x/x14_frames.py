"""Unresolved items: decide in place, save all with one button (#1660), with the colour row of #1659. Round 1.

    python3 x14_frames.py build|check|narrow

x14_base.html is the shipped Unresolved items page as the app rendered it on main a4068cfd (tests/app4 world, page
/manage/unresolved; scripts, icon links and the CSRF value taken out). This script swaps in the sample rows, draws the new
states on the app's own classes and inlines the app's stylesheets (fonts from design/fonts, the lockup from design/logo), so every
shipped word and component stays as it is. Dark is the app's own `tw-dark` class on the root. Brief: the wiki-agent for brick-work-product, 2026-12-21, with Ulf's words relayed by brick-work:
"every change can be added directly in the page and then there is a save button (or submit changes) to porocess all in one turn".
Product's calls of 2026-12-21: every decision on the page is pending until Save changes (Keep as unmatched, Move to <kind>,
Link BrickLink number and Merge into included); See what moves asks first when changes are pending; pending choices live in
the open page only (a reload or a closed tab gets the browser's own prompt).

Approved by Ulf on 2026-12-21 (round 1, "approved with recomendations"; relayed by the wiki-agent: "approved, all recommended
(Recommended)"): U-01 to U-04, Q1 A (the save bar at the foot), Q2 A (three leave buttons), Q3 A (the existing colour select);
with the wiki-agent's text fix: a row held in [Unknown] reads "Its colour is not known yet." in place of "You hold it in <colour>.".

Frames: 170 the page with three pending choices (a merge, a guess, a colour) and the save bar; 171 after Save changes with one
change refused; 172 the leave prompt. Sample content: catalogue numbers and names, no collection data.
"""
import importlib.util, pathlib, re, sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


B = _load('b_frames', HERE.parent / 'b' / 'b_frames.py')

CSS = '''
.bu-row.p-pending{box-shadow:inset 0 0 0 2px var(--tw-accent)}
.bu-row.p-refused{box-shadow:inset 0 0 0 2px var(--tw-danger)}
.bu-guess.p-chosen{background:var(--tw-accent-soft);border:2px solid var(--tw-accent);padding:8.5px}
.bu-guess.p-chosen .bi-btn,.p-chosen-btn{background:var(--tw-accent)!important;box-shadow:none!important;color:var(--tw-on-accent)!important}
.bu-pills .bi-pill{white-space:normal;height:auto;min-height:24px;padding-block:3px}
.bu-cand-tags{display:flex;flex-wrap:wrap;gap:4px;min-width:0}
.bu-guess .bi-tag{white-space:normal!important;height:auto!important;min-height:22px;max-width:100%;flex:0 1 auto;overflow-wrap:anywhere;padding-block:2px;line-height:16px}
.p-state{display:flex;align-items:center;gap:4px 12px;flex-wrap:wrap;margin:2px 0 0}
.p-tag{display:inline-flex;align-items:center;min-height:24px;padding:2px 10px;border-radius:999px;background:var(--tw-accent-soft);color:var(--tw-accent-text);font:600 12px/16px var(--tw-font)}
.p-tag-no{background:transparent;color:var(--tw-danger);box-shadow:inset 0 0 0 1.5px var(--tw-danger)}
.p-why{font:400 13px/18px var(--tw-font);color:var(--tw-danger);margin:0;flex-basis:100%}
.p-clear{border:0;background:transparent;color:var(--tw-accent-text);font:500 14px var(--tw-font);min-height:44px;padding:0 4px;cursor:pointer}
.p-colours{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.p-colours .bi-btn{margin:0}
.p-pick{display:flex;flex-direction:column;gap:4px;font:500 13px var(--tw-font);color:var(--tw-text-2)}
.p-pick select{min-height:44px;padding:0 12px;border-radius:var(--tw-r-1);border:1px solid var(--tw-divider);background:var(--tw-field);color:var(--tw-text);font:400 15px var(--tw-font);width:320px;max-width:100%}
.p-bar{position:sticky;bottom:16px;z-index:5;margin:16px 0 0;display:flex;align-items:center;gap:8px 16px;flex-wrap:wrap;padding:12px 16px;border-radius:8px;background:var(--tw-accent-soft);box-shadow:inset 0 0 0 1.5px var(--tw-text)}
.p-bar b{font:600 16px var(--tw-font)}
.p-bar span{font:400 14px var(--tw-font);color:var(--tw-text-2)}
.p-bar .p-acts{margin-left:auto;display:flex;gap:8px}
.p-bar .bk-btn{min-height:44px}
.p-dim{position:fixed;inset:0;background:rgba(26,30,30,.45);z-index:50;display:flex;align-items:center;justify-content:center;padding:16px}
.p-dialog{background:var(--tw-surface);border-radius:8px;max-width:440px;width:100%;padding:24px;display:flex;flex-direction:column;gap:12px}
.p-dialog h2{margin:0;font:600 20px/26px var(--tw-font)}
.p-dialog p{margin:0;font:400 15px/22px var(--tw-font);color:var(--tw-text-2)}
.p-dialog .p-acts{display:flex;flex-direction:column;gap:8px;margin-top:8px}
.p-dialog .bk-btn{min-height:48px;width:100%;border:0;border-radius:var(--tw-r-1);font:600 15px var(--tw-font);background:transparent;color:var(--tw-text);box-shadow:inset 0 0 0 1.5px var(--tw-text)}
.p-dialog .bk-btn.bk-primary{background:var(--tw-accent);color:var(--tw-on-accent);box-shadow:none}
@media(max-width:600px){
 .p-bar{position:fixed;left:0;right:0;bottom:var(--p-tabbar,84px);margin:0;border-radius:0;padding:12px 16px;box-shadow:inset 0 1.5px 0 var(--tw-text)}
 .p-bar .p-acts{margin-left:0;width:100%}
 .p-bar .bk-btn{flex:1;min-height:52px}
 .bu-rows{padding-bottom:132px}
 .p-dim{align-items:flex-end;padding:0}
 .p-dialog{max-width:none;border-radius:16px 16px 0 0;padding:20px 16px 32px}
 .p-pick select{min-width:0;width:100%}
}
'''

TILE = '<span class="bu-tile{cls}"><span class="bi-noimg">No image</span></span>'


def head(number, kind, name, uses, pills, colours='', local=True):
    pill = ''.join(f'<span class="bi-pill {c}"><span class="bi-dot"></span>{w}</span>' for w, c in pills)
    return (f'<div class="bu-ident"><div class="bu-head">{TILE.format(cls=" bu-tile-item")}<div class="bu-title">'
            f'<span class="mono">{number} · {kind}{" · local" if local else ""}</span><a href="#"><strong>{name}</strong></a>'
            f'<p class="bu-uses">{uses}</p><div class="bu-pills">{pill}</div>{colours}{{state}}</div></div></div>')


def chip(name, rgb, ink):
    return f'<span class="bc-colour" style="background:{rgb};color:{ink}">{name}</span>'


def state(kind, words, why=''):
    if kind == 'pending':
        return f'<div class="p-state"><span class="p-tag">To save · {words}</span><button class="p-clear" type="button">Clear</button></div>'
    if kind == 'refused':
        return (f'<div class="p-state"><span class="p-tag p-tag-no">Not saved</span><button class="p-clear" type="button">Clear</button>'
                f'<p class="p-why">{why}</p></div>')
    return ''


def row(ident, decide, mode=''):
    cls = {'pending': ' p-pending', 'refused': ' p-refused'}.get(mode, '')
    return f'<article class="bu-row{cls}" data-bu-row>{ident}<div class="bu-decide">{decide}</div></article>\n'


def merge_row(mode='', why=''):
    ident = head('2780 (BrickLink)', 'part', 'Technic pin, friction', 'Your collection holds it in 2 loose stock',
                 [('Merge candidates', 'bi-inferred')], '<div class="bu-colours">' + chip('Black', '#05131D', '#FAFAF8') + '</div>')
    chosen = mode in ('pending', 'refused')
    card = (f'<div class="bu-guess{" p-chosen" if chosen else ""}">{TILE.format(cls="")}<span class="mono">2780</span>'
            '<strong>Technic, Pin with Short Friction Ridges</strong><div class="bu-cand-tags"><span class="bi-tag">Same BrickLink number</span>'
            '<span class="bi-tag bi-tag-ok">Your copies use this one · 14 part lines</span></div>'
            f'<button class="bi-btn bi-outline bi-btn-wide" aria-pressed="{"true" if chosen else "false"}">Merge into this</button></div>'
            '<div class="bu-guess bu-moves"><span class="bi-note">Merging moves the 2 rows that name this item. Undo puts them back.</span>'
            '<a class="bi-btn bi-quiet" href="#">See what moves</a></div>')
    block = f'<div class="bu-block"><h4>May be this catalogue part</h4><div class="bu-grid">{card}</div></div>'
    return row(ident.replace('{state}', state(mode, 'merge into 2780', why)), block, mode)


GUESSES = (('sp005', 'Classic Space - Red with Air Tanks'), ('sp003', 'Classic Space - Black with Air Tanks'))


def guess_row(mode='', pick=0):
    ident = head('fig-000412 · BrickLink sp005', 'minifigure', 'Classic spaceman, red', 'Your collection holds it in 1 copy',
                 [('2 guesses', 'bi-to-check')], local=False)
    cards = ''
    for i, (no, name) in enumerate(GUESSES):
        on = mode in ('pending', 'refused') and i == pick
        cards += (f'<div class="bu-guess{" p-chosen" if on else ""}">{TILE.format(cls="")}<span class="mono">{no}</span><strong>{name}</strong>'
                  f'<span class="bi-tag">Found by external ids</span><button class="bi-btn bi-outline bi-btn-wide" aria-pressed="{"true" if on else "false"}">This one</button></div>')
    cards += ('<div class="bu-guess bu-neither"><span class="bi-note">Neither fits?</span><div class="bu-actions">'
              '<button class="bi-btn bi-quiet">None of these</button></div><details class="bu-more"><summary>Type a number</summary></details></div>')
    block = f'<div class="bu-block"><h4>Which BrickLink figure is it?</h4><div class="bu-grid">{cards}</div></div>'
    return row(ident.replace('{state}', state(mode, f'this one, {GUESSES[pick][0]}')), block, mode)


COLOURS = (('Light Bluish Gray', '#A0A5A9', '#1A1E1E'), ('Black', '#05131D', '#FAFAF8'), ('White', '#FFFFFF', '#1A1E1E'))


def colour_row(mode=''):
    ident = head('3069', 'part', 'Tile 1 x 2', 'Your collection holds it in 1 loose stock · 6 pieces',
                 [('Colour not known for this part', 'bi-to-check')],
                 '<div class="bu-colours">' + chip('[Unknown]', '', '') .replace(' style="background:;color:"', '') + '</div>', local=False)
    btns = ''.join(f'<button class="bi-btn bi-outline{" p-chosen-btn" if mode in ("pending", "refused") and i == 0 else ""}" aria-pressed="{"true" if mode in ("pending", "refused") and i == 0 else "false"}">'
                   f'Change to {n}</button>' for i, (n, _, _) in enumerate(COLOURS))
    pick = ('<label class="p-pick">Other colour<select><option>Pick a colour</option></select></label>')
    block = ('<div class="bu-block"><h4>Which colour is it?</h4><p class="bi-note" style="display:block">Its colour is not known yet. '
             'The catalogue knows this part in these colours, most common first.</p>'
             f'<div class="p-colours">{btns}</div>{pick}<p class="bi-note" style="display:block">A row with the same part, colour, condition '
             'and storage takes the pieces in. Undo puts them back.</p></div>')
    return row(ident.replace('{state}', state(mode, 'change to Light Bluish Gray')), block, mode)


def open_row():
    ident = head('Gear bag', 'gear', 'Gear bag', 'Your collection holds it in 1 loose stock', [('Unidentified', 'bi-to-check')])
    block = ('<div class="bu-block"><h4>Link a number</h4><form class="bu-link-form"><label class="bi-field">BrickLink number'
             '<input placeholder="For example 3001"></label><button class="bi-btn" type="button">Link BrickLink number</button>'
             '<button class="bi-btn" type="button">Merge into the item with this number</button></form></div>')
    return row(ident.replace('{state}', ''), block)


def bar(n, kinds):
    return (f'<div class="p-bar" role="region" aria-label="Changes to save"><b>{n} {"change" if n == 1 else "changes"} to save</b>'
            f'<span>{kinds}</span><div class="p-acts"><button class="bk-btn" type="button">Clear all</button>'
            f'<button class="bk-btn bk-primary" type="button">Save changes</button></div></div>')


LEAD_OLD = 'Every decision has an Undo.'
LEAD_NEW = 'Choose on each item, then save them all at once. One Undo puts back the whole save.'


def page(base, rows, n_items, extra_top='', bar_html='', dialog=''):
    h = base
    assert h.count(LEAD_OLD) == 1
    h = h.replace(LEAD_OLD, LEAD_NEW)
    h = re.sub(r'<h1>\d+ items? to decide</h1>', f'<h1>{n_items} items to decide</h1>', h)
    h = re.sub(r'<p class="bu-count"([^>]*)>\d+ items?</p>', rf'<p class="bu-count"\1>{n_items} items</p>', h)
    h = re.sub(r'<div class="bi-notice".*?</div>', '', h, flags=re.S)
    start = h.index('<div class="bu-rows" data-bu-rows>')
    end = h.index('<p class="bu-empty"')
    h = h[:start] + extra_top + '<div class="bu-rows" data-bu-rows>' + rows + '</div>\n' + bar_html + h[end:]
    h = h.replace('</head>', f'<style>{CSS}</style></head>', 1)
    if dialog:
        h = h.replace('</body>', dialog + '</body>', 1)
    return h


STATIC = ROOT / 'static'


def inline(html):
    """The app's stylesheets inlined; fonts and the lockup from design/, so a frame needs nothing outside design/."""
    def css(m):
        text = (STATIC / m.group(1)).read_text()
        text = text.replace("../../brickwork/fonts/", "../../fonts/")
        text = re.sub(r'@font-face\s*{[^}]*PatrickHand[^}]*}', '', text)
        return '<style>' + text + '</style>'
    html = re.sub(r'<link rel="stylesheet" href="/static/([^"]+)">', css, html)
    html = html.replace('src="/static/brickwork/lockup-horizontal', 'src="../../logo/lockup-horizontal')
    assert '/static/' not in html, re.findall(r'.{40}/static/.{40}', html)[:3]
    return html


def frames():
    base = (HERE / 'x14_base.html').read_text()
    a = merge_row('pending') + guess_row('pending') + colour_row('pending') + open_row()
    notice = ('<div class="bi-notice" role="status"><span>Saved 2 changes · 1 not saved</span>'
              '<button class="bi-btn" type="button">Undo</button></div>')
    why = 'This item changed after you chose: a sync moved one of its rows. Look again, then save.'
    b = merge_row('refused', why) + open_row()
    dialog = ('<div class="p-dim"><div class="p-dialog" role="alertdialog" aria-labelledby="p-dh"><h2 id="p-dh">Save your changes?</h2>'
              '<p>3 changes are not saved yet: 1 merge, 1 guess, 1 colour. Leaving this page drops them.</p><div class="p-acts">'
              '<button class="bk-btn bk-primary" type="button">Save changes and go</button>'
              '<button class="bk-btn" type="button">Leave without saving</button>'
              '<button class="bk-btn" type="button">Stay on this page</button></div></div></div>')
    three = bar(3, '1 merge · 1 guess · 1 colour')
    # folder: (html, {width: height})
    return {'170-unresolved-pending': (page(base, a, 4, bar_html=three), {1440: 2351, 390: 3625}),
            '171-unresolved-refused': (page(base, b, 2, extra_top=notice, bar_html=bar(1, '1 merge')), {1440: 1572, 390: 2428}),
            '172-unresolved-leave': (page(base, a, 4, bar_html=three, dialog=dialog), {1440: 900, 390: 844})}


def sources(widths=(1440, 390)):
    out = {}
    for folder, (html, heights) in frames().items():
        html = inline(html)
        for w in widths:
            h = heights.get(w, heights[390] + (400 if folder != '172-unresolved-leave' else 0))
            sized = html.replace('<head>', f'<head>\n<meta name="frame-size" content="{w} {h}">', 1)
            out[f'{folder}/light-{w}.html'] = (sized, w, h)
            dark = sized.replace('<html lang="en"', '<html class="tw-dark" lang="en"', 1)
            assert dark != sized
            out[f'{folder}/dark-{w}.html'] = (dark, w, h)
    return out


def main(cmd):
    if cmd not in ('build', 'check', 'narrow'):
        print(__doc__); return 0 if cmd in ('-h', '--help') else 2
    B.OUT = ROOT / 'design' / 'screens-b'
    B.all_sources = sources
    if cmd == 'narrow':
        B.OUT = ROOT / 'design' / 'narrow' / 'screens-b'
        B.all_sources = lambda: sources((320, 375))
    return B.main('check' if cmd == 'check' else 'build')


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
