"""Workbench gaps, matching, picking and stock transfers on the collection store.

**Gaps.** What a copy lacks: a live set line's missing and damaged pieces, a live figure line's missing figures, a missing booklet or box
(a set copy without the status flag "Instructions present" / "Box present"), and a loose figure's missing parts. A retired line is no line,
a spare is not a gap, a figure's own parts are not set gaps (design 4.4, 4.5).

**Matching is by item id.** A gap names an item (and a colour for a part); loose stock matches when it is the same item in the same colour.
A booklet or box is the exception: a set's booklet is the item whose BrickLink number is the set's BrickLink number, so a gap and a stock
row meet on `('instructions', <that number>)`. Nothing is blocked because a link is still "to check" (the Rebrickable id is exact); the
mark stays on the row (`unresolved`) for the screen. Retired lines are never matched.

**Take and Give** move loose stock into a gap and lower the gap in one transaction under one `workbench` receipt event (tables before and
after, undone by `core/undo.py` through the collection's generic undoer). Each move also writes a `stock_transfer` row naming the rows
involved and that event; Undo keeps those rows (they are provenance, like the event itself).

A receipt's last entry may be `context` (what a history row says); it is not a table.
"""
from collections import Counter, defaultdict
import json
import re

from . import add, collection, items, pictures, part_groups
from . import set_scoring
from . import stand_ins
from . import stock as stock_module
from . import undo as undoing
from .completeness import shown_sql
from .errors import StaleMatch
from .gaps import figure_gap_sql, part_gap_sql
from .lending import DONOR_SHORT, _lend_rows, donor_lines, open_by_line, refuse_undo, undo_part_out
from .transaction import transaction
from ..store4 import fetched
from ..store4.connect import has_catalogue, now as stamp_now

ENTITY = 'workbench'
GAP_KINDS = {'part': 'P', 'figure': 'M', 'stock-part': 'P', 'instructions': 'I', 'box': 'O'}
STATUS_FLAG = {'instructions': 'Instructions present', 'box': 'Box present'}
BOOKLET_KIND = {'instructions': 'instructions', 'box': 'box'}


def stamp():
    return stamp_now()


# ---------- flags and stock availability ----------

def flag(db, name):
    """The id of the live status flag called `name`, or None unless there is exactly one."""
    rows = db.execute("SELECT id FROM main.flag WHERE archived_at IS NULL AND kind='status' AND lower(name)=lower(?)", (name,)).fetchall()
    return rows[0][0] if len(rows) == 1 else None


def asserted(db, copy_id, name):
    identifier = flag(db, name)
    return bool(identifier and db.execute('SELECT 1 FROM main.copy_flag WHERE copy_id=? AND flag_id=?', (copy_id, identifier)).fetchone())


def defective_figures(db):
    """Ids of the loose figures with a live part line marked missing or damaged: they are not offered."""
    return {r[0] for r in db.execute('SELECT DISTINCT stock_id FROM main.stock_part WHERE retired_at IS NULL AND (missing>0 OR damaged>0)')}


def available(db, row, *, defective=None):
    """How many of a loose stock row can be given: none when damaged, none for a figure whose own parts are defective."""
    if row['condition'] == 'damaged':
        return 0
    if row['kind'] == 'minifigure':
        bad = row['id'] in defective if defective is not None else db.execute(
            'SELECT 1 FROM main.stock_part WHERE stock_id=? AND retired_at IS NULL AND (missing>0 OR damaged>0)', (row['id'],)).fetchone()
        if bad:
            return 0
    return max(0, (row['quantity'] or 0) - (row['missing'] or 0) - (row['damaged'] or 0))


def identity(row):
    """What a gap or a stock row is matched by: `key` when the row carries one, else item and colour."""
    return row['key'] if 'key' in row else (row['item_id'], row['color_id'])


def _booklet_numbers(db, rows, id_column='item_id'):
    """`{item id: BrickLink number}` of booklet or box items, in one batch (None for an item with no BrickLink number)."""
    pairs = {(r[id_column], None) for r in rows}
    return {item: (label.bricklink[1] if label.bricklink else None) for (item, _), label in items.labels(db, pairs).items()}


def stock_key(row, numbers):
    """The matching key of a stock row (`numbers` is `_booklet_numbers` of the booklet and box rows)."""
    if row['kind'] in BOOKLET_KIND.values():
        return (row['kind'], numbers.get(row['item_id']))
    return (row['item_id'], row['color_id'])


# ---------- gaps ----------

def _scope(only):
    return (None, None) if only is None else (json.dumps(sorted(only[0])), json.dumps(sorted(only[1])))


def _in_scope(column, ids):
    """The ` AND <column> IN (...)` clause and its arguments for a JSON id list, or nothing when `ids` is None (the whole store)."""
    return (f' AND {column} IN (SELECT value FROM json_each(?))', (ids,)) if ids is not None else ('', ())


def _copy_headers(db, scope):
    """`{copy id: header}` of the live copies in scope: the copy row with its label and its set's name, number and picture. `completeness`
    is the shown one (`completeness.shown_sql`), never to be written back."""
    clause, args = _in_scope('c.id', scope[0])
    live_copy = f"SELECT c.id,c.item_id,{shown_sql('c')} AS completeness,c.completeness_source,c.condition,c.created_at FROM main.copy c WHERE c.archived_at IS NULL"
    copies = {r['id']: dict(r) for r in db.execute(live_copy + clause + ' ORDER BY c.item_id,c.created_at,c.id', args)}
    for copy_id, label in collection.copy_labels(db, list(copies)).items():
        copies[copy_id]['label'] = label
    decorated = {r['item_id']: r for r in collection.decorate(db, [dict(item_id=i) for i in sorted({c['item_id'] for c in copies.values()})])}
    for c in copies.values():
        d = decorated[c['item_id']]
        c.update(set_no=d['item_no'], set_name=d['name'], name=d['name'], item_no=d['item_no'], item_type='S', number_text=d['number_text'], image=d['image'], unresolved=d['unresolved'], number_source=d['number_source'])
    return copies


def _part_gaps(db, copies, scope):
    clause, args = _in_scope('p.copy_id', scope[0])
    result = []
    for r in db.execute(f'''SELECT p.* FROM main.copy_part p JOIN main.copy c ON c.id=p.copy_id AND c.archived_at IS NULL
                           WHERE p.retired_at IS NULL AND {part_gap_sql('p.')}''' + clause + ' ORDER BY p.id', args):
        need = collection.part_gap(r)
        if need and r['copy_id'] in copies:
            result.append(dict(target='part', target_id=r['id'], copy_id=r['copy_id'], need=need, item_id=r['item_id'], color_id=r['color_id'],
                               quantity=r['quantity'], missing=r['missing'], damaged=r['damaged'], key=(r['item_id'], r['color_id']), copy=copies[r['copy_id']]))
    return result


def _figure_gaps(db, copies, scope):
    clause, args = _in_scope('f.copy_id', scope[0])
    result = []
    for r in db.execute(f'''SELECT f.* FROM main.copy_figure f JOIN main.copy c ON c.id=f.copy_id AND c.archived_at IS NULL
                           WHERE f.retired_at IS NULL AND {figure_gap_sql('f.')}''' + clause + ' ORDER BY f.id', args):
        if r['copy_id'] in copies:
            result.append(dict(target='figure', target_id=r['id'], copy_id=r['copy_id'], need=r['missing'], item_id=r['item_id'], color_id=None,
                               quantity=r['quantity'], missing=r['missing'], damaged=0, key=(r['item_id'], None), copy=copies[r['copy_id']]))
    return result


def _status_gaps(db, copies):
    asserted_flags = {(r[0], r[1]) for r in db.execute('SELECT copy_id,flag_id FROM main.copy_flag')}
    set_numbers = _booklet_numbers(db, [dict(item_id=c['item_id']) for c in copies.values()])
    status_ids = {target: flag(db, name) for target, name in STATUS_FLAG.items()}
    result = []
    for c in copies.values():
        for target, name in STATUS_FLAG.items():
            found = status_ids[target]
            if found and (c['id'], found) not in asserted_flags:
                result.append(dict(target=target, target_id=c['id'], copy_id=c['id'], need=1, item_id=c['item_id'], color_id=None, quantity=1, missing=1, damaged=0,
                                   key=(target, set_numbers.get(c['item_id'])), copy=c, name=name.replace(' present', ' missing')))
    return result


def _loose_figure_gaps(db, scope):
    clause, args = _in_scope('s.id', scope[1])
    result = []
    for r in db.execute('''SELECT p.*,s.item_id AS figure_item FROM main.stock_part p JOIN main.stock s ON s.id=p.stock_id
                           WHERE s.archived_at IS NULL AND s.quantity>0 AND s.kind='minifigure' AND p.retired_at IS NULL AND p.is_spare=0 AND p.missing>0'''
                          + clause + ' ORDER BY s.created_at,s.id,p.id', args):
        result.append(dict(target='stock-part', target_id=r['id'], copy_id=r['stock_id'], need=r['missing'], item_id=r['item_id'], color_id=r['color_id'],
                           quantity=r['quantity'], missing=r['missing'], damaged=r['damaged'], key=(r['item_id'], r['color_id']), figure_item=r['figure_item']))
    figure_stock = {g['copy_id'] for g in result}
    loose = {}
    if figure_stock:
        figures = {r['id']: dict(r) for r in db.execute('SELECT id,item_id FROM main.stock WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(sorted(figure_stock)),))}
        fig_decorated = {r['item_id']: r for r in collection.decorate(db, [dict(item_id=i) for i in sorted({f['item_id'] for f in figures.values()})])}
        for stock_id, f in figures.items():
            d = fig_decorated[f['item_id']]
            loose[stock_id] = dict(id=stock_id, item_id=f['item_id'], set_no=d['item_no'], set_name=d['name'], name=d['name'], item_no=d['item_no'], label='Loose minifigure', item_type='M',
                                   number_text=d['number_text'], image=d['image'], unresolved=d['unresolved'], completeness=None, completeness_source=None)
    for g in result:
        g['copy'] = loose[g['copy_id']]
    return result


def _decorate_gaps(db, result):
    custom = [g.pop('name', None) for g in result]
    decorated = collection.decorate(db, [dict(item_id=g['item_id'], color_id=g['color_id']) for g in result])
    for g, d, name in zip(result, decorated, custom):
        g.update({k: v for k, v in d.items() if k not in ('item_id', 'color_id')})
        if g['target'] in STATUS_FLAG:                       # a missing booklet or box: the set's number and picture, its own words
            g.update(name=name, item_type=GAP_KINDS[g['target']], kind=g['target'], color_name=None, rgb=None, ink=None)
        g['unresolved'] = bool(g['unresolved'] or g['copy'].get('unresolved'))
    return result


def gaps(db, only=None):
    """Every gap, decorated for a screen; `only=(copy_ids, stock_ids)` keeps just those copies' and loose figures' gaps.

    A gap is `dict(target, target_id, copy_id, need, item_id, color_id, key, copy, ...)` plus the decoration of `collection.decorate`
    (`name`, `item_type`, `item_no`, `number_text`, `color_name`, `rgb`, `ink`, `image`, `unresolved`, ...). `target` is `part`
    (`target_id` = the copy_part id), `figure` (the copy_figure id), `instructions` / `box` (the copy id) or `stock-part` (the stock_part
    id of a loose figure, whose id is `copy_id`). Parts first, then figures, booklets and boxes, then loose figures' parts.
    A new gap source goes into its own `_..._gaps` helper, not back into this body."""
    scope = _scope(only)
    copies = _copy_headers(db, scope)
    return _decorate_gaps(db, _part_gaps(db, copies, scope) + _figure_gaps(db, copies, scope) + _status_gaps(db, copies) + _loose_figure_gaps(db, scope))


def relevant(db, item_id, colour, kind, *, copy_ids=(), stock_ids=()):
    """Copies and loose figures whose gaps can reach the matches of one item: those holding a gap on it, and the named ones.

    A superset is fine: `gaps(only=...)` returns every gap of these and the caller filters. A copy is relevant when it holds a gap on the
    item's identity or is named; its other gaps matter because `completes` counts all of a copy's gaps. A booklet or box can fill any set
    copy, so all copies are relevant to it."""
    copies, stock = set(copy_ids), set(stock_ids)
    if kind in BOOKLET_KIND.values():
        copies.update(r[0] for r in db.execute('SELECT id FROM main.copy WHERE archived_at IS NULL'))
        return copies, stock
    copies.update(r[0] for r in db.execute(f'SELECT DISTINCT copy_id FROM main.copy_part WHERE item_id=? AND color_id IS ? AND retired_at IS NULL AND {part_gap_sql()}', (item_id, colour)))
    copies.update(r[0] for r in db.execute(f'SELECT DISTINCT copy_id FROM main.copy_figure WHERE item_id=? AND retired_at IS NULL AND {figure_gap_sql()}', (item_id,)))
    stock.update(r[0] for r in db.execute('SELECT DISTINCT stock_id FROM main.stock_part WHERE item_id=? AND color_id IS ? AND is_spare=0 AND retired_at IS NULL AND missing>0', (item_id, colour)))
    return copies, stock


def completion_context(db, all_gaps):
    """Group required gaps once and load copy-level ranking facts once: `({copy: Counter(key)}, {copies a match can complete})`: those with
    "Set is checked", less the ones in the first part that have parts lent out (#1821)."""
    counts = defaultdict(Counter)
    for gap in all_gaps:
        if gap['target'] in ('part', 'figure'):
            counts[gap['copy_id']][identity(gap)] += 1
    identifier = flag(db, 'Set is checked')
    checked = {r[0] for r in db.execute('SELECT copy_id FROM main.copy_flag WHERE flag_id=?', (identifier,))} if identifier else set()
    checked |= {r[0] for r in db.execute('SELECT id FROM main.copy WHERE checked_by IS NOT NULL AND archived_at IS NULL')}      # #489: a Rebrickable pull checked it
    lent = open_by_line(db, counts)
    if lent:
        checked -= {r[0] for r in db.execute('SELECT DISTINCT copy_id FROM main.copy_part WHERE retired_at IS NULL AND id IN (SELECT value FROM json_each(?))', (json.dumps(sorted(lent)),))}
    return counts, checked


# ---------- the order stock is drawn in ----------

# Stock rows with the names `take_order` reads; an archived lot counts as no lot, an archived storage as no storage.
NAMED_STOCK = '''SELECT s.*,l.id AS live_lot_id,l.name AS lot_name,t.name AS storage_name FROM main.stock s
    LEFT JOIN main.lot l ON l.id=s.lot_id AND l.archived_at IS NULL LEFT JOIN main.storage t ON t.id=s.storage_id AND t.archived_at IS NULL'''


def take_order(row, have, need):
    """The sort key of a `NAMED_STOCK` row for a missing line that still needs `need`: the most usable pieces first (capped at `need`), then
    a row in a lot before one in no lot, lot name, storage name, stock id. The single place for this order, use it rather than writing a copy."""
    return (-min(have, need), row['live_lot_id'] is None, row['lot_name'] or '', row['storage_name'] is None, row['storage_name'] or '', row['id'])


# ---------- the Matchmaker ----------

def _usable_stock(db, wanted):
    """`{key: [(stock row, have)]}` for the live loose stock whose key some gap wants and of which some can be given."""
    # A part or figure row's key is its (item, colour): only rows of a wanted item can match. A booklet or box row's key is its BrickLink
    # number, read below for every such row.
    items_wanted = json.dumps(sorted({key[0] for key in wanted if isinstance(key[0], int)}))
    rows = [dict(r) for r in db.execute(f"""SELECT * FROM main.stock WHERE archived_at IS NULL AND quantity>0 AND kind IN ('part','minifigure','instructions','box')
        AND (kind IN ({','.join(repr(k) for k in sorted(set(BOOKLET_KIND.values())))}) OR item_id IN (SELECT value FROM json_each(?))) ORDER BY id""", (items_wanted,))]
    numbers = _booklet_numbers(db, [r for r in rows if r['kind'] in BOOKLET_KIND.values()])
    defective = defective_figures(db)
    found = defaultdict(list)
    for row in rows:
        key = stock_key(row, numbers)
        if key not in wanted or key[1] is None and row['kind'] in BOOKLET_KIND.values():
            continue
        have = available(db, row, defective=defective)
        if have:
            found[key].append((row, have))
    return found


def _match_order(r):
    """Completing first, then the amount and the set; equal rows by what the reader sees (#1384), the ids only last. In a tie loose stock
    stands before a donor, and the donor with more pieces before one with fewer."""
    seen = (r.get('name') or '', r.get('item_no') or '', r.get('color_name') or '')
    donor = r.get('source_kind') == 'copy'
    # A stock id is text and a donor's id is a number: `str` lets the two meet.
    return (not r['completes'], -r['suggested'], r['copy']['set_no'], *seen, r['copy_id'], donor, -r['have'] if donor else 0, str(r['source_id']))


def _completes(gap, have, totals, eligible):
    """Whether `have` pieces complete the gap's copy: the gap is its only one, the copy can be completed and the pieces cover the need."""
    return bool(gap['target'] in ('part', 'figure') and totals[gap['copy_id']] == 1 and gap['copy_id'] in eligible and have >= gap['need'])


def _donor_rows(db, all_gaps, stock, totals, eligible):
    """The donor rows of `matches`: one per part gap and donor line, for what the loose `stock` lacks of the gap. A gap of a parted-out
    copy gets none."""
    part_gaps = [g for g in all_gaps if g['target'] == 'part']
    if not part_gaps:
        return []
    parted = {r[0] for r in db.execute("SELECT id FROM main.copy WHERE archived_at IS NULL AND build_state='parted_out'")}
    lines = defaultdict(list)
    for line in donor_lines(db, wanted={identity(g) for g in part_gaps}):
        lines[line['item_id'], line['color_id']].append(line)
    result = []
    for gap in part_gaps:
        loose = sum(have for _, have in stock.get(identity(gap), ()))
        rest = gap['need'] - loose
        if rest <= 0 or gap['copy_id'] in parted:
            continue
        for line in lines.get(identity(gap), ()):
            if line['copy_id'] == gap['copy_id']:
                continue
            result.append(dict(gap, source_kind='copy', source_id=line['copy_part_id'], source_copy_id=line['copy_id'], have=line['have'],
                               suggested=min(line['have'], rest), completes=_completes(gap, loose + line['have'], totals, eligible),
                               source_note=None, storage=line['storage_id']))
    return result


def matches(db, *, all_gaps=None, donors=False):
    """Loose stock that could fill gaps: one row per (gap, stock row), completing matches first, then the larger amount.

    With `donors=True` each row has `source_kind` ('stock' or 'copy'), and a part gap that loose stock does not cover also has one row per
    donor line of a parted-out copy (`source_id` = its copy_part id, `source_copy_id` = the donor)."""
    all_gaps = gaps(db) if all_gaps is None else all_gaps
    counts, eligible = completion_context(db, all_gaps)
    totals = {copy_id: sum(keys.values()) for copy_id, keys in counts.items()}
    stock = _usable_stock(db, {identity(g) for g in all_gaps})
    kind = dict(source_kind='stock') if donors else {}
    result = []
    for gap in all_gaps:
        for source, have in stock.get(identity(gap), ()):
            result.append(dict(gap, **kind, source_id=source['id'], have=have, suggested=min(have, gap['need']),
                               completes=_completes(gap, have, totals, eligible), source_note=source['note'], storage=source['storage_id']))
    if donors:
        result += _donor_rows(db, all_gaps, stock, totals, eligible)
    return sorted(result, key=_match_order)


def _source(row):
    """What a match row draws from, `(source_kind, source_id)`; a row without a kind is loose stock."""
    return row.get('source_kind', 'stock'), row['source_id']


def group_matches(db, rows, all_gaps):
    """Candidate coverage per copy; each source is capped within each copy, not reserved, and loose stock is used before donors.

    `from_donors` is the part of `covered` that comes from donors."""
    grouped = {}
    for row in rows:
        group = grouped.setdefault(row['copy_id'], dict(copy=row['copy'], rows=[], covered=0, missing=0, completes=False, owned_copy=row['target'] != 'stock-part'))
        group['rows'].append(row)
    _, checked_copies = completion_context(db, all_gaps)
    gaps_by_copy = defaultdict(list)
    for gap in all_gaps:
        gaps_by_copy[gap['copy_id']].append(gap)
    for identifier, group in grouped.items():
        remaining = {_source(r): r['have'] for r in group['rows']}
        candidates = defaultdict(list)
        for row in sorted(group['rows'], key=lambda r: _source(r)[0] != 'stock'):
            candidates[(row['target'], str(row['target_id']))].append(row)
        required_missing = required_covered = group['from_donors'] = 0
        for gap in gaps_by_copy[identifier]:
            need, covered = gap['need'], 0
            for row in candidates[(gap['target'], str(gap['target_id']))]:
                amount = min(need - covered, remaining[_source(row)])
                covered += amount
                remaining[_source(row)] -= amount
                if _source(row)[0] == 'copy':
                    group['from_donors'] += amount
            group['missing'] += need
            group['covered'] += covered
            if gap['target'] in ('part', 'figure'):
                required_missing += need
                required_covered += covered
        c = group['copy']
        group['completes'] = bool(required_missing and required_missing == required_covered
                                  and identifier in checked_copies and c.get('completeness_source') == 'derived')
        group['kinds'] = list(dict.fromkeys(r['item_type'] for r in group['rows']))
    return sorted((g for g in grouped.values() if g['missing']),
                  key=lambda g: (not g['completes'], -(g['covered'] / g['missing'] if g['missing'] else 1), g['copy']['set_no'], g['copy']['id']))


def _donor_boxes(db, rows):
    """`{donor copy id: (copy header, storage name or None)}` of the donor rows among the match `rows`, all donors in one read."""
    donor_rows = [r for r in rows if r['source_kind'] == 'copy']
    if not donor_rows:
        return {}
    headers = _copy_headers(db, _scope(({r['source_copy_id'] for r in donor_rows}, ())))
    wanted = json.dumps(sorted({r['storage'] for r in donor_rows if r['storage'] is not None}))
    names = {r['id']: r['name'] for r in db.execute('SELECT id,name FROM main.storage WHERE archived_at IS NULL AND id IN (SELECT value FROM json_each(?))', (wanted,))}
    return {r['source_copy_id']: (headers[r['source_copy_id']], names.get(r['storage'])) for r in donor_rows}


def split_match_lines(db, groups):
    """Give each group of `group_matches` (made from `matches(donors=True)`) its `lines`, and leave only the loose rows in `rows`.

    A line is one missing line of the copy: `row` (a match row of it, for what is missing), `rows` (its loose rows), `loose` (their
    pieces), `in_donors` (the pieces of its donors, 0 without one) and `donors` (one box per donor, the one that covers the most first;
    `suggested` is the most it can lend here, `start` the count its box opens with)."""
    donors = _donor_boxes(db, [r for g in groups for r in g['rows']])
    for group in groups:
        lines = {}
        for row in group['rows']:
            line = lines.setdefault((row['target'], str(row['target_id'])), dict(row=row, rows=[], loose=0, in_donors=0, donors=[]))
            if row['source_kind'] == 'stock':
                line['rows'].append(row)
                line['loose'] += row['have']
                continue
            copy, storage = donors[row['source_copy_id']]
            line['in_donors'] += row['have']
            line['donors'].append(dict(copy_part_id=row['source_id'], copy_id=row['source_copy_id'], name=copy['name'], label=copy['label'],
                                       have=row['have'], storage=storage, suggested=row['suggested']))
        for line in lines.values():
            line['donors'].sort(key=lambda d: (-d['suggested'], -d['have'], d['copy_id'], d['copy_part_id']))
            rest = line['row']['need'] - line['loose']
            for donor in line['donors']:                        # each box starts at what loose stock and the boxes above it leave open
                donor['start'] = max(1, min(donor['suggested'], rest))
                rest -= donor['start']
        group['lines'] = list(lines.values())
        group['rows'] = [r for r in group['rows'] if r['source_kind'] == 'stock']


# ---------- the Part Runner ----------

PICKER_KEYS = ('category', 'group', 'colour', 'size', 'set', 'storage')
PICKER_DEFAULT = ('category', 'colour', 'size', 'set', 'storage')


def _stored_parts(db):
    """Single place, use it rather than writing a copy: the usable loose part rows (dicts with `storage_name`) that sit in a named live storage."""
    defective = defective_figures(db)
    for raw in db.execute('''SELECT s.*,t.name AS storage_name FROM main.stock s JOIN main.storage t ON t.id=s.storage_id
                             WHERE s.kind='part' AND s.archived_at IS NULL AND t.archived_at IS NULL AND t.name IS NOT NULL'''):
        source = dict(raw)
        if available(db, source, defective=defective):
            yield source


def _picker_donors(db, grouped, stock):
    """Give each picker row `loose`, the usable loose pieces of `stock`, and `donors`, the donor lines for what `loose` lacks of `total`, the
    line that covers the most first. Parted-out copies take nothing from donors: their needs do not count here."""
    parted = {r[0] for r in db.execute("SELECT id FROM main.copy WHERE archived_at IS NULL AND build_state='parted_out'")}
    lines = defaultdict(list)
    for line in donor_lines(db, wanted={identity(g) for g in grouped}):
        lines[line['item_id'], line['color_id']].append(line)
    for g in grouped:
        g['loose'] = sum(have for _, have in stock.get(identity(g), ()))
        g['donors'] = []
        rest = sum(r['need'] for r in g['needs'] if r['copy_id'] not in parted) - g['loose']
        if rest <= 0:
            continue
        g['donors'] = [dict(copy_part_id=line['copy_part_id'], copy_id=line['copy_id'], have=line['have'], storage_id=line['storage_id'])
                       for line in sorted(lines.get(identity(g), ()), key=lambda line: (-min(line['have'], rest), line['copy_id'], line['copy_part_id']))]


def picker(db, selected, ranking=None, *, all_gaps=None, donors=False):
    """The missing parts of the chosen copies, one row per part and colour, in the picking order.

    With `donors=True` each row also has `loose` (the usable loose pieces) and `donors` (the donor lines for what loose stock lacks)."""
    all_gaps = gaps(db) if all_gaps is None else all_gaps
    selected = set(selected)
    counts, eligible = completion_context(db, all_gaps)
    totals = {copy_id: sum(keys.values()) for copy_id, keys in counts.items()}
    grouped = {}
    for r in (r for r in all_gaps if r['target'] == 'part' and r['copy_id'] in selected):
        g = grouped.setdefault(identity(r), dict(r, needs=[], total=0, completes=0))
        g['needs'].append(r)
        g['total'] += r['need']
    for g in grouped.values():
        for copy_id in {r['copy_id'] for r in g['needs']}:
            if totals[copy_id] == counts[copy_id][identity(g)] and copy_id in eligible:
                g['completes'] += 1
    names = collection._names(db, [g['item_id'] for g in grouped.values()])
    for g in grouped.values():
        g['category'] = (names.get(g['item_id'], {}).get('category_name') or '').strip() or None
    storage_names = defaultdict(set)
    for source in _stored_parts(db):
        storage_names[(source['item_id'], source['color_id'])].add(source['storage_name'])
    for g in grouped.values():
        g['rank_set'] = min(r['copy']['set_no'] for r in g['needs'])
        g['rank_storage'] = ' · '.join(sorted(storage_names[identity(g)]))
    if donors:
        _picker_donors(db, list(grouped.values()), _usable_stock(db, {identity(g) for g in grouped.values()}))
    return order_picker(list(grouped.values()), ranking, part_groups.overrides(db))


def _live_storages(db):
    """`{storage id: row}` of the live storages, what `_storage_place` reads."""
    return {r['id']: dict(r) for r in db.execute('SELECT id,name,short_id,parent_id FROM main.storage WHERE archived_at IS NULL')}


def _storage_place(storages, identifier):
    """`dict(code, root, leaf)` of one storage of `_live_storages`, or None when it is not among them."""
    leaf = storages.get(identifier)
    if leaf is None:
        return None
    top, seen = leaf, set()
    while top['parent_id'] in storages and top['id'] not in seen:
        seen.add(top['id'])
        top = storages[top['parent_id']]
    return dict(code=top['short_id'], root=top['name'], leaf=leaf['name'])


def picker_places(db, rows):
    """Where each part of a picker snapshot sits: `{(item_id, color_id): [{code, root, leaf}]}`, the usable loose lots' storages in the order the picker ranks them by
    (by name). `leaf` is the storage the lot is in (a drawer), `root` the top storage that holds it (a shelf) and `code` its label code."""
    storages = _live_storages(db)
    wanted = {(r['item_id'], r['color_id']) for r in rows}
    found = defaultdict(dict)
    for source in _stored_parts(db):
        key = (source['item_id'], source['color_id'])
        if key in wanted:
            place = _storage_place(storages, source['storage_id'])
            if place is None:     # a lot whose storage is gone from the list: no location rather than an error
                continue
            found[key].setdefault(source['storage_id'], place)
    return {key: sorted(places.values(), key=lambda p: p['leaf']) for key, places in found.items()}


def _reader_label(label):
    """A copy label as the reader sees it: a numbered `Set 2` reads `Copy 2`."""
    return re.sub(r'^Set (?=\d+$)', 'Copy ', label)


def _title(copy):
    """A copy header as the reader names it: `<set name> · <copy label>`."""
    return f"{copy['name']} · {_reader_label(copy['label'])}"


def copy_titles(db, copy_ids):
    """`{copy id: '<set name> · <copy label>'}` of the live copies among `copy_ids`, in one read of all."""
    copy_ids = set(copy_ids)
    return {copy_id: _title(header) for copy_id, header in _copy_headers(db, _scope((copy_ids, ()))).items()} if copy_ids else {}


def copy_title(db, copy_id):
    """`<set name> · <copy label>` of a live copy, or None when there is none."""
    return copy_titles(db, {copy_id}).get(copy_id)


def _donor_choices(db, rows, parted):
    """`{(item_id, color_id): [choice]}` of the picker `rows` whose part a donor has, the donor that covers the most first.

    A choice is `dict(copy_id, title, name, label, have, storage, place)`: `have` is what `found` can take from that donor (its first line of
    the part), `storage` the donor's storage name and `place` its `_storage_place`, both None without one. A part that only parted-out copies
    need has no choices; `parted` are the ids of the parted-out copies."""
    if not rows:
        return {}
    needs = {identity(r): sum(n['need'] for n in r['needs'] if n['copy_id'] not in parted) for r in rows}
    wanted = {key for key, need in needs.items() if need}
    if not wanted:
        return {}
    lines = {}
    for line in donor_lines(db, wanted=wanted):
        lines.setdefault(((line['item_id'], line['color_id']), line['copy_id']), line)
    donors = _donor_boxes(db, [dict(source_kind='copy', source_copy_id=line['copy_id'], storage=line['storage_id']) for line in lines.values()])
    storages = _live_storages(db) if donors else {}
    result = defaultdict(list)
    for (key, copy_id), line in sorted(lines.items(), key=lambda entry: (-min(entry[1]['have'], needs[entry[0][0]]), entry[0][1])):
        copy, storage = donors[copy_id]
        result[key].append(dict(copy_id=copy_id, title=_title(copy), name=copy['name'], label=_reader_label(copy['label']), have=line['have'],
                                storage=storage, place=_storage_place(storages, line['storage_id'])))
    return result


def _name_source(row, donors, loose, parted):
    """Give a picker row whose part a donor has its `loose` pieces, its `donors` and `donor_selected` (the donor the Found form opens on,
    None for "Not from a donor"). `no_lending` holds the target ids of the needs a donor cannot lend to: those of parted-out copies.
    Without loose stock it also gets `from_donor`, the donor to take it from, whose storage is its place."""
    row.update(loose=loose, donors=donors, donor_selected=None if loose else donors[0]['copy_id'],
               no_lending={n['target_id'] for n in row['needs'] if n['copy_id'] in parted})
    if not loose:
        row['from_donor'] = donors[0]
        row['places'] = [donors[0]['place']] if donors[0]['place'] else []


def place_picker_rows(db, rows):
    """Give each row of `picker(donors=True)` its `places`, where to take the part. A row whose part no donor has holds nothing else new;
    for the others see `_name_source`."""
    parted = {r[0] for r in db.execute("SELECT id FROM main.copy WHERE archived_at IS NULL AND build_state='parted_out'")} if rows else set()
    donors = _donor_choices(db, rows, parted)
    places = picker_places(db, rows)
    for row in rows:
        key = identity(row)
        row['places'] = places.get(key, [])
        row.pop('donors', None)
        loose = row.pop('loose', 0)
        if key in donors:
            _name_source(row, donors[key], loose, parted)


def found_sentence(db, item_id, color_id, destination, assignments, amount, donor_copy_id):
    """What a find with a donor did: the pieces, the sets (or loose stock) they went to and the donor that lent them."""
    name = collection.decorate(db, [dict(item_id=item_id, color_id=color_id)])[0]['name'].replace(' x ', ' × ')
    target = 'loose stock'
    if destination == 'set':
        wanted = [int(i) for i in assignments]
        copy_of = {r['id']: r['copy_id'] for r in db.execute('SELECT id,copy_id FROM main.copy_part WHERE retired_at IS NULL AND id IN (SELECT value FROM json_each(?))', (json.dumps(wanted),))}
        headers = _copy_headers(db, _scope((set(copy_of.values()), ())))
        sets = list(dict.fromkeys(headers[copy_of[i]]['name'] for i in wanted))
        target = ' and '.join(filter(None, (', '.join(sets[:-1]), sets[-1])))
    return f'{amount} × {name} added to {target}. Lent by {copy_title(db, donor_copy_id)}.'


def picker_keys(rows):
    """Return ranking keys, labels and unavailable reasons for a picker snapshot.

    Category and Category group require a collection category or its catalogue fallback.
    """
    reasons = dict(size='No part sizes are recorded',
                   category='' if any(r.get('category') for r in rows) else 'No category is recorded for these parts',
                   storage='' if any(r.get('rank_storage') for r in rows) else 'No usable loose parts have a recorded location')
    reasons['group'] = reasons['category']
    return [dict(key=k, label='Category group' if k == 'group' else k.capitalize(), reason=reasons.get(k, '')) for k in PICKER_KEYS]


def order_picker(rows, ranking=None, moved=None):
    """Order picker rows by enabled ranking keys, ignoring unknown or unavailable keys.

    `None` uses `PICKER_DEFAULT`, which leaves Category group off. An explicit empty
    ranking uses the completion, item number, colour id and item id tie-breakers.
    Group ordering follows `part_groups.GROUPS`, with absent categories in Other; `moved` (`part_groups.overrides`) are the person's category moves.
    """
    enabled = set(k['key'] for k in picker_keys(rows) if not k['reason'])
    ranking = list(dict.fromkeys(k for k in (PICKER_DEFAULT if ranking is None else ranking) if k in enabled))

    def key(row):
        values = dict(group=list(part_groups.GROUPS).index(part_groups.group_of(row.get('category'), overrides=moved)), completes=-row['completes'], colour=row.get('color_name') or '', category=row.get('category') or '', set=row['rank_set'], storage=row['rank_storage'])
        return tuple((k != 'colour' and values[k] == '', values[k]) for k in ranking) + (-row['completes'], row['item_no'], row['color_id'] or 0, row['item_id'])
    return sorted(rows, key=key)


# ---------- the receipt of a request ----------

class Tracker:
    """Collects the rows a request changes, before and after, and writes the one receipt event (`collection.receipt`'s tables format).

    `touch` a row (or link set) before changing it; `created` the rows the request inserts; `write` then snapshots every touched row
    again, keeps those that really changed and writes the event. A modified row and a created row of one table are separate entries
    (the undoer archives created rows and puts modified rows back)."""

    def __init__(self, db):
        self.db = db
        self.before = {}               # table -> {id: row dict, or None for a row the request created}
        self.links = {}                # link table -> {owner id: rows before}
        self.extra = None

    def snapshot(self, table, ids):
        """The rows of `table` with these keys; a subclass adds tables (the orders' journal does)."""
        return collection.snapshot(self.db, table, ids)

    def key(self, table):
        return 'id'

    def touch(self, table, *ids):
        seen = self.before.setdefault(table, {})
        new = [i for i in dict.fromkeys(ids) if i not in seen]
        if new:
            rows = {r[self.key(table)]: r for r in self.snapshot(table, new)}
            for identifier in new:
                seen[identifier] = rows.get(identifier if table not in collection.INTEGER_IDS else int(identifier))

    def touch_links(self, table, owner):
        self.links.setdefault(table, {}).setdefault(owner, collection.links(self.db, table, owner))

    def created(self, table, identifier):
        self.before.setdefault(table, {}).setdefault(identifier, None)

    def context(self, **values):
        self.extra = values

    def entries(self):
        entries = []
        for table, seen in self.before.items():
            key = self.key(table)
            now_rows = {r[key]: r for r in self.snapshot(table, list(seen))}
            changed = [i for i, old in seen.items() if old is not None and i in now_rows and now_rows[i] != old]
            if changed:
                after = self.snapshot(table, changed)
                entries.append((table, [seen[r[key]] for r in after], after))
            made = [i for i, old in seen.items() if old is None and i in now_rows]
            if made:
                entries.append((table, [], self.snapshot(table, made)))
            removed = [i for i, old in seen.items() if old is not None and i not in now_rows]
            if removed:
                entries.append((table, [seen[i] for i in removed], []))
        for table, owners in self.links.items():
            for owner, old in owners.items():
                new = collection.links(self.db, table, owner)
                if new != old:
                    entries.append((table, old, new))
        return entries

    def write(self, field, entity=ENTITY):
        entries = self.entries()
        if self.extra is not None:
            entries.append(('context', [self.extra], [self.extra]))
        return collection.receipt(self.db, entries, field, entity=entity)


def _recompute(db, tracker, copy_id):
    """A copy whose completeness is derived follows its gaps."""
    state = collection_derived(db, copy_id)
    if state is None:
        return
    row = db.execute('SELECT completeness FROM main.copy WHERE id=?', (copy_id,)).fetchone()
    if state != row['completeness']:
        tracker.touch('copy', copy_id)
        db.execute('UPDATE main.copy SET completeness=?,updated_at=? WHERE id=?', (state, stamp(), copy_id))


def collection_derived(db, copy_id):
    from .completeness import derived_state
    return derived_state(db, copy_id)


def _give_back_surplus(db, tracker, copy_part_id):
    """Return stand-ins above a copy part line's missing count to loose stock."""
    rows = [dict(r) for r in db.execute('SELECT * FROM main.copy_part_substitute WHERE copy_part_id=? ORDER BY id DESC', (copy_part_id,))]
    if not rows:
        return
    line = db.execute('SELECT missing FROM main.copy_part WHERE id=?', (copy_part_id,)).fetchone()
    left = stand_ins.surplus(line['missing'] if line else 0, rows)
    for row in rows:
        if left <= 0:
            break
        k = min(row['quantity'], left)
        _remove_stand_in(db, tracker, row, k)
        left -= k


def reduce_gap(db, tracker, gap, amount, *, update_completeness=True):
    """Lower a gap by `amount` (a part's missing first, then its damaged; a figure's missing and its parts'; a flag set)."""
    target = gap['target']
    if target == 'part':
        tracker.touch('copy_part', gap['target_id'])
        db.execute('UPDATE main.copy_part SET missing=max(0,missing-?),damaged=max(0,damaged-max(0,?-missing)) WHERE id=?', (amount, amount, gap['target_id']))
        _give_back_surplus(db, tracker, gap['target_id'])
    elif target == 'stock-part':
        tracker.touch('stock_part', gap['target_id'])
        db.execute('UPDATE main.stock_part SET missing=missing-? WHERE id=?', (amount, gap['target_id']))
    elif target == 'figure':
        tracker.touch('copy_figure', gap['target_id'])
        db.execute('UPDATE main.copy_figure SET missing=missing-? WHERE id=?', (amount, gap['target_id']))
        # Parts covered by the whole missing figure cease to be missing too.
        # A component row's quantity already counts every figure of the line, so one figure covers quantity / figures of it.
        figures = db.execute('SELECT quantity FROM main.copy_figure WHERE id=?', (gap['target_id'],)).fetchone()[0] or 1
        for part in db.execute('SELECT * FROM main.copy_part WHERE copy_figure_id=? AND retired_at IS NULL AND is_spare=0', (gap['target_id'],)).fetchall():
            delta = min(part['missing'] + part['damaged'], amount * part['quantity'] // figures)
            if delta:
                tracker.touch('copy_part', part['id'])
                db.execute('UPDATE main.copy_part SET missing=max(0,missing-?),damaged=max(0,damaged-max(0,?-missing)) WHERE id=?', (delta, delta, part['id']))
    else:
        tracker.touch_links('copy_flag', gap['copy_id'])
        db.execute('INSERT INTO main.copy_flag(copy_id,flag_id) VALUES(?,?)', (gap['copy_id'], flag(db, STATUS_FLAG[target])))
    if update_completeness and target != 'stock-part':
        _recompute(db, tracker, gap['copy_id'])


def _line_id(target_id):
    """Single place, use it rather than writing a copy: the line id as an int, or None when it is not one."""
    text = str(target_id).strip() if isinstance(target_id, (int, str)) and not isinstance(target_id, bool) else ''
    if text[:1] == '-':
        text = text[1:]
    if not (text.isascii() and text.isdigit()) or len(text) > 19:      # no '1_0', no non-ASCII digits, no 5000-digit string
        return None
    number = int(text)
    return int(target_id) if number <= 2 ** 63 - 1 else None          # SQLite cannot bind a wider integer


def _stock_part_gap(db, skey, copy_id, target_id):
    figure = db.execute("SELECT * FROM main.stock WHERE id=? AND archived_at IS NULL AND quantity>0 AND kind='minifigure'", (copy_id,)).fetchone()
    part_id = _line_id(target_id)
    if part_id is None:
        return None
    row = db.execute('SELECT * FROM main.stock_part WHERE id=? AND stock_id=? AND retired_at IS NULL AND is_spare=0 AND missing>0', (part_id, copy_id)).fetchone() if figure else None
    if not row or (row['item_id'], row['color_id']) != skey:
        return None
    return dict(row, copy_id=copy_id, target='stock-part', target_id=row['id'], need=row['missing'], key=skey)


def _copy_part_gap(db, skey, copy_id, target_id):
    part_id = _line_id(target_id)
    if part_id is None:
        return None
    row = db.execute(f'SELECT * FROM main.copy_part WHERE copy_id=? AND id=? AND retired_at IS NULL AND {part_gap_sql()}', (copy_id, part_id)).fetchone()
    if not row or (row['item_id'], row['color_id']) != skey:
        return None
    return dict(row, copy_id=copy_id, target='part', target_id=row['id'], need=collection.part_gap(row), key=skey)


def _figure_gap(db, skey, copy_id, target_id):
    figure_id = _line_id(target_id)
    if figure_id is None:
        return None
    row = db.execute(f'SELECT * FROM main.copy_figure WHERE id=? AND copy_id=? AND retired_at IS NULL AND {figure_gap_sql()}', (figure_id, copy_id)).fetchone()
    if not row or (row['item_id'], None) != skey:
        return None
    return dict(row, color_id=None, copy_id=copy_id, target='figure', target_id=row['id'], need=row['missing'], key=skey)


def _status_gap(db, skey, copy_id, copy, target, target_id):
    name = STATUS_FLAG[target]
    if str(target_id) != str(copy_id) or not flag(db, name) or asserted(db, copy_id, name):
        return None
    number = _booklet_numbers(db, [copy])[copy['item_id']]
    if number is None or skey != (target, number):
        return None
    return dict(item_id=copy['item_id'], color_id=None, copy_id=copy_id, target=target, target_id=copy_id, need=1, key=skey)


def requested_gap(db, source, copy_id, target, target_id):
    """Read only the requested copy (or loose figure) and line under the write lock; None when it is not a gap `source` can fill. New targets go into their own helper, not back into this body."""
    skey = stock_key(source, _booklet_numbers(db, [source]) if source['kind'] in BOOKLET_KIND.values() else {})
    if target == 'stock-part':
        return _stock_part_gap(db, skey, copy_id, target_id)
    copy = db.execute('SELECT * FROM main.copy WHERE id=? AND archived_at IS NULL', (copy_id,)).fetchone()
    if not copy:
        return None
    if target == 'part':
        return _copy_part_gap(db, skey, copy_id, target_id)
    if target == 'figure':
        return _figure_gap(db, skey, copy_id, target_id)
    if target in STATUS_FLAG:
        return _status_gap(db, skey, copy_id, copy, target, target_id)
    return None


def move_stock(db, tracker, source, match, amount):
    """One source row into one gap: the stock arithmetic behind every transfer and take. Returns the `stock_transfer` row to write."""
    tracker.touch('stock', source['id'])
    snapshot = json.dumps(tracker.before['stock'][source['id']], sort_keys=True)
    db.execute('UPDATE main.stock SET quantity=quantity-?,updated_at=? WHERE id=?', (amount, stamp(), source['id']))
    reduce_gap(db, tracker, match, amount)
    target = match['target']
    return dict(kind=target, stock_id=source['id'], copy_id=None if target == 'stock-part' else match['copy_id'],
                copy_part_id=match['target_id'] if target == 'part' else None, copy_figure_id=match['target_id'] if target == 'figure' else None,
                stock_part_id=match['target_id'] if target == 'stock-part' else None, item_id=source['item_id'], color_id=source['color_id'],
                quantity=amount, source_snapshot=snapshot)


def _finish_transfer(db, tracker, transfers, field, **context):
    """Write the receipt, then the `stock_transfer` rows that name its event. Returns the event id."""
    tracker.context(**context)
    event = tracker.write(field)
    when = stamp()
    for t in transfers:
        db.execute('''INSERT INTO main.stock_transfer(at,kind,stock_id,copy_id,copy_part_id,copy_figure_id,stock_part_id,item_id,color_id,quantity,source_snapshot,event_id)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''', (when, t['kind'], t['stock_id'], t['copy_id'], t['copy_part_id'], t['copy_figure_id'], t['stock_part_id'],
                                                             t['item_id'], t['color_id'], t['quantity'], t['source_snapshot'], event))
    return event


def transfer(db, source_id, copy_id, target, target_id, amount):
    """Give (or Take) `amount` of one stock row into one gap. Raises `StaleMatch` when the stock or the gap changed."""
    amount = add.quantity(amount)
    with transaction(db):
        row = db.execute("SELECT * FROM main.stock WHERE id=? AND archived_at IS NULL AND quantity>0 AND kind IN ('part','minifigure','instructions','box')", (source_id,)).fetchone()
        source = dict(row) if row else None
        match = requested_gap(db, source, copy_id, target, target_id) if source else None
        if not match or amount > min(available(db, source), match['need']):
            raise StaleMatch('Stock or missing count changed · review matches again')
        tracker = Tracker(db)
        moved = move_stock(db, tracker, source, match, amount)
        return _finish_transfer(db, tracker, [moved], 'transfer', item_id=source['item_id'], color_id=source['color_id'], quantity=amount, target=target)


def take_for_gap(db, copy_id, item_id, color_id, quantity_wanted):
    """Take N of one missing part (or whole minifigure) from loose stock into a set copy, all or nothing.

    Sources follow `take_order` per gap; one transaction and one receipt, so one Undo reverses every move."""
    amount = add.quantity(quantity_wanted)
    kind = (db.execute('SELECT kind FROM main.item WHERE id=?', (item_id,)).fetchone() or [None])[0]
    figure = kind == 'minifigure'
    if figure:
        color_id = None
    elif kind != 'part' or color_id is None:
        raise ValueError('Only parts with a colour and whole minifigures can be taken')
    with transaction(db):
        stock = [dict(r) for r in db.execute(NAMED_STOCK + ' WHERE s.item_id=? AND s.color_id IS ? AND s.archived_at IS NULL AND s.quantity>0 ORDER BY s.id', (item_id, color_id))]
        if not stock:
            raise ValueError('Nothing is left in loose stock')
        sample = stock[0]
        wanted = []
        if figure:
            rows = db.execute(f'SELECT id FROM main.copy_figure WHERE copy_id=? AND item_id=? AND retired_at IS NULL AND {figure_gap_sql()} ORDER BY id', (copy_id, item_id)).fetchall()
            target = 'figure'
        else:
            rows = db.execute(f'SELECT id FROM main.copy_part WHERE copy_id=? AND item_id=? AND color_id=? AND retired_at IS NULL AND {part_gap_sql()} ORDER BY id', (copy_id, item_id, color_id)).fetchall()
            target = 'part'
        for row in rows:
            gap = requested_gap(db, sample, copy_id, target, row['id'])
            if gap:
                wanted.append(gap)
        missing = sum(g['need'] for g in wanted)
        if not missing:
            raise ValueError('Nothing is missing of this ' + ('minifigure' if figure else 'part'))
        if amount > missing:
            raise ValueError(f'Only {missing} are missing')
        defective = defective_figures(db) if figure else None
        have = {s['id']: available(db, s, defective=defective) for s in stock}
        usable = sum(have.values())
        if amount > usable:
            raise ValueError(f'Only {usable} are left in loose stock' if usable else 'Nothing is left in loose stock')
        by_id = {s['id']: s for s in stock if have[s['id']]}
        tracker, moved, left = Tracker(db), [], amount
        for gap in wanted:
            need = gap['need']
            while left and need and by_id:
                # `take_order` from the in-memory amounts.
                chosen = min(by_id, key=lambda i: take_order(by_id[i], have[i], need))
                source = by_id[chosen]
                step = min(left, need, have[chosen])
                moved.append(move_stock(db, tracker, source, gap, step))
                source['quantity'] -= step
                have[chosen] -= step
                if not have[chosen]:
                    del by_id[chosen]
                left -= step
                need -= step
        if left:
            raise StaleMatch('Stock or missing count changed · try again')
        return _finish_transfer(db, tracker, moved, 'transfer', item_id=item_id, color_id=color_id, quantity=amount, target=target)


def alternatives(db, copy_part_id):
    """Usable loose stock of the same part in other colours, then alternate or mould parts, for one copy part line."""
    line = db.execute('SELECT item_id,color_id FROM main.copy_part WHERE id=?', (copy_part_id,)).fetchone()
    if not line:
        return []

    def collect(rows, relation_for):
        found = []
        for row in rows:
            have = available(db, row)
            if have > 0:
                found.append(dict(stock_id=row['id'], item_id=row['item_id'], color_id=row['color_id'], have=have,
                                  storage_id=row['storage_id'], relation=relation_for(row)))
        return sorted(found, key=lambda r: (-r['have'], r['stock_id']))

    rows = db.execute("SELECT * FROM main.stock WHERE kind='part' AND archived_at IS NULL AND quantity>0 AND item_id=? AND color_id IS NOT NULL AND color_id IS NOT ?",
                      (line['item_id'], line['color_id'])).fetchall()
    result = collect(rows, lambda _: 'colour')
    rel = set_scoring.alternates_of(db, line['item_id'])
    if not rel:
        return result
    placeholders = ','.join('?' * len(rel))
    alt_rows = db.execute(f"SELECT * FROM main.stock WHERE kind='part' AND archived_at IS NULL AND quantity>0 AND color_id IS NOT NULL AND item_id IN ({placeholders})",
                          tuple(rel)).fetchall()
    return result + collect(alt_rows, lambda row: 'alternate' if rel[row['item_id']] == 'A' else 'mould')


def _remove_stand_in(db, tracker, row, amount):
    """Give back `amount` of one stand-in row to its source stock row, or loose stock as a fallback."""
    return stand_ins.remove_stand_in(db, row, amount, touch=tracker.touch, note=lambda change: _note_added(tracker, change))


def take_substitute(db, copy_id, copy_part_id, stock_id, amount):
    """Move `amount` of a loose part (another colour, alternate, or mould) into a copy part's stand-ins without changing `missing`."""
    amount = add.quantity(amount)
    with transaction(db):
        line = db.execute('SELECT * FROM main.copy_part WHERE id=? AND copy_id=? AND retired_at IS NULL AND is_spare=0 AND copy_figure_id IS NULL',
                          (copy_part_id, copy_id)).fetchone()
        if not line:
            raise StaleMatch('Missing count changed · review the part again')
        source = db.execute("SELECT * FROM main.stock WHERE id=? AND archived_at IS NULL AND quantity>0 AND kind='part' AND color_id IS NOT NULL", (stock_id,)).fetchone()
        if not source or amount > available(db, source):
            raise StaleMatch('Stock or missing count changed · review matches again')
        if source['item_id'] == line['item_id']:
            valid = source['color_id'] != line['color_id']
        else:
            valid = source['item_id'] in set_scoring.alternates_of(db, line['item_id'])
        if not valid:
            raise StaleMatch('Stock or missing count changed · review matches again')
        held = db.execute('SELECT COALESCE(SUM(quantity),0) FROM main.copy_part_substitute WHERE copy_part_id=?', (copy_part_id,)).fetchone()[0]
        if held + amount > (line['missing'] or 0):
            raise StaleMatch('Missing count changed · review the part again')
        tracker = Tracker(db)
        tracker.touch('stock', source['id'])
        snapshot = json.dumps(tracker.before['stock'][source['id']], sort_keys=True)
        db.execute('UPDATE main.stock SET quantity=quantity-?,updated_at=? WHERE id=?', (amount, stamp(), source['id']))
        existing = db.execute('SELECT id FROM main.copy_part_substitute WHERE copy_part_id=? AND item_id=? AND color_id IS ?',
                              (copy_part_id, source['item_id'], source['color_id'])).fetchone()
        if existing:
            tracker.touch('copy_part_substitute', existing['id'])
            db.execute('UPDATE main.copy_part_substitute SET quantity=quantity+? WHERE id=?', (amount, existing['id']))
        else:
            created_id = db.execute('INSERT INTO main.copy_part_substitute(copy_part_id,item_id,color_id,quantity,source_stock_id) VALUES(?,?,?,?,?)',
                                    (copy_part_id, source['item_id'], source['color_id'], amount, source['id'])).lastrowid
            tracker.created('copy_part_substitute', created_id)
        moved = dict(kind='part', stock_id=source['id'], copy_id=copy_id, copy_part_id=line['id'], copy_figure_id=None, stock_part_id=None,
                     item_id=source['item_id'], color_id=source['color_id'], quantity=amount, source_snapshot=snapshot)
        return _finish_transfer(db, tracker, [moved], 'transfer', item_id=source['item_id'], color_id=source['color_id'], quantity=amount, target='stand-in')


def give_back_substitute(db, copy_id, copy_part_id, item_id, color_id, amount):
    """Return `amount` of a copy part's stand-in to loose stock."""
    amount = add.quantity(amount)
    with transaction(db):
        line = db.execute('SELECT id FROM main.copy_part WHERE id=? AND copy_id=? AND retired_at IS NULL AND is_spare=0 AND copy_figure_id IS NULL',
                          (copy_part_id, copy_id)).fetchone()
        if not line:
            raise StaleMatch('Missing count changed · review the part again')
        row = db.execute('SELECT * FROM main.copy_part_substitute WHERE copy_part_id=? AND item_id=? AND color_id IS ?',
                         (copy_part_id, item_id, color_id)).fetchone()
        if not row or row['quantity'] < amount:
            raise StaleMatch('Stand-in count changed · review the part again')
        tracker = Tracker(db)
        _remove_stand_in(db, tracker, row, amount)
        tracker.context(copy_id=copy_id, item_id=item_id, color_id=color_id, quantity=amount)
        return tracker.write('give_back')


def found(db, item_id, color_id, destination, assignments, amount, *, donor_copy_id=None):
    """The picker's "Found it": lower the chosen copies' gaps of a part, add it to loose stock, or only record the find.

    With `donor_copy_id` the parts are taken from that parted-out copy and lent to the chosen copies or to loose stock; a find that is
    only recorded lends nothing. A parted-out copy takes no parts from another donor. All of it is one receipt with one Undo."""
    amount = add.quantity(amount)
    if destination not in ('set', 'loose', 'list'):
        raise ValueError('Choose a resolved part and destination')
    with transaction(db):
        row = db.execute("SELECT kind FROM main.item WHERE id=?", (item_id,)).fetchone()
        if not row or row['kind'] != 'part' or color_id is None or not db.execute('SELECT 1 FROM main.color WHERE id=?', (color_id,)).fetchone():
            raise ValueError('Part or colour is unavailable')
        donor = None
        if donor_copy_id is not None and destination == 'list':       # nothing is lent, so only what the copy is counts, not what it has
            if not db.execute("SELECT 1 FROM main.copy WHERE id=? AND archived_at IS NULL AND build_state='parted_out'", (donor_copy_id,)).fetchone():
                raise StaleMatch(DONOR_SHORT)
        elif donor_copy_id is not None:
            donor = next(iter(donor_lines(db, wanted={(item_id, color_id)}, copy_ids={donor_copy_id})), None)
            if donor is None or donor['have'] < amount:
                raise StaleMatch(DONOR_SHORT)
        tracker = Tracker(db)
        if destination == 'set':
            current = {str(r['target_id']): r for r in gaps(db) if r['target'] == 'part' and (r['item_id'], r['color_id']) == (item_id, color_id)}
            if not isinstance(assignments, dict) or not assignments or sum(add.quantity(q) for q in assignments.values()) != amount:
                raise ValueError('Assign the found count to copies')
            chosen = []
            for identifier, q in assignments.items():
                q = add.quantity(q)
                gap = current.get(str(identifier))
                if not gap or q > gap['need']:
                    raise StaleMatch('Missing count changed · review the part again')
                chosen.append((gap, q))
            for gap, q in chosen:
                if donor:
                    _lend_rows(db, tracker, donor['copy_part_id'], q, to_copy_part_id=gap['target_id'])
                else:
                    reduce_gap(db, tracker, gap, q)
        elif destination == 'loose' and donor:
            _lend_rows(db, tracker, donor['copy_part_id'], amount, to_loose=True)
        elif destination == 'loose':
            change = stock_module.add_loose(db, item_id=item_id, color_id=color_id, quantity=amount, condition='used')
            _note_added(tracker, change)
        tracker.context(item_id=item_id, color_id=color_id, quantity=amount, destination=destination)
        event = tracker.write('found')
    if destination == 'loose':
        pictures.queue_missing(db, [item_id])                       # #183: after the write commits; an Undo leaves a harmless job
    return event


def _note_added(tracker, change):
    """Tell the tracker about a stock row `stock.add_loose` created or increased (its before state is the change's)."""
    seen = tracker.before.setdefault('stock', {})
    if change['id'] not in seen:
        names = collection.columns(tracker.db, 'stock')            # `add_loose` reads `SELECT *`, which carries the generated columns too
        seen[change['id']] = {k: v for k, v in change['before'].items() if k in names} if change['before'] else None


def booklet_fits(db, number):
    """`{full number: item id, or ('new', number, name)}` of every instruction booklet a number can mean (`booklet_item` says what counts)."""
    number = number.strip()
    held = {r['born_key']: r['id'] for r in db.execute("SELECT id,born_key FROM main.item WHERE kind='instructions' AND born_key IS NOT NULL AND merged_into IS NULL "
                                                      'AND (born_key=? OR born_key GLOB ?)', (number, number + '-[0-9]*'))}
    if has_catalogue(db):
        held.update({r['born_key']: r['id'] for r in db.execute("SELECT id,born_key FROM catalogue.item WHERE kind='instructions' AND retired_at IS NULL "
                                                               'AND (born_key=? OR born_key GLOB ?)', (number, number + '-[0-9]*'))
                     if r['born_key'] not in held})
    listed = {}
    if has_catalogue(db):
        listed = {r['item_no']: r['name'] for r in db.execute("SELECT item_no,name FROM catalogue.bricklink_item WHERE item_type='I' AND (item_no=? OR item_no GLOB ?)",
                                                              (number, number + '-[0-9]*')) if r['item_no'] not in held}
    names = {k for k in (*held, *listed) if k == number or (k.startswith(number + '-') and k[len(number) + 1:].isdigit())}
    if '-' in number:
        names = names & {number}
    return {key: held[key] if key in held else ('new', key, listed[key]) for key in names}


def booklet_item(db, number):
    """`(item id, error)` of the instruction booklet a number names: the full number (`4819-1`), or a bare set number with exactly one
    booklet (`4819`). A booklet is an item of kind `instructions`: one the collection already holds, else one the BrickLink item list
    (catalogue `bricklink_item`, type I, when loaded) names, which is created as a local BrickLink-born item. A set's own number does
    not name its booklet. The item id is `('new', number, name)` for a booklet to create."""
    fits = booklet_fits(db, number)
    if len(fits) != 1:
        return None, 'ambiguous; enter the full booklet number' if fits else 'unknown booklet number'
    return next(iter(fits.values())), 'unknown booklet number'


def create_booklet(db, key, name, **options):
    """The local item of a booklet the BrickLink item list names, with its link; the single place, also for Add. `options` (`events`) go to the store."""
    item = fetched.create_local_item(db, kind='instructions', born_provider='bricklink', born_namespace='I', born_key=key, name=name, kind_source='bricklink', **options)
    fetched.add_item_link(db, item, provider='bricklink', provider_kind='I', provider_key=key, status='matched', method='bricklink_list', origin='bricklink_list', **options)
    return item


def booklets(db, text, amount):
    """Add physical booklets to loose stock: one booklet number per line, an optional `,quantity`."""
    import re
    amount = add.quantity(amount)
    if amount > 99 or not isinstance(text, str) or len(text) > 20000:
        raise ValueError('Enter up to 200 booklet lines · quantity 1 to 99')
    lines = [(index, s.strip()) for index, s in enumerate(text.splitlines(), 1) if s.strip()]
    if not 1 <= len(lines) <= 200:
        raise ValueError('Enter 1 to 200 booklet lines')
    parsed, errors_ = [], []
    for index, line in lines:
        cells = [s.strip() for s in line.split(',')]
        if len(cells) > 2 or not re.fullmatch(r'[A-Za-z0-9]+(?:-[0-9]+)?', cells[0]):
            raise ValueError(f'Line {index}: use a set number, optionally comma and quantity')
        q = add.quantity(cells[1]) if len(cells) == 2 else amount
        if q > 99:
            raise ValueError(f'Line {index}: quantity must be 1 to 99')
        item, reason = booklet_item(db, cells[0])
        if item is None:
            errors_.append(f'Line {index}: {cells[0]} · {reason}')
        else:
            parsed.append((item, q))
    if errors_:
        raise ValueError('Nothing was saved · ' + '; '.join(errors_))
    with transaction(db):
        tracker = Tracker(db)
        for item, q in parsed:
            if isinstance(item, tuple):                                   # a booklet the BrickLink list names and no item holds yet
                _, key, name = item
                item = create_booklet(db, key, name)
            change = stock_module.add_loose(db, item_id=item, quantity=q, condition='used')
            _note_added(tracker, change)
        tracker.context(lines=len(parsed), quantity=sum(q for _, q in parsed))
        return tracker.write('booklets')


# ---------- undo and history ----------

def undo(db, event_id, *, receipt=None):
    """Undo a workbench receipt; a second Undo of the same receipt does nothing."""
    row = db.execute('SELECT entity_kind FROM main.event WHERE id=?', (int(event_id),)).fetchone()
    if row is None or row['entity_kind'] != ENTITY:
        raise ValueError('Save is unavailable')
    return collection.undo(db, event_id)


def _undo_receipt(db, event, via, actor):
    refuse_undo(db, event['field'], json.loads(event['new_value']))     # #1823: the refusals of a lending or a part out come before the general one
    if event['field'] == 'part_out':
        return undo_part_out(db, event, via, actor)
    return collection._undo_collection(db, event, via, actor)


for _field in ('transfer', 'found', 'booklets', 'give_back', 'lend', 'return', 'not_coming_back', 'part_out'):      # the last four are written by core/lending.py
    undoing.register(ENTITY, _field, _undo_receipt)


def history(db, limit=50):
    """The newest workbench saves that are not undone: `[dict(id, at, action, label, quantity, undo_available)]`."""
    rows = []
    for e in db.execute(f'''SELECT e.id,e.at,e.field,e.new_value FROM main.event e WHERE e.entity_kind=? AND NOT {undoing.undone_sql('e')}
                            ORDER BY e.id DESC LIMIT ?''', (ENTITY, limit)):
        context = next((t['rows'][0] for t in json.loads(e['new_value']) if t['table'] == 'context' and t['rows']), {})
        rows.append(dict(id=e['id'], at=e['at'], action=e['field'], item_id=context.get('item_id'), color_id=context.get('color_id'),
                         quantity=context.get('quantity'), undo_available=True))
    labels = items.labels(db, {(r['item_id'], r['color_id']) for r in rows if r['item_id'] is not None})
    for r in rows:
        label = labels.get((r['item_id'], r['color_id']))
        r['label'] = label.text if label else ''
    return rows
