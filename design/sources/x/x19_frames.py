"""The donor line on the set page and in Complete sets (#14): missing parts that sit in a donor copy are named before somebody orders them.

Approved by Ulf on 2026-12-23 (round 1), asked by brick-work-product "Do you approve this new line on the set page and on Complete sets, as
shown in the pictures?": "looks good".

    python3 x19_frames.py build|check

Built on x17_frames.py (the set page after the approved count) and x15_frames.py (Complete sets as approved). The number to order does not
change. The line counts only parts that loose stock does not cover, because loose stock comes first; it shows only when a donor copy has
such a part. The link opens Matchmaker, searched for this set.

Frames: 213 the set page; 214 Complete sets, with several parts and with one.
"""
import importlib.util, pathlib, re, sys

_d = pathlib.Path(__file__).resolve().parent


def _load(name):
    spec = importlib.util.spec_from_file_location(name, _d / f'{name}.py')
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


D, C = _load('x17_frames'), _load('x15_frames')
swap = C.swap

CSS = '''
.q-line{display:flex!important;flex-wrap:wrap;align-items:center;gap:0 14px;margin:0!important;font:400 14px/20px var(--tw-font)!important;color:var(--tw-text)!important}
.q-line b{font-weight:600}
.q-line a{display:inline-flex!important;align-items:center;min-height:44px;font:600 14px var(--tw-font);color:var(--tw-accent-text)!important;text-decoration:none}
'''


def line(text):
    return f'<p class="q-line"><span>{text}</span><a href="#">Open Matchmaker ›</a></p>'


def styled(html):
    return swap(html, '</head>', f'<style>{CSS}</style></head>')


def set_page():
    """Loose stock covers 2 of the 5 parts; 2 of the other 3 are in donor copies."""
    html = D.page(('Built', 'Disassembled'))
    html = swap(html, '3 damaged, 5 in loose stock', '3 damaged, 2 in loose stock')
    html = swap(html, 'aria-label="5 in loose stock, 0 to order"><i style="flex:5"></i>',
                'aria-label="2 in loose stock, 3 to order"><i style="flex:2"></i><span class="bc-progress-outline" style="flex:3"></span>')
    html = swap(html, '<span>5 can be taken</span><span>0 to order</span></div>',
                '<span>2 can be taken</span><span>3 to order</span></div>' + line('<b>2 of the 3</b> to order are in donor copies'))
    for part, colour in (('3644', 'Red'), ('18980', 'Black'), ('63864', 'Dark Bluish Gray')):
        row = D.part_row(html, part, colour)
        new, n = re.subn(r'<div class="bc-take".*?<p data-bc-take-message="".*?</p></div>', '', row, flags=re.S)
        assert n == 1, part
        html = swap(html, row, new)
    return styled(html)


def complete(ways):
    html = C.complete(ways=ways)
    for number, count, text in (('99105-1', '1 recorded gap · 0 in loose stock · 1 to buy', '<b>The part</b> to buy is in a donor copy'),
                                ('99118-1', '10 recorded gap · 0 in loose stock · 10 to buy', '<b>4 of the 10</b> to buy are in donor copies')):
        i = html.index(f'<span class="mono">{number} · Copy 1</span>')
        p = f'<p class="mono">{count}</p>'
        j = html.index(p, i) + len(p)
        assert j - i < 900, number
        html = html[:j] + line(text) + html[j:]
    return styled(html)


def frames():
    both = lambda html: {1440: html, 390: html}                                                           # noqa: E731
    return {'213-set-donor-line': (both(set_page()), {1440: 900, 390: 1100}),
            '214-complete-sets-donor-line': ({1440: complete(True), 390: complete(False)}, {1440: 1100, 390: 1300})}


def main(cmd):
    C.frames = frames
    return C.main(cmd)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
