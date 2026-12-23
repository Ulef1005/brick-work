"""Parting out, group 2 of #14: the keep-or-dissolve question, the donor copy, lent parts and returning them. Round 2.

    python3 x17_frames.py build|check

Built on x16_frames.py (group 1, approved): its base pages, `s-` classes, sheet and state row. New here are the `d-` classes. The line
under the parts bar follows main d9b4871d (#1797). How parts get lent (taking them from a donor) is group 3; here lent lines are given.

Frames: 192 the question, "Keep as donor" chosen; 193 the question, "Dissolve copy" chosen; 194 donor just made, nothing lent; 195 donor
with lent parts; 196 all returned, with Undo; 197 dissolved, on the Sets list, with Undo; 198 the state sheet while parts are lent; 199 a
return refused, because the part is no longer in loose stock; 200 that part marked "Not coming back": it counts as missing, with Undo;
211 the question for a copy that is not checked to the end; 212 a return refused, because the other build no longer has the parts.
Sample content: the test world's made-up sets. "Harbour Crane" is a made-up MOC.
"""
import importlib.util, pathlib, re, sys

HERE = pathlib.Path(__file__).resolve().parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


X16 = _load('x16_frames', HERE / 'x16_frames.py')
X15, B, swap, swap_re = X16.X15, X16.B, X16.swap, X16.swap_re

DOTS = 'radial-gradient(circle,var(--tw-text) 0 1.1px,transparent 1.5px) 0 0/4px 4px'
CSS = f'''
#bw-collection .bc-hero-status .s-note{{flex:1 1 100%;min-width:0;max-width:100%;width:0}}
#bw-collection .bc-hero-status .s-note>span{{flex:1 1 200px;min-width:0;white-space:normal}}
#bw-collection .bc-progress i.d-lent{{background:{DOTS}!important;box-shadow:inset 0 0 0 1px var(--tw-text);border-radius:0}}
.bp-sets:not(#_):not(#_):not(#_):not(#_) .bar i.d-lent{{background:{DOTS}!important;box-shadow:inset 0 0 0 1px var(--tw-text)}}
#bw-collection[data-b-copy] .d-donor.bc-module{{display:block;margin:16px 0;padding:0 14px;border:0;border-radius:var(--tw-r-1);box-shadow:inset 0 0 0 1px var(--tw-divider)}}
#bw-collection[data-b-copy] .d-donor .bw-fold-body{{gap:12px}}
#bw-collection .d-donor .d-facts{{display:flex;flex-wrap:wrap;gap:4px 32px;margin:0;padding:0}}
.d-facts div{{display:flex;align-items:baseline;gap:8px}}
.d-facts dt{{font:400 15px/22px var(--tw-font);color:var(--tw-text-2)}}
.d-facts dd{{margin:0;font:600 18px/24px var(--tw-font);color:var(--tw-text)}}
.d-row{{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}}
.d-row p{{margin:0;font:400 15px/22px var(--tw-font);color:var(--tw-text-2);flex:1 1 240px}}
#bw-collection .d-groups{{display:grid;grid-template-columns:1fr 1fr;gap:20px 32px;margin:4px 0 0;padding:0}}
#bw-collection .d-group{{display:block;margin:0;padding:0}}
.d-group h3{{margin:0;padding:0 0 6px;font:600 15px/22px var(--tw-font);letter-spacing:0;text-transform:none;color:var(--tw-text)}}
.d-group h3 a{{color:var(--tw-accent-text);text-decoration:none}}
.d-group h3+p{{margin:0 0 6px;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}}
#bw-collection .d-group h3:has(a)+p{{margin-top:-10px}}
.d-group ul{{list-style:none;margin:0;padding:0}}
.d-group li{{display:grid;grid-template-columns:48px minmax(0,1fr) auto;gap:2px 12px;align-items:center;padding:8px 0;border-top:1px solid var(--tw-divider)}}
.d-group li:last-child{{border-bottom:1px solid var(--tw-divider)}}
.d-pic{{width:48px;height:48px;box-sizing:border-box;padding:3px;border-radius:var(--tw-r-1);background:#fff}}
.d-pic img{{width:100%;height:100%;object-fit:contain}}
.d-group strong{{display:block;font:600 15px/20px var(--tw-font);color:var(--tw-text)}}
.d-act{{grid-column:2/-1;display:flex;flex-wrap:wrap;align-items:center;gap:0 12px}}
.d-act button{{display:inline-flex;align-items:center;min-height:44px;padding:0;border:0;background:transparent;font:400 14px/20px var(--tw-font);color:var(--tw-text-2);text-decoration:underline;text-underline-offset:3px;cursor:pointer}}
.d-act p{{flex:1 1 100%;margin:4px 0 0;font:600 14px/20px var(--tw-font);color:var(--tw-text)}}
.d-group li{{padding-bottom:0!important}}
.d-meta{{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px;margin-top:3px;font:400 13px/18px var(--tw-mono);color:var(--tw-text-2)}}
@media(max-width:767px){{#bw-collection .d-groups{{grid-template-columns:minmax(0,1fr)}}}}
'''

NUMBER, NAME, COPY = '99102-1', 'Fishing Cutter', 'Copy 1'
# destination: (heading, note, [(part, colour, quantity)]); 12 parts in all
LENT = (('<a href="#">Highway Diner · 99105-1</a>', 'Returning them makes 6 parts missing there again.', (('3666', 'Reddish Brown', 4), ('3039', 'Blue', 2))),
        ('<a href="#">Harbour Crane · MOC</a>', 'Returning them makes 4 parts missing there again.', (('3021', 'Light Gray', 3), ('3710', 'Lime', 1))),
        ('loose stock', 'Returning it takes 1 part out of loose stock.', (('3070b', 'Orange', 1),)),
        ('a deleted copy of Night Express · 99117-1', 'The copy is gone. Return the part here when you have it back.', (('60474', 'Light Bluish Gray', 1),)))
GONE = LENT[2][2][0]                                     # the loose-stock line of frames 199 and 200
REFUSED = '<p role="alert">Not returned: this part is no longer in loose stock.</p>'
REFUSED_BUILD = '<p role="alert">Not returned: these parts are no longer in Highway Diner · Copy 1.</p>'
TOTAL = sum(n for _, _, rows in LENT for _, _, n in rows)
USABLE = 169                                           # present and not damaged, when nothing is lent


def styled(html):
    return swap(html, '</head>', f'<style>{CSS}</style></head>')


# --- the question ------------------------------------------------------------------------------------------------------------------

CHOICES = (('keep', 'Keep as donor', 'The copy stays in your collection. 169 parts become available for other builds; the 3 damaged ones do not.'),
           ('dissolve', 'Dissolve copy', 'All 172 parts present and the minifigure move to loose stock, damaged ones marked. The copy leaves your collection.'))


# 12 of the 174 parts were never checked: 160 found (3 of them damaged), 2 missing, 157 to lend
UNCHECKED = (('keep', 'Keep as donor', 'The copy stays in your collection. 157 parts become available for other builds. 12 more were never checked and count once you check them.'),
             ('dissolve', 'Dissolve copy', '172 parts and the minifigure move to loose stock, damaged ones marked. 12 of them were never checked. The copy leaves your collection.'))


def half_checked(html):
    """The set page of a copy whose check is not finished: the parts still to check are dashed, as on the Sets list."""
    html = swap(html, '</head>', '<style>#bw-collection .bc-progress .d-open{box-sizing:border-box;border:1.5px dashed var(--tw-text-2)}</style></head>')
    html = swap(html, '54 different parts · all checked', '54 different parts · 52 checked')
    html = swap(html, 'aria-labelledby="bc-pl-checked-label" aria-checked="true"', 'aria-labelledby="bc-pl-checked-label" aria-checked="false"')
    html = swap(html, '<span class="bc-status complete">Checked</span>', '')
    html = swap(html, '<span class="bw-fold-key">172/174</span>', '<span class="bw-fold-key">160/174</span>')
    html = swap(html, 'aria-label="172 present, 3 of them damaged, 2 missing"><i style="flex:172"></i><span class="bc-progress-outline" style="flex:2"></span>',
                'aria-label="160 present, 3 of them damaged, 2 missing, 12 to check"><i style="flex:160"></i><span class="bc-progress-outline" style="flex:2"></span><span class="d-open" style="flex:12"></span>')
    return swap(html, '<p class="bc-progress-present">172/174</p><span>2 missing · 3 damaged</span>',
                '<p class="bc-progress-present">160/174</p><span>12 to check · 2 missing · 3 damaged</span>')


def question(chosen, choices=CHOICES, behind=lambda html: html):
    rows = ''.join(f'<label><input type="radio" name="part_out" value="{v}"{" checked" if v == chosen else ""}><b>{n}</b><small>{why}</small></label>'
                   for v, n, why in choices)
    name = dict((v, n) for v, n, _ in CHOICES)[chosen]
    foot = f'<button type="button" class="s-btn">Cancel</button><button type="button" class="s-btn v">{name}</button>'
    part = X16.sheet(f'Part out {COPY}?', f'{NUMBER} · {NAME}', rows, foot)
    part = swap(part, '<div class="s-foot">', '<p class="s-sub">You can undo either choice.</p><div class="s-foot">')
    return X16.over(behind(page(('Built', 'Disassembled'))), part)


# --- the donor copy ------------------------------------------------------------------------------------------------------------------

def page(states, saved=''):
    html = X16.set_page(states, saved=saved)
    return styled(swap(html, '54 different parts · 52 checked', '54 different parts · all checked'))


def part_row(html, part, colour):
    for row in re.findall(r'<article class="bc-row bc-inventory-row.*?</article>', html, re.S):
        if f'data-item-no="{part}"' in row and f'>{colour}</span>' in row:
            return row
    raise AssertionError((part, colour))


def lent_groups(html, lent, refused):
    out = ''
    for head, note, rows in lent:
        items = ''
        for part, colour, n in rows:
            row = part_row(html, part, colour)
            img = re.search(r'<img src="([^"]+)"', row).group(1)
            name = re.search(r'<strong>(.*?)</strong>', row, re.S).group(1)
            chip = re.search(r'<span class="bc-colour".*?</span>', row, re.S).group(0)
            plain = name.replace('&nbsp;', ' ')
            items += (f'<li><span class="d-pic"><img src="{img}" alt=""></span><div><strong>{n} × {name}</strong><span class="d-meta">{chip}<span>{part}</span></span>'
                      f'</div><button type="button" class="s-btn" aria-label="Return {n} × {plain}, {colour}">Return</button><div class="d-act">'
                      f'{(REFUSED if head == 'loose stock' else REFUSED_BUILD) if part == refused else ""}<button type="button" aria-label="Not coming back: {n} × {plain}, {colour}">Not coming back</button></div></li>')
        count = sum(r[2] for r in rows)
        out += (f'<section class="d-group"><h3>Lent to {head} · {count} part{"" if count == 1 else "s"}</h3>'
                f'{f"<p>{note}</p>" if note else ""}<ul>{items}</ul></section>')
    return f'<div class="d-groups">{out}</div>'


def donor(saved='', lent=LENT, refused='', gone=()):
    html = page(('Parted out', 'Disassembled'), saved)
    away = sum(n for _, _, rows in lent for _, _, n in rows)
    lost = sum(n for _, _, n in gone)
    missing, free = 2 + lost, USABLE - away - lost
    here = free + 3                                    # the 3 damaged parts are there, but not available
    assert away or not gone, 'the end state "nothing lent, one part gone" is not drawn'
    if away:
        facts, key = free, f'{free} available · {away} lent'
        body = (f'<div class="d-row"><p>To dissolve this copy, return the lent parts or mark them as not coming back.</p>'
                f'<button type="button" class="s-btn">Return all {away}</button></div>' + lent_groups(html, lent, refused))
        back = f'{away} parts'
        html = swap(html, '2 parts missing · 3 damaged, 5 in loose stock', f'{away} parts lent · {missing} missing · 3 damaged')
        html = swap(html, '<span class="bw-fold-key">172/174</span>', f'<span class="bw-fold-key">{here}/174</span>')
        html = swap(html, 'aria-label="172 present, 3 of them damaged, 2 missing"><i style="flex:172"></i><span class="bc-progress-outline" style="flex:2"></span>',
                    f'aria-label="{here} present, 3 of them damaged, {away} lent, {missing} missing"><i style="flex:{here}"></i><i class="d-lent" style="flex:{away}"></i>'
                    f'<span class="bc-progress-outline" style="flex:{missing}"></span>')
        html = swap(html, '<p class="bc-progress-present">172/174</p><span>2 missing · 3 damaged</span>',
                    f'<p class="bc-progress-present">{here}/174</p><span>{away} lent · {missing} missing · 3 damaged</span>')
        html = swap(html, 'Stays Incomplete while 2 parts are missing and 3 damaged. Complete needs Set is checked and nothing missing.',
                    f'Stays Incomplete while {away} parts are lent, {missing} missing and 3 damaged. Complete needs Set is checked and nothing missing or lent.')
        for _, _, rows in lent:
            for part, colour, n in rows:
                html = row_text(html, part, colour, f' · {n} lent')
        if gone:                                       # its loose piece is used up, so it must be bought
            assert html.count('0 to order') == 2; html = html.replace('0 to order', '1 to order')
        for part, colour, n in gone:
            html = row_text(html, part, colour, f' · {n} missing')
            row = part_row(html, part, colour)
            html = swap(html, row, swap(row, 'class="bc-row bc-inventory-row ', 'class="bc-row bc-inventory-row bc-missing-card bc-pl-plain '))
    else:
        facts, key, back = USABLE, f'{USABLE} available · nothing lent', ''
        body = '<div class="d-row"><p>Nothing lent.</p><button type="button" class="s-btn">Dissolve copy</button></div>'
    box = (f'<section class="bc-module bw-fold d-donor" data-module="donor" data-fold=""><div class="actions"><h2><button type="button" class="bw-fold-toggle" '
           f'aria-expanded="true" aria-controls="bw-box-donor">Donor copy{X16.CHEVRON}<span class="bw-fold-key">{key}</span></button></h2></div>'
           f'<div class="bw-fold-body" id="bw-box-donor"><dl class="d-facts"><div><dt>Available parts</dt><dd>{facts}</dd></div>'
           f'{f"<div><dt>Needs back</dt><dd>{back}</dd></div>" if back else ""}</dl>{body}</div></section>')
    return swap(html, '<div class="bc-detail-layout">', box + '<div class="bc-detail-layout">')


def row_text(html, part, colour, text):
    """The reading line of one part row: "needs 4 · checked" becomes "needs 4 · 1 lent"."""
    row = part_row(html, part, colour)
    m = re.search(r'bc-pl-read"[^>]*>[^<]*?( · checked)<', row)
    assert m, (part, colour)
    return swap(html, row, row[:m.start(1)] + text + row[m.end(1):])


def blocked():
    others = [v for v, _, _ in X16.STATES if v != 'parted_out']
    why = f'<p class="s-why">{TOTAL} parts of this copy are lent. Return them or mark them as not coming back, then change the build state.</p>'
    foot = '<button type="button" class="s-btn">Close</button><button type="button" class="s-btn v">Show lent parts</button>'
    rows = X16.options('parted_out', off=others, notes={'parted_out': 'Its parts may go into other builds'})
    return X16.over(donor(), X16.sheet('Build state', f'{NUMBER} · {NAME} · {COPY}', rows, foot, why))


# --- the Sets list ------------------------------------------------------------------------------------------------------------------

def dissolved(w):
    """The dissolved copy is gone: Fishing Cutter has one copy left. Dragon Keep Gatehouse is a donor with 12 parts lent."""
    states = dict(X16.SET, **{NUMBER: ['Disassembled']})

    def tile(m):
        t = m.group(0)
        if X16.number(t) == NUMBER:
            t = swap(t, ' · 2 copies', '')
            t = swap_re(t, r'<div class="bar"><i class="f".*?</div><div class="bartxt two".*?</div>', '')
            t = swap(t, '#2 0/174', '0/174')
        elif X16.number(t) == '99110-1':
            t = swap(t, '<i class="f" style="width: 95.81%;"></i>', '<i class="f" style="width: 92.67%;"></i><i class="d-lent" style="width: 3.14%;"></i>')
            t = t.replace('366/382', '354/382').replace('16 missing · 1 figure missing · 1 damaged', '12 lent · 16 missing · 1 figure missing · 1 damaged')
        return t
    html = re.sub(X16.ARTICLE, tile, styled(X16.base(f'sets_{w}')), flags=re.S)
    html = X16.tag_list(html, states)
    html = swap(html, '9 of 22 sets incomplete', '8 of 22 sets incomplete')
    html = swap(html, '25 copies · 78 parts missing in view', '24 copies · 76 parts missing in view')
    for old, new in (('Every storage</span><span class="mono bp-idx-n">25', 'Every storage</span><span class="mono bp-idx-n">24'),
                     ('Shelf A2 – Town</span><span class="mono bp-idx-n">7', 'Shelf A2 – Town</span><span class="mono bp-idx-n">6'),
                     ('Incomplete <span class="mono bp-count">9', 'Incomplete <span class="mono bp-count">8'),       # the copy that stays is
                     ('Not checked <span class="mono bp-count">8', 'Not checked <span class="mono bp-count">9')):    # not checked yet
        html = swap(html, old, new)
    html = html.replace('Hatched: missing.<br>', 'Hatched: missing.<br>Dotted: lent.<br>')
    return X16.message(html, f'<span><b>{NAME}, {COPY} is dissolved.</b> 172 parts and 1 minifigure moved to loose stock.</span>'
                             '<button type="button">Undo</button><a class="s-link" href="#">Show loose stock ›</a>')


def frames():
    both = lambda html: {1440: html, 390: html}                                                           # noqa: E731
    h = {1440: 900, 390: 844}
    return {'192-part-out-keep': (both(question('keep')), h),
            '193-part-out-dissolve': (both(question('dissolve')), h),
            '194-donor-nothing-lent': (both(donor(f'<b>{COPY} is now a donor.</b> 169 parts are available.', lent=())), {1440: 1100, 390: 1500}),
            '195-donor-lent': (both(donor()), {1440: 1300, 390: 2600}),
            '196-donor-returned': (both(donor(f'<span><b>All {TOTAL} parts are back in {COPY}.</b> 6 parts are missing in Highway Diner again, 4 in Harbour Crane.</span>', lent=())), {1440: 1100, 390: 1500}),
            '197-dissolved': ({1440: dissolved(1440), 390: dissolved(390)}, {1440: 1100, 390: 1400}),
            '198-build-state-lent': (both(blocked()), h),
            '199-return-refused': (both(donor(refused=GONE[0])), {1440: 1300, 390: 2600}),
            '200-not-coming-back': (both(donor(f'<span><b>1 × Tile 1 × 1 with Groove is not coming back.</b> It counts as missing in {COPY}.</span>',
                                               lent=LENT[:2] + LENT[3:], gone=(GONE,))), {1440: 1300, 390: 2600}),
            '211-part-out-not-checked': (both(question('dissolve', UNCHECKED, half_checked)), h),
            '212-return-refused-build': (both(donor(refused='3666')), {1440: 1300, 390: 2600})}


def main(cmd):
    if cmd not in ('build', 'check'):
        print(__doc__); return 0 if cmd in ('-h', '--help') else 2
    X15.frames = frames
    B.OUT = X16.ROOT / 'design' / 'screens-b'
    B.all_sources = X15.sources
    return B.main(cmd)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
