"""The Build Scout screen (#9): what its page and its actions read from the request and from `core/build_scout.py`.

The filters and the stock sources live in the query string (a GET form), so a result is a link: `parse` reads them (a refused value keeps its
default and is named in `problem`), `context` builds what the list page and the set page show. The page size is `PAGE`.

Opening the list page starts nothing (#668): the bare address (the rail, a reload of the screen) shows `idle`; the ranking runs on `scan=1`,
which the Scan button and the filter form send and every link of a scanned page carries, or on a link that already names a filter, a source,
a set or a page (`SCAN_KEYS`)."""
from urllib.parse import urlencode

from flask import url_for

from ..core import build_scout, collection, models3d

PAGE = 25
SHOWN_LINES = 2                 # missing lines a set's panel shows before "Show all"
SCAN_KEYS = ('lot', 'storage', 'loose', 'damaged', 'donors', 'disassembled', 'set', 'page', 'min_percent', 'max_missing', 'theme', 'year_from', 'year_to',
             'size_from', 'size_to')
FILTERS = ('min_percent', 'max_missing', 'theme', 'year_from', 'year_to', 'size_from', 'size_to')


def parse(args):
    """`dict(lots, storages, loose, damaged, donors, disassembled, filters, page, problem, scan)` of the request's query; `filters` holds only
    what is set."""
    problem, filters = None, {}
    for name in FILTERS:
        value = (args.get(name) or '').strip()
        if value:
            filters[name] = value
    filters.setdefault('min_percent', str(build_scout.DEFAULT_MIN_PERCENT))
    try:
        build_scout._filters(dict(filters))
    except ValueError as error:
        problem = str(error)
        filters = {'min_percent': str(build_scout.DEFAULT_MIN_PERCENT)}
    try:
        page = max(1, int(args.get('page') or 1))
    except ValueError:
        page = 1
    return dict(lots=args.getlist('lot'), storages=args.getlist('storage'), loose=args.get('loose') == '1', damaged=args.get('damaged') == '1',
                donors=args.get('donors') == '1', disassembled=args.get('disassembled') == '1', filters=filters, page=page, problem=problem,
                scan=args.get('scan') == '1' or any(k in args for k in SCAN_KEYS))


def query(params, **extra):
    """The query string that carries a parse back into a link (`extra` replaces or adds; a None drops)."""
    pairs = [('scan', '1')] if params.get('scan') else []
    pairs += [('lot', v) for v in params['lots']] + [('storage', v) for v in params['storages']]
    if params['loose']:
        pairs.append(('loose', '1'))
    pairs += [(k, '1') for k in ('damaged', 'donors', 'disassembled') if params[k]]
    pairs += [(k, v) for k, v in params['filters'].items() if not (k == 'min_percent' and v == str(build_scout.DEFAULT_MIN_PERCENT))]
    for key, value in extra.items():
        pairs = [p for p in pairs if p[0] != key]
        if value is not None:
            pairs.append((key, str(value)))
    return urlencode(pairs)


def sources(params):
    """The chosen stock and copies, as the core functions take them."""
    return {k: params[k] for k in ('lots', 'storages', 'loose', 'damaged', 'donors', 'disassembled')}


def _switched(params):
    """Whether copies are counted on top of the loose stock."""
    return params['donors'] or params['disassembled']


def _source_label(db, params):
    """The words on the closed "Parts from" control: the chosen stock, with "+ copies" when a switch is on."""
    text = build_scout.sources_text(db, params['lots'], params['storages'], params['loose'])
    return f'{text} + copies' if _switched(params) else text


def _and(words):
    """'A', 'A and B', 'A, B and C'."""
    return ' and '.join(filter(None, (', '.join(words[:-1]), words[-1])))


def _count(n, noun):
    """'1 part', '1,042 parts'."""
    return f'{n:,} {noun}{"" if n == 1 else "s"}'


def _counted_text(params, counted):
    """'1,042 loose, 522 donor and 439 disassembled pieces counted', naming the kinds that are on."""
    kinds = ['loose'] + [kind for kind, on in (('donor', params['donors']), ('disassembled', params['disassembled'])) if on]
    return f'{_and([f"{counted[kind]:,} {kind}" for kind in kinds])} pieces counted'


def _plan_text(split, parts_total):
    """The sentences above Build it when copies are counted: what moves, what is lent, what stays."""
    moved = [_count(n, noun) for n, noun in ((split['loose'], 'part'), (split['figures'], 'figure')) if n]
    lent = [f'{_count(c["quantity"], "part")} of {c["title"]}' for c in split['copies'] if c['kind'] == 'donor']
    clauses = [f'moves {_and(moved)} out of loose stock'] if moved else []
    if lent:
        clauses.append(f'marks {_and(lent)} as lent to the new copy')
    text = f'Build it {" and ".join(clauses)}.'
    if parts_total:
        stays = [f'the {c["quantity"]:,} in {c["title"]}' for c in split['copies'] if c['kind'] == 'disassembled']
        tail = f'; {_and(stays)} {"stays" if split["disassembled"] == 1 else "stay"} there' if stays else ''
        text += f' The copy starts with {split["loose"] + split["donors"]:,} of {_count(parts_total, "part")}{tail}.'
    return f'{text} You can undo it in one step.'


def _with_split(db, params, shown):
    """Adds to a panel what each source gives (`split`), whether Build it has something to take (`usable`) and the words above it."""
    split = build_scout.build_split(db, shown['set_item_id'], **sources(params))
    usable = bool(split['loose'] or split['figures'] or split['donors'])
    shown['split'] = split
    shown['usable'] = usable
    if usable:
        shown['plan_text'] = _plan_text(split, shown['parts_total'])
    elif split['disassembled']:
        shown['plan_text'] = 'Only disassembled copies have parts this set needs. Part one out first, then Build it can take them.'
    else:
        shown['plan_text'] = 'The chosen stock holds nothing this set needs.'


def options(db, themes=True):
    """What the filter pop-overs offer: the live lots and storages, the numbers of the donor and disassembled copies and the catalogue's theme
    names (`themes=False`: none, so the index of the catalogue is not built before a scan)."""
    names = sorted({name for name, _ in build_scout.scout_for(db).themes.values()}, key=str.casefold) if themes else []
    return dict(lots=[dict(r) for r in db.execute('SELECT id, name FROM main.lot WHERE archived_at IS NULL ORDER BY lower(name), id')],
                storages=[dict(r) for r in db.execute('SELECT id, name FROM main.storage WHERE archived_at IS NULL ORDER BY lower(name), id')],
                themes=names, copies=build_scout.copy_summary(db))


def idle(db, params):
    """What the list page shows before a scan: the filters with the chosen stock in words, no ranking (#668)."""
    return dict(answer=None, rows=[], panel=None, options=options(db, themes=False), idle=True,
                source_text=_source_label(db, params))


def _named(db, rows):
    """The rows with the screens' words for their item (and colour): number, name, picture, colour name and ink."""
    return collection.decorate(db, rows)


def _sets(db, results):
    shown = {r['item_id']: r for r in _named(db, [dict(item_id=r['set_item_id'], color_id=None) for r in results])}
    return [{**shown[r['set_item_id']], **r} for r in results]


def _lines(db, lines):
    """Gap lines with their item and colour words."""
    shown = _named(db, [dict(item_id=l['item_id'], color_id=l.get('color_id')) for l in lines])
    return [{**s, **l} for l, s in zip(lines, shown)]


def _see_3d(db, set_item_id):
    """The full view with the switch on, for a set with a ready 3D model; `None` otherwise (#1110 slice 2, rule 6)."""
    if any(row['state'] == 'ready' for row in models3d.for_item(db, set_item_id)):
        return url_for('web.bw_model_full_view', item_id=set_item_id, build='stock')
    return None


def detail(db, params, set_item_id):
    """The panel of one set: its numbers, missing lines (with words), swaps and cost, or `None` when it is no candidate."""
    try:
        found = build_scout.set_detail(db, set_item_id, **sources(params))
    except ValueError:
        return None
    shown = _sets(db, [dict(found, set_item_id=found['set_item_id'])])[0]
    shown['gaps'] = _lines(db, found['gaps'])
    shown['figure_gaps'] = _lines(db, found['figure_gaps'])
    swaps = found['swaps']
    pairs = []
    for s in swaps['items']:
        have, wanted = _lines(db, [dict(item_id=s['have']['item_id'], color_id=s['have']['color_id']), dict(item_id=s['wanted']['item_id'], color_id=s['wanted']['color_id'])])
        pairs.append(dict(kind=s['kind'], quantity=s['quantity'], have=have, wanted=wanted))
    shown['swaps'] = dict(swaps, items=pairs)
    shown['hidden_lines'] = max(0, len(shown['gaps']) - SHOWN_LINES)
    shown['gap_lines_total'] = found['missing_lines']
    shown['see_3d'] = _see_3d(db, set_item_id)
    if _switched(params):
        _with_split(db, params, shown)
    return shown


def context(db, params, selected=None):
    """What the list page shows: the ranked page with its words, the options, and the panel of the selected set (the first when none is named)."""
    answer = build_scout.scout(db, limit=PAGE, offset=(params['page'] - 1) * PAGE, cost=True, split=True, **sources(params), **params['filters'])
    answer['sets'] = build_scout.sets_count(db, answer)
    rows = _sets(db, answer['results'])
    panel = None
    if rows:
        panel = (detail(db, params, selected) if selected else None) or detail(db, params, rows[0]['set_item_id'])
        for r in rows:
            r['selected'] = r['set_item_id'] == (panel or {}).get('set_item_id')
    pages = max(1, -(-answer['total'] // PAGE))
    found = dict(answer=answer, rows=rows, panel=panel, options=options(db), pages=pages, page=params['page'],
                 has_stock=bool(answer['input']['lines']))
    if _switched(params):
        found.update(source_text=_source_label(db, params), counted_text=_counted_text(params, answer['counted']))
    return found
