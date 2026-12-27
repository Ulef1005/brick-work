"""#1876: the plan and the row work of bringing the copies of a custom set to a new version of its parts list.

`plan_copy` is pure, so the comparison and the import cannot disagree. The writers run inside the caller's transaction and write no
event: the caller's receipt records them."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json

from . import copies, custom_items, custom_match

PART_COLUMNS = ('quantity', 'missing', 'damaged', 'checked', 'retired_at')
FIGURE_COLUMNS = ('inventory_source', 'inventory_version', 'fetched_inventory_id', 'inventory_digest', 'quantity', 'missing', 'retired_at',
                  'updated_at')
_COUNTS = ('lines_kept', 'lines_to_check', 'pieces_to_check', 'usable', 'damaged', 'figures', 'never_checked')


@dataclass
class Plan:
    """What bringing one copy to the target changes; nothing of it is written yet."""
    parts: list = field(default_factory=list)            # copy_part rows as they will be
    figures: list = field(default_factory=list)          # copy_figure rows as they will be
    new_figures: list = field(default_factory=list)
    new_parts: list = field(default_factory=list)        # `figure` is the figure's item id, None for a set line
    give_back: list = field(default_factory=list)        # (stand-in row, amount)
    loose: Counter = field(default_factory=Counter)      # (item, colour, 'used'|'damaged') -> pieces
    loose_figures: list = field(default_factory=list)    # (figure row, component rows), as lending._figures_to_loose takes them
    counts: dict = field(default_factory=lambda: dict.fromkeys(_COUNTS, 0))

    @property
    def is_empty(self):
        """Whether bringing the copy to the target changes no row and moves nothing."""
        return not (self.parts or self.figures or self.new_figures or self.new_parts or self.give_back or self.loose
                    or self.loose_figures)


# ---------- reads ----------

def live_copies(db, set_id):
    """The live copies of the set, by set and not by version: a restored copy may hold an older one, or none."""
    return [dict(r) for r in db.execute('SELECT * FROM main.copy WHERE item_id=? AND archived_at IS NULL ORDER BY created_at, id', (set_id,))]


def rows_of(db, table, copy_ids):
    """`{copy id: rows}` of `copy_part` or `copy_figure`, retired rows too."""
    found = defaultdict(list)
    for r in db.execute(f'SELECT * FROM main.{table} WHERE copy_id IN (SELECT value FROM json_each(?)) ORDER BY id', (json.dumps(copy_ids),)):
        found[r['copy_id']].append(dict(r))
    return found


def stand_ins(db, copy_ids):
    """The stand-in rows on these copies, retired lines included."""
    return [dict(r) for r in db.execute('''SELECT * FROM main.copy_part_substitute WHERE copy_part_id IN
                                           (SELECT id FROM main.copy_part WHERE copy_id IN (SELECT value FROM json_each(?))) ORDER BY id''',
                                        (json.dumps(copy_ids),))]


def target_of(db, set_id, lines, kinds):
    """What a copy should carry for these lines (only matched ones count); `kinds` is `{item id: kind}`. Writes nothing."""
    parts, figures = custom_items.summed((kinds[line['item_id']], line['item_id'], line['color_id'], int(line['is_spare']), line['quantity'])
                                         for line in lines if line['state'] == 'matched')
    return copies.Target(set_id, 'none', None, None, None, parts,
                         [copies._figure_target(db, item_id, quantity) for item_id, quantity in sorted(figures.items())])


# ---------- the plan (pure) ----------

def _key(row):
    return row['item_id'], row['color_id'], row['is_spare']


def _live_last(rows):
    """Retired rows first, so a mapping built from them keeps the live row of a key."""
    return sorted(rows, key=lambda r: r['retired_at'] is None)


def _is_live(row):
    return row is not None and row['retired_at'] is None and row['quantity'] > 0


def _move(plan, row, used, hurt, checked):
    """Pieces of a line that leave the copy as loose parts."""
    for condition, pieces in (('used', used), ('damaged', hurt)):
        if pieces:
            plan.loose[row['item_id'], row['color_id'], condition] += pieces
    plan.counts['usable'] += used
    plan.counts['damaged'] += hurt
    if not checked:
        plan.counts['never_checked'] += used + hurt


def _brought(plan, row, wanted, whole, stamp, *, floor=None, lacking=0):
    """The row brought to `wanted` pieces; what is too many moves to loose stock. `floor` is what of the row is not there (its missing
    count unless given), `lacking` what will still not be there afterwards (the pieces of a missing figure)."""
    if not _is_live(row):
        if wanted:
            return dict(row, quantity=wanted, missing=0, damaged=0, checked=0, retired_at=None)
        return dict(row, retired_at=row['retired_at'] or stamp)
    quantity = row['quantity']
    if wanted >= quantity:
        return dict(row, quantity=wanted)
    floor = row['missing'] if floor is None else floor
    gone = min(floor - min(floor, lacking), quantity - wanted)           # missing pieces come off first
    moved = quantity - wanted - gone
    hurt = min(row['damaged'], quantity - floor)
    hurt_moved = min(hurt, moved)
    _move(plan, row, moved - hurt_moved, hurt_moved, row['checked'] or whole)
    if not wanted:
        return dict(row, retired_at=stamp)
    return dict(row, quantity=wanted, missing=max(row['missing'] - gone, 0), damaged=hurt - hurt_moved)


def _keep_row(plan, old, new, whole, *, recheck=False):
    """Put a changed row into the plan. A new quantity (or `recheck`) needs a check; an unchanged line of a copy checked as a whole gets
    its mark."""
    if new['retired_at'] is None:
        if recheck or new['quantity'] != old['quantity'] or old['retired_at'] is not None:
            new = dict(new, checked=0)
        elif whole:
            new = dict(new, checked=1)
    if new != old:
        plan.parts.append(new)


def _to_check(plan, quantity):
    plan.counts['lines_to_check'] += 1
    plan.counts['pieces_to_check'] += quantity


def _new_part(figure, key, quantity):
    return dict(figure=figure, item_id=key[0], color_id=key[1], is_spare=key[2], quantity=quantity)


def _plan_line(plan, key, row, wanted, whole, stamp):
    if wanted and _is_live(row) and row['quantity'] == wanted:
        plan.counts['lines_kept'] += 1
    elif wanted:
        _to_check(plan, wanted)
    if row is None:
        if wanted:
            plan.new_parts.append(_new_part(None, key, wanted))
    elif wanted or row['retired_at'] is None:
        _keep_row(plan, row, _brought(plan, row, wanted, whole, stamp), whole)


def _columns(found):
    return dict(inventory_source=found.source, inventory_version=found.version, fetched_inventory_id=found.fetched_inventory_id,
                inventory_digest=found.digest)


def _fill_figure(plan, item_id, figure, rows, wanted, whole, stamp):
    """A figure the copy does not hold yet (or holds none of), or one that is gone already."""
    number = wanted.quantity if wanted else 0
    listed = {key: each for key, each in wanted.parts.items() if each > 0} if wanted else {}
    if number:
        if figure is None:
            plan.new_figures.append(dict(item_id=item_id, quantity=number, **_columns(wanted)))
        else:
            plan.figures.append(dict(figure, **_columns(wanted), quantity=number, missing=0, retired_at=None, updated_at=stamp))
        _to_check(plan, number)
    elif figure is not None and figure['retired_at'] is None:
        plan.figures.append(dict(figure, retired_at=stamp, updated_at=stamp))
    for key, row in rows.items():
        pieces = listed.get(key, 0) * number
        if pieces or row['retired_at'] is None:
            _keep_row(plan, row, _brought(plan, row, pieces, whole, stamp), whole)
    plan.new_parts += [_new_part(item_id, key, each * number) for key, each in sorted(listed.items(), key=lambda kv: copies._order(kv[0]))
                       if key not in rows]


def _resize_figure(plan, figure, rows, number, known, whole, stamp):
    """Change how many of a live figure the copy holds, by the copy's own list. Present figures that are too many leave with their parts
    (the defective pieces first), missing ones are dropped first. Gives `(component rows, missing figures)`. A rise of a figure whose
    list of today is known is left to `_relist`, so no piece is added and then moved."""
    quantity, missing = figure['quantity'], figure['missing']
    cut = max(quantity - number, 0)
    gone = min(missing, cut)
    whole_figures = cut - gone
    staged, leaving = dict(rows), []
    for key, row in rows.items():
        if row['retired_at'] is not None:
            continue
        each = row['quantity'] // quantity
        if number < quantity:
            of_missing = min(row['missing'], missing * each)
            of_present = row['missing'] - of_missing
            moved_missing = min(of_present, whole_figures * each)
            moved_damaged = min(row['damaged'], whole_figures * each - moved_missing)
            if whole_figures:
                leaving.append(dict(row, quantity=whole_figures * each, missing=moved_missing, damaged=moved_damaged,
                                    checked=int(bool(row['checked'] or whole))))
            if number:
                stays = row['quantity'] - cut * each
                left = of_missing - min(of_missing, gone * each) + of_present - moved_missing
                staged[key] = dict(row, quantity=stays, missing=min(left, stays), damaged=min(row['damaged'] - moved_damaged, stays))
            else:
                staged[key] = dict(row, retired_at=stamp)
        elif number > quantity and not known:
            staged[key] = dict(row, quantity=row['quantity'] + (number - quantity) * each)
    if whole_figures:
        plan.loose_figures.append((dict(figure, quantity=whole_figures, missing=0), leaving))
        plan.counts['figures'] += whole_figures
    return staged, missing - gone


def _relist(plan, staged, listed, number, held, missing, whole, stamp):
    """Bring the component rows of `number` figures to today's list; `held` is how many figures the rows still count."""
    for key in sorted(set(staged) | set(listed), key=copies._order):
        each_new = listed.get(key, 0)
        row = staged.get(key)
        if row is None:
            continue
        if _is_live(row):
            each = row['quantity'] // held
            floor = min(max(row['missing'], missing * each), row['quantity'])     # pieces of a missing figure are not there
            staged[key] = _brought(plan, row, number * each_new, whole, stamp, floor=floor, lacking=missing * each_new)
        elif each_new:
            staged[key] = _brought(plan, row, number * each_new, whole, stamp)


def _plan_figure(plan, item_id, figure, rows, wanted, whole, stamp):
    if not _is_live(figure):
        _fill_figure(plan, item_id, figure, rows, wanted, whole, stamp)
        return
    number = wanted.quantity if wanted else 0
    known = wanted is not None and wanted.source != 'none'
    staged, missing = _resize_figure(plan, figure, rows, number, known, whole, stamp)
    added = []
    if known:
        listed = {key: each for key, each in wanted.parts.items() if each > 0}
        _relist(plan, staged, listed, number, min(number, figure['quantity']), missing, whole, stamp)
        added = [_new_part(item_id, key, each * number) for key, each in sorted(listed.items(), key=lambda kv: copies._order(kv[0]))
                 if key not in rows]
    changed = bool(added) or any((new['quantity'], new['retired_at']) != (rows[key]['quantity'], rows[key]['retired_at'])
                                 for key, new in staged.items())
    for key, new in staged.items():
        old = rows[key]
        # A live component whose pieces per figure changed needs a check even when its total quantity happens to stay the same.
        recheck = bool(number) and _is_live(old) and _is_live(new) and new['quantity'] // number != old['quantity'] // figure['quantity']
        _keep_row(plan, old, new, whole, recheck=recheck)
    plan.new_parts += added
    if number:
        after = dict(figure, quantity=number, missing=missing, **(_columns(wanted) if known else {}))
        if number == figure['quantity'] and not changed:
            plan.counts['lines_kept'] += 1
        else:
            _to_check(plan, number)
    else:
        after = dict(figure, retired_at=stamp)
    if after != figure:
        plan.figures.append(dict(after, updated_at=stamp))


def _plan_give_back(plan, stand_in_rows):
    """Stand-ins above a line's new missing count go back, newest first; all of a retired line."""
    by_line = defaultdict(list)
    for row in sorted(stand_in_rows, key=lambda r: r['id'], reverse=True):
        by_line[row['copy_part_id']].append(row)
    for line in plan.parts:
        found = by_line.get(line['id'], [])
        left = sum(r['quantity'] for r in found) - (0 if line['retired_at'] else line['missing'])
        for row in found:
            if left <= 0:
                break
            amount = min(row['quantity'], left)
            plan.give_back.append((row, amount))
            left -= amount


def plan_copy(part_rows, figure_rows, stand_in_rows, target, whole, stamp):
    """What bringing one copy to `target` does, reading no database. The rows are all of the copy, retired ones too; `whole` says the
    copy is checked as a whole, so every live line of it counts as checked."""
    plan = Plan()
    lines, components = {}, defaultdict(dict)
    for row in _live_last(part_rows):
        if row['copy_figure_id'] is None:
            lines[_key(row)] = row
        else:
            components[row['copy_figure_id']][_key(row)] = row
    for key in sorted(set(lines) | set(target.parts), key=copies._order):
        _plan_line(plan, key, lines.get(key), target.parts.get(key, 0), whole, stamp)
    figures = {row['item_id']: row for row in _live_last(figure_rows)}
    wanted = {f.item_id: f for f in target.figures if f.quantity > 0}
    for item_id in sorted(set(figures) | set(wanted)):
        figure = figures.get(item_id)
        rows = components.get(figure['id'], {}) if figure else {}
        _plan_figure(plan, item_id, figure, rows, wanted.get(item_id), whole, stamp)
    _plan_give_back(plan, stand_in_rows)
    return plan


# ---------- writers, each a fixed number of statements ----------

def _extracted(columns):
    return ', '.join(f"json_extract(value,'$.{c}') AS {c}" for c in columns)


def put_rows(db, table, columns, rows):
    """Write these columns of the rows back by id (`table` and `columns` come from the code, never from a request)."""
    if not rows:
        return
    sets = ', '.join(f'{c}=j.{c}' for c in columns)
    db.execute(f'''UPDATE main.{table} SET {sets} FROM (SELECT {_extracted(('id', *columns))} FROM json_each(?)) j
                   WHERE {table}.id=j.id''', (json.dumps(rows),))


def insert_rows(db, table, columns, rows):
    if rows:
        db.execute(f'INSERT INTO main.{table}({", ".join(columns)}) SELECT {_extracted(columns)} FROM json_each(?)', (json.dumps(rows),))


def apply(db, copy_id, plan, stamp):
    """Write the rows of one copy's plan."""
    put_rows(db, 'copy_part', PART_COLUMNS, plan.parts)
    put_rows(db, 'copy_figure', FIGURE_COLUMNS, plan.figures)
    insert_rows(db, 'copy_figure', ('copy_id', 'item_id', 'inventory_source', 'inventory_version', 'fetched_inventory_id', 'inventory_digest',
                                    'quantity', 'updated_at'),
                [dict(row, copy_id=copy_id, updated_at=stamp) for row in plan.new_figures])
    if not plan.new_parts:
        return
    figure_ids = {r['item_id']: r['id'] for r in db.execute('SELECT id, item_id FROM main.copy_figure WHERE copy_id=? AND retired_at IS NULL', (copy_id,))}
    insert_rows(db, 'copy_part', ('copy_id', 'copy_figure_id', 'item_id', 'color_id', 'is_spare', 'quantity'),
                [dict(row, copy_id=copy_id, copy_figure_id=None if row['figure'] is None else figure_ids[row['figure']])
                 for row in plan.new_parts])


def clear_checked_flag(db, copy_id):
    db.execute(f'DELETE FROM main.copy_flag WHERE copy_id=? AND flag_id IN ({custom_match._checked_flags_sql()})', (copy_id,))


def set_copy(db, copy_id, version_id, checked_by, stamp):
    db.execute('UPDATE main.copy SET custom_version_id=?, checked_by=?, updated_at=? WHERE id=?', (version_id, checked_by, stamp, copy_id))


def set_latest(db, set_id, version_id):
    """Make this version the set's latest, or none (`version_id` None). The others are cleared first: only one may be latest."""
    db.execute('UPDATE main.custom_item_version SET is_latest=0 WHERE item_id=? AND is_latest=1', (set_id,))
    if version_id is not None:
        db.execute('UPDATE main.custom_item_version SET is_latest=1 WHERE id=?', (version_id,))
