"""The shared lending rule (#1821): what of a copy is lent right now, and what a donor copy still has to give. The writes (#1823) are
`lend_in`, `end` and `part_out`: each writes one `workbench` receipt, undone by the undoers `core/workbench.py` registers.

A lending row is written before the `missing` of a line, and Undo runs in the reverse order, so the copy_lending triggers never see more
lent and missing pieces than a line has. workbench and collection import this module at the top, so the writes import them inside."""
from collections import Counter, defaultdict
import json
import sqlite3
from uuid import uuid4

from .errors import StaleMatch

RETURN_FIRST = 'Undo the return of this lending first.'
NO_STOCK = 'Not returned: this part is no longer in loose stock.'
PARTED_OUT = 'This copy is already parted out'
NO_COLOUR = 'A part of this copy has no colour · it cannot move to loose stock'
DISSOLVED = 'This copy was dissolved · undo that first'
DONOR_DELETED = 'The copy that lent this part was deleted · restore it first'
DONOR_CHANGED = 'The copy that lent this part is no longer parted out'
NO_LEND_TO_DONOR = 'A parted-out copy takes no parts from another donor'
DONOR_SHORT = 'The donor no longer has these parts'
MODES = ('keep', 'dissolve')                                                  # how a copy is parted out
ANY_STATE = ('built', 'in_progress', 'disassembled', 'parted_out', None)      # every build state a copy can have, none included
ENDED_AS = {'returned': 'return', 'not_coming_back': 'not_coming_back'}      # how a lending ends: the field of its receipt

# The words of the copy_lending_* triggers (store4/brickwork.sql), the safety net below the code.
_TRIGGER_SENTENCES = ('The donor no longer has these parts', 'Parts of this copy are lent · return them first',
                      'Parts of this line are lent · return them first')


def lent_sql(alias='p'):
    """The one SQL fragment for "open lent pieces of a copy_part line" (`alias` = the copy_part alias), use it rather than writing a copy."""
    return f"(SELECT coalesce(sum(l.quantity),0) FROM copy_lending l WHERE l.copy_part_id={alias}.id AND l.ended_at IS NULL)"


def open_by_line(db, copy_ids):
    """`{copy_part_id: lent}` for the lines of these copies, the only place in Python that sums open lendings. A line with no open
    lending is absent: read it with `.get(id, 0)`."""
    ids = sorted({i for i in copy_ids if i is not None})
    if not ids:
        return {}
    return {r['copy_part_id']: r['lent'] for r in db.execute('''SELECT l.copy_part_id, sum(l.quantity) AS lent
                         FROM copy_lending l JOIN copy_part p ON p.id=l.copy_part_id
                         WHERE l.ended_at IS NULL AND p.retired_at IS NULL AND p.copy_id IN (SELECT value FROM json_each(?))
                         GROUP BY l.copy_part_id''', (json.dumps(ids),))}


def copy_has_open_lendings(db, copy_id):
    """Whether a copy is the donor of an open lending: one of its live lines has lent parts. The only place that asks it."""
    return db.execute('''SELECT 1 FROM main.copy_lending l JOIN main.copy_part p ON p.id=l.copy_part_id
                         WHERE p.copy_id=? AND p.retired_at IS NULL AND l.ended_at IS NULL LIMIT 1''', (copy_id,)).fetchone() is not None


def borrows_open(db, copy_id):
    """Whether a copy is the borrower of an open lending: one of its live lines is filled with lent parts. The only place that asks it."""
    return db.execute('''SELECT 1 FROM main.copy_lending l JOIN main.copy_part p ON p.id=l.to_copy_part_id
                         WHERE p.copy_id=? AND p.retired_at IS NULL AND l.ended_at IS NULL LIMIT 1''', (copy_id,)).fetchone() is not None


def is_lending_refusal(exc):
    """Whether a database error is a refusal by one of the copy_lending triggers, whose message can be shown as it is. Any other
    integrity error is not."""
    return (isinstance(exc, sqlite3.IntegrityError) and getattr(exc, 'sqlite_errorname', None) == 'SQLITE_CONSTRAINT_TRIGGER'
            and str(exc) in _TRIGGER_SENTENCES)


def donor_lines(db, wanted=None, states=('parted_out',), copy_ids=None):
    """The lines live copies in one of `states` can give from: live, checked, required set lines with `have` above 0, ordered by copy and
    line. `wanted` narrows them to an iterable of `(item_id, color_id)` pairs, `copy_ids` to those copies; None means all. The only place that works out `have`,
    what a donor line still has: use it rather than repeating the arithmetic."""
    states = list(states)
    rows = db.execute(f'''SELECT p.id AS copy_part_id, p.copy_id, p.item_id, p.color_id,
                                 max(p.quantity - p.missing - p.damaged - {lent_sql('p')}, 0) AS have, c.storage_id
                          FROM copy_part p JOIN copy c ON c.id=p.copy_id
                          WHERE p.retired_at IS NULL AND p.is_spare=0 AND p.copy_figure_id IS NULL AND p.checked=1
                          AND c.archived_at IS NULL
                          AND (c.build_state IN (SELECT value FROM json_each(?)){' OR c.build_state IS NULL' if None in states else ''})
                          {'' if copy_ids is None else 'AND c.id IN (SELECT value FROM json_each(?))'}
                          ORDER BY c.id, p.id''', (json.dumps(states), *([] if copy_ids is None else [json.dumps(sorted(copy_ids))])))
    pairs = None if wanted is None else {tuple(pair) for pair in wanted}
    return [dict(r) for r in rows if r['have'] > 0 and (pairs is None or (r['item_id'], r['color_id']) in pairs)]


def available(db, copy_id):
    """The pieces a Keep as donor offers from this copy, whatever its stored build state is now. One query, the same arithmetic as
    donor_lines (checked lines only, spares and figures left out, damaged and lent pieces taken off)."""
    return sum(r['have'] for r in donor_lines(db, copy_ids=[copy_id], states=ANY_STATE))


def donor_counts(lines, wants):
    """`{copy_id: pieces}` the donor `lines` cover of `wants`, a list of `(copy_id, item_id, color_id, to_order)` served in list order.
    A piece is counted once over the whole list, and no copy counts its own lines."""
    by_part = defaultdict(list)
    for line in lines:
        by_part[line['item_id'], line['color_id']].append(line)
    left = {line['copy_part_id']: line['have'] for line in lines}
    counts = Counter()
    for copy_id, item_id, color_id, to_order in wants:
        for line in by_part.get((item_id, color_id), ()):
            if line['copy_id'] == copy_id:
                continue
            step = min(to_order, left[line['copy_part_id']])
            left[line['copy_part_id']] -= step
            to_order -= step
            counts[copy_id] += step
    return {copy_id: pieces for copy_id, pieces in counts.items() if pieces}


def in_donors(db, wants):
    """`donor_counts` over the donor lines of the store. A wanter that is parted out counts nothing. Two queries at most."""
    if not wants:
        return {}
    parted = {r[0] for r in db.execute('''SELECT id FROM copy WHERE build_state='parted_out' AND id IN (SELECT value FROM json_each(?))''',
                                       (json.dumps(sorted({w[0] for w in wants})),))}
    wants = [w for w in wants if w[0] not in parted]
    return donor_counts(donor_lines(db, wanted={(w[1], w[2]) for w in wants}), wants) if wants else {}


# ---------- lend ----------

def _line(db, copy_part_id):
    return db.execute('SELECT id,copy_id,item_id,color_id FROM main.copy_part WHERE id=? AND retired_at IS NULL', (copy_part_id,)).fetchone()


def _target_gap(db, donor, target, amount):
    """The gap of the borrowing line, when it is one of the donor line's part and colour that needs at least `amount`; else StaleMatch."""
    from . import workbench
    found = [g for g in workbench.gaps(db, only=({target['copy_id']}, set())) if g['target'] == 'part' and g['target_id'] == target['id']] if target else []
    if not found or (found[0]['item_id'], found[0]['color_id']) != (donor['item_id'], donor['color_id']) or found[0]['need'] < amount:
        raise StaleMatch('Missing count changed · review the part again')
    return found[0]


def _lend_rows(db, tracker, copy_part_id, amount, *, to_copy_part_id=None, to_loose=False):
    """Write the rows of one lending and return its id. The caller holds the transaction and writes the receipt."""
    from . import add, stock, workbench
    from ..store4.connect import now
    if (to_copy_part_id is not None) == bool(to_loose):
        raise ValueError('Choose one place to lend to: a copy or loose stock')
    amount = add.quantity(amount)
    line = _line(db, copy_part_id)
    target = _line(db, to_copy_part_id) if to_copy_part_id is not None else None
    if line and target and target['copy_id'] == line['copy_id']:
        raise ValueError('A copy cannot lend parts to itself.')
    if target and db.execute("SELECT 1 FROM main.copy WHERE id=? AND archived_at IS NULL AND build_state='parted_out'", (target['copy_id'],)).fetchone():
        raise ValueError(NO_LEND_TO_DONOR)
    donor = next((r for r in donor_lines(db, copy_ids=[line['copy_id']]) if r['copy_part_id'] == line['id']), None) if line else None
    if donor is None or donor['have'] < amount:
        raise StaleMatch(DONOR_SHORT)
    gap = stock_id = None
    if to_loose:
        # The stock row comes first here: the lending names it. Its own audit event is left out, the receipt is the one event.
        change = stock.add_loose(db, item_id=donor['item_id'], color_id=donor['color_id'], quantity=amount, condition='used', record=False)
        workbench._note_added(tracker, change)
        stock_id = change['id']
    else:
        gap = _target_gap(db, donor, target, amount)
    lending_id = db.execute('INSERT INTO main.copy_lending(copy_part_id,quantity,to_copy_part_id,to_stock_id,lent_at) VALUES(?,?,?,?,?)',
                            (donor['copy_part_id'], amount, target['id'] if target else None, stock_id, now())).lastrowid
    tracker.created('copy_lending', lending_id)
    if gap:
        workbench.reduce_gap(db, tracker, gap, amount)
    return lending_id


def lend_in(db, tracker, copy_part_id, amount, *, to_copy_part_id=None, to_loose=False):
    """Lend `amount` pieces of a donor line to a line of another copy or to loose stock, under one `lend` receipt written by `tracker`.
    Returns `(lending id, event id)`. Too few pieces left, or a gap that changed, raises `StaleMatch` and writes nothing."""
    from .transaction import transaction
    with transaction(db):                                          # a savepoint inside the caller's transaction
        lending_id = _lend_rows(db, tracker, copy_part_id, amount, to_copy_part_id=to_copy_part_id, to_loose=to_loose)
        row = _lendings(db, [lending_id])[lending_id]
        tracker.context(item_id=row['item_id'], color_id=row['color_id'], quantity=row['quantity'], copy_id=row['donor_id'],
                        to_copy_id=row['borrower_id'])
        return lending_id, tracker.write('lend')


def lend(db, copy_part_id, amount, *, to_copy_part_id=None, to_loose=False):
    """`lend_in` as a write of its own: one transaction, one receipt. Returns `dict(lending_id, event_id)`."""
    from . import workbench
    from .transaction import transaction
    with transaction(db):
        lending_id, event_id = lend_in(db, workbench.Tracker(db), copy_part_id, amount, to_copy_part_id=to_copy_part_id, to_loose=to_loose)
        return dict(lending_id=lending_id, event_id=event_id)


# ---------- the open lendings of a copy ----------

def lendings_of(db, copy_id):
    """The open lendings a copy is a side of, as the donor or as the copy the parts went to, oldest first. `to_kind` is 'copy' or 'stock';
    `to_deleted` is 1 when the copy the parts went to is archived."""
    return [dict(r) for r in db.execute('''SELECT l.id,l.copy_part_id,d.item_id,d.color_id,l.quantity,
            CASE WHEN l.to_copy_part_id IS NULL THEN 'stock' ELSE 'copy' END AS to_kind,t.copy_id AS to_copy_id,l.to_copy_part_id,l.to_stock_id,
            c.archived_at IS NOT NULL AS to_deleted,l.lent_at,l.ended_at,l.ended_as
            FROM main.copy_lending l JOIN main.copy_part d ON d.id=l.copy_part_id AND d.retired_at IS NULL
            LEFT JOIN main.copy_part t ON t.id=l.to_copy_part_id AND t.retired_at IS NULL LEFT JOIN main.copy c ON c.id=t.copy_id
            WHERE l.ended_at IS NULL AND (d.copy_id=? OR t.copy_id=?) ORDER BY l.id''', (copy_id, copy_id))]


def lines_ever_lent(db, copy_id):
    """The ids of a copy's live lines that have a lending, open or ended."""
    return [r[0] for r in db.execute('''SELECT DISTINCT p.id FROM main.copy_lending l JOIN main.copy_part p ON p.id=l.copy_part_id
            WHERE p.copy_id=? AND p.retired_at IS NULL ORDER BY p.id''', (copy_id,))]


# ---------- return and not coming back ----------

def _lendings(db, ids):
    """`{lending id: row}` with the donor line's part and copy, and the borrowing line's counts and copy (None for loose stock)."""
    return {r['id']: dict(r) for r in db.execute('''SELECT l.*,d.copy_id AS donor_id,d.item_id,d.color_id,
            t.copy_id AS borrower_id,t.quantity AS line_quantity,t.missing AS line_missing,c.item_id AS set_id,c.archived_at AS borrower_archived
            FROM main.copy_lending l JOIN main.copy_part d ON d.id=l.copy_part_id
            LEFT JOIN main.copy_part t ON t.id=l.to_copy_part_id AND t.retired_at IS NULL LEFT JOIN main.copy c ON c.id=t.copy_id
            WHERE l.id IN (SELECT value FROM json_each(?))''', (json.dumps(ids),))}


class _LooseStock:
    """The usable loose stock of the parts some lendings bring back, read in one query and spent in memory: `take` plans, `taken` holds
    `{stock id: pieces}` to write."""

    def __init__(self, db, rows):
        from . import workbench
        self.order = workbench.take_order
        self.rows, self.have, self.by_part, self.taken = {}, {}, defaultdict(list), Counter()
        items = sorted({r['item_id'] for r in rows})
        if not items:
            return
        for r in db.execute(workbench.NAMED_STOCK + ''' WHERE s.kind='part' AND s.archived_at IS NULL AND s.quantity>0
                            AND s.item_id IN (SELECT value FROM json_each(?)) ORDER BY s.id''', (json.dumps(items),)):
            row = dict(r)
            have = workbench.available(db, row)
            if have:
                self.rows[row['id']], self.have[row['id']] = row, have
                self.by_part[row['item_id'], row['color_id']].append(row['id'])

    def take(self, lending):
        """Plan the pieces of one lending, from the stock row it names first. False, with nothing planned, when there are too few."""
        ids, left = self.by_part[lending['item_id'], lending['color_id']], lending['quantity']
        if sum(self.have[i] for i in ids) < left:
            return False
        while left:
            usable = [i for i in ids if self.have[i]]
            chosen = min(usable, key=lambda i: (i != lending['to_stock_id'], self.order(self.rows[i], self.have[i], left)))
            step = min(left, self.have[chosen])
            self.have[chosen] -= step
            self.taken[chosen] += step
            left -= step
        return True


def _plan_returns(db, rows):
    """What returning these open lendings does: `(ended rows, {line id: pieces to mark missing}, {stock id: pieces to take}, refused)`.
    `refused` lists `(row, reason)`, the reason None for a line with no room (its sentence names the set)."""
    lent = open_by_line(db, [r['borrower_id'] for r in rows if r['borrower_id'] and not r['borrower_archived']])
    loose = _LooseStock(db, [r for r in rows if r['to_copy_part_id'] is None])
    ended, raised, refused = [], Counter(), []
    for r in rows:
        line = r['to_copy_part_id']
        if line is None:
            if not loose.take(r):
                refused.append((r, NO_STOCK))
                continue
        elif not r['borrower_archived']:                           # the line of a deleted copy is left alone until the copy is restored
            room = (r['line_quantity'] or 0) - (r['line_missing'] or 0) - raised[line] - lent.get(line, 0)
            if room < r['quantity']:
                refused.append((r, None))
                continue
            raised[line] += r['quantity']
        if r['copy_part_id'] in lent:                              # the donor line of this one can be a borrowing line of another
            lent[r['copy_part_id']] -= r['quantity']
        ended.append(r)
    return ended, raised, loose.taken, refused


def _named_refusals(db, refused):
    """`{lending id: reason}` of a plan's refusals, with the names of the sets in one read."""
    from . import collection
    sets = sorted({r['set_id'] for r, reason in refused if reason is None and r['set_id'] is not None})
    names = {d['item_id']: d['name'] for d in collection.decorate(db, [dict(item_id=i) for i in sets])}
    return {r['id']: reason or f"Not returned: {'these parts are' if r['quantity'] > 1 else 'this part is'} no longer in {names.get(r['set_id']) or 'the set'}."
            for r, reason in refused}


def _write_end(db, ended, ended_as, raised, taken):
    """Write a planned end under one receipt: the lendings first, then the lines, the loose stock and the completeness. Returns the event id."""
    from . import workbench
    from ..store4.connect import now
    stamp, ids = now(), [r['id'] for r in ended]
    tracker = workbench.Tracker(db)
    tracker.touch('copy_lending', *ids)
    db.execute('UPDATE main.copy_lending SET ended_at=?,ended_as=? WHERE id IN (SELECT value FROM json_each(?))', (stamp, ended_as, json.dumps(ids)))
    if raised:
        tracker.touch('copy_part', *raised)
        db.executemany('UPDATE main.copy_part SET missing=missing+? WHERE id=? AND retired_at IS NULL', [(n, line) for line, n in raised.items()])
    if taken:
        tracker.touch('stock', *taken)
        db.executemany('UPDATE main.stock SET quantity=quantity-?,updated_at=? WHERE id=?', [(n, stamp, row) for row, n in taken.items()])
    owner, line = ('donor_id', 'copy_part_id') if ended_as == 'not_coming_back' else ('borrower_id', 'to_copy_part_id')
    for copy_id in sorted({r[owner] for r in ended if r[line] in raised}):
        workbench._recompute(db, tracker, copy_id)
    parts = {(r['item_id'], r['color_id']) for r in ended}
    item_id, color_id = parts.pop() if len(parts) == 1 else (None, None)
    tracker.context(item_id=item_id, color_id=color_id, quantity=sum(r['quantity'] for r in ended), lendings=len(ended))
    return tracker.write(ENDED_AS[ended_as])


def end(db, lending_ids, ended_as):
    """End lendings as 'returned' or 'not_coming_back', in one transaction under one receipt.

    Returns `dict(event_id, ended, refused)`: the ids that were ended and `dict(id, reason)` for each one that was not. A return marks
    the borrowing line missing again, or takes the pieces out of loose stock; the row of a deleted copy is not touched
    (`collection.restore` catches up). Not coming back marks the donor's line missing. With nothing ended, `event_id` is None."""
    from .transaction import transaction
    if ended_as not in ENDED_AS:
        raise ValueError('Choose returned or not coming back')
    ids = list(dict.fromkeys(lending_ids))
    if not ids or not all(type(i) is int for i in ids):
        raise ValueError('Choose lendings to end')
    with transaction(db):
        rows = _lendings(db, ids)
        reasons = {i: 'This lending does not exist.' if i not in rows else 'This lending has already ended.'
                   for i in ids if i not in rows or rows[i]['ended_at'] is not None}
        ended, raised, taken = [rows[i] for i in ids if i not in reasons], Counter(), Counter()
        if ended_as == 'returned':
            ended, raised, taken, refused = _plan_returns(db, ended)
            if refused:
                reasons.update(_named_refusals(db, refused))
        else:
            for r in ended:
                raised[r['copy_part_id']] += r['quantity']
        event = _write_end(db, ended, ended_as, raised, taken) if ended else None
        return dict(event_id=event, ended=[r['id'] for r in ended], refused=[dict(id=i, reason=reasons[i]) for i in ids if i in reasons])


def return_all(db, copy_id):
    """Bring back every part this copy has lent, in one `end`. Returns its dict: `refused` names what stays lent. With nothing lent,
    `event_id` is None and both lists are empty."""
    from .transaction import transaction
    with transaction(db):
        ids = [r[0] for r in db.execute('''SELECT l.id FROM main.copy_lending l JOIN main.copy_part p ON p.id=l.copy_part_id AND p.retired_at IS NULL
                                           WHERE p.copy_id=? AND l.ended_at IS NULL ORDER BY l.id''', (copy_id,))]
        return end(db, ids, 'returned') if ids else dict(event_id=None, ended=[], refused=[])


# ---------- part out ----------

def part_out(db, copy_id, mode):
    """Part out a copy in one transaction under one `part_out` receipt. 'keep' only sets its build state: the parts stay with the copy, which
    can lend them. 'dissolve' moves its parts, figures and stand-ins to loose stock and archives the copy.

    Returns `dict(event_id, mode, moved, damaged, never_checked, lendings_moved)`: the pieces moved as usable and as damaged, how many of
    those were never checked (the parts of a whole figure are in none of the three), and the open lendings that now name a stock row.
    A keep also has `available`, the pieces the copy now offers as a donor (`available`). A dissolve also has `figures`, their number,
    0 when it moved none."""
    from . import build_state, collection, workbench
    from .transaction import transaction
    from ..store4.connect import now
    if mode not in MODES:
        raise ValueError('Choose keep or dissolve')
    with transaction(db):
        found = collection.snapshot(db, 'copy', [copy_id])
        if not found or found[0]['archived_at']:
            raise ValueError('Instance is unavailable')
        copy = found[0]
        if copy['completeness'] == 'sealed':
            raise ValueError(build_state.SEALED)
        if mode == 'dissolve' and copy_has_open_lendings(db, copy['id']):      # before the next one: only a parted-out copy lends its parts
            raise ValueError(build_state.LENT)
        if mode == 'keep' and copy['build_state'] == 'parted_out':     # a copy kept as a donor can still be dissolved
            raise ValueError(PARTED_OUT)
        stamp, tracker = now(), workbench.Tracker(db)
        counts = dict(moved=0, damaged=0, never_checked=0, lendings_moved=0)
        if mode == 'dissolve':
            counts = _dissolve(db, tracker, copy, stamp)
        tracker.touch('copy', copy['id'])                          # last in the receipt, so its Undo brings the copy back first
        db.execute("UPDATE main.copy SET build_state='parted_out',updated_at=? WHERE id=?", (stamp, copy['id']))
        if mode == 'dissolve':
            db.execute('UPDATE main.copy SET archived_at=? WHERE id=?', (stamp, copy['id']))
            collection._release_pending(db, [copy])
        else:
            counts['available'] = available(db, copy['id'])        # after the UPDATE: what the kept copy offers now
        tracker.context(item_id=copy['item_id'], color_id=None, quantity=counts['moved'] + counts['damaged'], copy_id=copy['id'], mode=mode)
        return dict(event_id=tracker.write('part_out'), mode=mode, **counts)


def _dissolve(db, tracker, copy, stamp):
    """Move what a copy holds to loose stock. Returns the counts of `part_out`. Unchecked spares, booklet and box stay behind."""
    from . import workbench
    lines = [dict(r) for r in db.execute('''SELECT id,copy_figure_id,item_id,color_id,is_spare,quantity,missing,damaged,checked FROM main.copy_part
                                            WHERE copy_id=? AND retired_at IS NULL AND (is_spare=0 OR checked=1) ORDER BY id''', (copy['id'],))]
    if any(r['color_id'] is None for r in lines):
        raise ValueError(NO_COLOUR)
    figures = db.execute('SELECT * FROM main.copy_figure WHERE copy_id=? AND retired_at IS NULL ORDER BY id', (copy['id'],)).fetchall()
    stand_ins = db.execute('''SELECT s.* FROM main.copy_part_substitute s JOIN main.copy_part p ON p.id=s.copy_part_id
                              WHERE p.copy_id=? AND p.retired_at IS NULL ORDER BY s.id DESC''', (copy['id'],)).fetchall()
    lendings = db.execute('''SELECT l.id,p.item_id,p.color_id FROM main.copy_lending l JOIN main.copy_part p ON p.id=l.to_copy_part_id
                             WHERE p.copy_id=? AND p.retired_at IS NULL AND l.ended_at IS NULL ORDER BY l.id''', (copy['id'],)).fetchall()
    wanted, never_checked, of_figure = Counter(), 0, defaultdict(list)
    for r in lines:
        if r['copy_figure_id'] is not None:
            of_figure[r['copy_figure_id']].append(r)
            continue
        present = max((r['quantity'] or 0) - (r['missing'] or 0), 0)
        hurt = min(r['damaged'] or 0, present)
        for condition, pieces in (('used', present - hurt), ('damaged', hurt)):
            if pieces:
                wanted[r['item_id'], r['color_id'], condition] += pieces
        never_checked += 0 if r['checked'] else present
    for r in lendings:                                             # a lending needs a row to name, also when none of its line is usable now
        wanted[r['item_id'], r['color_id'], 'used'] += 0
    for row in map(dict, stand_ins):                               # first: a stock row made here is one the parts can go onto
        workbench._remove_stand_in(db, tracker, row, row['quantity'])
    stock_ids = _parts_to_loose(db, tracker, copy['storage_id'], wanted, stamp)
    _figures_to_loose(db, tracker, copy['storage_id'], figures, of_figure)
    if lendings:
        tracker.touch('copy_lending', *[r['id'] for r in lendings])
        db.executemany('UPDATE main.copy_lending SET to_copy_part_id=NULL,to_stock_id=? WHERE id=?',
                       [(stock_ids[r['item_id'], r['color_id'], 'used'], r['id']) for r in lendings])
    total = Counter()
    for (_, _, condition), pieces in wanted.items():
        total[condition] += pieces
    whole = sum(max((f['quantity'] or 0) - (f['missing'] or 0), 0) for f in figures)      # as `_figures_to_loose` makes them
    return dict(moved=total['used'], damaged=total['damaged'], never_checked=never_checked, lendings_moved=len(lendings), figures=whole)


def _parts_to_loose(db, tracker, storage_id, wanted, stamp):
    """Add `{(item, colour, condition): pieces}` to loose stock in one storage and no lot, and return `{the same key: stock id}`. The rule is
    the one of `stock.add_loose` (onto the live row with the same merge key, else a new row), in a fixed number of statements."""
    from . import stock
    from ..store4 import origins
    rows = {key: dict(id=uuid4().hex, kind='part', item_id=key[0], color_id=key[1], condition=key[2], lot_id=None, storage_id=storage_id, quantity=pieces)
            for key, pieces in wanted.items()}
    if not rows:
        return {}
    target = dict(stock.plan_edit(db, list(rows.values()), dict(storage_id=storage_id)))      # the live row each one lands on, None for a new row
    onto = [dict(id=target[r['id']], quantity=r['quantity']) for r in rows.values() if target[r['id']] is not None and r['quantity']]
    made = [r for r in rows.values() if target[r['id']] is None]
    if onto:
        tracker.touch('stock', *[r['id'] for r in onto])
        db.execute('''UPDATE main.stock SET quantity=stock.quantity+j.quantity, updated_at=?
                      FROM (SELECT json_extract(value,'$.id') AS id, json_extract(value,'$.quantity') AS quantity FROM json_each(?)) j
                      WHERE stock.id=j.id''', (stamp, json.dumps(onto)))
    if made:
        db.execute('''INSERT INTO main.stock(id,kind,item_id,color_id,quantity,condition,storage_id,created_at,updated_at,added_via)
                      SELECT json_extract(value,'$.id'),'part',json_extract(value,'$.item_id'),json_extract(value,'$.color_id'),
                             json_extract(value,'$.quantity'),json_extract(value,'$.condition'),json_extract(value,'$.storage_id'),?,?,? FROM json_each(?)''',
                   (stamp, stamp, origins.current(), json.dumps(made)))
        for r in made:
            tracker.created('stock', r['id'])
    return {key: target[r['id']] or r['id'] for key, r in rows.items()}


def _figures_to_loose(db, tracker, storage_id, figures, of_figure):
    """Make a loose minifigure of every figure that is present, with the part lines (`of_figure`) it has in the copy. One stock row per figure:
    a line's counts cover all its figures, and a loose row with one defect gives none of its figures. The marks go to the first ones."""
    from . import collection, stock, workbench
    made, parts = {}, []
    for figure in figures:
        count, gone = figure['quantity'] or 0, figure['missing'] or 0
        shares = []
        for p in of_figure[figure['id']] if count else ():
            each = (p['quantity'] or 0) // count
            if each:                                               # a whole missing figure accounts for its own missing parts
                shares.append(dict(line=p, each=each, missing=max((p['missing'] or 0) - gone * each, 0), damaged=p['damaged'] or 0))
        for _ in range(count - gone):
            change = stock.add_loose(db, item_id=figure['item_id'], quantity=1, condition='used', storage_id=storage_id, record=False)
            workbench._note_added(tracker, change)
            made[change['id']] = figure
            for s in shares:
                missing = min(s['each'], s['missing'])
                damaged = min(s['each'] - missing, s['damaged'])
                s['missing'] -= missing
                s['damaged'] -= damaged
                parts.append(dict(stock_id=change['id'], item_id=s['line']['item_id'], color_id=s['line']['color_id'], is_spare=s['line']['is_spare'],
                                  quantity=s['each'], missing=missing, damaged=damaged, checked=s['line']['checked']))
    if not made:
        return
    # `add_loose` gives a figure the part list of today: the copy's own lines, and the list they came from, take its place.
    ids = json.dumps(list(made))
    listed = [c for c in ('inventory_source', 'inventory_version', 'fetched_inventory_id', 'inventory_digest') if c in collection.columns(db, 'stock')]
    if listed:
        db.executemany('UPDATE main.stock SET ' + ','.join(f'{c}=?' for c in listed) + ' WHERE id=?',
                       [(*[figure[c] for c in listed], stock_id) for stock_id, figure in made.items()])
    db.execute('DELETE FROM main.stock_part WHERE retired_at IS NULL AND stock_id IN (SELECT value FROM json_each(?))', (ids,))
    names = ('stock_id', 'item_id', 'color_id', 'is_spare', 'quantity', 'missing', 'damaged', 'checked')
    db.execute(f"INSERT INTO main.stock_part({','.join(names)}) SELECT " + ','.join(f"json_extract(value,'$.{n}')" for n in names) + ' FROM json_each(?)',
               (json.dumps(parts),))
    for r in db.execute('SELECT id FROM main.stock_part WHERE retired_at IS NULL AND stock_id IN (SELECT value FROM json_each(?)) ORDER BY id', (ids,)).fetchall():
        tracker.created('stock_part', r['id'])


# ---------- undo ----------

def _receipt_ids(tables, table):
    return json.dumps([r['id'] for t in tables if t['table'] == table for r in t['rows']])


def refuse_undo(db, field, tables):
    """The refusals of an Undo that lending and parting out add; `tables` is the receipt's `new_value`. A lend is not undone while its lending
    is ended. A return or a not coming back is not undone when the donor cannot lend the parts again. A
    return from a deleted copy is not undone once that copy is back: its line was marked missing when it came back."""
    if field == 'part_out':
        _refuse_part_out(db, tables)
        return
    ids = _receipt_ids(tables, 'copy_lending')
    if field in ('lend', 'found') and _any_ended(db, ids):
        raise ValueError(RETURN_FIRST)
    if field in ENDED_AS.values():
        _refuse_reopen(db, field, ids, _receipt_ids(tables, 'copy_part'))


def _any_ended(db, ids):
    return db.execute('SELECT 1 FROM main.copy_lending WHERE ended_at IS NOT NULL AND id IN (SELECT value FROM json_each(?)) LIMIT 1', (ids,)).fetchone() is not None


def _refuse_part_out(db, tables):
    """A part out is not undone while a lending it moved is ended, or while the copy it kept has lent parts."""
    from . import build_state
    if _any_ended(db, _receipt_ids(tables, 'copy_lending')):
        raise ValueError(RETURN_FIRST)
    if any(copy_has_open_lendings(db, i) for i in json.loads(_receipt_ids(tables, 'copy'))):
        raise ValueError(build_state.LENT)


def _refuse_reopen(db, field, ids, lines):
    """Undo of a return or of a not coming back opens the lendings again: the donor must still be a copy that can lend these parts."""
    from . import build_state, collection
    marked = set(json.loads(lines))
    for r in db.execute(f'''SELECT d.id,d.quantity,d.missing,c.archived_at,c.completeness,c.build_state,sum(l.quantity) AS returned,{lent_sql('d')} AS lent
                            FROM main.copy_lending l JOIN main.copy_part d ON d.id=l.copy_part_id AND d.retired_at IS NULL
                            JOIN main.copy c ON c.id=d.copy_id
                            WHERE l.id IN (SELECT value FROM json_each(?)) GROUP BY d.id ORDER BY d.id''', (ids,)).fetchall():
        if r['archived_at'] is not None:
            raise ValueError(DONOR_DELETED)
        if r['completeness'] == 'sealed':
            raise ValueError(build_state.SEALED)
        if r['build_state'] != 'parted_out':
            raise ValueError(DONOR_CHANGED)
        # A donor line this return marked missing too gets those pieces back in the same Undo: the store checks that one.
        if r['id'] not in marked and r['quantity'] - r['missing'] - r['lent'] < r['returned']:
            raise ValueError(DONOR_SHORT)
    if field == 'return' and db.execute('''SELECT 1 FROM main.copy_lending l JOIN main.copy_part p ON p.id=l.to_copy_part_id AND p.retired_at IS NULL
                     JOIN main.copy c ON c.id=p.copy_id AND c.archived_at IS NULL WHERE l.id IN (SELECT value FROM json_each(?))
                     AND p.id NOT IN (SELECT value FROM json_each(?)) LIMIT 1''', (ids, lines)).fetchone():
        raise ValueError(collection.UNDO_CHANGED)


def refuse_dissolved(db, event):
    """Refuse the Undo of any event that made a copy which was dissolved since, or wrote its lines, figures, stand-ins, lendings or a check of
    it: its parts are in loose stock, where the old rows would count them twice, and the Undo of an Add, import or sync would leave them.
    `undo_event` asks this for every kind of event; the part out itself is left to `refuse_undo`."""
    kind, field = event['entity_kind'], event['field']
    if (kind, field) == ('workbench', 'part_out'):
        return
    copies, lines = set(), set()
    if kind == 'part_check' or (kind, field) == ('copy', 'part_list_switch'):
        copies.add(str(event['entity_id']).partition(':fig:')[0])
    for text in (event['old_value'], event['new_value']):            # both sides: a stand-in given back is in the old one only
        try:
            tables = json.loads(text) if text else []
        except ValueError:                                         # an event of another shape holds no rows
            continue
        if kind in ('add', 'import', 'sync') and isinstance(tables, dict):      # one receipt; `copies` are the ids of the copies it made
            made = tables.get('copies')
            copies.update(i for i in (made if isinstance(made, list) else ()) if isinstance(i, str))
        for table in tables if isinstance(tables, list) else ():
            if not isinstance(table, dict):
                continue
            for row in (r for r in table.get('rows') or () if isinstance(r, dict)):
                if table.get('table') in ('copy_part', 'copy_figure'):
                    copies.add(row.get('copy_id'))
                elif table.get('table') in ('copy_part_substitute', 'copy_lending'):
                    lines.update((row.get('copy_part_id'), row.get('to_copy_part_id')))
    if lines:
        copies |= {r[0] for r in db.execute('SELECT copy_id FROM main.copy_part WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(list(lines)),))}
    if any_dissolved(db, copies):
        raise ValueError(DISSOLVED)


def any_dissolved(db, copy_ids):
    """Whether one of these copies was dissolved and that part out was not undone: its parts are in loose stock."""
    from . import undo as undoing
    if not copy_ids:
        return False
    # `Tracker.write` puts the context last.
    return db.execute(f'''SELECT 1 FROM main.event e WHERE e.entity_kind='workbench' AND e.field='part_out' AND NOT {undoing.undone_sql('e')}
                          AND json_extract(e.new_value,'$[#-1].rows[0].mode')='dissolve'
                          AND json_extract(e.new_value,'$[#-1].rows[0].copy_id') IN (SELECT value FROM json_each(?)) LIMIT 1''', (json.dumps(list(copy_ids)),)).fetchone() is not None


def undo_part_out(db, event, via, actor):
    """Put every row of a part out back (after `refuse_undo`). The part lines of the loose figures it made have no archived state: they are
    deleted here, and the collection's undoer does the rest."""
    from . import collection
    pairs = list(zip(json.loads(event['old_value']), json.loads(event['new_value'])))
    made = [r for old, new in pairs if new['table'] == 'stock_part' and not old['rows'] for r in new['rows']]
    if made and collection.snapshot(db, 'stock_part', [r['id'] for r in made]) != made:
        raise ValueError(collection.UNDO_CHANGED)
    rest = [(old, new) for old, new in pairs if new['table'] != 'stock_part' or old['rows']]
    result = collection._undo_collection(db, dict(event, old_value=json.dumps([old for old, _ in rest]), new_value=json.dumps([new for _, new in rest])), via, actor)
    if made:
        try:
            db.executemany('DELETE FROM main.stock_part WHERE id=?', [(r['id'],) for r in made])
        except sqlite3.IntegrityError:                              # something names one of these lines since
            raise ValueError(collection.UNDO_CHANGED) from None
    return result
