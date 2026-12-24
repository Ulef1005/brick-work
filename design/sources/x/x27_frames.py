"""Loose parts entered faster: a lot on Add's review (#303), and in Part Spotter the only colour, the place and the last storage (#42).
Round 1, drafts, not approved.

    python3 x27_frames.py build|check

x27_base_parts.html, x27_base_sets.html and x27_base_spotter_*.html are the shipped pages as the app rendered them on main f0590f3b (test
world `showcase`, taken out as described in x15_frames.py). This script swaps the parts that change, with the `l-` classes below.

Frames: 235 Add, four parts into a new lot; 236 Add, three sets bought together; 237 Part Spotter, a piece with one known colour that you
already have in two places; 238 the next piece, new to you, with the last storage kept. Sample content: the test world's made-up items.

Rules drawn here
- The switch replaces the lot field in every row: one lot for all parts of this step. Off is today's screen.
- An existing lot shows only the lot to choose and "Its price, date and place stay as they are."
- Sets are never in a lot (Ulf, milestone H, variant A): the details are saved on each copy, the price split evenly.
- Part Spotter saves at the end, so the button of a piece says Confirm, not Add.
- A piece goes to the first place that has it. "Another place" takes the storage of the line on top, which stays until Done.
"""
import importlib.util, pathlib, re, sys

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('x15_frames', HERE / 'x15_frames.py')
C = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(C)
swap, swap_re = C.swap, C.swap_re

CSS = '''
.l-box{box-sizing:border-box;max-width:760px;margin:0 0 16px;padding:14px 16px 16px;background:var(--tw-surface);border:1px solid var(--tw-divider);border-radius:var(--tw-r-2);display:grid;gap:14px}
.l-sw{display:flex;align-items:center;gap:12px;min-height:44px;font:600 15px/20px var(--tw-font);color:var(--tw-text)}
.l-sw i{flex:none;position:relative;width:44px;height:24px;border-radius:12px;background:var(--tw-accent)}
.l-sw i::after{content:"";position:absolute;right:3px;top:3px;width:18px;height:18px;border-radius:50%;background:var(--tw-on-accent)}
.l-sw small,.l-note{display:block;margin:0!important;font:400 14px/20px var(--tw-font)!important;color:var(--tw-text-2)!important}
.l-seg{display:inline-flex;justify-self:start;border:1.5px solid var(--tw-text);border-radius:var(--tw-r-1);overflow:hidden}
.l-seg span{display:flex;align-items:center;min-height:41px;padding:0 16px;font:600 14px/1 var(--tw-font);color:var(--tw-text)}
.l-seg .on{background:var(--tw-text);color:var(--tw-bg)}
.l-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px 16px}
.l-f{display:grid;gap:4px;min-width:0;font:600 14px/20px var(--tw-font);color:var(--tw-text)}
.l-f.w{grid-column:1/-1}
.l-f b{box-sizing:border-box;display:flex;align-items:center;justify-content:space-between;gap:8px;height:44px;padding:0 12px!important;background:var(--tw-field);border:1px solid var(--tw-text-2);border-radius:var(--tw-r-1);font:400 15px/1 var(--tw-font);white-space:nowrap;overflow:hidden}
.l-batch{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:0}
.l-batch .lbl{margin-right:4px}
.l-chip{display:inline-flex;align-items:center;gap:6px;min-height:44px;padding:0 12px!important;border:1.5px solid var(--tw-text);border-radius:var(--tw-r-1);font:600 14px/1.2 var(--tw-font);color:var(--tw-text)}
.l-place{display:grid;gap:0;margin:0}
.l-place label{display:flex;align-items:center;gap:12px;min-height:44px;padding:6px 0;box-sizing:border-box;border-bottom:1px solid var(--tw-divider);font:500 14px/20px var(--tw-font);color:var(--tw-text)}
.l-place label span{flex:1;min-width:0}
.l-place label small{display:block;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.l-place i{flex:none;box-sizing:border-box;width:20px;height:20px;border-radius:50%;border:1.5px solid var(--tw-text)}
.l-place .on i{border:6px solid var(--tw-accent)}
.l-place em{font:500 14px/20px var(--tw-mono);font-style:normal;color:var(--tw-text-2)}
nav a.on .nav-title,.psub a.on .nav-title{color:var(--tw-text)!important}
@media(max-width:480px){.l-batch .lbl{flex-basis:100%;margin:0}.l-box{padding:10px 14px 14px}.l-seg{justify-self:stretch}.l-seg span{flex:1;justify-content:center}}
'''
DOWN = C.icon('M6 9l6 6 6-6')
LOT = r'<select aria-label="Lot for [^"]*" class="bw-add-lot">.*?</select>'


def base(name):
    return swap((HERE / f'x27_base_{name}.html').read_text(), '</head>', f'<style>{CSS}</style></head>')


def field(label, value, cls='', pick=False):
    return f'<label class="l-f {cls}">{label}<b>{value}{DOWN if pick else ""}</b></label>'


def switch(title, note):
    return f'<div class="l-sw" role="switch" aria-checked="true"><i></i><span>{title}<small>{note}</small></span></div>'


def into(html, box):
    return swap(html, '<div class="bw-add-table">', f'<div class="l-box">{box}</div><div class="bw-add-table">')


BOUGHT = field('Date', '20 Dec 2026') + field('Place', 'Flea market', pick=True) + field('Storage', 'Drawer 3', pick=True)


def lot():
    box = (switch('Put these parts in a lot', 'All 4 lines go into the same lot.')
           + '<div class="l-seg"><span class="on">New lot</span><span>Existing lot</span></div>'
           + f'<div class="l-grid">{field("Lot name", "Box of bricks", "w")}{field("Price paid for the lot", "€12.00")}{BOUGHT}</div>')
    html, n = re.subn(LOT, '', into(base('parts'), box), flags=re.S)
    assert n == 4, n
    return swap(html, 'Add 4 items to loose stock', 'Add 4 items to the new lot')


def sets():
    box = (switch('These sets were bought together', 'Sets are not kept in a lot. The details are saved on each copy.')
           + f'<div class="l-grid">{field("Price paid for all 3 sets", "€45.00")}{BOUGHT}</div>'
           + '<p class="l-note">Split evenly: €15.00 for each set. You can change the price of one set later on its page.</p>')
    html = into(base('sets'), box)
    html, n = re.subn(r'<option value="" selected="">Choose: another or skip</option><option value="another">', '<option value="another" selected="">', html)
    assert n == 3, n
    html = swap_re(html, r'<div class="actions" data-waiting="">.*?</div>', '')
    return swap(html, '<button data-confirm="" type="button" class="button primary" disabled="">3 need a choice', '<button data-confirm="" type="button" class="button primary">Add 3 items')


def place(rows):
    return '<div class="l-place">' + ''.join(f'<label{" class=on" if on else ""}><i></i><span>{name}{f"<small>{sub}</small>" if sub else ""}</span><em>{have}</em></label>' for on, name, sub, have in rows) + '</div>'


def swatch(name, rgb, on=False):
    return f'<button class="inv-swatch" type="button" aria-pressed="{str(on).lower()}"><i aria-hidden="true" style="background-color:{rgb}"></i>{name}</button>'


CHIP = {'Dark Bluish Gray': '#6c6e68;color:#fff', 'Yellow': '#f2cd37;color:#1a1816'}


def row(n, part, sub, tag):
    number, colour = sub.split(' · ')[:2]
    return (f'<span class="mono inv-note">Piece {n} · {number}</span><span class="inv-name">{part}</span><span class="chip inv-chip" style="background-color:{CHIP[colour]}">{colour}</span></div>'
            f'<span class="tag{"" if tag == "Ready" else " dash"}">{tag}</span>')


def queue(html, piece, part, sub):
    """The queue beside the review names the same pieces as the review."""
    last = piece == 'Piece 3 of 3'
    html = swap_re(html, r'<span class="mono inv-note">Piece 2 · 3009</span>.*?<span class="tag dash">To review</span>',
                   row(2, ONE[2], ONE[3], 'Ready' if last else 'To review'))
    if last:
        html = swap_re(html, r'<span class="mono inv-note">Piece 3</span>.*?<span class="tag dash">Recognizing</span>', row(3, part, sub, 'To review'))
        html = swap(html, '<span data-results-count="">1', '<span data-results-count="">2')
        html = swap(html, '<span data-results-total="">1', '<span data-results-total="">2')
        done = re.search(r'<div data-results-list="">(<div class="scan-row">.*?Confirmed</span></div>)', html, re.S).group(1)
        new = re.sub(r'<span class="inv-name">.*?</span>', f'<span class="inv-name">{ONE[2]}</span>', done)
        new = re.sub(r'<span class="chip inv-chip".*?</span>', '<span class="chip inv-chip" style="background-color:#6c6e68;color:#fff">Dark Bluish Gray</span>', new).replace('3005 · ×1', '3633 · ×3')
        html = swap(html, done, done + new)
    return html


def spotter(width, piece, storage, part, sub, owned, note, colours, places, count, button):
    html = base(f'spotter_{width}')
    html = swap(html, 'Piece 2 of 3', piece)
    html = swap(html, '<div class="scan-reference">', f'<div class="l-batch"><span class="lbl">For every piece</span><span class="l-chip">Storage: {storage}{DOWN}</span><span class="l-chip">Used{DOWN}</span></div><div class="scan-reference">')
    html = queue(html, piece, part, sub)
    a = html.index('<div class="inv-part-meta">'); b = html.index('<div class="inv-stack">', a); c = html.index('<div class="inv-swatch-row">', b); d = html.index('</div>', c) + 6
    html = (html[:a] + f'<div class="inv-part-meta"><h3>{part}</h3><div class="mono inv-part-sub">{sub}</div></div><p class="inv-owned">{owned}</p>'
            + html[b:c] + f'<div class="inv-swatch-row">{"".join(colours)}</div>' + (f'<p class="l-note">{note}</p>' if note else '') + html[d:])
    e = html.index('<div class="inv-qty-row">')
    html = html[:e] + f'<div class="inv-stack"><h3 class="lbl">Where it goes</h3>{places}</div>' + html[e:]
    html = swap_re(html, r'(?<=<div class="inv-qty-row">).*?aria-label="Quantity"[^>]*>', re.search(r'(?<=<div class="inv-qty-row">).*?aria-label="Quantity"', html, re.S).group(0) + f' value="{count}">')
    return swap(html, 'Confirm · Light Bluish Gray ×1', button)


ONE = ('Piece 2 of 3', 'Drawer 3', 'Fence Lattice 1 × 4 × 1', '3633 · Dark Bluish Gray · 0.87 match', 'You have 14 in 1 colour: Dark Bluish Gray 14',
       'The only colour known for this part.', [swatch('Dark Bluish Gray', '#6c6e68', True)],
       place([(1, 'Box 5', 'Shelf B', 'has 12'), (0, 'Drawer 8', 'Cabinet A · lot Flea market bag', 'has 2'), (0, 'Another place', 'Drawer 3', '')]), 3, 'Confirm · 3 to Box 5')
NEW = ('Piece 3 of 3', 'Drawer 3', 'Plate 2 × 4', '3020 · Yellow · 0.91 match', 'You have none of this part.', '',
       [swatch('Light Bluish Gray', '#a0a5a9'), swatch('Yellow', '#f2cd37', True), swatch('White', '#fff'), swatch('Black', '#05131d'), swatch('Tan', '#e4cd9e'), swatch('Red', '#c91a09')],
       field('Storage', 'Drawer 3 · Cabinet A', pick=True) + '<p class="l-note">Kept from the last piece.</p>', 1, 'Confirm · 1 to Drawer 3')


def frames():
    both = lambda html: {1440: html, 390: html}                                                           # noqa: E731
    return {'235-add-parts-into-a-lot': (both(lot()), {1440: 1500, 390: 3300}),
            '236-add-sets-bought-together': (both(sets()), {1440: 1400, 390: 2700}),
            '237-part-spotter-one-colour-and-place': ({w: spotter(w, *ONE) for w in (1440, 390)}, {1440: 1180, 390: 1440}),
            '238-part-spotter-storage-kept': ({w: spotter(w, *NEW) for w in (1440, 390)}, {1440: 1100, 390: 1360})}


def main(cmd):
    C.frames = frames
    return C.main(cmd)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
