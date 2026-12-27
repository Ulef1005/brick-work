"""Build Scout (#9): which catalogue sets can be built, or nearly built, from the loose stock. Read-only except `build_set` and `wish_set`.

It sits on the set-scoring engine (`core/set_scoring.py`, ADR 0026) but answers a different question. The engine ranks by rarity-weighted
evidence; Build Scout ranks by how much of a set the stock covers, and its numbers are the buildability ones (ADR 0027):

* **Parts** are a set's own part lines (sub-sets expanded, spares left out). A minifigure's components are not part lines of the set: the
  figure is one whole line, counted apart. So `parts_available = sum over the set's part lines of min(have, need)`, `percent = parts_available /
  parts_total`, `missing = parts_total - parts_available` (pieces) and `missing_lines` (lines not covered in full).
* **Figures** are the set's whole minifigures, `figures_available = sum of min(have, need)` over its figure lines. A loose whole figure counts;
  loose parts of a figure never do.
* **Swaps** (another colour, an alternate mould) are the engine's, listed apart and never in a number.
* **Cost** is the missing lines (parts and figures) priced from `price_current` where a price is known, in the one currency most of them are
  priced in, with the number of missing lines left unpriced. It is worked out for the page shown, never for the whole catalogue.

The stock is one eligibility rule (`stock_rows`) shared by the ranking and by Build it, so the pieces on the screen are the pieces that move:
live loose parts and minifigures, with `workbench.available` (damaged rows give nothing unless asked for, and then only damaged parts, never a whole
figure, and Build it records what they give as damaged on the copy's lines; a figure with defective parts gives none, a row's missing and damaged
counts are taken off). A source selection is the union of the stock kept in no lot or storage (`loose`), the chosen
lots and the chosen storages with the storages inside them; none chosen means all loose stock.

Two switches add pieces of copies on top of that stock (`piece_rows`): `donors` the parted-out copies, `disassembled` the disassembled ones. They
never narrow the loose stock. Build it lends from donors after the loose stock and never takes from a disassembled copy.

Two indexes are built from the engine's loader with the engine's `build_index`, once per catalogue build and process: the parts one (the sets'
own parts only) and the figures one (whole figures only), so sub-sets are expanded by the same code as everywhere.

**Custom sets** (the user's own designs) take part with the matched lines of their latest version. They have a small pair of indexes of their own
(`CustomScout`) beside the catalogue's, made again when those lines change, so the catalogue's is never rebuilt for them; `holders_for` gives both
and `Holders.of` says which one a set belongs to. Their open (inferred and unmatched) lines are never counted, only named (`not_matched_of`).
They have no year and no theme, so a year or theme filter leaves them out."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import json
import threading
import uuid

from ..store4 import found_copy
from ..store4.audit import OPERATION_KEY
from ..store4.errors import MergeRefused
from . import add, collection, errors, gaps, lending, set_scoring, workbench
from . import undo as undoing
from .admin import origin
from .transaction import transaction

DEFAULT_MIN_PERCENT = 60
MAX_LIMIT = 100
MAX_LINES = 500                 # missing lines a set's detail lists
WISH_NOTE = 'Buildable from stock'
# the note of a copy Build it made, by (took loose stock, was lent parts)
BUILT_FROM = {(True, False): 'Built from loose stock', (True, True): 'Built from loose stock and donor copies', (False, True): 'Built from donor copies'}
NO_PART_LIST_TO_COMPARE = 'This set has no part list to compare'


# ---------- the stock ----------

def stock_rows(db, *, lots=(), storages=(), loose=False, damaged=False):
    """The live loose rows the chosen sources hold, each `dict(id, item_id, color_id, kind, have, lot_id, storage_id, condition)`, `have` being what can be given
    (`workbench.available`). With no source chosen: all loose stock. A row in a chosen lot and a chosen storage is one row."""
    lots, storages = list(dict.fromkeys(lots)), list(dict.fromkeys(storages))
    where, params = '', []
    if lots or storages or loose:
        parts = []
        if loose:
            parts.append('(s.lot_id IS NULL AND s.storage_id IS NULL)')
        if lots:
            parts.append('s.lot_id IN (SELECT value FROM json_each(?))')
            params.append(json.dumps(lots))
        if storages:
            parts.append('''s.storage_id IN (WITH RECURSIVE t(id) AS (SELECT value FROM json_each(?) UNION
                              SELECT c.id FROM main.storage c JOIN t ON c.parent_id=t.id WHERE c.archived_at IS NULL) SELECT id FROM t)''')
            params.append(json.dumps(storages))
        where = ' AND (' + ' OR '.join(parts) + ')'
    rows = [dict(r) for r in db.execute(f"""SELECT s.* FROM main.stock s WHERE s.archived_at IS NULL AND s.quantity>0 AND s.kind IN ('part','minifigure') {where}
                                            ORDER BY s.id""", params)]
    defective = workbench.defective_figures(db)
    found = []
    for row in rows:
        if damaged and row['condition'] == 'damaged' and row['kind'] == 'minifigure':
            continue                                    # a copy's figure line has nowhere to carry damage: a damaged whole figure is never given
        have = workbench.available(db, dict(row, condition='used') if damaged and row['condition'] == 'damaged' else row, defective=defective)
        if have:
            found.append(dict(id=row['id'], item_id=row['item_id'], color_id=None if row['kind'] == 'minifigure' else row['color_id'], kind=row['kind'],
                              have=have, lot_id=row['lot_id'], storage_id=row['storage_id'], condition=row['condition']))
    return found


def _copy_states(donors, disassembled):
    """`[(row kind, build state)]` of the copies the switches that are on add."""
    return [(kind, state) for on, kind, state in ((donors, 'donor', 'parted_out'), (disassembled, 'disassembled', 'disassembled')) if on]


def _donor_rows(db, kind, state):
    """The part pieces the live copies in `state` can give (`lending.donor_lines`), each with `kind`. A line with no colour is left out."""
    return [dict(row, kind=kind) for row in lending.donor_lines(db, states=(state,)) if row['color_id'] is not None]


def piece_rows(db, *, lots=(), storages=(), loose=False, damaged=False, donors=False, disassembled=False):
    """The rows of `stock_rows` with `kind` 'stock', then the pieces of the copies the switches add, with `kind` 'donor' or 'disassembled'. The
    chosen lots and storages narrow the loose stock only."""
    rows = [dict(row, kind='stock') for row in stock_rows(db, lots=lots, storages=storages, loose=loose, damaged=damaged)]
    for kind, state in _copy_states(donors, disassembled):
        rows += _donor_rows(db, kind, state)
    return rows


def not_checked(db, states):
    """The ids of the live copies in `states` that have required set lines and none of them checked."""
    return [r[0] for r in db.execute('''SELECT c.id FROM main.copy c JOIN main.copy_part p ON p.copy_id=c.id
                                        WHERE c.archived_at IS NULL AND c.build_state IN (SELECT value FROM json_each(?))
                                        AND p.retired_at IS NULL AND p.is_spare=0 AND p.copy_figure_id IS NULL
                                        GROUP BY c.id HAVING coalesce(max(p.checked=1), 0)=0 ORDER BY c.id''', (json.dumps(list(states)),))]


def _with_not_checked(db, answer, donors=False, disassembled=False):
    """The answer, with `not_checked` added when a switch is on."""
    states = [state for _, state in _copy_states(donors, disassembled)]
    if states:
        answer['not_checked'] = not_checked(db, states)
    return answer


def copy_summary(db):
    """`dict(donor, disassembled, not_checked)`: for each kind `dict(copies, parts)` of the live copies that have a countable part, and the number
    of copies of both states that are not checked. Reads no catalogue index."""
    found = {}
    for kind, state in _copy_states(True, True):
        rows = [r for r in _donor_rows(db, kind, state) if r['have'] > 0]
        found[kind] = dict(copies=len({r['copy_id'] for r in rows}), parts=sum(r['have'] for r in rows))
    found['not_checked'] = len(not_checked(db, [state for _, state in _copy_states(True, True)]))
    return found


def pile_of(rows):
    """`{line key: quantity}` of the rows (a figure is a line with colour 0, as in the engine)."""
    lines = defaultdict(int)
    for row in rows:
        lines[set_scoring.key_of(row['item_id'], row['color_id'])] += row['have']
    return dict(lines)


def sources_text(db, lots=(), storages=(), loose=False, *, donors=False, disassembled=False):
    """The words of a selection: 'Loose stock · 2 lots · 3 storages · donor copies'."""
    parts = ['Loose stock'] if loose else []
    if lots:
        parts.append(f'{len(lots)} lot{"" if len(lots) == 1 else "s"}')
    if storages:
        parts.append(f'{len(storages)} storage{"" if len(storages) == 1 else "s"}')
    if not parts:
        parts.append('All loose stock')
    if donors:
        parts.append('donor copies')
    if disassembled:
        parts.append('disassembled copies')
    return ' · '.join(parts)


def _source(db, lots, storages, loose, damaged, donors, disassembled):
    """The `source` of a `scout` answer; it names the two switches only when one is on."""
    source = dict(lots=list(lots), storages=list(storages), loose=bool(loose), damaged=bool(damaged),
                  text=sources_text(db, lots, storages, loose, donors=donors, disassembled=disassembled))
    if donors or disassembled:
        source.update(donors=bool(donors), disassembled=bool(disassembled))
    return source


# ---------- the indexes ----------

def _build_indexes(holder, sets, figures, subsets, relations, key):
    """Gives a holder its `parts` and `figures` indexes and `figure_only`: the single place for both kinds of holder."""
    holder.parts = set_scoring.build_index(set_scoring.Rows(sets, (), subsets, (), relations, key))
    holder.figures = set_scoring.build_index(set_scoring.Rows([(s, []) for s, _ in sets], figures, subsets, (), (), key))
    # a set with no part line of its own, only whole figures (a figure pack): the parts index omits it, the figures one has it
    holder.figure_only = sorted(set(holder.figures.position) - set(holder.parts.position))


class Scout:
    """What one catalogue build gives: the parts index, the figures index and the sets' year and theme."""

    def __init__(self, db):
        rows = set_scoring.load_rows(db)
        self.key = rows.key
        _build_indexes(self, list(rows.sets), rows.figures, rows.subsets, rows.relations, rows.key)
        cur = db.cursor()
        cur.row_factory = None
        # a set made of other sets, from the catalogue's own records: the engine's list leaves out a child that is not scorable, but a copy still lacks it
        self.nested = {r[0] for r in cur.execute('''SELECT DISTINCT i.item_id FROM catalogue.inventory i JOIN catalogue.inventory_set s ON s.inventory_id=i.id
                                                    WHERE i.is_latest=1 AND i.retired_at IS NULL''')}
        self.meta = {r[0]: (r[1], r[2]) for r in cur.execute("SELECT id, year, theme_id FROM catalogue.item WHERE kind='set'")}
        self.themes = {r[0]: (r[1], r[2]) for r in cur.execute('SELECT id, name, parent_id FROM catalogue.theme')}
        self.children = defaultdict(list)
        for theme, (_, parent) in self.themes.items():
            self.children[parent].append(theme)

    def theme_ids(self, wanted):
        """The theme ids a theme filter means (an id, or a name in any case) with every sub-theme, or `ValueError`."""
        text = str(wanted).strip()
        start = [int(text)] if text.isdigit() and int(text) in self.themes else [t for t, (n, _) in self.themes.items() if n.casefold() == text.casefold()]
        if not start:
            raise ValueError(f'No such theme: {text}')
        found, todo = set(), list(start)
        while todo:
            theme = todo.pop()
            if theme not in found:
                found.add(theme)
                todo += self.children.get(theme, ())
        return found

    def theme_name(self, theme_id):
        return (self.themes.get(theme_id) or (None,))[0]


_SCOUTS = {}
_LOCK = threading.Lock()


def scout_for(db):
    """The `Scout` of the attached catalogue build (built once per build and process; the engine's key says when it is a new build)."""
    key = set_scoring.build_key(db)
    with _LOCK:
        held = _SCOUTS.get(key[0])
        if held is not None and held.key == key:
            return held
        _SCOUTS[key[0]] = held = Scout(db)
        return held


class CustomScout(Scout):
    """The live custom sets as a `Scout`, built from `set_scoring.custom_rows` beside the catalogue holder. A figure is a whole line, its parts are no
    part lines. It has no sub-sets, years or themes of its own sets; the theme list is the catalogue's."""

    def __init__(self, rows, catalogue):
        self.rows, self.catalogue, self.key = rows, catalogue, catalogue.key
        sets, figures = {}, []
        for item, kind, line, colour, quantity in rows:
            own = sets.setdefault(item, [])
            if kind == 'minifigure':
                figures.append((item, line, quantity))
            else:
                own.append((line, colour, quantity))
        _build_indexes(self, list(sets.items()), figures, (), (), self.key)
        # the catalogue's moulds and line weights (they order the swaps), so equal lines list equal swaps
        self.parts.alternates, self.parts.weight = catalogue.parts.alternates, catalogue.parts.weight
        self.nested, self.meta = set(), {}
        self.themes, self.children = catalogue.themes, catalogue.children


_CUSTOM = {}                    # (catalogue file, collection file) -> CustomScout


class Holders:
    """The catalogue holder and the custom one (None without a live custom set with a matched line)."""

    def __init__(self, catalogue, custom):
        self.catalogue, self.custom = catalogue, custom

    def is_custom(self, item_id):
        return self.custom is not None and (item_id in self.custom.parts.position or item_id in self.custom.figures.position)

    def of(self, item_id):
        """The holder of a set: the one place that decides it."""
        return self.custom if self.is_custom(item_id) else self.catalogue

    def all(self):
        return [self.catalogue] if self.custom is None else [self.catalogue, self.custom]


def sets_count(db, answer):
    """How many sets a `scout` answer was chosen from: the catalogue's and the custom ones."""
    custom = holders_for(db).custom
    return answer['catalogue']['sets'] + (len(custom.parts.position) + len(custom.figure_only) if custom else 0)


def holders_for(db):
    """`Holders` for the attached catalogue and this collection's custom sets. The custom index is kept while its lines are equal and it was made for
    this very catalogue holder, so a changed custom set counts at once."""
    catalogue = scout_for(db)                           # outside _LOCK, which is not re-entrant
    rows = set_scoring.custom_rows(db)
    if not rows:
        return Holders(catalogue, None)
    slot = (catalogue.key[0], next(r[2] for r in db.execute('PRAGMA database_list') if r[1] == 'main'))
    with _LOCK:
        held = _CUSTOM.get(slot)
        if held is None or held.rows != rows or held.catalogue is not catalogue:
            _CUSTOM[slot] = held = CustomScout(rows, catalogue)
    return Holders(catalogue, held)


def not_matched_of(db, item_ids):
    """`{set item id: dict(not_matched, not_matched_lines_count)}` of custom sets: the pieces and lines of the latest version that are inferred or
    unmatched, spares left out."""
    found = {item: dict(not_matched=0, not_matched_lines_count=0) for item in item_ids}
    if found:
        for item, pieces, lines in db.execute('''SELECT v.item_id, sum(l.quantity), count(*) FROM main.custom_item_version v
                JOIN main.custom_item_line l ON l.version_id=v.id WHERE v.is_latest=1 AND l.state IN ('inferred','unmatched') AND l.is_spare=0
                AND v.item_id IN (SELECT value FROM json_each(?)) GROUP BY v.item_id''', (json.dumps(list(found)),)):
            found[item] = dict(not_matched=pieces, not_matched_lines_count=lines)
    return found


# ---------- the ranking ----------

def covered_by(index, lines):
    """`{position: pieces covered}` and `{position: lines covered in full}` of a pile against an index: the engine's min(have, need)."""
    covered, complete = defaultdict(int), defaultdict(int)
    for key, have in lines.items():
        found = index.posting.get(key)
        if found is None:
            continue
        for position, need in zip(*found):
            if have >= need:
                covered[position] += need
                complete[position] += 1
            else:
                covered[position] += have
    return covered, complete


def _whole(value, name, low=0):
    if value is None or value == '':
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ValueError(f'{name} is a whole number') from None
    if value < low:
        raise ValueError(f'{name} is {low} or more')
    return value


def ranked(scout, pile, **filters):
    """Every set that shares a part line (or, for a set of whole figures only, a figure line) with the pile and passes the filters, best first:
    `[(set item id, position, covered, complete lines)]` and the count of sets that share a line. Sorted by percent available, then fewest missing pieces, then set id.
    A figures-only set has `position` None (no parts index entry), no parts (covered 0, size 0) and its percent is its figures' (`percent_of`)."""
    found, sharing = _sort_rows(scout, pile, **filters)
    return _best_first(found), sharing


def _best_first(rows):
    """The sort rows of `_sort_rows`, of one holder or several, as `ranked` lists them."""
    return [r[3:] for r in sorted(rows, key=lambda r: r[:3])]


def _ranked_all(holders, pile, options):
    """`ranked` over the catalogue's and the custom sets together."""
    found, sharing = [], 0
    for holder in holders.all():
        rows, shared = _sort_rows(holder, pile, **options)
        found += rows
        sharing += shared
    return _best_first(found), sharing


def _sort_rows(scout, pile, *, min_percent=DEFAULT_MIN_PERCENT, max_missing=None, theme=None, year_from=None, year_to=None, size_from=None, size_to=None):
    """One holder's rows of `ranked`, unsorted, each led by its sort key, and the count of sets that share a line.
    New filters go into `passes` or `_ranked_figure_only`, not back into the body."""
    index = scout.parts
    min_percent = 0 if min_percent is None else min_percent
    if not 0 <= min_percent <= 100:
        raise ValueError('minimum is 0 to 100')
    themes = scout.theme_ids(theme) if theme not in (None, '') else None
    covered, complete = covered_by(index, pile)
    total, item, found = index.set_quantity, index.set_item, []

    def passes(item_id):
        year, theme_id = scout.meta.get(item_id, (None, None))
        if (year_from is not None or year_to is not None) and (year is None or (year_from is not None and year < year_from) or (year_to is not None and year > year_to)):
            return False
        return themes is None or theme_id in themes

    for position, pieces in covered.items():
        size = total[position]
        if pieces * 100 < min_percent * size:
            continue
        if max_missing is not None and size - pieces > max_missing:
            continue
        if size_from is not None and size < size_from or size_to is not None and size > size_to:
            continue
        if not passes(item[position]):
            continue
        found.append((-pieces / size, size - pieces, item[position], item[position], position, pieces, complete[position]))
    sharing = len(covered)
    if scout.figure_only:
        rows, shared = _ranked_figure_only(scout, pile, min_percent, size_from, passes)
        found += rows
        sharing += shared
    return found, sharing


def _ranked_figure_only(scout, pile, min_percent, size_from, passes):
    """The figures-only sets that share a figure line with the pile and pass the filters, as `ranked`'s sort rows, and how many share one."""
    figures, _ = figures_of(scout, pile)
    rows, sharing = [], 0
    for item_id in scout.figure_only:
        have_f, need_f = figures[item_id]
        if not have_f:
            continue
        sharing += 1
        if have_f * 100 < min_percent * need_f or size_from is not None and size_from > 0:
            continue
        if not passes(item_id):
            continue
        rows.append((-have_f / need_f, 0, item_id, item_id, None, 0, 0))
    return rows, sharing


def percent_of(pieces, size, have_f, need_f):
    """The percent shown: the parts' (`pieces` of `size`), or the figures' for a set with no part of its own."""
    return round(100 * pieces / size, 1) if size else round(100 * have_f / need_f, 1) if need_f else 0.0


def build_answer(numbers):
    """`(complete, percent)`: whether the stock covers everything of the set, and the whole percent said in a sentence. The single place for the page,
    the share picture and the API (#1846): use it rather than comparing a number of your own. A missing minifigure is a gap like a missing part, and
    100 is only for a complete set (the percent rounds half up). With pieces that were not matched (`not_matched`, #1619) the answer is
    never complete and the percent is rounded down. `numbers` are `set_detail`'s, or an alternate model's in the same keys."""
    not_matched = numbers.get('not_matched', 0)
    complete = not numbers['missing_parts'] and numbers.get('missing_figures', 0) <= 0 and not not_matched
    if complete:
        return True, 100
    return False, min(99, int(numbers['percent'] + (0 if not_matched else 0.5)))


def figures_of(scout, pile):
    """`{set item id: (figures covered, figures needed)}` for the sets that have figures."""
    index = scout.figures
    covered, _ = covered_by(index, {k: v for k, v in pile.items() if set_scoring.is_whole_figure(k)})
    return {index.set_item[p]: (covered.get(p, 0), index.set_quantity[p]) for p in range(index.total)}, covered


def _filters(args):
    return dict(min_percent=_whole(args.get('min_percent', DEFAULT_MIN_PERCENT), 'min_percent'), max_missing=_whole(args.get('max_missing'), 'max_missing'),
                theme=args.get('theme') or None, year_from=_whole(args.get('year_from'), 'year_from'), year_to=_whole(args.get('year_to'), 'year_to'),
                size_from=_whole(args.get('size_from'), 'size_from'), size_to=_whole(args.get('size_to'), 'size_to'))


def _from_copies_in_set(chosen, position, piles):
    """`(from donors, in disassembled copies)`: the part pieces of a set that each kind of copy would give, after the loose stock and in that
    order. `piles` are the loose, donor and disassembled piles."""
    stock, donor, apart = piles
    lent = only_counted = 0
    if position is None:
        return lent, only_counted
    for key, need in zip(chosen.parts.set_keys[position], chosen.parts.set_needs[position]):
        left = need - min(stock.get(key, 0), need)
        step = min(donor.get(key, 0), left)
        lent += step
        only_counted += min(apart.get(key, 0), left - step)
    return lent, only_counted


def _add_split(holders, answer, page, rows):
    """Adds `counted` (part pieces by kind of row) to the answer, and `from_donors` and `in_disassembled` to each of its sets."""
    piles = [pile_of([r for r in rows if r['kind'] == kind]) for kind in ('stock', 'donor', 'disassembled')]
    answer['counted'] = {kind: sum(v for k, v in pile.items() if not set_scoring.is_whole_figure(k))
                         for kind, pile in zip(('loose', 'donor', 'disassembled'), piles)}
    for (item, position, _, _), result in zip(page, answer['results']):
        result['from_donors'], result['in_disassembled'] = _from_copies_in_set(holders.of(item), position, piles)


def scout(db, *, lots=(), storages=(), loose=False, damaged=False, donors=False, disassembled=False, limit=20, offset=0, detail=0, cost=False,
          split=False, **filters):
    """The Build Scout answer: `dict(catalogue, source, input, total, limit, offset, results)`; `results` are the page's sets, each
    `dict(rank, set_item_id, year, theme, parts_available, parts_total, percent, missing_parts, missing_lines, figures_available, figures_required, cost, ...)`.
    With `detail` above 0 each set lists that many of its biggest missing lines (`gaps`), its missing figures (`figure_gaps`), its cost and its swaps; `cost` alone adds the cost.
    `donors` and `disassembled` count the pieces of those copies too, and the answer then has `not_checked`. With `split` and a switch on it also
    has `counted`, and each set `from_donors` and `in_disassembled` (the Build Scout page asks for them). Read-only; `ValueError` for a refused argument."""
    if not 1 <= limit <= MAX_LIMIT or offset < 0 or not 0 <= detail <= MAX_LINES:
        raise ValueError(f'limit is 1 to {MAX_LIMIT}, offset from 0, detail 0 to {MAX_LINES}')
    options = _filters(filters)
    unknown = set(filters) - set(options)
    if unknown:
        raise ValueError('Unknown filter ' + ', '.join(sorted(unknown)))
    holders = holders_for(db)
    rows = piece_rows(db, lots=lots, storages=storages, loose=loose, damaged=damaged, donors=donors, disassembled=disassembled)
    pile = pile_of(rows)
    ordered, sharing = _ranked_all(holders, pile, options)
    figures = {}
    for holder in holders.all():
        figures.update(figures_of(holder, pile)[0])
    page = ordered[offset:offset + limit]
    shown = _present(db, holders, pile, page, offset, figures, detail, cost)
    answer = dict(catalogue=dict(holders.catalogue.parts.describe(), nested=len(holders.catalogue.nested)),
                  source=_source(db, lots, storages, loose, damaged, donors, disassembled),
                  input=dict(lines=len(pile), pieces=sum(v for k, v in pile.items() if not set_scoring.is_whole_figure(k)),figures=sum(v for k, v in pile.items() if set_scoring.is_whole_figure(k))),
                  filters=options, sharing=sharing, total=len(ordered), limit=limit, offset=offset, results=shown)
    if split and (donors or disassembled):
        _add_split(holders, answer, page, rows)
    return _with_not_checked(db, answer, donors, disassembled)


def _position(chosen, item, message):
    # single place, use it rather than writing a copy: a set's position in the parts index (None for a figures-only set), or `ValueError(message)`
    position = chosen.parts.position.get(item)
    if position is None and item not in chosen.figure_only:
        raise ValueError(message)
    return position


def _numbers(chosen, item, position, pieces, complete, figures):
    # single place, use it rather than writing a copy: a set's Build Scout numbers (`complete` the lines covered in full); the caller adds its own keys
    index = chosen.parts
    size = 0 if position is None else index.set_quantity[position]
    have_f, need_f = figures.get(item, (0, 0))
    year, theme_id = chosen.meta.get(item, (None, None))
    return dict(set_item_id=item, year=year, theme=chosen.theme_name(theme_id), parts_available=pieces, parts_total=size,
                percent=percent_of(pieces, size, have_f, need_f), missing_parts=size - pieces,
                missing_lines=0 if position is None else index.set_lines[position] - complete,
                figures_available=have_f, figures_required=need_f, missing_figures=need_f - have_f, nested=item in chosen.nested)


def _present(db, holders, pile, page, offset, figures, detail, cost=False):
    prices = _prices(db, holders, [(item, position) for item, position, _, _ in page], pile) if detail or cost else None
    not_matched = not_matched_of(db, [item for item, _, _, _ in page if holders.is_custom(item)])
    out = []
    for n, (item, position, pieces, complete) in enumerate(page):
        chosen = holders.of(item)
        numbers = _numbers(chosen, item, position, pieces, complete, figures)
        row = dict(rank=offset + n + 1, set_item_id=numbers.pop('set_item_id'), year=numbers.pop('year'), theme=numbers.pop('theme'),
                   theme_id=chosen.meta.get(item, (None, None))[1], **numbers)
        row.update(not_matched.get(item, {}))
        if detail:
            row.update(set_detail_in(db, chosen, item, position, pile, lines_shown=detail, prices=prices))
        elif cost:
            row['cost'] = cost_of([(k, gap) for k, _, _, gap in missing_lines(chosen, position, pile) + figure_lines_missing(chosen, item, pile)], prices)
        out.append(row)
    return out


# ---------- one set ----------

def missing_lines(chosen, position, pile):
    """The set's part lines the pile does not cover in full: `[(key, need, have, missing)]`, the biggest gap first (none for a figures-only set, `position` None)."""
    index = chosen.parts
    lines = []
    if position is None:
        return lines
    for key, need in zip(index.set_keys[position], index.set_needs[position]):
        have = min(pile.get(key, 0), need)
        if have < need:
            lines.append((key, need, have, need - have))
    lines.sort(key=lambda r: (-r[3], r[0]))
    return lines


def figure_lines(chosen, item, pile):
    """The set's whole-figure lines as `[(key, need, have, missing)]` (all of them, covered or not)."""
    index = chosen.figures
    position = index.position.get(item)
    if position is None:
        return []
    return [(k, need, min(pile.get(k, 0), need), need - min(pile.get(k, 0), need)) for k, need in zip(index.set_keys[position], index.set_needs[position])]


def _prices(db, holders, sets, pile):
    """`price_map` over the missing lines (parts and figures) of the page's sets, `[(item id, position)]`: one lookup for the page (see the module doc)."""
    pairs = set()
    for item, position in sets:
        chosen = holders.of(item)
        for key, _, _, _ in missing_lines(chosen, position, pile):
            pairs.add(set_scoring.unkey(key))
        for key, _, _, _ in figure_lines_missing(chosen, item, pile):
            pairs.add(set_scoring.unkey(key))
    return price_map(db, pairs)


def price_map(db, pairs):
    """`dict(prices={(item, colour or 0): Decimal}, currency)` from `price_current` for the (item id, colour id or None) pairs: the used price before
    the new one, a sold average before a stock listing, the newest observation last; a price in another currency than most are is left out."""
    pairs = list(pairs)
    if not pairs:
        return dict(prices={}, currency=None)
    wanted = json.dumps([[i, c or 0] for i, c in pairs])
    best = {}
    for row in db.execute("""SELECT p.item_id, p.color_key AS color_id, p.condition, p.guide, o.price, o.currency, o.id
        FROM json_each(?) j JOIN price_current p ON p.item_id=json_extract(j.value,'$[0]') AND p.color_key=json_extract(j.value,'$[1]')
        JOIN price_observation o ON o.id=p.observation_id
        WHERE o.voided_at IS NULL AND coalesce(o.error,'')='' AND o.price IS NOT NULL AND coalesce(o.slot,'')!='boxed' AND p.guide IN ('sold','stock')""", (wanted,)):
        try:
            value = Decimal(row['price'])
        except (InvalidOperation, TypeError):
            continue
        rank = (row['condition'] != 'used', row['guide'] != 'sold', -row['id'])
        key = (row['item_id'], row['color_id'], row['currency'] or '')
        if key not in best or rank < best[key][0]:
            best[key] = (rank, value)
    if not best:
        return dict(prices={}, currency=None)
    counts = defaultdict(int)
    for _, _, currency in best:
        counts[currency] += 1
    currency = max(counts, key=lambda c: (counts[c], c))
    return dict(prices={(i, c): v for (i, c, cur), (_, v) in best.items() if cur == currency}, currency=currency or None)


def cost_of(missing, prices):
    """`dict(amount, currency, priced_lines, unpriced_lines)` for `[(key, quantity)]` missing lines against `price_map`'s answer; `amount` is None when
    no line is priced."""
    amount, priced, unpriced = Decimal(0), 0, 0
    for key, quantity in missing:
        item, colour = set_scoring.unkey(key)
        price = prices['prices'].get((item, colour or 0))
        if price is None:
            unpriced += 1
        else:
            amount += price * quantity
            priced += 1
    return dict(amount=str(amount.quantize(Decimal('0.01'))) if priced else None, currency=prices['currency'] if priced else None,
                priced_lines=priced, unpriced_lines=unpriced)


def set_detail_in(db, chosen, item, position, pile, *, lines_shown=MAX_LINES, prices=None):
    """What a set adds to a row: its biggest missing part lines, its missing figure lines, the cost to complete and its swaps (none for a figures-only set)."""
    index = chosen.parts
    missing = missing_lines(chosen, position, pile)
    figs = figure_lines_missing(chosen, item, pile)
    prices = prices if prices is not None else price_map(db, [set_scoring.unkey(k) for k, *_ in missing + figs])
    swaps = dict(lines=0, quantity=0, items=[]) if position is None else set_scoring._swaps(
        index, position, pile, dict(zip(index.set_keys[position], index.set_needs[position])), set_scoring.by_item_of(pile))
    return dict(gaps=[dict(item_id=set_scoring.unkey(k)[0], color_id=set_scoring.unkey(k)[1], need=need, have=have, missing=gap) for k, need, have, gap in missing[:lines_shown]],
                figure_gaps=[dict(item_id=set_scoring.unkey(k)[0], need=need, have=have, missing=gap) for k, need, have, gap in figs],
                cost=cost_of([(k, gap) for k, _, _, gap in missing + figs], prices), swaps=swaps)


def set_detail(db, set_item_id, *, lots=(), storages=(), loose=False, damaged=False, donors=False, disassembled=False):
    """One set's full Build Scout numbers for the chosen stock (whether or not it passes a filter), or `ValueError` for a set that is no candidate.
    `donors` and `disassembled` count the pieces of those copies too, and the answer then has `not_checked`."""
    holders = holders_for(db)
    rows = piece_rows(db, lots=lots, storages=storages, loose=loose, damaged=damaged, donors=donors, disassembled=disassembled)
    pile = pile_of(rows)
    item = int(set_item_id)
    chosen = holders.of(item)
    position = _position(chosen, item, NO_PART_LIST_TO_COMPARE)
    covered, complete = covered_by(chosen.parts, pile)
    figures, _ = figures_of(chosen, pile)
    answer = dict(**_numbers(chosen, item, position, covered.get(position, 0), complete.get(position, 0), figures),
                  input=dict(pieces=sum(v for k, v in pile.items() if not set_scoring.is_whole_figure(k))),
                  **set_detail_in(db, chosen, item, position, pile))
    if holders.is_custom(item):
        answer.update(not_matched_of(db, [item])[item])
    return _with_not_checked(db, answer, donors, disassembled)


def set_gaps(db, set_item_id, *, lots=(), storages=(), loose=False, damaged=False, donors=False, disassembled=False):
    """The gaps of one set for the chosen stock, every line (not cut to MAX_LINES): `(gaps, figure_gaps)` in the shapes of models3d.state_for_gaps: gaps `{(item_id, colour_id): {'missing': n, 'damaged': 0, 'quantity': need}}` for each part line with a gap, figure_gaps `{figure_item_id: {'missing': n, 'damaged': 0, 'quantity': need}}` for each whole-figure line with a gap. `ValueError` for a set that is no candidate."""
    holders = holders_for(db)
    rows = piece_rows(db, lots=lots, storages=storages, loose=loose, damaged=damaged, donors=donors, disassembled=disassembled)
    pile = pile_of(rows)
    item = int(set_item_id)
    chosen = holders.of(item)
    position = _position(chosen, item, NO_PART_LIST_TO_COMPARE)
    part_gaps = {set_scoring.unkey(key): {'missing': gap, 'damaged': 0, 'quantity': need}
                 for key, need, _, gap in missing_lines(chosen, position, pile)}
    figure_gaps = {set_scoring.unkey(key)[0]: {'missing': gap, 'damaged': 0, 'quantity': need}
                   for key, need, _, gap in figure_lines_missing(chosen, item, pile)}
    return part_gaps, figure_gaps


def gaps_export(db, part_gaps, figure_gaps, *, of='set'):
    """The BrickLink wanted-list XML of gaps in the shapes of `set_gaps`, by the exporter the copies use (`gaps.export_lines`):
    `dict(xml, lines, skipped)`. `ValueError` when nothing is missing; `of` is the word for what the gaps are of, in that message.
    The single place for the file of a set's gaps and of a model's gaps (#1618); use it rather than writing a copy."""
    total = defaultdict(int)
    for (item, colour), entry in part_gaps.items():
        total[item, colour, 'N'] += entry['missing']
    for item, entry in figure_gaps.items():
        total[item, None, 'N'] += entry['missing']
    if not total:
        raise ValueError(f'Nothing is missing of this {of}')
    return gaps.export_lines(db, total)


def missing_export(db, set_item_id, **sources):
    """The file of a set's missing parts and figures for the chosen stock (`gaps_export`): `dict(xml, lines, skipped)`, and `not_checked`
    when `sources` switches `donors` or `disassembled` on."""
    part_gaps, figure_gaps = set_gaps(db, int(set_item_id), **sources)     # single place, use it rather than writing a copy
    return _with_not_checked(db, gaps_export(db, part_gaps, figure_gaps), sources.get('donors'), sources.get('disassembled'))


def figure_lines_missing(chosen, item, pile):
    return [r for r in figure_lines(chosen, item, pile) if r[3]]


# ---------- the actions ----------

def wish_set(db, set_item_id):
    """Put the set on the default wishlist, marked `WISH_NOTE` in the wish's note (by the Add flow, so the receipt is its own and Undo is Add's).
    Returns `dict(event_id, wish_id, already)`; a set already wished is `already` and nothing is written."""
    via, actor = origin()
    row = {'item_id': int(set_item_id), 'color_id': None, 'quantity': 1, 'condition': 'any', 'note': WISH_NOTE, 'max_price': None}
    with transaction(db):                                   # the check and the write are one transaction, so a second request sees the first one's wish
        if (add.lookup(db, row['item_id']) or {}).get('kind') != 'set':
            raise ValueError('Only a set can be added to the wishlist from Build Scout')
        proposal = add.resolve(db, [row], 'wishlist', list_id='default')
        if proposal['unresolved']:
            raise ValueError(proposal['unresolved'][0]['reason'])
        if proposal['items'][0]['wished']:
            return dict(event_id=None, wish_id=None, already=True)
        rows = add.validate_edits(db, proposal['items'], [dict(quantity=1, decision='another', note=WISH_NOTE, list_id='default')])
        made = add.confirm(db, rows, batch=uuid.uuid4().hex, via=via, actor=actor)
    if not made:
        raise ValueError('Nothing was added')
    return dict(event_id=made[0].get('event_id'), wish_id=made[0]['wish']['id'], already=False)


def plan_takes(db, set_item_id, rows):
    """How a Build it takes from `rows` (`stock_rows`): `[(stock id, amount)]` so that every part line gets min(have, need) and every figure line
    min(have, need), good rows before damaged ones, then the largest usable row first and then the lowest id (the Matchmaker's order), and the totals taken."""
    chosen = holders_for(db).of(int(set_item_id))
    position = _position(chosen, int(set_item_id), 'This set has no part list to build from')
    if int(set_item_id) in chosen.nested:
        raise ValueError('This set is made of other sets · Build it does not handle those yet')
    return _takes(chosen, int(set_item_id), position, rows)


def _takes(chosen, item, position, rows):
    """`plan_takes`' answer for a set already looked up, also for one Build it refuses."""
    by_key = defaultdict(list)
    for row in rows:
        by_key[set_scoring.key_of(row['item_id'], row['color_id'])].append(dict(row))
    takes, pieces, figures = [], 0, 0
    for key, need in _needs(chosen, item, position):
        left = need
        for row in sorted(by_key.get(key, ()), key=lambda r: (r['condition'] == 'damaged', -min(r['have'], need), r['id'])):
            step = min(left, row['have'])
            if step:
                takes.append((row['id'], step))
                row['have'] -= step
                left -= step
            if not left:
                break
        if set_scoring.is_whole_figure(key):
            figures += need - left
        else:
            pieces += need - left
    return takes, dict(pieces=pieces, figures=figures)


def _needs(chosen, item, position):
    """`[(key, need)]` of the set's part lines, then its whole-figure lines."""
    needs = [] if position is None else list(zip(chosen.parts.set_keys[position], chosen.parts.set_needs[position]))
    fig = chosen.figures.position.get(item)
    if fig is not None:
        needs += list(zip(chosen.figures.set_keys[fig], chosen.figures.set_needs[fig]))
    return needs


def plan_lends(db, set_item_id, rows, takes):
    """What the donor copies lend after the loose `takes` from `rows`: `[(copy_part id, amount)]` for what each part line still needs, the line
    that covers the most first, then copy id and line id."""
    item = int(set_item_id)
    chosen = holders_for(db).of(item)
    position = _position(chosen, item, 'This set has no part list to build from')
    given = _from_copies(_needs(chosen, item, position), _taken(rows, takes), _donor_rows(db, 'donor', 'parted_out'))
    return [(row['copy_part_id'], step) for row, step in given]


def _taken(rows, takes):
    """`{line key: pieces}` of the `takes` from the stock `rows`."""
    keys = {row['id']: set_scoring.key_of(row['item_id'], row['color_id']) for row in rows}
    taken = defaultdict(int)
    for stock_id, amount in takes:
        taken[keys[stock_id]] += amount
    return taken


def _from_copies(needs, held, copy_rows):
    """`[(copy row, amount)]` for what `held` (`{key: pieces}`) leaves open of the `needs`, the line that covers the most first."""
    by_key = defaultdict(list)
    for row in copy_rows:
        by_key[set_scoring.key_of(row['item_id'], row['color_id'])].append(row)
    given = []
    for key, need in needs:
        left = need - held.get(key, 0)
        for row in sorted(by_key.get(key, ()), key=lambda r: (-min(r['have'], left), r['copy_id'], r['copy_part_id'])):
            step = min(left, row['have'])
            if step > 0:
                given.append((row, step))
                left -= step
    return given


def _by_copy(kind, given):
    """`[dict(copy_id, kind, quantity)]` of `[(copy id, amount)]`, the copy that gives the most first."""
    totals = defaultdict(int)
    for copy_id, amount in given:
        totals[copy_id] += amount
    return [dict(copy_id=c, kind=kind, quantity=n) for c, n in sorted(totals.items(), key=lambda t: (-t[1], t[0]))]


def build_split(db, set_item_id, *, lots=(), storages=(), loose=False, damaged=False, donors=False, disassembled=False):
    """What a build of the set uses, in the order of Build it: loose stock, then donors, then disassembled copies for what is still open.
    `dict(loose, figures, donors, disassembled, copies)`: part pieces by kind, the loose whole figures, and `copies` the
    `dict(copy_id, kind, quantity, title)` of each copy that gives, donors first. The donor amounts are `plan_lends`'. Read-only."""
    item = int(set_item_id)
    chosen = holders_for(db).of(item)
    position = _position(chosen, item, NO_PART_LIST_TO_COMPARE)
    rows = stock_rows(db, lots=lots, storages=storages, loose=loose, damaged=damaged)
    takes, totals = _takes(chosen, item, position, rows)
    held = _taken(rows, takes)
    lent, counted = [], []
    if donors:
        lines = {r['copy_part_id']: r for r in _donor_rows(db, 'donor', 'parted_out')}
        for line_id, amount in plan_lends(db, item, rows, takes):
            row = lines[line_id]
            held[set_scoring.key_of(row['item_id'], row['color_id'])] += amount
            lent.append((row['copy_id'], amount))
    if disassembled:
        given = _from_copies(_needs(chosen, item, position), held, _donor_rows(db, 'disassembled', 'disassembled'))
        counted = [(row['copy_id'], amount) for row, amount in given]
    copies = _by_copy('donor', lent) + _by_copy('disassembled', counted)
    titles = workbench.copy_titles(db, [found['copy_id'] for found in copies])
    for found in copies:
        found['title'] = titles.get(found['copy_id'])
    return dict(loose=totals['pieces'], figures=totals['figures'], donors=sum(n for _, n in lent), disassembled=sum(n for _, n in counted),
                copies=copies)


def lent_to(db, copy_id):
    """`[(donor copy title, pieces)]` of the open lendings to the copy, the donor that lent the most first."""
    found = db.execute('''SELECT d.copy_id, sum(l.quantity) FROM main.copy_lending l JOIN main.copy_part d ON d.id=l.copy_part_id
                          JOIN main.copy_part t ON t.id=l.to_copy_part_id WHERE t.copy_id=? AND l.ended_at IS NULL AND d.retired_at IS NULL AND t.retired_at IS NULL
                          GROUP BY d.copy_id ORDER BY 2 DESC, 1''', (copy_id,)).fetchall()
    titles = workbench.copy_titles(db, [donor for donor, _ in found])
    return [(titles.get(donor), pieces) for donor, pieces in found]


def _make_copy(db, set_item_id, takes, lends, *, via, actor, note):
    """`found_copy.make_copy_in` with its refusals as this module's: `StaleMatch` when a donor has less than planned, else `ValueError`."""
    try:
        return found_copy.make_copy_in(db, int(set_item_id), takes, lends, via=via, actor=actor, operation_key=OPERATION_KEY.get(), note=note)
    except MergeRefused as error:                       # lent loose stock (#1822): the class of the other refusals here
        if lends and str(error) == lending.DONOR_SHORT:
            raise errors.StaleMatch(str(error)) from None
        raise ValueError(str(error)) from None


def build_set(db, set_item_id, *, lots=(), storages=(), loose=False, damaged=False, donors=False, disassembled=False, note=None):
    """Build it: one copy of the set, the matching parts and whole figures moved out of the chosen stock into it, the rest recorded as missing on
    the copy, as one transaction and one undoable event (`found_copy.make_copy_in`). Returns `dict(event_id, copy_id, pieces, figures, missing_parts,
    missing_figures)`; a `ValueError` is a refusal that wrote nothing (a set with no part list or made of sets, nothing in stock for it).
    With `donors` the donor copies lend what the loose stock does not cover, and the result then has `lent` (pieces).
    `note` is the new copy's note; by default it says what it was built from.
    `disassembled` changes nothing here: those copies are never taken from."""
    via, actor = origin()
    holders_for(db)                                     # the indexes are built outside the write transaction; the reads inside see the collection as it is then
    with transaction(db):
        rows = stock_rows(db, lots=lots, storages=storages, loose=loose, damaged=damaged)
        takes, _ = plan_takes(db, set_item_id, rows)
        lends = plan_lends(db, set_item_id, rows, takes) if donors else []
        if not takes and not lends:
            raise ValueError('The chosen stock holds nothing this set needs')
        made = _make_copy(db, set_item_id, takes, lends, via=via, actor=actor, note=note or BUILT_FROM[bool(takes), bool(lends)])
    return made


def _undo_build(db, event, via, actor):
    return found_copy.undo_make_copy_in(db, event['id'], via=via, actor=actor, operation_key=OPERATION_KEY.get())


undoing.register('copy', found_copy.FIELD, _undo_build)
