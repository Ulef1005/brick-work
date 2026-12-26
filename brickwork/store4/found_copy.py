"""Make a copy from found parts: one new copy of a set, built from loose stock rows, in one transaction under one event (issue #9, Build it).

`make_copy_in(db, set_item_id, takes, lends, ...)` is the shared piece: Build Scout's *Build it* uses it, and so can any later action that turns parts
already held (a lot's found parts, say) into a copy. The caller decides which stock rows give how much (`takes`, a list of `(stock id, amount)`)
and which donor lines lend how much (`lends`, a list of `(copy_part id, amount)`, a donor being a live parted-out copy, #1826);
this function writes:

* the copy of the set from the catalogue's latest Rebrickable list (the list the Scout ranked with), its figure lines and its part lines
  (`copies.build_target`, the same target `create_copy_in` writes), every line starting as missing;
* the taken parts and whole figures into the lines that name them, lowering `missing` (pieces taken from a stock row of condition `damaged` are set as `copy_part.damaged`; a figure line's missing figures, and the missing parts
  of those figures, as `workbench.reduce_gap` does);
* the stock rows' quantities down by what was taken (a row that reaches 0 stays, as a Take leaves it);
* one `stock_transfer` row per take and line, kept as provenance as the Workbench keeps them;
* one `copy_lending` row per donor line that lends, lowering `missing` of the line it fills; the donor's line is not touched and no transfer is written;
* ONE event `copy` / `make_from_stock` whose receipt is a `RowLog` of every row the call changed or inserted.

Undo (`undo_make_copy_in`) puts the stock rows back, removes the lendings the call made and archives the copy, as the Add flow's Undo does (a copy
is archived, never deleted); it is refused when any row it changed differs now, or the copy has since been given flags, a check, photos, other
transfers or other lendings.

The copy gets condition `used`, completeness `complete` when nothing is missing or damaged and else `incomplete` (set by hand: the derived rule needs a
Set is checked flag), and `note`. Refused (`MergeRefused`): a take that names no live stock row or more than the row holds, a take that matches no
line of the copy or more than the line needs, a lend from a line that is not live or cannot lend that much, a lend that matches no missing line or
more than the line needs, a set with no catalogue part list."""
import json
import uuid

from . import copies, merge as moves, origins
from .connect import now
from .custom_items import is_custom
from .errors import MergeRefused, Store4Error
from .rowlog import RowLog

FIELD = 'make_from_stock'
RETURN_FIRST = 'Undo the return of this lending first.'            # the sentence of core/lending.py (store4 does not import core)


class NothingToBuild(Store4Error):
    """The set has no part list to build a copy from."""


def _target(db, set_item_id):
    """The copy's lines for the list the Scout used (the catalogue's latest Rebrickable one, whatever the set's preference says);
    a custom set's own list."""
    custom = is_custom(db, set_item_id)
    try:
        target = copies.build_target(db, set_item_id, None if custom else {'source': 'rebrickable'})
    except copies.NoPartList as error:
        raise NothingToBuild(str(error)) from None
    if custom and not target.lines() and not target.figures:      # a figure without a list of its own gives no line
        raise NothingToBuild('This custom set has no parts list to build from.')
    return target


def _checked_takes(db, log, takes):
    """The single place a take list is validated (summed per stock row, each row live and holding enough) and sorted into the pool of what is taken per
    line key; use it rather than writing a copy. Returns `(taken, rows, pool)`: stock id -> amount, stock id -> row, (item, colour or None) -> [[stock id, amount]]."""
    taken = {}                                                    # stock id -> amount (a stock row named twice is summed)
    for stock_id, amount in takes:
        if int(amount) < 1:
            raise MergeRefused('a take is a whole number above 0')
        taken[stock_id] = taken.get(stock_id, 0) + int(amount)
    rows = {}
    for stock_id, amount in taken.items():
        found = log.select('stock', "id=? AND archived_at IS NULL AND kind IN ('part','minifigure')", (stock_id,))
        if not found or found[0]['quantity'] < amount:
            raise MergeRefused(f'stock {stock_id} is not live or holds less than {amount}')
        if db.execute('SELECT 1 FROM main.copy_lending WHERE to_stock_id=? AND ended_at IS NULL LIMIT 1', (stock_id,)).fetchone():      # #1822
            raise MergeRefused('This loose stock has lent parts · return them first')
        rows[stock_id] = found[0]
    pool = {}
    for stock_id, amount in taken.items():
        row = rows[stock_id]
        pool.setdefault((row['item_id'], None if row['kind'] == 'minifigure' else row['color_id']), []).append([stock_id, amount])
    return taken, rows, pool


def _checked_lends(db, lends, lines, pool):
    """Gives the checked lends as `(lent, filled)`: donor line id -> amount (a line named twice is summed), and (item, colour) -> {donor line id: amount}
    for the line of the new copy each one fills. Refuses any lend that cannot be made; writes nothing. `pool` is what the loose takes hold, not yet drawn."""
    lent = {}
    for part_id, amount in lends:
        if int(amount) != amount or amount < 1:
            raise MergeRefused('a lend is a whole number above 0')
        lent[part_id] = lent.get(part_id, 0) + int(amount)
    if not lent:
        return {}, {}
    donors = {r['id']: r for r in db.execute(
        '''SELECT p.id, p.item_id, p.color_id, p.quantity, p.missing, p.damaged, p.checked, p.is_spare, p.copy_figure_id, c.build_state, c.completeness,
                  (SELECT coalesce(sum(l.quantity), 0) FROM main.copy_lending l WHERE l.copy_part_id=p.id AND l.ended_at IS NULL) AS out
           FROM main.copy_part p JOIN main.copy c ON c.id=p.copy_id
           WHERE p.id IN (SELECT value FROM json_each(?)) AND p.retired_at IS NULL AND c.archived_at IS NULL''', (json.dumps(list(lent)),))}
    filled = {}
    for part_id, amount in lent.items():
        donor = donors.get(part_id)
        if donor is None:
            raise MergeRefused(f'donor line {part_id} is not a live line of a live copy')
        if (donor['build_state'] != 'parted_out' or donor['completeness'] == 'sealed' or donor['is_spare'] or donor['copy_figure_id'] is not None
                or not donor['checked'] or donor['missing'] + donor['damaged'] + donor['out'] + amount > donor['quantity']):
            raise MergeRefused('The donor no longer has these parts')
        key = (donor['item_id'], donor['color_id'])
        need = max(lines.get((None, *key, 0), 0) - sum(a for _, a in pool.get(key, ())), 0)
        if not need:
            raise MergeRefused(f'donor line {part_id} matches no missing part of the copy')
        filled.setdefault(key, {})[part_id] = amount
        if sum(filled[key].values()) > need:
            raise MergeRefused(f'the lends give more of item {key[0]} than the copy still needs')
    return lent, filled


def _draw(pool, key, wanted):
    """The single place the pool of a line key is drawn from; use it rather than writing a copy. Up to `wanted` from the pool of `key`: `[(stock id, amount)]`."""
    got, rest = [], wanted
    for entry in pool.get(key, ()):
        step = min(rest, entry[1])
        if step:
            got.append((entry[0], step))
            entry[1] -= step
            rest -= step
        if not rest:
            break
    return got


def _write_lends(log, filled, line_ids, stamp):
    """Gives each lend its open `copy_lending` row, logged in `log`: the donor's line to the new copy's line (`line_ids`: (item, colour) -> line id)."""
    for key, donors in filled.items():
        for part_id, amount in donors.items():
            log.insert('copy_lending', copy_part_id=part_id, quantity=amount, to_copy_part_id=line_ids[key], to_stock_id=None, lent_at=stamp, ended_at=None)


def _write_transfers(db, transfers, before, stamp, copy_id, event):
    """The single place the `stock_transfer` rows of a make are inserted; use it rather than writing a copy."""
    for kind, stock_id, table, line_id, item, colour, amount in transfers:
        db.execute('''INSERT INTO main.stock_transfer(at, kind, stock_id, copy_id, copy_part_id, copy_figure_id, stock_part_id, item_id, color_id, quantity,
                      source_snapshot, event_id) VALUES(?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)''',
                   (stamp, kind, stock_id, copy_id, line_id if table == 'copy_part' else None, line_id if table == 'copy_figure' else None, item, colour,
                    amount, before[stock_id], event))


def make_copy_in(db, set_item_id, takes, lends=(), *, via, actor=None, operation_key=None, note=None):
    """Make the copy inside the caller's open write transaction. Returns `dict(event_id, copy_id, pieces, figures, missing_parts, missing_figures,
    completeness)`, plus `lent` (the pieces lent to it) when `lends` is not empty; the receipt is the event's `new_value`. New branches go into
    its helpers, not back into this body."""
    moves._need_transaction(db, 'make_copy_in')
    target = _target(db, set_item_id)
    copies._project(db, target)
    log = RowLog(db)
    taken, rows, pool = _checked_takes(db, log, takes)
    stamp = now()
    copy_id = str(uuid.uuid4())
    lines = target.lines()
    lent, filled = _checked_lends(db, lends, lines, pool)         # before the pool is drawn and before the first row of the copy
    line_ids = {}                                                 # (item, colour) -> id of the line a lend can fill
    transfers = []                                                # (kind, stock id, line table, line id, item, colour, amount)
    figure_rows, figure_taken = {}, {}
    for fig in target.figures:
        got = _draw(pool, (fig.item_id, None), fig.quantity)
        figure_taken[fig.item_id] = got
    taken_figs = {item: sum(a for _, a in got) for item, got in figure_taken.items()}
    log_copy = log.insert('copy', id=copy_id, item_id=set_item_id, inventory_source=target.source, inventory_version=target.version,
                          fetched_inventory_id=target.fetched_inventory_id, inventory_digest=target.digest,
                          materialised_at=None if target.source == 'none' else stamp, inventory_pending=None,
                          pending_job_id=None, condition='used', completeness='incomplete', completeness_source='manual', note=note,
                          created_at=stamp, updated_at=stamp, added_via=origins.current(), custom_version_id=target.custom_version_id)
    missing_figures = 0
    for fig in target.figures:
        missing = fig.quantity - taken_figs[fig.item_id]
        missing_figures += missing
        row = log.insert('copy_figure', copy_id=copy_id, item_id=fig.item_id, inventory_source=fig.source, inventory_version=fig.version,
                         fetched_inventory_id=fig.fetched_inventory_id, inventory_digest=fig.digest, quantity=fig.quantity, missing=missing, updated_at=stamp)
        figure_rows[fig.item_id] = (row['id'], fig.quantity, missing)
        for stock_id, amount in figure_taken[fig.item_id]:
            transfers.append(('figure', stock_id, 'copy_figure', row['id'], fig.item_id, None, amount))
    missing_parts = damaged_parts = 0
    for (figure, item, colour, spare), quantity in sorted(lines.items(), key=lambda kv: tuple(-1 if x is None else x for x in kv[0])):
        own = figure is None and not spare
        got = _draw(pool, (item, colour), quantity) if own else []
        figure_id, missing = None, 0
        if figure is not None:
            figure_id, figure_quantity, figure_missing = figure_rows[figure]
            missing = min(quantity, figure_missing * quantity // figure_quantity) if figure_quantity else 0
        elif own:
            missing = quantity - sum(a for _, a in got) - sum(filled.get((item, colour), {}).values())      # lent pieces count as present
            missing_parts += missing
        hurt = sum(a for s, a in got if rows[s]['condition'] == 'damaged')      # pieces taken from a damaged stock row arrive damaged (present, to be replaced)
        damaged_parts += hurt
        part = log.insert('copy_part', copy_id=copy_id, copy_figure_id=figure_id, item_id=item, color_id=colour, is_spare=spare, quantity=quantity, missing=missing,
                          damaged=hurt)
        if own:
            line_ids[item, colour] = part['id']
        for stock_id, amount in got:
            transfers.append(('part', stock_id, 'copy_part', part['id'], item, colour, amount))
    left = [(key, entry) for key, entries in pool.items() for entry in entries if entry[1]]
    if left:
        key, entry = left[0]
        raise MergeRefused(f'stock {entry[0]} gives {entry[1]} more of item {key[0]} than the copy has lines for')
    _write_lends(log, filled, line_ids, stamp)
    complete = not missing_parts and not missing_figures and not damaged_parts
    if complete:
        log.update('copy', log_copy, completeness='complete')
    before = {}
    for stock_id, amount in taken.items():
        before[stock_id] = json.dumps(rows[stock_id], sort_keys=True)
        log.update('stock', rows[stock_id], quantity=rows[stock_id]['quantity'] - amount, updated_at=stamp)
    moves._foreign_keys(db, log.tables())
    pieces = sum(a for t in transfers if t[0] == 'part' for a in (t[6],))
    figures = sum(t[6] for t in transfers if t[0] == 'figure')
    receipt = dict(copy=copy_id, item=set_item_id, taken=[[s, a] for s, a in taken.items()], pieces=pieces, figures=figures, missing_parts=missing_parts,
                   missing_figures=missing_figures, damaged_parts=damaged_parts, changes=log.changes)
    if lent:
        receipt['lent'] = [[p, a] for p, a in lent.items()]
    event = moves._event(db, via, actor, operation_key or uuid.uuid4().hex, 'copy', copy_id, FIELD, None, receipt)
    _write_transfers(db, transfers, before, stamp, copy_id, event)
    return dict(event_id=event, copy_id=copy_id, pieces=pieces, figures=figures, missing_parts=missing_parts, missing_figures=missing_figures,
                damaged_parts=damaged_parts, completeness='complete' if complete else 'incomplete',
                **({'lent': sum(lent.values())} if lent else {}))


def _refuse_other_lendings(db, copy_id, receipt):
    """Gives a refusal when the lendings of the copy are not as the build left them: the copy lends parts itself, a lend of this build has ended,
    or another part was lent to the copy later. A build without lends is asked as `copies.refuse_lent` asks it."""
    if not receipt.get('lent'):
        copies.refuse_lent(db, copy_id, MergeRefused)
        return
    if db.execute('''SELECT 1 FROM main.copy_lending l JOIN main.copy_part p ON p.id=l.copy_part_id
                     WHERE p.copy_id=? AND p.retired_at IS NULL AND l.ended_at IS NULL LIMIT 1''', (copy_id,)).fetchone():
        raise MergeRefused('Parts of this copy are lent · return them first')
    made = {c['a']['id'] for c in receipt['changes'] if c['t'] == 'copy_lending' and c['b'] is None}
    found = db.execute('''SELECT id, ended_at FROM main.copy_lending WHERE id IN (SELECT value FROM json_each(?))
                          OR to_copy_part_id IN (SELECT id FROM main.copy_part WHERE copy_id=? AND retired_at IS NULL)''',
                       (json.dumps(sorted(made)), copy_id)).fetchall()
    if any(r['id'] in made and r['ended_at'] is not None for r in found):
        raise MergeRefused(RETURN_FIRST)
    if any(r['id'] not in made and r['ended_at'] is None for r in found):
        raise MergeRefused('another part was lent to the copy since Build it · undo the later change first')


def undo_make_copy_in(db, event_id, *, via, actor=None, operation_key=None):
    """Put the stock back, remove the lendings and archive the copy a `make_copy_in` made, inside the caller's open write transaction."""
    moves._need_transaction(db, 'undo_make_copy_in')
    _, receipt = moves._load_undoable(db, event_id, 'copy', FIELD, 'a copy made from stock')
    copy_id = receipt['copy']
    copy = db.execute('SELECT archived_at FROM main.copy WHERE id=?', (copy_id,)).fetchone()
    if copy is None or copy['archived_at'] is not None:
        raise MergeRefused('the copy was archived since · nothing to undo')
    _refuse_other_lendings(db, copy_id, receipt)
    log = RowLog(db, receipt['changes'])
    changed = log.verify()
    if changed is not None:
        raise MergeRefused(f'{changed["t"]} changed since Build it · undo the later change first')
    for table, sql in (('flags', 'SELECT 1 FROM main.copy_flag WHERE copy_id=?'), ('a check', 'SELECT 1 FROM main.part_check WHERE copy_id=?'),
                       ('photos', 'SELECT 1 FROM main.photo WHERE copy_id=? AND archived_at IS NULL'), ('an allocation', 'SELECT 1 FROM main.allocation WHERE copy_id=?'),
                       ('another transfer', 'SELECT 1 FROM main.stock_transfer WHERE copy_id=? AND event_id!=? AND event_id NOT IN (SELECT event_id FROM main.event_undo)')):
        if db.execute(sql, (copy_id, event_id) if table == 'another transfer' else (copy_id,)).fetchone():
            raise MergeRefused(f'the copy has {table} since Build it · undo the later change first')
    put_back = RowLog(db, [c for c in receipt['changes'] if c['t'] in ('stock', 'copy_lending')])      # the copy and its lines stay, archived
    try:
        put_back.restore()
    except Exception as error:                                   # a row added since holds the place of one to restore
        raise MergeRefused(f'the stock could not be put back ({error})') from None
    stamp = now()
    db.execute('UPDATE main.copy SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, copy_id))
    undo = moves._finish_undo(db, via, actor, operation_key, event_id, 'copy', copy_id, FIELD + '_undo', None, dict(undoes=event_id, archived=copy_id))
    return {'event_id': undo, 'undoes': event_id}
