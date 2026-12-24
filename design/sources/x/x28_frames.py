"""Storage history on a phone: the date above the sentence, Undo beside both (follow-up of #1798, same layout as 234).

    python3 x28_frames.py build|check

Today (bw-storage.css, .st-history .bw-ledger-row) date, sentence and Undo wrap in one line, so at 390 px Undo falls under the sentence and
the rows look uneven. Only below 768 px; from 768 px on nothing changes. The words are the shipped ones; a date of another year has the year.

An empty history says so in one sentence, without search, Filters and Sort (nothing to search yet); "0 results" stays for a search without a hit.
This part holds at every width, on Storage and on Orders.

Frame: 240 today and new, at 390 and 320, and the empty history.
"""
import importlib.util, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
s = importlib.util.spec_from_file_location('x25_frames', HERE / 'x25_frames.py')
M = importlib.util.module_from_spec(s); s.loader.exec_module(M)
X = M.X
X.CSS += '''
.sh{border:1px solid var(--tw-divider);background:var(--tw-bg);box-sizing:border-box;max-width:100%;padding:6px 0 0}
.sh .r{border-bottom:1px solid var(--tw-divider);padding:8px 0;font:400 15px/22px var(--tw-font)}
.sh .d{font:400 15px/22px var(--tw-mono)}.sh .s{min-width:0;overflow-wrap:anywhere}
.sh .u{display:inline-flex;align-items:center;min-height:44px;font:500 15px/22px var(--tw-font)}
h3.e{margin:0;padding:10px 0;border-bottom:1px solid var(--tw-divider);font:600 15px/22px var(--tw-font)}.sh p.s{margin:0;padding:14px 0 18px;font:400 15px/22px var(--tw-font);color:var(--tw-text-2)}
.sh .o .r{display:flex;flex-wrap:wrap;align-items:center;gap:4px 12px}.sh .o .s{flex:1 1 180px}.sh .o .r>:last-child{flex:none;margin-left:auto}
.sh .n .r{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 12px}.sh .n .d{align-self:end}.sh .n .d,.sh .n .s{grid-column:1}
.sh .n .s{text-wrap:pretty}
.sh .n .r>:last-child{grid-column:2;grid-row:1/3;align-self:center}
'''
ROWS = [('14 Oct · 18:40', '4 sets moved from Shelf A1 – Castle to Shelf B', 1), ('14 Oct · 18:22', 'Drawer 14 added', 0),
        ('12 Oct · 08:05', '2 part lots moved from Not stored to Drawer 3', 1), ('28 Dec 2025 · 20:16', 'Old shoebox archived', 1)]


def rows(w, new, pad):
    end = lambda u: '<span class="u">Undo</span>' if u else '<span class="tag">Undone</span>'  # noqa: E731
    return (f'<div class="sh" style="width:{w}px;padding-inline:{pad}px"><div class="{"n" if new else "o"}">'
            + ''.join(f'<div class="r"><span class="d">{d}</span><span class="s">{t}</span>{end(u)}</div>' for d, t, u in ROWS) + '</div></div>')



def empty(w, pad, text):
    return f'<div class="sh" style="width:{w}px;padding-inline:{pad}px"><h3 class="e">History</h3><p class="s">{text}</p></div>'


def states(phone):
    w, pad = (358, 0) if phone else (390, 15)   # 358 px inside, as on a 390 px screen
    cells = [('Today, 390 px wide', rows(w, False, pad), 'Undo falls under the sentence.'),
             ('New, 390 px wide', rows(w, True, pad), 'The date stands above the sentence, Undo beside both.'),
             ('Today, 320 px wide', rows(320, False, 15), 'Undo stands beside the sentence only.'),
             ('New, 320 px wide', rows(320, True, 15), 'The same layout as on a wider phone.'),
             ('New, nothing in it: Storage', empty(w, pad or 14, 'Nothing moved, added or archived yet.'), 'Today it says “0 results”. Search, Filters and Sort come with the first entry. On every width.'),
             ('New, nothing in it: Orders', empty(w, pad or 14, 'Nothing has changed in this order yet.'), 'The same on the page of an order. On every width.')]
    return X.sheet(phone, 'Storage: the history on a phone', 'The rows change only on phones. The sentence for an empty history is the same everywhere.', cells, cols=2)


FRAMES = [('240-storage-history-phone', 'Workbench', 'Storage', states, (1360, 2360), 1)]
X.FRAMES = M.FRAMES = FRAMES

if __name__ == '__main__':
    X.__doc__ = __doc__; X.sources = M.sources
    sys.exit(X.main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
