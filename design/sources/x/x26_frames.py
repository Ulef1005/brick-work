"""Orders: the history in plain words (#1801).

    python3 x26_frames.py build|check

The rows, the date ("12 Oct · 08:05", with the year when it is not the current one) and the wrapping are Storage's from #1798; on a phone the date stands
above the sentence, so Undo stays beside it. The allocation list above it loses its internal words.

Frame: 234 the tab "Allocations and reconcile" of an order.
"""
import importlib.util, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
s = importlib.util.spec_from_file_location('x13_frames', HERE / 'x13_frames.py')
P = importlib.util.module_from_spec(s); s.loader.exec_module(P)
X, B, ic = P.X, P.B, P.ic
X.CSS += '''
.hr{display:flex;flex-wrap:wrap;align-items:center;gap:4px 12px;padding:8px 0;min-height:44px;box-sizing:border-box;border-bottom:1px solid var(--tw-divider);font:400 14px/20px var(--tw-font)}
.hr .w{flex:none;font-size:12.5px;color:var(--tw-text-2)}
.hr .s{flex:1 1 180px;min-width:0;overflow-wrap:anywhere}
.hr>:last-child{flex:none;margin-left:auto}
@media (max-width:767px){.hr.t{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 12px}.hr.t .w,.hr.t .s{grid-column:1}.hr.t>:last-child{grid-column:2;grid-row:1/3}}
'''
START = '<div style="font:600 18px var(--tw-font)">Count what arrived</div>'
HISTORY = [('14 Oct · 18:40', '40 pieces allocated · 24 to 2 sets · 16 to loose stock', 'Undo'),
           ('14 Oct · 18:22', 'Line 4 put on hold · part 91988', 'Undone'),
           ('12 Oct · 08:05', '56 pieces counted', 'Undo'),
           ('07 Oct · 20:16', '5 lines saved', 'Undo'),
           ('07 Oct · 20:15', 'Line review finished', 'Undo'),
           ('07 Oct · 20:14', 'Line 3 matched to part 3004', 'Undo'),
           ('07 Oct · 20:10', 'Email imported · 5 lines · 1 to match', 'Undo')]
PLACED = [('14 Oct', 'Brick 1 × 3 · 3622', 'Copy 6085-1', 11), ('14 Oct', 'Brick 1 × 2 · 3004', 'Copy 7213-1', 13), ('14 Oct', 'Plate 2 × 14 · 91988', 'Loose stock · Drawer 12', 16)]


def end(word):
    return '<span class="btn sec sm">Undo</span>' if word == 'Undo' else f'<span class="tag">{word}</span>'


def tools():
    return (f'<span class="input" style="height:38px;color:var(--tw-text-muted)">{ic("search", 16)}&nbsp; Number or name</span>'
            '<div style="display:flex;gap:8px"><span class="btn sec sm">Filters</span><span class="btn sec sm">Sort</span></div>')


def body(phone):
    html = B.orders_body(phone)
    assert html.count(START) == 1 and html.count('allocated 0') == (0 if phone else 1)
    html = html[:html.index(START)].replace('allocated 0', 'allocated 40')
    html = html.replace('<span class="on">Count what arrived</span>', '<span>Count what arrived</span>').replace('<span>Allocations and reconcile</span>', '<span class="on">Allocations and reconcile</span>')
    if phone:                                    # the row of tabs is scrolled to the open one
        html = html.replace('<span>Order detail</span><span>Count what arrived</span>', '')
    h2 = '<div style="font:600 18px var(--tw-font);margin-top:8px">'
    rec = (f'{h2}Reconcile</div><p style="font-size:14px;color:var(--tw-text-2)">Received and allocated should add up on every line. Fix the count or move the difference to loose stock.</p>')
    placed = ''.join(f'<div class="hr"><span class="mono w">{d}</span><span class="s"><b style="font-weight:600">{n}</b><br>{t}</span><span class="mono">{q} ×</span>{end("Undo")}</div>' for d, n, t, q in PLACED)
    rows = ''.join(f'<div class="hr t"><span class="mono w">{d}</span><span class="s">{t}</span>{end(e)}</div>' for d, t, e in HISTORY)
    return (html + rec + f'{h2}Allocated pieces</div><div>{placed}</div><p style="font-size:13px;color:var(--tw-text-2)">Undo takes back everything that was allocated in the same step.</p>'
            f'{h2}History</div>{tools()}<div>{rows}</div></div></div>')


FRAMES = [('234-order-history', 'Workbench', 'Orders', body, (1220, 1400), 1)]
X.FRAMES = FRAMES


def sources(widths=None):
    out = {}
    for folder, g, sub, fn, hs, shell in FRAMES:
        for phone, w in (widths or ((False, 1440), (True, 390))):
            h = hs[1 if phone else 0] + (300 if w < 390 else 0)
            out[f'{folder}/light-{w}.html'] = (X.page((B.phone_shell if phone else B.desk_shell)(g, sub, fn(phone)), w, h), w, h)
    return out


if __name__ == '__main__':
    X.__doc__ = __doc__; X.sources = sources
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
