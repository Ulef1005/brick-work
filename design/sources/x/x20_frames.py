"""Catalogues & keys, Add and Matchmaker for #1788: a source switch saves at once, and booklets are added with Add's own Paste.

    python3 x20_frames.py build|check

Approved by Ulf on 2026-12-23 (round 1), asked "Do you approve the four screens, and may the field "Quantity per line" go?": "yes, approved,
and "Quantity per line" can go".

x20_base_keys.html, x20_base_add.html and x20_base_match.html are the shipped pages as the app rendered them on main bf3562de (test world
`showcase`, taken out as described in x15_frames.py). This script swaps the parts that change, with the `r-` classes below.

Frames: 215 a switch just saved; 216 the reply to a switch got lost; 217 Paste with Instruction chosen; 218 Matchmaker with a link in
place of the booklet form. Sample content: the test world's made-up sets.
"""
import importlib.util, pathlib, re, sys

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('x15_frames', HERE / 'x15_frames.py')
C = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(C)
swap, swap_re = C.swap, C.swap_re

CSS = '''
.r-said{font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.r-lost{grid-column:1/-1!important;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 16px;margin:0;padding:2px 0 0;font:400 14px/20px var(--tw-font);color:var(--tw-text)}
.r-lost span{flex:1 1 200px}
@media(min-width:900px){.r-lost{padding:0 0 14px}.bk-row:has(.r-lost){grid-template-rows:72px auto;row-gap:0}}
.r-hint{margin:8px 0 0!important;font:400 14px/20px var(--tw-font)!important;color:var(--tw-text-2)!important}
.r-go{display:flex!important;align-items:center;justify-content:space-between;gap:16px;min-height:56px;padding:8px 0;border-bottom:1px solid var(--tw-divider);color:var(--tw-text)!important;text-decoration:none!important;font:600 15px/20px var(--tw-font)}
.r-go small{display:block;margin-top:2px;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.r-go svg{flex:none}
'''
SAVE = r'<div class="bk-cell bk-c-sv"><button class="bk-btn bk-quiet">Save<span class="sr"> [^<]*</span></button></div>'


def base(name):
    return swap((HERE / f'x20_base_{name}.html').read_text(), '</head>', f'<style>{CSS}</style></head>')


def keys(cell='', below=''):
    """Brickset has just been switched off; `cell` stands where Save stood, `below` on a line of its own in the row."""
    html = base('keys')
    a = html.index('data-name="Brickset"'); b = html.index('</form>', a)
    row = swap(html[a:b], 'aria-label="Brickset enabled" checked=""', 'aria-label="Brickset enabled"')
    row = swap_re(row, SAVE, f'<div class="bk-cell bk-c-sv" role="status">{cell}</div>{below}')
    html, n = re.subn(SAVE, '<div class="bk-cell bk-c-sv" role="status"></div>', html[:a] + row + html[b:])
    assert n == 3, n
    return html


def add():
    html = swap(base('add'), '>6081-1</textarea></label>',
                '>6081-1\n4819-1, 2</textarea></label><p class="r-hint">For more than one of a booklet, add x2 or a comma: 4819-1 x2 or 4819-1, 2. '
                'Use the full number when a set has several booklets.</p>')
    html = swap(html, '1 item pasted', '2 items pasted')
    return swap(html, 'Review 1 item<', 'Review 2 items<')


def match():
    return swap_re(base('match'), r'<section class="group bp-match-booklets">.*?</section>',
                   '<a class="r-go" href="#"><span>Add instruction booklets<small>Opens Add. Booklets go to your loose stock.</small></span>'
                   + C.icon('M9 6l6 6-6 6') + '</a>')


def frames():
    both = lambda html: {1440: html, 390: html}                                                           # noqa: E731
    lost = '<p class="r-lost" role="alert"><span>No connection. It is not certain whether this was saved.</span><button class="bk-btn bk-outline">Retry</button></p>'
    return {'215-source-switch-saved': (both(keys('<span class="r-said">Saved</span>')), {1440: 900, 390: 1100}),
            '216-source-switch-lost-reply': (both(keys(below=lost)), {1440: 900, 390: 1140}),
            '217-add-paste-booklets': (both(add()), {1440: 960, 390: 1100}),
            '218-matchmaker-without-booklet-form': (both(match()), {1440: 1640, 390: 1840})}


def main(cmd):
    C.frames = frames
    return C.main(cmd)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
