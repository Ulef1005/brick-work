"""Lot Detective, the service (#200): which sets, of the catalogue or your own, could a lot have come from? Read-only, over the scoring engine of `set_scoring.py`.

The lot's live loose parts and figures are scored (ADR 0026); this module adds what a person reads on top of the engine's evidence:

* **Ignore common parts** (on by default): lines held by more than N sets are dropped from the pile before scoring. N is the stored setting
  `candidate_sets_common_max` (default 300, at least the engine's distinctive limit); it is not an environment variable.
* **Set filters**: theme (id or name, with its sub-themes), year range and the catalogue's part count range.
* **Score**: `100 * evidence / the best candidate's evidence`, a whole number 0 to 100. It says how strongly the found parts point to a set relative
  to the best candidate; it is not a probability. The best candidate is the first set that passes the set filters (theme, year, size), so the top
  set shown is always 100; `min_score` then cuts the list.
* **Reasons**: plain sentences built from the engine's counts and the catalogue (see `reasons_of`).
* **Distinctive parts**: found and not found, the engine's distinctive lines (held by at most `DISTINCTIVE_MAX` sets).
* **Stickers** (#201): a line flagged Sticker is never dropped as common (its base part is usually a tile or a brick many sets hold), and the engine's
  sticker rule (`set_scoring.apply_stickers`) is applied to the cached ranking before the set filters, so the best candidate and the scores include it.
  A set a sticker is confirmed for says so in its reasons.
* **Swaps**: the engine's swaps (another colour, an alternate mould) are listed per set and never count in the score.
* **Custom sets**: your own designs are ranked together with the catalogue's sets (`set_scoring.merge`). Common parts are those of the catalogue. They have
  no theme and no year, so those filters leave them out; the part count filter uses the pieces of their matched lines. A part is only in a custom set
  when no catalogue set holds it. A custom set's result also counts what is not matched.

The ranking is the engine's cached one (per catalogue build and input), so a lot that did not change costs only the filters; a changed lot is a
different input and ranks again."""
import json
import re

from . import set_scoring as engine

SETTING_KEY = 'candidate_sets_common_max'
COMMON_MAX_DEFAULT = 300
COMMON_MAX_LOWEST = engine.DISTINCTIVE_MAX      # lower would drop lines the engine calls distinctive
STICKER = 'sticker'
PARTS_SHOWN = 20                                # distinctive parts listed per set and side; the counts say how many there are
MAX_LIMIT = 100
_PRINT = re.compile(r'pr\d', re.I)


def common_max(db):
    """N, the most sets a line may be held by and still count: the stored setting, else 300 (an invalid stored value is the default)."""
    row = db.execute('SELECT value FROM main.setting WHERE key=?', (SETTING_KEY,)).fetchone()
    try:
        value = int(row[0]) if row and row[0] is not None else COMMON_MAX_DEFAULT
    except ValueError:
        return COMMON_MAX_DEFAULT
    return value if value >= COMMON_MAX_LOWEST else COMMON_MAX_DEFAULT


def valid_common_max(value):
    """The setting's value as a whole number of at least `COMMON_MAX_LOWEST`, else `ValueError`."""
    if type(value) is not int or value < COMMON_MAX_LOWEST:
        raise ValueError(f'{SETTING_KEY} is a whole number of {COMMON_MAX_LOWEST} or more')
    return value


def theme_ids(db, theme):
    """The ids of a theme and the themes below it: `theme` is a catalogue theme id (digits) or a name (case-insensitive). `ValueError` when unknown."""
    text = str(theme).strip()
    if text.isdigit() and int(text) > 2 ** 63 - 1:
        raise ValueError('No such theme')                     # beyond SQLite's integer range: no such id
    if text.isdigit():
        roots = [r[0] for r in db.execute('SELECT id FROM catalogue.theme WHERE id=?', (int(text),))]
    else:
        roots = [r[0] for r in db.execute('SELECT id FROM catalogue.theme WHERE lower(name)=lower(?)', (text,))]
    if not roots:
        raise ValueError('No such theme')
    return {r[0] for r in db.execute(
        '''WITH RECURSIVE t(id) AS (SELECT value FROM json_each(?) UNION SELECT c.id FROM catalogue.theme c JOIN t ON c.parent_id=t.id)
           SELECT id FROM t''', (json.dumps(roots),))}


def _facts(db, items):
    return {r[0]: (r[1], r[2], r[3]) for r in db.execute(
        'SELECT id,year,num_parts,theme_id FROM catalogue.item WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(sorted(items)),))}


def printed(db, items):
    """The part items among `items` that are printed: the part number has a print suffix (`pr` and digits, as in 3626bpr0001 or 973pr1234c01) or the
    catalogue lists the part as the printed child of another part (relationship type P). Derived from what the catalogue holds."""
    found = set()
    for item, number in db.execute('SELECT id,born_key FROM catalogue.item WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(sorted(items)),)):
        if _PRINT.search(number or ''):
            found.add(item)
    found.update(r[0] for r in db.execute(
        "SELECT child_item_id FROM catalogue.part_relationship WHERE rel_type='P' AND child_item_id IN (SELECT value FROM json_each(?))",
        (json.dumps(sorted(items)),)))
    return found


def plural(count, one, many):
    return f'{count} {one if count == 1 else many}'


def reasons_of(found, total, only_printed, only_other, covered_lines, set_lines, stickers=()):
    """The sentences that say why a set is a candidate. `found` of `total` distinctive parts; `only_printed` and `only_other` the found parts that
    exactly one set holds (printed or not); then how much of the set's part lines the lot holds. `stickers`: the numbers of the sets a sticker in the
    lot is confirmed for, one reason each."""
    reasons = [f'sticker of set {number} confirmed' for number in dict.fromkeys(stickers)]
    if total:
        reasons.append(f'{found} of {total} distinctive parts found')
    if found == 0:
        reasons.append('Matched on common parts only')
    if only_printed:
        reasons.append(f'{plural(only_printed, "printed part", "printed parts")} only in this set')
    if only_other:
        reasons.append(f'{plural(only_other, "part", "parts") if not only_printed else plural(only_other, "other part", "other parts")} only in this set')
    reasons.append(f'{covered_lines} of {set_lines} part lines of the set are in the lot')
    return reasons


def sticker_flags(flags):
    """The engine's flags from the lot's stock flag names: a flag named Sticker (any case) is passed on as `sticker`, the others are not used."""
    return {k: {STICKER} for k, names in flags.items() if any(n.casefold() == STICKER for n in names)}


def _without_common(index, given, stickers, n, ignore_common):
    """`(lines, ignored)`: the pile without the lines held by more than `n` sets (a sticker line stays), and how many were dropped."""
    lines, ignored = {}, 0
    for k, quantity in given.items():
        held = index.posting.get(k)
        if ignore_common and held is not None and len(held[0]) > n and k not in stickers:
            ignored += 1
            continue
        lines[k] = quantity
    return lines, ignored


def _filter_sets(db, rows, theme, year_from, year_to, parts_min, parts_max):
    """The `(index, row)` pairs whose set passes the theme, year and part count filters (all of them when none is given). A theme or year filter leaves
    custom sets out."""
    if theme in (None, '') and year_from is None and year_to is None and parts_min is None and parts_max is None:
        return rows
    wanted = theme_ids(db, theme) if theme not in (None, '') else None
    dated = wanted is not None or year_from is not None or year_to is not None
    facts = _facts(db, {index.set_item[r[0]] for index, r in rows if index.base is None})
    kept = []
    for index, r in rows:
        item = index.set_item[r[0]]
        if index.base is None:
            year, size, theme_id = facts.get(item, (None, None, None))
        elif dated:
            continue
        else:
            year, size, theme_id = None, index.pieces[item], None
        if wanted is not None and theme_id not in wanted:
            continue
        if (year_from is not None and (year is None or year < year_from)) or (year_to is not None and (year is None or year > year_to)):
            continue
        if (parts_min is not None and (size is None or size < parts_min)) or (parts_max is not None and (size is None or size > parts_max)):
            continue
        kept.append((index, r))
    return kept


def _result(db, lines, marks, grouped, stickers, offset, numbers, prints, listed):
    """The answer's `results`: one dict per listed `(score, (index, row), found, missing)` with its printed marks, reasons and the parts shown."""
    opened = engine.open_lines_of(db, [pair for _, pair, _, _ in listed])
    out = []
    for i, (score, (index, row), found, missing) in enumerate(listed):
        for f in found + missing:
            f['printed'] = f['only_in_set'] and engine.unkey(f['key'])[0] in prints
        only = [f for f in found if f['only_in_set']]
        n_printed = sum(1 for f in only if f['printed'])
        detail = engine._detail(index, row, lines, marks, 0, grouped, stickers)
        shown = {k: v for k, v in detail.items() if k != 'matched'}
        chosen = sorted(numbers[s] for v in stickers.values() for s in v if s == detail['set_item_id'] and s in numbers)
        shown.update(rank=offset + i + 1, score=score,
                     reasons=reasons_of(len(found), len(found) + len(missing), n_printed, len(only) - n_printed, detail['covered_lines'],
                                        detail['set_lines'], chosen),
                     distinctive_found_parts=[_public(f) for f in found[:PARTS_SHOWN]],
                     distinctive_missing_parts=[_public(f) for f in missing[:PARTS_SHOWN]], **opened.get(detail['set_item_id'], {}))
        out.append(shown)
    return out


def candidates(db, lot_id, *, min_score=0.0, theme=None, year_from=None, year_to=None, parts_min=None, parts_max=None,
               ignore_common=True, limit=20, offset=0):
    """The ranked candidate sets of a lot, `dict(catalogue, input, total, limit, offset, results)`; `ValueError` for no such lot or theme.

    Each result: `rank`, `set_item_id`, `score`, `evidence`, `coverage`, `reasons`, `covered_lines`, `set_lines`, `distinctive_found`,
    `distinctive_total`, `distinctive_found_parts` and `distinctive_missing_parts` (up to `PARTS_SHOWN` each, heaviest first; each line is
    `item_id, color_id, quantity, need, weight, only_in_set, printed`) and `flags`.
    New branches go into its helpers (`_without_common`, `_filter_sets`, `_result`), not back into the body."""
    if not 1 <= limit <= MAX_LIMIT or offset < 0:
        raise ValueError(f'limit is 1 to {MAX_LIMIT}, offset from 0')
    parts, flags = engine.from_lot(db, lot_id)
    index, _ = engine.index_for(db)
    n = common_max(db)
    given = engine.clean(parts)
    stickers = engine.stickers_of(given, flags)
    lines, ignored = _without_common(index, given, stickers, n, ignore_common)
    marks = engine.marks_of(lines, sticker_flags(flags))
    stickers = engine.stickers_of(lines, flags)
    grouped = engine.by_item_of(lines)
    index, held, _, _ = engine.ranking(db, lines)
    ranked = engine.apply_stickers(index, held[0], lines, stickers)
    custom, others = engine.rank_custom(db, index, lines, stickers)
    merged = engine.merge(index, ranked, custom, others)
    rows = _filter_sets(db, [p for p in merged if p[1][1] > 0], theme, year_from, year_to, parts_min, parts_max)
    top = rows[0][1][1] if rows else 0.0
    scored = [(round(100 * p[1][1] / top) if top else 0, p) for p in rows]
    scored = [s for s in scored if s[0] >= min_score]
    page = scored[offset:offset + limit]
    listed = []
    for score, (own, row) in page:
        found, missing = distinctive_of(own, row[0], lines)
        listed.append((score, (own, row), found, missing))
    single = {engine.unkey(f['key'])[0] for _, _, found, missing in listed for f in found + missing if f['only_in_set']}
    prints = printed(db, single) if single else set()
    numbers = set_numbers(db, {i for v in stickers.values() for i in v})
    out = _result(db, lines, marks, grouped, stickers, offset, numbers, prints, listed)
    return dict(catalogue=index.describe(), common_max=n if ignore_common else None,
                input=dict(lines=len(lines), quantity=sum(lines.values()), ignored_common_lines=ignored,
                           unmatched_lines=len(engine.unmatched_of(lines, index, custom))),
                total=len(scored), limit=limit, offset=offset, results=out)


def set_numbers(db, items):
    """`{set item id: its number, as `1682-1`}`."""
    return {r[0]: r[1] for r in db.execute('SELECT id,born_key FROM catalogue.item WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(sorted(items)),))}


def distinctive_of(index, position, lines):
    """`(found, missing)`: the distinctive lines of a set (held by at most `DISTINCTIVE_MAX` sets) the lot has and has not, each
    `dict(key, have, need, weight, only_in_set)`, heaviest first. A common-part drop never touches a distinctive line (N is at least the limit)."""
    found, missing = [], []
    for k, need in zip(index.set_keys[position], index.set_needs[position]):
        df = index.held_by(k)
        if df > engine.DISTINCTIVE_MAX:
            continue
        have = lines.get(k, 0)
        only = df == 1 if index.base is None else not index.base.held_by(k)     # a custom set is not among the catalogue's holders
        (found if have else missing).append(dict(key=k, have=have, need=need, weight=index.weight[k], only_in_set=only))
    for side in (found, missing):
        side.sort(key=lambda f: (-f['weight'] * (min(f['have'], f['need']) / f['need'] if f['have'] else 1), f['key']))
    return found, missing


def _public(f):
    item, colour = engine.unkey(f['key'])
    return dict(item_id=item, color_id=colour, quantity=f['have'], need=f['need'], weight=round(f['weight'], 4),
                only_in_set=f['only_in_set'], printed=f.get('printed', False))
