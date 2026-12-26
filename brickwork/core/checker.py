"""Set Inspector sessions and answers on the collection store.

A session is a `part_check` row per copy (and one per figure line inside the copy): its order and answers are kept by token, and a
token is a line's own id, which an in-place part-list switch keeps: `p:<copy_part.id>` for a required or spare part line and
`f:<copy_figure.id>` for a whole figure line. Only live lines (`retired_at IS NULL`) are in a check. The set sequence is the required
parts, then the whole figures, then an optional spare pass the user opts into at the end; a figure's own parts (its `copy_part` rows,
`copy_figure_id` set) are checked in a separate session inside the copy.

Every answer is ONE event `(part_check, <copy id>[:fig:<line id>], save)` holding the old and new state of what it touched (the
session row, the lines, the "Set is checked" flag, the copy's derived completeness) and the client's `operation` id, so a retried
request returns the first answer's result. Undo is the registered undoer of that event (`core.undo`): it refuses when the touched rows
changed since, restores them and writes `event_undo`. Check sessions restart at 4.0: the 3.3 `checker:*` settings were not migrated.
"""
from collections import defaultdict
from contextvars import ContextVar
import json
import re
import sqlite3
import uuid

from ..store4 import copies as store_copies
from ..store4.audit import value_text
from ..store4.connect import now
from . import collection, errors, lending, part_groups
from . import undo as undoing
from .admin import OPERATION_KEY, audit, origin
from .completeness import derived_state, shown
from .transaction import transaction

CHECKED_FLAG = store_copies.CHECKED_FLAG
ORDERS = ('inventory', 'largest', 'colour', 'group', 'section')
SESSION_COLUMNS = ('session_id', 'order_mode', 'spares', 'session_json', 'finished', 'started_at', 'updated_at')
_REQUEST = ContextVar('checker_request_operation', default=None)       # the client's operation id while an Undo runs, for its receipt


def entity_id(copy_id, figure=None):
    """The event entity id of a session: the copy, or one figure line inside it."""
    return copy_id + (':fig:' + str(figure) if figure else '')


def _figure_of(entity):
    copy_id, _, figure = entity.partition(':fig:')
    return copy_id, int(figure) if figure else None


# ---------- ordering ----------

def sorter(mode, position, moved=None):
    """Sort key of the rows of one kind for an order mode. Largest first is the physical size from the catalogue name and category
    (`part_size.volume`; the item's `size_key` is the sorted dimensions of the same name and cannot tell a plate from a brick), then
    the larger count, then colour, item number and sequence position. Category group uses the fixed
    `part_groups.GROUPS` order with that same size key within each group; figures come first in their sequence.
    `moved` is the person's category moves (`part_groups.overrides`). Unknown modes use sequence position."""
    if mode == 'group':
        largest = sorter('largest', position)
        groups = list(part_groups.GROUPS)
        return lambda r: ((0, position[r['token']]) if r.get('kind') == 'figure' else
                          (1 + groups.index(part_groups.group_of(r.get('category'), overrides=moved)), *largest(r)))
    if mode == 'largest':
        from .part_size import volume
        return lambda r: (-volume(r.get('name') or '', r.get('category') or ''), -(r['quantity'] or 0),
                          (r.get('color_name') or '').casefold(), r.get('item_no') or '', position[r['token']])
    if mode == 'colour':
        return lambda r: (r.get('color_name') or 'Unknown colour', r.get('item_no') or '', position[r['token']])
    return lambda r: position[r['token']]


def base_token(token):
    """The line token of a step token: `p:7@main` is the line `p:7`; a line or figure token is its own base."""
    return token.partition('@')[0]


def _sectioned(s):
    return bool(s and s.get('sections'))


def _kinds(s, by_token):
    """The kind of every step token of a check. `by_token` maps a line token to its row. A section session walks section tokens (kind
    `part`), the figure lines and the spare lines; any other session walks the lines themselves."""
    if not _sectioned(s):
        return {t: r['kind'] for t, r in by_token.items()}
    kinds = {t: 'part' for t in s['sections'] if base_token(t) in by_token and by_token[base_token(t)]['kind'] == 'part'}
    split = {base_token(t) for t in kinds}
    kinds.update({t: r['kind'] for t, r in by_token.items() if r['kind'] != 'part' or t not in split})     # a line added after the start has no section: it is its own step
    return kinds


def _steps(s, inventory):
    """`(token, missing)` of every step that must be answered before the set counts as checked (spares never)."""
    if _sectioned(s):
        lines = {r['token'] for r in inventory if r['kind'] == 'part'}
        steps = [(t, v['missing'] or 0) for t, v in s['sections'].items() if base_token(t) in lines]
        split = {base_token(t) for t, _ in steps}
        return steps + [(r['token'], r['missing'] or 0) for r in inventory if r['kind'] == 'figure' or (r['kind'] == 'part' and r['token'] not in split)]
    return [(r['token'], r['missing'] or 0) for r in inventory if r['kind'] != 'spare']


def _required(s, rows):
    """The tokens that must be answered: section tokens and figure tokens in a section session, else the non-spare line tokens."""
    return [t for t, _ in _steps(s, rows)]


def _found_in_full(s, inventory):
    found = recovered(inventory)
    if _sectioned(s):
        found |= {t for t, v in s['sections'].items() if not v['missing']}
    return found


def recovered(inventory):
    """The tokens of the rows that count a known quantity and have none missing: a miss that was found in full."""
    return {r['token'] for r in inventory if r.get('quantity') is not None and r.get('missing') == 0}


def normalise(s, kinds, found_in_full=()):
    """Read model of a stored session against the current sequence.

    Tokens that are no longer part of the sequence (a line a switch retired, or spare rows before the spare question was answered
    "Yes") are dropped from the visible order without error, and the cursor keeps pointing at the same remaining step. A required line the
    session has not met (a switch to another part list added it, design 4.4) joins the end of the walk, so the check can still answer it and
    finish. Nothing stored is rewritten here; the next save persists the changed form and its receipt keeps the raw old value.
    `found_in_full` names the tokens whose missing count is 0 now (`recovered()`): Found 1 on the copy page, Take and an order receipt lower the count
    without touching the session, and such a part must not stay in Missing so far with 0 missing (#383)."""
    if not s:
        return s
    if s.get('sort') not in ORDERS:
        s['sort'] = 'inventory'
    keep_spares = s['spares'] == 'yes'

    def visible(token):
        return token in kinds and (kinds[token] != 'spare' or keep_spares)
    dropped = sum(not visible(t) for t in s['order'][:s['cursor']])
    s['order'] = [t for t in s['order'] if visible(t)]
    s['cursor'] = max(0, min(len(s['order']), s['cursor'] - dropped))
    known = set(s['order'])
    if not s.get('scope'):                                              # a missing-only or skipped-only walk is a chosen subset: nothing joins it
        s['order'] += [t for t, kind in kinds.items() if kind != 'spare' and t not in known]
    s['answers'] = {t: a for t, a in s['answers'].items() if visible(t)}
    s['misses'] = [t for t in s['misses'] if visible(t) and t not in found_in_full]   # a part found in full leaves Missing so far, whoever lowered its count (#383)
    return s


# ---------- the copy, the flag, the rows ----------

def copy(db, copy_id):
    row = db.execute('SELECT * FROM main.copy WHERE id=? AND archived_at IS NULL', (copy_id,)).fetchone()
    if not row:
        raise ValueError('This copy is no longer available')
    return dict(row)


def checked_flag(db, create=False):
    """The id of the status flag "Set is checked" (live), or None; with `create` it is made as a system flag and the creation is audited."""
    return status_flag(db, CHECKED_FLAG, create)


SWITCH_FLAGS = (CHECKED_FLAG, 'Box present', 'Instructions present')      # #1607: the copy page's row of three switches


def status_flag(db, name, create=False):
    """The id of the live status flag `name`, or None; with `create` it is made as a system flag and the creation is audited.
    The other names in `SWITCH_FLAGS` match case-insensitively (`collection.system_flag_rows`) and raise if more than one live flag matches."""
    if name in SWITCH_FLAGS and name != CHECKED_FLAG:
        found = collection.system_flag_rows(db, name)
        if len(found) > 1:
            raise ValueError(f'Two status flags are called {name} · keep one')
        if found:
            return found[0][0]
    else:
        row = db.execute("SELECT id FROM main.flag WHERE archived_at IS NULL AND kind='status' AND name=? ORDER BY id LIMIT 1", (name,)).fetchone()
        if row:
            return row[0]
    if not create:
        return None
    flag = dict(id=uuid.uuid4().hex, name=name, kind='status', shown_on_grid=1, system=1, created_at=now())
    db.execute('INSERT INTO main.flag(id,name,kind,shown_on_grid,system,created_at) VALUES(:id,:name,:kind,:shown_on_grid,:system,:created_at)', flag)
    audit(db, 'flag:' + flag['id'], 'record', None, flag)
    return flag['id']


def checked(db, copy_id):
    """Whether the copy has the flag "Set is checked"; flag-only on purpose (the API shows `checked` and `checked_by` apart)."""
    return db.execute(f'SELECT {store_copies.checked_flag_on("?")}', (copy_id,)).fetchone()[0] == 1


def _tidy(text):
    return (text or '').replace('LEGO', '').strip()


_PARTS = '''SELECT p.id,p.item_id,p.color_id,p.is_spare,p.quantity,p.missing,p.damaged,p.checked,i.name,i.category_name AS category,c.name AS color_name
            FROM main.copy_part p JOIN main.item i ON i.id=p.item_id LEFT JOIN main.color c ON c.id=p.color_id
            WHERE p.copy_id=? AND p.retired_at IS NULL AND '''
_FIGURES = '''SELECT f.id,f.item_id,NULL AS color_id,0 AS is_spare,f.quantity,f.missing,0 AS damaged,0 AS checked,i.name,i.category_name AS category,NULL AS color_name
              FROM main.copy_figure f JOIN main.item i ON i.id=f.item_id WHERE f.copy_id=? AND f.retired_at IS NULL ORDER BY f.id'''


def _all_lent(quantity, lent):
    """Whether every piece of a line is lent (#1822): such a line is no step of a check."""
    return lent > 0 and quantity is not None and lent >= quantity


def _lent_in_full(db, copy_id, inventory, figure=None):
    """The pieces of the required part lines that are lent completely, so not in `inventory` (the rows of the check): the screen's total counts them (#1822)."""
    lent = lending.open_by_line(db, [copy_id])
    if not lent:
        return 0
    asked = {r['id'] for r in inventory if r['kind'] == 'part'}
    return sum(lent.get(r[0], 0) for r in db.execute(
        'SELECT id FROM main.copy_part WHERE copy_id=? AND copy_figure_id IS ? AND is_spare=0 AND retired_at IS NULL', (copy_id, figure)) if r[0] not in asked)


def _lent_lines(db, copy_id):
    """What this copy has lent, for the words of the check (#1824): one row per part line and destination, with the part's name, colour and picture,
    `token` (the part line), `quantity` (the lent pieces), `to` (the set's name, "loose stock" or "a deleted copy") and `to_copy` ("Copy 1", or None).
    Display only: the counts of the check come from `rows()` and `_lent_in_full()`."""
    lent = [r for r in lending.lendings_of(db, copy_id) if r['to_copy_id'] != copy_id]          # the other side is what this copy borrowed
    if not lent:
        return []
    ids = sorted({r['to_copy_id'] for r in lent if r['to_copy_id'] and not r['to_deleted']})
    sets, labels, names = {}, {}, {}
    if ids:
        sets = {r['id']: r['item_id'] for r in db.execute('SELECT id,item_id FROM main.copy WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(ids),))}
        labels = collection.copy_labels(db, ids)
        names = {d['item_id']: _tidy(d['name']) or d['number_text'] for d in collection.decorate(db, [dict(item_id=i) for i in sorted(set(sets.values()))])}
    lines = {}
    for r in lent:
        to, to_copy = 'another copy', None
        if r['to_kind'] == 'stock':
            to = 'loose stock'
        elif r['to_deleted']:
            to = 'a deleted copy'
        elif r['to_copy_id'] in sets:
            to = names.get(sets[r['to_copy_id']]) or to
            to_copy = (labels.get(r['to_copy_id']) or '').replace('Set ', 'Copy ', 1) or None
        line = lines.setdefault((r['copy_part_id'], to, to_copy), dict(token='p:' + str(r['copy_part_id']), kind='part', item_id=r['item_id'],
                                                                       color_id=r['color_id'], quantity=0, to=to, to_copy=to_copy))
        line['quantity'] += r['quantity']
    result = list(lines.values())
    _decorated(db, result, True)
    return result


def _sequence(db, copy_id, figure, tokens):
    """Single place for the live lines of a check with token, kind, figure part counts and category, use it rather than writing a copy."""
    result = []
    lent = lending.open_by_line(db, [copy_id])
    if figure:
        sources = [('part', _PARTS + 'p.copy_figure_id=? AND p.is_spare=0 ORDER BY p.id', (copy_id, figure))]
        components = {}
    else:
        sources = [('part', _PARTS + 'p.copy_figure_id IS NULL ORDER BY p.id', (copy_id,)), ('figure', _FIGURES, (copy_id,))]
        components = {r[0]: (r[1], r[2] or 0) for r in db.execute(
            '''SELECT copy_figure_id,count(*),sum(missing) FROM main.copy_part WHERE copy_id=? AND copy_figure_id IS NOT NULL
               AND retired_at IS NULL AND is_spare=0 GROUP BY copy_figure_id''', (copy_id,))}
    for table, sql, params in sources:
        for raw in db.execute(sql, params):
            r = dict(raw)
            r['token'] = ('p:' if table == 'part' else 'f:') + str(r['id'])
            if tokens is not None and r['token'] not in tokens:
                continue
            away = lent.get(r['id'], 0) if table == 'part' else 0
            if _all_lent(r['quantity'], away):
                continue
            if away and r['quantity'] is not None:                 # #1822: the check asks only for the pieces that are not lent
                r['quantity'] -= away
                r['lent'] = away
            r['kind'] = 'spare' if r['is_spare'] else table
            if table == 'figure':
                r['parts_lines'], r['parts_missing'] = components.get(r['id'], (0, 0))
            result.append(r)
    names = collection._names(db, [r['item_id'] for r in result])
    for r in result:
        r['category'] = (names.get(r['item_id'], {}).get('category_name') or '').strip() or None
    return result


def _decorated(db, result, images):
    """Single place for the names, colours and pictures of the sequence rows, use it rather than writing a copy."""
    for r, d in zip(result, collection.decorate(db, result)):
        kind = r['kind']
        r.update(d)
        r['kind'] = kind                                           # the row's role in the check, not the item's kind
        r['name'] = _tidy(d['name']) or d['item_no']
        r['color_name'] = d.get('color_name') or 'Unknown colour'
        r['rgb'] = '#' + d['rgb'] if d.get('rgb') else None
        if not r['rgb']:
            r['ink'] = None
        if not images:
            r.pop('image', None)


def _plain_labels(db, result):
    """Single place for the light read of names and item numbers (no pictures), use it rather than writing a copy."""
    # Match the decorated sort keys without looking up pictures.
    from . import items
    labels = items.labels(db, [(r['item_id'], r['color_id']) for r in result])
    for r in result:
        label = labels.get((r['item_id'], r['color_id']))
        r['item_no'] = (label.number if label else None) or ''
        r['name'] = _tidy(r['name'] or (label.name if label else '')) or r['item_no']
        r['color_name'] = r['color_name'] or 'Unknown colour'


def _orders(db, result):
    """Single place for the group and largest ranks of the sequence rows, use it rather than writing a copy."""
    # Server-computed positions keep optimistic offline spare ordering identical.
    position = {r['token']: i for i, r in enumerate(result)}
    for mode in ('group', 'largest'):
        for rank, r in enumerate(sorted(result, key=sorter(mode, position, part_groups.overrides(db)))):
            r[mode + '_order'] = rank


def rows(db, copy_id, images=True, tokens=None, decorate=True, figure=None):
    """The sequence of a check: the required parts, the whole figures and the spare lines of a copy, all live.

    With `figure` (a `copy_figure` id) the rows are exactly that figure's required (non-spare) component lines. `decorate=False` is the
    write path's light read (names and item numbers for ordering, no picture lookups); `images=False` leaves the pictures out of
    the decorated rows. Each row: `token`, `kind` (`part`, `figure`, `spare`), `id`, `item_id`, `color_id`, `quantity`, `missing`,
    `damaged`, `checked` (a figure line has no `damaged` or `checked`: its `missing` is the answer). A line lent in part has `lent`, and
    its `quantity` is the rest; a line lent completely is not in the rows (#1822)."""
    # New branches go into the helpers, not back into this body.
    result = _sequence(db, copy_id, figure, tokens)
    if decorate and result:
        _decorated(db, result, images)
    if not decorate and result:
        _plain_labels(db, result)
    if decorate and tokens is None:
        _orders(db, result)
    return result


def _copy_item_id(db, copy_id):
    row = db.execute('SELECT item_id FROM main.copy WHERE id=?', (copy_id,)).fetchone()
    return row[0] if row else None


def section_rows(db, copy_id, model_id):
    """Group a copy's live checker rows by 3D model section, or None when the model has no sub-models or is not the copy's set's.

    A line used in several sections is one row per section with that section's `quantity`; its `missing`, `damaged` and `checked` stay the
    line's own (slice 3 gives each section its own answer, #1463)."""
    from . import models3d
    model = models3d.get(db, model_id, include_own=True)
    if model is None or model['item_id'] != _copy_item_id(db, copy_id):
        return None                                      # a model of another set never splits this copy
    sections = models3d.section_counts(db, model_id)
    if not sections:
        return None                                      # no sections, or nothing of the model could be tied: no split is made up
    pools = [dict(s['lines']) for s in sections]
    buckets = [[] for _ in sections]
    not_in_model, figures, spares = [], [], []
    for r in rows(db, copy_id, images=False):
        kind = r['kind']
        if kind == 'figure':
            figures.append(dict(r))
        elif kind == 'spare':
            spares.append(dict(r))
        elif kind == 'part':
            key = (r['item_id'], r['color_id'])
            q = r['quantity'] or 0
            remaining = q
            for pool, bucket in zip(pools, buckets):
                if remaining == 0:
                    break
                take = min(remaining, pool.get(key, 0))
                if take > 0:
                    pool[key] -= take
                    remaining -= take
                    bucket.append(dict(r, quantity=take))
            # Model counts above inventory are cut (unused in the pool); remaining or zero-quantity lines appear in Not in the model.
            if remaining > 0 or q == 0:
                not_in_model.append(dict(r, quantity=remaining))
    groups = [{'section': s['section'], 'rows': b} for s, b in zip(sections, buckets) if b]
    if not_in_model:
        groups.append({'section': None, 'label': 'Not in the model', 'rows': not_in_model})
    if figures:
        groups.append({'section': None, 'label': 'Figures', 'rows': figures})
    if spares:
        groups.append({'section': None, 'label': 'Spares', 'rows': spares})
    return groups


def _describe(c, decorated, ordinal, set_checked):
    """Single place for the copy header fields of a set (label, name, set number, picture, flag), use it rather than writing a copy."""
    c['label'] = 'Set ' + str(ordinal)
    c['name'] = _tidy(decorated['name']) or decorated['number_text']
    c['set_no'] = decorated['number_text'] or ''
    c['item_type'] = 'S'
    c['image'] = decorated['image']
    c['set_checked'] = set_checked
    return c


def header(db, copy_id):
    c = copy(db, copy_id)
    c['completeness'] = shown(db, [copy_id])[copy_id]                                   # #1821: for the screen only, receipts keep the stored value
    base = collection.decorate(db, [dict(item_id=c['item_id'])])[0]
    siblings = [r[0] for r in db.execute('SELECT id FROM main.copy WHERE item_id=? AND archived_at IS NULL ORDER BY created_at,id', (c['item_id'],))]
    c['copy_no'], c['copy_count'] = siblings.index(copy_id) + 1, len(siblings)          # "Copy 2 of 2" on the Set Inspector's header
    place = db.execute('SELECT name FROM main.place WHERE id=?', (c['place_id'],)).fetchone() if c.get('place_id') else None
    c['place'] = place[0] if place else None
    return _describe(c, base, c['copy_no'], checked(db, copy_id))


# ---------- the session ----------

def _session_row(db, copy_id, figure=None):
    return db.execute('SELECT * FROM main.part_check WHERE copy_id=? AND figure_key=?', (copy_id, figure or 0)).fetchone()


def _model(row):
    """The client's session from a `part_check` row."""
    if row is None:
        return None
    body = json.loads(row['session_json'])
    sort = body.get('sort')
    if sort not in ORDERS:
        sort = row['order_mode']
    if sort not in ORDERS:
        sort = 'inventory'
    result = dict(id=row['session_id'], order=body['order'], cursor=body['cursor'], answers=body['answers'], misses=body['misses'], undo=body['undo'],
                  finished=bool(row['finished']), sort=sort, spares=row['spares'],
                  scope=body.get('scope'), members=body.get('members'), model=body.get('model'), sections=body.get('sections'))
    if 'need' in body:
        result['need'] = body['need']                                # #1682: missing-only step targets
    if 'before' in body:
        result['before'] = body['before']                            # #1682: pieces already found before the missing-only run
    if 'gap' in body:
        result['gap'] = body['gap']                                  # #1682: missing each plain step contributes now
    return result


def _resize_section(s, token, q):
    """Give a section step another quantity: its missing and damaged pieces stay within it, and so does its share of a missing-only run (#1822)."""
    section = s['sections'][token]
    section['q'] = q
    section['missing'] = min(section['missing'] or 0, q)
    if 'damaged' in section:
        section['damaged'] = min(section['damaged'] or 0, q - section['missing'])
    if token in (s.get('need') or {}) and token in (s.get('before') or {}):
        s['need'][token] = min(s['need'][token], q)
        s['before'][token] = q - s['need'][token]


def _fit_sections(db, copy_id, s):
    """#1822: the stored sections have the quantities of the start of the check. Where parts of a line were lent or came back since, its sections
    add up to the pieces that are here now, as the quantity of its row in `rows()`. Lent pieces leave the sections in order, found pieces first;
    pieces that came back join the first section. A line that was never lent keeps its sections, and one lent completely is no step."""
    here = {'p:' + str(r[0]): r[1] for r in db.execute(
        f'''SELECT p.id,p.quantity-{lending.lent_sql('p')} FROM main.copy_part p WHERE p.copy_id=? AND p.retired_at IS NULL AND p.quantity IS NOT NULL
            AND EXISTS(SELECT 1 FROM main.copy_lending x WHERE x.copy_part_id=p.id)''', (copy_id,))}
    for line, quantity in here.items():
        mine = [t for t in s['sections'] if base_token(t) == line]
        if not mine or quantity <= 0:
            continue
        excess = sum(s['sections'][t]['q'] for t in mine) - quantity
        if excess < 0:
            _resize_section(s, mine[0], s['sections'][mine[0]]['q'] - excess)
            continue
        for found_only in (True, False):
            for t in mine:
                section = s['sections'][t]
                kept = (section['missing'] or 0) + (section.get('damaged') or 0) if found_only else 0
                take = min(excess, max(0, section['q'] - kept))
                if take:
                    _resize_section(s, t, section['q'] - take)
                    excess -= take
    return s


def session(db, copy_id, figure=None):
    s = _model(_session_row(db, copy_id, figure))
    return _fit_sections(db, copy_id, s) if _sectioned(s) else s


def _with_replaced(db, s):
    """The session as a screen reads it: `replaced` is `finished`, `running` or `empty` (running, without an answer) when its start replaced
    an earlier check, which Undo of that start brings back (#1795). Read from the start's own receipt (the first of `undo`), never stored; absent when the start replaced nothing."""
    row = db.execute("SELECT json_extract(old_value,'$.session.finished'),json_extract(json_extract(old_value,'$.session.session_json'),'$.answers') FROM main.event WHERE id=?", (s['undo'][0],)).fetchone() if s and s['undo'] else None
    if row is None or row[0] is None:
        return s
    answers = json.loads(row[1] or '{}')
    return dict(s, replaced='finished' if row[0] else 'running' if answers else 'empty')


def _legacy_order_mode(sort):
    """Keep the legacy column's three-value CHECK while session_json stores extensible order names, without a schema upgrade."""
    return sort if sort in ('inventory', 'largest', 'colour') else 'inventory'


def _put_session(db, copy_id, figure, s, started_at=None):
    """Write the session `s` (the client's model) as the copy's row, replacing the one there (nothing else points at the row)."""
    db.execute('DELETE FROM main.part_check WHERE copy_id=? AND figure_key=?', (copy_id, figure or 0))
    stamp = now()
    body = dict(order=s['order'], cursor=s['cursor'], answers=s['answers'], misses=s['misses'], undo=s['undo'])
    if s['sort'] not in ('inventory', 'largest', 'colour'):
        body['sort'] = s['sort']
    if s.get('members'):
        body['members'] = s['members']                                 # a missing-only run: every part it walks, whatever a later walk of the skipped ones narrows `order` to
    if s.get('sections'):
        body['model'] = s.get('model')                                 # a section session: its model and the frozen section steps (#1463)
        body['sections'] = s['sections']
    if s.get('scope'):
        body['scope'] = s['scope']                                   # #222/#214: `missing` (the parts the last check left missing) or `skipped`; absent is the whole set
    if s.get('need') is not None:
        body['need'] = s['need']                                     # #1682: missing-only step targets
    if s.get('before') is not None:
        body['before'] = s['before']                                 # #1682: pieces already found before the missing-only run
    if s.get('gap') is not None:
        body['gap'] = s['gap']                                       # #1682: missing each plain step contributes now
    body = json.dumps(body, separators=(',', ':'))
    db.execute('''INSERT INTO main.part_check(copy_id,copy_figure_id,session_id,order_mode,spares,session_json,finished,started_at,updated_at)
                  VALUES(?,?,?,?,?,?,?,?,?)''', (copy_id, figure, s['id'], _legacy_order_mode(s['sort']), s['spares'], body, int(bool(s['finished'])), started_at or stamp, stamp))


def _row_state(row):
    """A `part_check` row as a receipt keeps it (every stored column, the body as the text it is)."""
    return None if row is None else {k: row[k] for k in SESSION_COLUMNS}


def _restore_session(db, copy_id, figure, state):
    db.execute('DELETE FROM main.part_check WHERE copy_id=? AND figure_key=?', (copy_id, figure or 0))
    if state is not None:
        state = dict(state, order_mode=_legacy_order_mode(_model(state)['sort']))
        db.execute(f'INSERT INTO main.part_check(copy_id,copy_figure_id,{",".join(SESSION_COLUMNS)}) VALUES(?,?,{",".join("?" * len(SESSION_COLUMNS))})',
                   (copy_id, figure, *(state[k] for k in SESSION_COLUMNS)))


def snapshot(db, copy_id, tokens=(), figure=None):
    """What an answer touches, exactly as a receipt keeps it and an Undo compares it."""
    c = copy(db, copy_id)
    parts, figures = [], []
    for token in tokens:
        token = base_token(token)
        if token.startswith('p:'):
            row = db.execute('SELECT id,checked,missing,damaged FROM main.copy_part WHERE copy_id=? AND id=?', (copy_id, int(token[2:]))).fetchone()
            if row:
                parts.append(dict(row))
        elif token.startswith('f:'):
            row = db.execute('SELECT id,missing,updated_at FROM main.copy_figure WHERE copy_id=? AND id=?', (copy_id, int(token[2:]))).fetchone()
            if row:
                figures.append(dict(row))
    result = dict(session=_row_state(_session_row(db, copy_id, figure)), parts=parts, figures=figures)
    if not figure:
        # A figure check never touches the set's checked flag or completeness.
        result.update(checked_flag=checked(db, copy_id), copy={k: c[k] for k in ('completeness', 'completeness_source', 'checked_by', 'updated_at')})
    return result


def _restore(db, copy_id, value, figure=None):
    for name, on in (value.get('flags') or {}).items():      # #1607: a Box or Instructions switch
        if name in SWITCH_FLAGS:
            flag = status_flag(db, name, create=bool(on))
            if flag:
                db.execute('DELETE FROM main.copy_flag WHERE copy_id=? AND flag_id=?', (copy_id, flag))
                if on:
                    db.execute('INSERT INTO main.copy_flag(copy_id,flag_id) VALUES(?,?)', (copy_id, flag))
    if 'checked_flag' in value:
        flag = checked_flag(db, create=bool(value['checked_flag']))
        if flag:
            db.execute('DELETE FROM main.copy_flag WHERE copy_id=? AND flag_id=?', (copy_id, flag))
            if value['checked_flag']:
                db.execute('INSERT INTO main.copy_flag(copy_id,flag_id) VALUES(?,?)', (copy_id, flag))
    for r in value['parts']:
        db.execute('UPDATE main.copy_part SET checked=?,missing=?,damaged=? WHERE copy_id=? AND id=?', (r['checked'], r['missing'], r['damaged'], copy_id, r['id']))
    for r in value['figures']:
        db.execute('UPDATE main.copy_figure SET missing=?,updated_at=? WHERE copy_id=? AND id=?', (r['missing'], r['updated_at'], copy_id, r['id']))
    if 'copy' in value:
        c = value['copy']
        db.execute('UPDATE main.copy SET completeness=?,completeness_source=?,checked_by=?,updated_at=? WHERE id=?',
                   (c['completeness'], c['completeness_source'], c.get('checked_by'), c['updated_at'], copy_id))      # a receipt from before schema 4.7 has no checked_by: NULL
    _restore_session(db, copy_id, figure, value['session'])


def _tokens(value):
    return ['p:' + str(r['id']) for r in value['parts']] + ['f:' + str(r['id']) for r in value['figures']]


def unlabel(db, copy_id):
    """#489: a check or mark by hand makes the copy Brick Work's own, so "Checked on Rebrickable" goes (NULL = Brick Work). Inside the caller's write; the receipt
    it records holds the column, so Undo brings the label back."""
    db.execute('UPDATE main.copy SET checked_by=NULL WHERE id=? AND checked_by IS NOT NULL', (copy_id,))


def recompute(db, copy_id):
    """Derived completeness after an answer (only a copy whose completeness is derived changes)."""
    state = derived_state(db, copy_id)
    if state is not None:
        db.execute('UPDATE main.copy SET completeness=?,updated_at=? WHERE id=?', (state, now(), copy_id))


# ---------- the screens' reads ----------

def view(db, copy_id):
    """Return the copy, live checker rows and normalised saved session from the collection store."""
    c = header(db, copy_id)
    inventory = rows(db, copy_id)
    s = session(db, copy_id)
    s = normalise(s, _kinds(s, {r['token']: r for r in inventory}), _found_in_full(s, inventory))
    saved = db.execute("SELECT at FROM main.event WHERE entity_kind='part_check' AND entity_id=? AND field='save' AND via IN ('app','api','cli') ORDER BY id DESC LIMIT 1",
                       (entity_id(copy_id),)).fetchone() if s else None
    from . import models3d
    if _sectioned(s):
        s = dict(s, section_labels=_section_labels(s, models3d.section_counts(db, s.get('model'))))     # read-only: never stored
    main = models3d.main(db, _copy_item_id(db, copy_id))
    ready = bool(main) and main['state'] == 'ready' and bool(models3d.section_counts(db, main['id']))
    lent, lent_lines = _lent_in_full(db, copy_id, inventory), _lent_lines(db, copy_id)
    return dict(copy=c, rows=inventory, session=_with_replaced(db, s), saved_at=saved[0] if saved else None, section_model=dict(id=main['id']) if ready else None,
                **({'lent': lent} if lent else {}), **({'lent_lines': lent_lines} if lent_lines else {}))


def _section_labels(s, counts):
    """`{token: name}` of the sections of a section session: 'n' is "Not in the model", the rest is named by the model's section list."""
    names = {str(x['section']['sub']): x['section']['name'] for x in counts or []}
    labels = {}
    for token in s['sections']:
        key = token.partition('@')[2]
        labels[token] = 'Not in the model' if key == 'n' else names.get(key, key)
    return labels


def figure_view(db, copy_id, figure_id):
    """Check figure parts: one whole figure line's component rows inside this copy."""
    c = header(db, copy_id)
    whole = db.execute('SELECT * FROM main.copy_figure WHERE copy_id=? AND id=? AND retired_at IS NULL', (copy_id, figure_id)).fetchone()
    if not whole:
        raise ValueError('This figure is not in this copy')
    label = collection.decorate(db, [dict(item_id=whole['item_id'])])[0]
    inventory = rows(db, copy_id, figure=figure_id)
    info = dict(id=figure_id, item_id=whole['item_id'], item_type='M', item_no=label['item_no'], quantity=whole['quantity'], missing=whole['missing'],
                name=_tidy(label['name']) or label['item_no'], image=label['image'])
    s = session(db, copy_id, figure_id)
    s = normalise(s, _kinds(s, {r['token']: r for r in inventory}), _found_in_full(s, inventory))
    lent = _lent_in_full(db, copy_id, inventory, figure_id)
    return dict(copy=c, figure=info, rows=inventory, session=_with_replaced(db, s), **({'lent': lent} if lent else {}))


def _required_tokens(db, copy_ids):
    """Single place for the required line tokens (parts, then figures) of each copy, use it rather than writing a copy. A line lent completely is not asked (#1822)."""
    required = defaultdict(set)
    if copy_ids:
        wanted = json.dumps(sorted(copy_ids))
        lent = lending.open_by_line(db, copy_ids)
        for r in db.execute('''SELECT copy_id,id,quantity FROM main.copy_part WHERE retired_at IS NULL AND is_spare=0 AND copy_figure_id IS NULL
                               AND copy_id IN (SELECT value FROM json_each(?))''', (wanted,)):
            if not _all_lent(r[2], lent.get(r[1], 0)):
                required[r[0]].add('p:' + str(r[1]))
        for r in db.execute('SELECT copy_id,id FROM main.copy_figure WHERE retired_at IS NULL AND copy_id IN (SELECT value FROM json_each(?))', (wanted,)):
            required[r[0]].add('f:' + str(r[1]))
    return required


def choices(db):
    """The chooser: every live copy with its counts and its set-level session. A fixed number of queries, however many copies."""
    # New branches go into the helpers, not back into this body.
    sessions = {r['copy_id']: _model(r) for r in db.execute('SELECT * FROM main.part_check WHERE copy_figure_id IS NULL')}
    required = _required_tokens(db, sessions)
    counts = {r[0]: (r[1], r[2]) for r in db.execute('''SELECT copy_id,count(*),sum(is_spare=0) FROM main.copy_part
                                                         WHERE retired_at IS NULL AND copy_figure_id IS NULL GROUP BY copy_id''')}
    figures = {r[0]: r[1] for r in db.execute('SELECT copy_id,count(*) FROM main.copy_figure WHERE retired_at IS NULL GROUP BY copy_id')}
    base = [dict(r) for r in db.execute('SELECT * FROM main.copy WHERE archived_at IS NULL ORDER BY item_id,created_at,id')]
    counted = store_copies.checked_ids(db, [c['id'] for c in base])                          # #1797: the switch or a pull, as the set page and the sell box
    completeness = shown(db, [c['id'] for c in base])                                        # #1821: incomplete while parts are lent
    decorated = {r['item_id']: r for r in collection.decorate(db, [dict(item_id=i) for i in sorted({c['item_id'] for c in base})])}
    result, ordinals = [], defaultdict(int)
    for c in base:
        ordinals[c['item_id']] += 1
        c['completeness'] = completeness[c['id']]
        _describe(c, decorated[c['item_id']], ordinals[c['item_id']], c['id'] in counted)
        c['number_source'] = decorated[c['item_id']]['number_source']
        stored = sessions.get(c['id'])
        wanted_tokens = _required(stored, [dict(token=t, kind='part' if t.startswith('p:') else 'figure', missing=0) for t in required.get(c['id'], ())])
        completed = sum((stored or {}).get('answers', {}).get(t) == 'answered' for t in wanted_tokens)   # skipped tokens stay to check
        lines, parts = counts.get(c['id'], (0, 0))
        result.append(dict(copy=c, entries=lines + figures.get(c['id'], 0), parts=parts or 0, session=stored, completed=completed, total=len(wanted_tokens)))
    return sorted(result, key=lambda r: (0 if r['session'] and not r['session']['finished'] else 2 if r['copy']['set_checked'] else 1, -r['entries'], r['copy']['id']))


def saved_view(db, copy_id, tokens=(), figure=None):
    """The reply of a save: the changed rows only (the client keeps what it has, pictures included) and the progress counts.
    It always has `lent`, and for a set check `lent_lines`, as they are now (0 and [] clear the client's). For a set check the rows of every line the copy
    has lent come with them, lent now or ever: a line that was lent completely when the page loaded has no row there, so it needs one once it is back (#1824)."""
    inventory = rows(db, copy_id, decorate=False, figure=figure)
    s = session(db, copy_id, figure)
    s = normalise(s, _kinds(s, {r['token']: r for r in inventory}), _found_in_full(s, inventory))
    counts = dict(found=0, missing=0, skipped=0, remaining=0)
    walked = set(s.get('members') or s['order']) if (s or {}).get('scope') == 'missing' else None      # a missing-only run counts its own parts, as the screen does
    for token, missing in _steps(s, inventory):
        if walked is not None and token not in walked:
            continue
        answer = (s or {}).get('answers', {}).get(token)
        category = 'remaining' if not answer else 'skipped' if answer == 'skipped' else 'missing' if missing > 0 else 'found'
        counts[category] += 1
    c = copy(db, copy_id)
    c['completeness'] = shown(db, [copy_id])[copy_id]
    c['set_checked'] = checked(db, copy_id)
    if _sectioned(s):
        from . import models3d
        s = dict(s, section_labels=_section_labels(s, models3d.section_counts(db, s.get('model'))))
    lent = dict(lent=_lent_in_full(db, copy_id, inventory, figure))
    if not figure:
        lent['lent_lines'] = _lent_lines(db, copy_id)
    wanted = set(tokens) | {line['token'] for line in lent.get('lent_lines', ())}
    if not figure:
        wanted |= {f'p:{line}' for line in lending.lines_ever_lent(db, copy_id)}
    return dict(partial=True, copy=c, rows=rows(db, copy_id, images=False, tokens=wanted, figure=figure), progress=counts, session=_with_replaced(db, s), **lent)


# ---------- the writes ----------

def mark_row(db, table, key, row, fields, lent=0):
    """The checker's bounds and update for an answer (design 2.4 invariant 10: each count 0 to the quantity, and damaged with missing and
    lent stays within the quantity, #1906). `lent` is the line's open lent pieces when `row` has the full stored quantity: they cannot be
    missing or damaged (#1822). A row of `rows()` already has the rest as its quantity."""
    if not fields:
        raise errors.ValidationFailed('Choose a count to change')
    for field, value in fields.items():
        if field == 'checked':
            if type(value) is not bool:
                raise errors.ValidationFailed('Choose whether the part is checked')
        elif type(value) is not int or value < 0 or value > (9223372036854775807 if row['quantity'] is None else row['quantity']):
            raise errors.ValidationFailed('Choose a count within the required quantity')
        elif field in ('missing', 'damaged') and lent and row['quantity'] is not None and value > max(0, row['quantity'] - lent):
            raise errors.ValidationFailed('Parts of this line are lent · return them first')
    if row['quantity'] is not None:                                      # #1906: judged on the row as it will be
        missing = fields.get('missing', row['missing']) or 0
        damaged = fields.get('damaged', row['damaged'] if 'damaged' in row.keys() else 0) or 0
        if 'damaged' in fields:
            if damaged > max(0, row['quantity'] - missing - lent):
                raise errors.ValidationFailed('Choose a damaged count within the parts found')
        elif 'missing' in fields and missing + damaged > row['quantity'] - lent:
            raise errors.ValidationFailed('Choose a missing count that leaves the damaged parts within the parts found')
    values = {k: int(v) if k == 'checked' else v for k, v in fields.items()}
    if table == 'copy_figure':
        values['updated_at'] = now()
    db.execute('UPDATE main.' + table + ' SET ' + ','.join(k + '=?' for k in values) + ' WHERE ' + ' AND '.join(k + '=?' for k in key),
               (*values.values(), *key.values()))


def _counted(payload, quantity):
    """The found count of an answer. The page also sends `of`, the quantity it showed. When parts of the line were lent or came back since,
    the answer keeps its missing count, so pieces that came back are never written as missing (#1822)."""
    found, shown_as = payload.get('found'), payload.get('of')
    if type(found) is int and type(shown_as) is int and quantity is not None and shown_as != quantity and 0 <= found <= shown_as:
        return max(0, quantity - (shown_as - found))
    return found


def _figure_line(db, copy_id, figure):
    if not figure or not db.execute('SELECT 1 FROM main.copy_figure WHERE copy_id=? AND id=? AND retired_at IS NULL', (copy_id, figure)).fetchone():
        raise ValueError('This figure is not in this copy')


def _part_row(by_token, token):
    if not isinstance(token, str) or not token.startswith('p:') or token not in by_token or by_token[token]['kind'] == 'spare':
        raise ValueError('Choose a part from this copy')
    return by_token[token]


def _earlier(db, operation, entity):
    """The tokens of the answer already saved under this operation id, or None."""
    found = db.execute("""SELECT field,new_value FROM main.event WHERE entity_kind='part_check' AND entity_id=? AND field IN ('save','undo')
                          AND json_extract(new_value,'$.operation')=? ORDER BY id LIMIT 1""", (entity, operation)).fetchone()
    if not found:
        return None
    value = json.loads(found['new_value'])
    return value['tokens'] if found['field'] == 'undo' else _tokens(value)


def write(db, copy_id, payload, figure=None):
    """One ordered, idempotent answer and its receipt. `figure` is a `copy_figure` id (a figure check inside the copy)."""
    operation = payload.get('operation')
    if not isinstance(operation, str) or not re.fullmatch(r'[A-Za-z0-9-]{1,80}', operation):
        raise ValueError('A save receipt is required')
    entity = entity_id(copy_id, figure)
    with transaction(db):
        copy(db, copy_id)
        if figure:
            _figure_line(db, copy_id, figure)
        earlier = _earlier(db, operation, entity)
        if earlier is not None:
            return saved_view(db, copy_id, earlier, figure)
        if not figure:
            checked_flag(db, create=True)
        action = payload.get('action')
        all_rows = rows(db, copy_id, decorate=False, figure=figure)
        by_token = {r['token']: r for r in all_rows}
        position = {r['token']: i for i, r in enumerate(all_rows)}
        s = session(db, copy_id, figure)
        s = normalise(s, _kinds(s, by_token), _found_in_full(s, all_rows))
        kinds = _kinds(s, by_token)
        sectioned = _sectioned(s)
        token = payload.get('token')
        base = base_token(token) if isinstance(token, str) else None
        # The receipt names the line (base token); a section token must be a step of this session.
        tokens = [base] if base in by_token and (token == base or token in kinds) else []

        def settle():
            if not figure:                                   # a figure check never changes the set's derived completeness
                recompute(db, copy_id)

        if action == 'undo':
            if s and payload.get('session') != s['id']:
                raise ValueError('This check changed. Reload to continue.')
            if not s or not s['undo']:
                raise ValueError('Nothing to undo')
            via, actor = origin()
            event = db.execute('SELECT * FROM main.event WHERE id=?', (s['undo'][-1],)).fetchone()
            tokens = _tokens(json.loads(event['new_value']))
            marker = _REQUEST.set((operation, tokens))
            try:
                undoing.undo_event(db, event['id'], via=via, actor=actor)
            finally:
                _REQUEST.reset(marker)
            return saved_view(db, copy_id, tokens, figure)
        from . import workbench
        tracker = workbench.Tracker(db)
        old = snapshot(db, copy_id, tokens, figure)
        old_row = _session_row(db, copy_id, figure)
        started_at = old_row['started_at'] if old_row else None
        if action in ('start', 'restart'):
            if action == 'restart' and (not s or payload.get('session') != s['id']):
                raise ValueError('This check changed. Reload to continue.')
            scope = payload.get('scope')
            if scope not in (None, 'all', 'missing'):
                raise ValueError('Choose what to check')
            # A plain start resumes whatever check is running (also a walk of the skipped parts, after a reload); only a named scope that
            # is not the running one replaces it, and Undo brings the earlier check back.
            if action == 'start' and s and not s.get('finished') and (scope is None or (s.get('scope') or 'all') == scope):
                return saved_view(db, copy_id, figure=figure)
            scope = scope or 'all'
            order_mode = payload.get('order', 'inventory')
            if order_mode not in ORDERS:
                raise ValueError('Choose an order')
            if order_mode == 'section' and figure:
                raise ValueError('Choose a part from this copy')
            sort = sorter(order_mode, position, part_groups.overrides(db))
            ordered = sorted((r for r in all_rows if r['kind'] != 'spare'), key=lambda r: ({'part': 0, 'figure': 1}[r['kind']], sort(r)))
            if figure and not ordered:
                raise ValueError('This figure has no recorded parts')
            answers, spares, kept_scope, members = {}, None, None, None
            model_id, sections = None, None
            if order_mode == 'section':
                model_id = payload.get('model')
                if isinstance(model_id, str) and model_id.isascii() and model_id.isdigit() and len(model_id) < 19:
                    model_id = int(model_id)                                  # one form for the stored model, so a restart finds the earlier session
                groups = section_rows(db, copy_id, model_id) if type(model_id) is int and 0 < model_id < 2 ** 63 else None
                if groups is None:
                    raise ValueError('This set has no sections to check by')
                steps = {}                                                  # section token -> section quantity, in group order
                for group in groups:
                    if group['section'] is not None:
                        key = str(group['section']['sub'])
                    elif group.get('label') == 'Not in the model':
                        key = 'n'
                    else:
                        continue                                            # figures and spares keep their own tokens
                    for r in group['rows']:
                        steps[r['token'] + '@' + key] = r['quantity'] or 0
                if not steps:
                    raise ValueError('This set has no sections to check by')
                previous = (s or {}).get('sections') if (s or {}).get('model') == model_id else None
                sections = {t: dict(q=q, missing=0) for t, q in steps.items()}
                for line in {base_token(t) for t in steps}:
                    mine = [t for t in steps if base_token(t) == line]
                    line_missing = by_token[line]['missing'] or 0
                    # Keep the earlier section session's counts only while they still add up to the line's own missing count.
                    if previous and all(t in previous and 0 <= previous[t]['missing'] <= steps[t] for t in mine) and sum(previous[t]['missing'] for t in mine) == line_missing:
                        for t in mine:
                            sections[t]['missing'] = previous[t]['missing']
                            if 'damaged' in previous[t]:
                                sections[t]['damaged'] = max(0, min(previous[t].get('damaged', 0), steps[t] - previous[t]['missing']))
                    else:
                        remaining = line_missing
                        for t in mine:
                            take = min(remaining, steps[t])
                            sections[t]['missing'] = take
                            remaining -= take
                    # The line's damaged pieces stay on the sections: when the carried counts do not add up to the line, hand them out in order, each within its section's found.
                    line_damaged = max(0, min(by_token[line]['damaged'] or 0, sum(sections[t]['q'] - sections[t]['missing'] for t in mine)))
                    if sum(sections[t].get('damaged', 0) for t in mine) != line_damaged:
                        remaining = line_damaged
                        for t in mine:
                            take = min(remaining, sections[t]['q'] - sections[t]['missing'])
                            sections[t]['damaged'] = take
                            remaining -= take
                ordered = [dict(token=t, kind='part', missing=v['missing']) for t, v in sections.items()] + [r for r in ordered if r['kind'] == 'figure']
            need, before = None, None
            if scope == 'missing':
                # #222: walk only the parts the last check left missing; every other part keeps its answer from the earlier session.
                ordered_all = ordered
                ordered = [r for r in ordered if (r['missing'] or 0) > 0]
                if not ordered:
                    raise ValueError('No part is missing')
                walked = {r['token'] for r in ordered}
                valid = {r['token'] for r in ordered_all} if sections is not None else {t for t, r in by_token.items() if r['kind'] != 'spare'}
                answers = {t: a for t, a in (s or {}).get('answers', {}).items() if t not in walked and t in valid}
                spares, kept_scope, members = 'no', 'missing', [r['token'] for r in ordered]
                # #1682: record each walked step's missing count; plain steps keep their gap, section steps found before.
                need, before, gap = {}, {}, {}
                for r in ordered:
                    t = r['token']
                    if sections is not None and t in sections:
                        need[t] = sections[t]['missing']
                        before[t] = sections[t]['q'] - need[t]
                    else:
                        need[t] = r['missing'] or 0
                        gap[t] = need[t]
            s = dict(id=uuid.uuid4().hex, order=[r['token'] for r in ordered], cursor=0, answers=answers, misses=[], undo=[], finished=False, sort=order_mode,
                     spares=spares, scope=kept_scope, members=members, model=model_id, sections=sections)
            if kept_scope == 'missing':
                s['need'] = need
                s['gap'] = gap
                if before:
                    s['before'] = before
            started_at = None
        else:
            if not s or payload.get('session') != s['id']:
                raise ValueError('This check changed. Reload to continue.')
            if action in ('answer', 'found_one', 'set_count', 'set_damaged', 'skip', 'select'):
                if not tokens or (action not in ('found_one', 'set_count', 'set_damaged', 'select') and token not in s['order']):     # Found 1 and the stepper of Missing so far also reach a part outside a narrowed walk
                    raise ValueError('Choose a part from this copy')
                if sectioned and token not in kinds:                                 # a section session answers its section tokens, not the bare line
                    raise ValueError('Choose a part from this copy')
                r = by_token[base]
                if action == 'select':
                    if token not in s['order']:                          # Review of a part a narrowed walk left out: it joins the walk's end
                        if r['kind'] == 'spare' and s['spares'] != 'yes':
                            raise ValueError('Choose a part from this copy')
                        s['order'].append(token)
                        if s.get('scope') == 'missing':
                            if sectioned and token in s['sections']:
                                step_need = s['sections'][token]['missing']
                                s.setdefault('need', {})[token] = step_need
                                s.setdefault('before', {})[token] = s['sections'][token]['q'] - step_need
                            else:
                                step_need = r['missing'] or 0
                                s.setdefault('need', {})[token] = step_need
                                s.setdefault('gap', {})[token] = step_need
                    s['cursor'] = s['order'].index(token)
                elif action == 'skip':
                    s['answers'][token] = 'skipped'
                    s['cursor'] = min(s['order'].index(token) + 1, len(s['order']))
                    settle()
                elif action == 'set_damaged':
                    if figure:                                              # damaged is tracked on set checks only
                        raise ValueError('Choose a part from this copy')
                    section = s['sections'].get(token) if sectioned else None
                    if sectioned and section is None and any(base_token(t) == token for t in s['sections']):
                        raise ValueError('Choose a part from this copy')              # a split line is answered per section; a line added after the start is its own step
                    r = _part_row(by_token, base if section else token)
                    found = (section['q'] - section['missing']) if section else ((r['quantity'] or 0) - (r['missing'] or 0))
                    damaged = payload.get('damaged')
                    if isinstance(damaged, bool) or not isinstance(damaged, int) or not 0 <= damaged <= found:
                        raise ValueError('Choose a damaged count within the parts found')
                    if section:
                        old_damaged = section.get('damaged', 0)
                        new_line = max(0, min(r['quantity'] - (r['missing'] or 0), (r['damaged'] or 0) + (damaged - old_damaged)))
                        mark_row(db, 'copy_part', dict(id=r['id'], copy_id=copy_id), r, dict(damaged=new_line))
                        section['damaged'] = damaged
                    else:
                        mark_row(db, 'copy_part', dict(id=r['id'], copy_id=copy_id), r, dict(damaged=damaged))
                    unlabel(db, copy_id)                                      # a hand-made change drops the "Checked on Rebrickable" label (#489)
                    settle()
                else:
                    section = s['sections'].get(token) if sectioned else None
                    quantity = section['q'] if section else r['quantity']
                    before = section['missing'] if section else (r['missing'] or 0)
                    need_map = s.get('need') or {}
                    before_map = s.get('before') or {}
                    gap_map = s.get('gap') or {}
                    new_gap = None
                    if s.get('scope') == 'missing' and not section and token in gap_map and (action == 'found_one' or token in need_map):
                        # #1682: plain missing-only step moves the line by the change in its stored gap.
                        old_gap = gap_map[token]
                        if action == 'found_one':
                            new_gap = max(0, old_gap - 1)
                        else:
                            step_need = need_map[token]
                            counted = payload.get('found')
                            if isinstance(counted, bool) or not isinstance(counted, int) or not 0 <= counted <= step_need:
                                raise ValueError('Choose a count within the missing quantity')
                            new_gap = step_need - counted
                        missing = max(0, (r['missing'] or 0) + (new_gap - old_gap))
                        if r['quantity'] is not None:
                            missing = min(missing, r['quantity'])     # #1686: clamp the written count only; the stored gap stays as requested
                        found = (r['quantity'] - missing) if r['quantity'] is not None else None
                    elif s.get('scope') == 'missing' and action != 'found_one' and token in need_map and token in before_map:
                        # #1682: in a missing-only walk, found counts within the step's missing pieces only.
                        step_need = need_map.get(token)
                        step_before = before_map.get(token)
                        counted = payload.get('found')
                        if isinstance(counted, bool) or not isinstance(counted, int) or not 0 <= counted <= step_need:
                            raise ValueError('Choose a count within the missing quantity')
                        found = step_before + counted
                        missing = quantity - found
                    else:
                        found = quantity - before + 1 if action == 'found_one' else _counted(payload, quantity)
                        if isinstance(found, bool) or not isinstance(found, int) or not 0 <= found <= quantity:
                            raise ValueError('Choose a count within the required quantity')
                        missing = quantity - found
                    if section:
                        # The line moves by this section's change, so a change made meanwhile (Found 1, Take, an API mark) is kept.
                        line_missing = max(0, min(r['quantity'], (r['missing'] or 0) + missing - before))
                        fields = dict(missing=line_missing)
                        if all(s['answers'].get(t) == 'answered' for t in s['sections'] if base_token(t) == base and t != token):
                            fields['checked'] = True
                        section_damaged_before = section.get('damaged', 0)
                        section_damaged_after = min(section_damaged_before, found)
                        line_damaged = max(0, min(r['quantity'] - line_missing, (r['damaged'] or 0) + (section_damaged_after - section_damaged_before)))
                        if line_damaged != (r['damaged'] or 0):
                            fields['damaged'] = line_damaged
                        mark_row(db, 'copy_part', dict(id=r['id'], copy_id=copy_id), r, fields)
                        if line_missing < (r['missing'] or 0):
                            workbench._give_back_surplus(db, tracker, r['id'])
                        section['missing'] = missing
                        if 'damaged' in section or section_damaged_after != section_damaged_before:
                            section['damaged'] = section_damaged_after
                    elif token.startswith('p:'):
                        fields = dict(checked=True, missing=missing)
                        if found is not None and (r['damaged'] or 0) > found:
                            fields['damaged'] = found
                        mark_row(db, 'copy_part', dict(id=r['id'], copy_id=copy_id), r, fields)
                        if missing < (r['missing'] or 0):
                            workbench._give_back_surplus(db, tracker, r['id'])
                    else:
                        mark_row(db, 'copy_figure', dict(id=r['id'], copy_id=copy_id), r, dict(missing=missing))
                    if new_gap is not None:
                        s['gap'][token] = new_gap
                    s['answers'][token] = 'answered'
                    if not figure:
                        unlabel(db, copy_id)
                    # #213: a new miss goes to the top of Missing so far; one already listed keeps its place there. A part found in full
                    # leaves the list (#383).
                    if missing and token not in s['misses']:
                        s['misses'] = [token] + s['misses']
                    elif not missing:
                        s['misses'] = [t for t in s['misses'] if t != token]
                    if action == 'answer':
                        s['cursor'] = min(s['order'].index(token) + 1, len(s['order']))
                    settle()
            elif action in ('back', 'next'):
                s['cursor'] = max(0, min(len(s['order']), s['cursor'] + (-1 if action == 'back' else 1)))
            elif action == 'recheck':
                # #214: walk the skipped parts (all, or the named ones) in the usual part view; every other answer stays.
                skipped = {t for t, kind in kinds.items() if kind != 'spare' and s['answers'].get(t) == 'skipped'}
                wanted = payload.get('tokens')
                if wanted is None:
                    chosen = skipped
                elif isinstance(wanted, list) and wanted and all(isinstance(t, str) and t in skipped for t in wanted):
                    chosen = set(wanted)
                else:
                    raise ValueError('Choose skipped parts')
                if not chosen:
                    raise ValueError('Nothing is skipped')
                sort = sorter(s.get('sort', 'inventory'), position, part_groups.overrides(db))
                s['order'] = sorted(chosen, key=lambda t: ({'part': 0, 'figure': 1}[kinds[t]], sort(by_token[base_token(t)]), t))
                s['cursor'] = 0
                if s.get('scope') != 'missing':                                                        # a missing-only run stays one (badge, heading, counts)
                    s['scope'] = 'skipped'
            elif action == 'spares':
                # The last step of the set check: spare parts are opt in, default no (design 4.5).
                include = payload.get('include')
                spare = [r for r in all_rows if r['kind'] == 'spare']
                if figure or not spare:
                    raise ValueError('This copy has no spare parts')
                if not isinstance(include, bool):
                    raise ValueError('Choose whether to include spare parts')
                if s['spares'] == 'yes':
                    raise ValueError('Spare parts are already included')
                s['spares'] = 'yes' if include else 'no'
                if include:
                    sort = sorter(s.get('sort', 'inventory'), position, part_groups.overrides(db))
                    s['order'] += [r['token'] for r in sorted(spare, key=sort) if r['token'] not in s['order']]
            elif action == 'finish':
                if not figure:
                    required = _required(s, all_rows)
                    wants = payload.get('checked')
                    if not isinstance(wants, bool):
                        raise ValueError('Choose whether the set is checked')
                    if wants and any(s['answers'].get(t) != 'answered' for t in required):
                        raise ValueError('Answer the skipped and unchecked parts and figures first')
                    unlabel(db, copy_id)
                    flag = checked_flag(db)
                    if wants:
                        db.execute('INSERT OR IGNORE INTO main.copy_flag(copy_id,flag_id) VALUES(?,?)', (copy_id, flag))
                    else:
                        db.execute('DELETE FROM main.copy_flag WHERE copy_id=? AND flag_id=?', (copy_id, flag))
                s['finished'] = True
                settle()
            else:
                raise ValueError('Unknown checker action')
        event_id = db.execute('SELECT coalesce(max(id),0)+1 FROM main.event').fetchone()[0]
        s['undo'].append(event_id)                                   # the session names the receipt that undoes this step
        _put_session(db, copy_id, figure, s, started_at)
        new = snapshot(db, copy_id, tokens, figure)
        changed = tracker.entries()
        if changed:
            old['tables'] = [dict(table=t, rows=b) for t, b, a in changed]
            new['tables'] = [dict(table=t, rows=a) for t, b, a in changed]
        via, actor = origin()
        stored = db.execute('''INSERT INTO main.event(at,via,actor,entity_kind,entity_id,field,old_value,new_value,operation_key)
                               VALUES(?,?,?,?,?,?,?,?,?)''', (now(), via, actor, 'part_check', entity, 'save', value_text(old),
                                                              value_text(dict(new, operation=operation)), OPERATION_KEY.get())).lastrowid
        if stored != event_id:
            raise RuntimeError('The save receipt got another id than the check session recorded')
    return saved_view(db, copy_id, tokens, figure)


# ---------- marks outside a check session (API v2, M.11c) ----------
#
# A person (or a client) sets a line's missing, damaged or checked count without walking a session, ticks a whole copy "checked", or sets the
# counts of a loose figure's parts. Each is ONE receipt: a copy's marks and its checked flag are `part_check` events of the same shape a check
# answer writes (`snapshot` before and after, so `_undo_save` takes them back and refuses when the touched rows changed since); a loose figure's
# parts are a `collection` receipt over `stock_part`, which the collection's undoer reverses.

def _record(db, copy_id, old, new):
    via, actor = origin()
    return db.execute('''INSERT INTO main.event(at,via,actor,entity_kind,entity_id,field,old_value,new_value,operation_key)
                          VALUES(?,?,?,?,?,?,?,?,?)''', (now(), via, actor, 'part_check', entity_id(copy_id), 'save', value_text(old), value_text(new),
                                                         OPERATION_KEY.get())).lastrowid


def mark(db, copy_id, edits):
    """Set counts on lines of a live copy: `edits` is `[(token, fields)]`, a token `p:<copy_part id>` or `f:<copy_figure id>` (a figure
    line takes `missing` only) and fields among `missing`, `damaged` (each 0 to the line's quantity) and `checked`. One receipt; the derived
    completeness follows. A token that is no live line of the copy is `NotFound`. A mark by hand takes "Checked on Rebrickable" off the copy
    (#489). Returns the event id."""
    return _mark(db, copy_id, edits, None)


KEEP = 'keep'                                                 # mark_pulled: write the marks, leave `checked_by` alone


def mark_pulled(db, copy_id, edits, source='rebrickable'):
    """The marks of a pull (`edits` as `mark`, may be empty) and the label of its source on the copy (`checked_by`, #489): the copy counts every piece that is not
    missing as found, and its completeness is derived unless the person chose it (a manual or sealed copy keeps its word and gets no label). One receipt, so
    Undo takes marks and label back together. `source` KEEP writes the marks and leaves the label as it is. A missing or damaged count stops at the pieces that are not lent
    (#1822), and damaged at those that are not missing either (#1906). Returns the event id, None when nothing at all would change."""
    return _mark(db, copy_id, edits, source)


def _pull_fields(row, fields, lent):
    """A pull's counts on a line, stopped at the limit: missing within the pieces that are not lent, damaged within the rest (#1906).
    A count the edit does not set is written only when it must change."""
    if not fields:
        return fields                                                    # mark_row refuses it
    stored = {k: row[k] or 0 for k in ('missing', 'damaged') if k in row.keys()}
    given = {k: fields.get(k, v) for k, v in stored.items()}
    if any(type(v) is not int for v in given.values()):
        return fields                                                    # mark_row refuses it
    left = max(0, row['quantity'] - lent)
    result = dict(fields)
    for name, value in given.items():                                    # missing first: the damaged count gives way
        value = min(value, left)
        left -= max(0, value)
        if name in fields or value != stored[name]:
            result[name] = value
    return result


def _mark(db, copy_id, edits, source):
    from . import workbench
    with transaction(db):
        current = copy(db, copy_id)
        tokens = [token for token, _ in edits]
        old = snapshot(db, copy_id, tokens)
        tracker = workbench.Tracker(db)
        lent = lending.open_by_line(db, [copy_id]) if edits else {}
        for token, fields in edits:
            kind, _, identifier = token.partition(':')
            table = {'p': 'copy_part', 'f': 'copy_figure'}[kind]
            row = db.execute(f'SELECT * FROM main.{table} WHERE copy_id=? AND id=? AND retired_at IS NULL', (copy_id, int(identifier))).fetchone()
            if row is None:
                raise errors.NotFound('No such line in this copy')
            if table == 'copy_figure' and set(fields) - {'missing'}:
                raise errors.ValidationFailed('A whole figure has a missing count only')
            away = lent.get(row['id'], 0) if table == 'copy_part' else 0
            if source is not None and row['quantity'] is not None:      # a pull stops at the limit, a mark by hand is refused
                fields = _pull_fields(row, fields, away)
            mark_row(db, table, dict(id=row['id'], copy_id=copy_id), row, fields, away)
            if table == 'copy_part' and 'missing' in fields and fields['missing'] < (row['missing'] or 0):
                workbench._give_back_surplus(db, tracker, row['id'])
        if source is None:
            unlabel(db, copy_id)
        elif source != KEEP and current['completeness'] != 'sealed' and current['completeness_source'] != 'manual' and not checked(db, copy_id):   # a copy Brick Work checked keeps no label
            db.execute("UPDATE main.copy SET checked_by=?, completeness_source=coalesce(completeness_source,'derived') WHERE id=?", (source, copy_id))
        recompute(db, copy_id)
        new = snapshot(db, copy_id, tokens)
        if not edits and new == old:
            return None
        changed = tracker.entries()
        if changed:
            old['tables'] = [dict(table=t, rows=b) for t, b, a in changed]
            new['tables'] = [dict(table=t, rows=a) for t, b, a in changed]
        return _record(db, copy_id, old, new)


def _found(db, copy_id, token, everything, expected=None):
    """Single place for Found 1 and Found all on a missing line (one receipt), use it rather than writing a copy."""
    kind, _, identifier = str(token).partition(':')
    table = {'p': 'copy_part', 'f': 'copy_figure'}.get(kind)
    if table is None or not (identifier.isascii() and identifier.isdigit()) or len(identifier) > 19 or int(identifier) > 2 ** 63 - 1:
        raise errors.ValidationFailed('Choose a part from this copy')
    with transaction(db):
        copy(db, copy_id)
        row = db.execute(f'SELECT missing FROM main.{table} WHERE copy_id=? AND id=? AND retired_at IS NULL', (copy_id, int(identifier))).fetchone()
        if row is None:
            raise errors.NotFound('No such line in this copy')
        if not (row['missing'] or 0) > 0:
            raise errors.ValidationFailed('This part is not missing')
        if expected is not None and (type(expected) is not int or expected < 0 or row['missing'] != expected):          # a retried Found 1: the first call already lowered it
            raise errors.ValidationFailed('This part changed since you opened the page; reload to see its missing count')
        fields = dict(missing=0 if everything else row['missing'] - 1)
        if table == 'copy_part':
            fields.update(_damaged_left(db, copy_id, int(identifier), fields['missing']))
        return mark(db, copy_id, [(token, fields)])


def _damaged_left(db, copy_id, line, missing, lent=None):
    """For an edit that does not raise a part line's missing count: the damaged count it must lower too, else nothing. A row stored
    above the limit can still be found or cleared (#1906). `lent` is `lending.open_by_line` of the copy when the caller has read it."""
    row = db.execute('SELECT quantity,missing,damaged FROM main.copy_part WHERE copy_id=? AND id=?', (copy_id, line)).fetchone()
    if row['quantity'] is None or missing > (row['missing'] or 0):
        return {}
    lent = lending.open_by_line(db, [copy_id]) if lent is None else lent
    left = max(0, row['quantity'] - lent.get(line, 0) - missing)
    return dict(damaged=left) if (row['damaged'] or 0) > left else {}


def found_one(db, copy_id, token, expected=None):
    """#215: Found 1 outside a check session (the set page's missing-part card): the line's missing count drops by one, as Found 1 in the
    Set Inspector does, and loose stock stays as it is. One `part_check` receipt, so Undo takes it back. Returns the event id.
    #1209: `expected` is the missing count the caller saw; when the line no longer has it (a retry of a call that went through) nothing
    is lowered and the call is refused, so a retry cannot drop the count twice."""
    return _found(db, copy_id, token, False, expected)


def save_missing(db, copy_id, rows):
    """#401: the set page's edit mode saves every tick at once. `rows` is `[{id, missing}]` over the copy's own required part lines (a
    `copy_part` id, never a spare, a retired line or a figure's own part): `missing` 1 to the line's quantity marks it missing and checked,
    0 clears it (the line stays as it was checked). Each line once. One receipt, so one Undo takes the whole save back, and the derived
    completeness follows; "Set is checked" stays the person's own switch. Returns the event id."""
    with transaction(db):
        if not isinstance(rows, list) or not rows:
            raise errors.ValidationFailed('Tick at least one part')
        wanted = {}
        for entry in rows:
            if not isinstance(entry, dict):
                raise errors.ValidationFailed('Choose a part from this copy')
            line, count = entry.get('id'), entry.get('missing')
            if type(line) is not int or type(count) is not int:
                raise errors.ValidationFailed('Choose a part and a whole number of missing pieces')
            if line in wanted:
                raise errors.ValidationFailed('Name each part line once')
            wanted[line] = count
        copy(db, copy_id)
        lines = {r['id']: r['quantity'] for r in db.execute(
            'SELECT id,quantity FROM main.copy_part WHERE copy_id=? AND copy_figure_id IS NULL AND is_spare=0 AND retired_at IS NULL', (copy_id,))}
        for line, count in wanted.items():
            if line not in lines:
                raise errors.NotFound('No such part line in this copy')
            if type(lines[line]) is not int:
                raise errors.ValidationFailed('Choose a whole number for the part quantity')
            if not 0 <= count <= lines[line]:
                raise errors.ValidationFailed('Choose a count from 0 to %d' % (lines[line] or 0))
        lent = lending.open_by_line(db, [copy_id])
        edits = []
        for line, count in wanted.items():
            fields = dict(missing=count, checked=True) if count else dict(missing=0)
            edits.append(('p:%d' % line, dict(fields, **_damaged_left(db, copy_id, line, count, lent))))
        return mark(db, copy_id, edits)


def found_all(db, copy_id, token):
    """#401: Found all on a part line that is missing: its missing count goes to 0 as one receipt (Found 1 lowers it by one). Returns the event id."""
    return _found(db, copy_id, token, True)


def set_checked(db, copy_id, wanted):
    """Set or clear the status flag "Set is checked" on a live copy (made when it does not exist yet and is wanted) and let the derived
    completeness follow. One receipt, also when nothing changes. Returns the event id."""
    return set_switch(db, copy_id, CHECKED_FLAG, wanted)


def set_switch(db, copy_id, name, wanted):
    """Set or clear one of the copy page's switch flags (`SWITCH_FLAGS`, #1607) on a live copy, the flag made when it does not exist yet
    and is wanted; the derived completeness follows. One receipt, also when nothing changes. Returns the event id."""
    if name not in SWITCH_FLAGS:
        raise errors.ValidationFailed('Not a switch of the copy page')
    with transaction(db):
        copy(db, copy_id)
        flag = status_flag(db, name, create=bool(wanted))

        def state():
            value = snapshot(db, copy_id)
            if name != CHECKED_FLAG:      # Box and Instructions are no check: the receipt keeps their own flag, so Undo brings it back
                value['flags'] = {name: _flag_on(db, copy_id, flag)}
            return value
        old = state()
        if name == CHECKED_FLAG:
            unlabel(db, copy_id)
        if flag:
            db.execute('DELETE FROM main.copy_flag WHERE copy_id=? AND flag_id=?', (copy_id, flag))
            if wanted:
                db.execute('INSERT INTO main.copy_flag(copy_id,flag_id) VALUES(?,?)', (copy_id, flag))
        recompute(db, copy_id)
        return _record(db, copy_id, old, state())


def _flag_on(db, copy_id, flag):
    return bool(flag) and db.execute('SELECT 1 FROM main.copy_flag WHERE copy_id=? AND flag_id=?', (copy_id, flag)).fetchone() is not None


def mark_stock_parts(db, stock_id, edits):
    """Set counts on the part lines of a live loose minifigure: `edits` is `[(item id, colour id, spare 0 or 1, fields)]` with fields among
    `missing`, `damaged` (each 0 to the line's quantity) and `checked`. One `collection` receipt over `stock_part`. Returns the event id."""
    from . import collection
    with transaction(db):
        figure = db.execute('SELECT * FROM main.stock WHERE id=? AND archived_at IS NULL', (stock_id,)).fetchone()
        if figure is None:
            raise errors.NotFound('No such stock line')
        if figure['kind'] != 'minifigure':
            raise errors.ValidationFailed('Only a loose minifigure has parts')
        lines = []
        for item_id, color_id, spare, fields in edits:
            row = db.execute('SELECT * FROM main.stock_part WHERE stock_id=? AND item_id=? AND color_id=? AND is_spare=? AND retired_at IS NULL',
                             (stock_id, item_id, color_id, spare)).fetchone()
            if row is None:
                raise errors.NotFound('This figure has no such part line')
            lines.append((row, fields))
        ids = [row['id'] for row, _ in lines]
        if len(set(ids)) != len(ids):
            raise errors.ValidationFailed('Name each part line once')
        old = collection.snapshot(db, 'stock_part', ids)
        for row, fields in lines:
            mark_row(db, 'stock_part', dict(id=row['id'], stock_id=stock_id), row, fields)
        return collection.receipt(db, [('stock_part', old, collection.snapshot(db, 'stock_part', ids))], 'save')


def _undo_save(db, event, via, actor):
    """Undo one answer: refused when what it touched changed since; restores the old state and the old session."""
    copy_id, figure = _figure_of(event['entity_id'])
    previous, following = json.loads(event['old_value']), json.loads(event['new_value'])
    before = previous.pop('tables', None)
    after = following.pop('tables', None)
    following.pop('operation', None)
    for state in (previous, following):
        if 'copy' in state:
            state['copy'].setdefault('checked_by', None)          # a receipt from before schema 4.7
    current = snapshot(db, copy_id, _tokens(following), figure)
    if 'flags' in following:      # #1607: a Box or Instructions switch keeps its own flag
        current['flags'] = {name: _flag_on(db, copy_id, status_flag(db, name)) for name in following['flags']}
    if current != following:
        raise ValueError('This answer changed elsewhere. Reload before undoing.')
    pairs = list(zip(before, after)) if before else None
    if pairs:
        collection._refuse_if_changed(db, pairs)
    _restore(db, copy_id, previous, figure)
    if pairs:
        try:
            collection._put_back(db, pairs, now())
        except sqlite3.IntegrityError:          # a deleted stand-in replaced by a same-key row since the save (#1649 finding 2)
            raise ValueError(collection.UNDO_CHANGED) from None
    from . import workbench
    tracker = workbench.Tracker(db)
    for r in previous['parts']:                 # #1697 core#2: a restored missing count gives back the stand-ins it no longer covers
        workbench._give_back_surplus(db, tracker, r['id'])
    request = _REQUEST.get()
    note = dict(undoes=event['id'], **({'operation': request[0], 'tokens': request[1]} if request else {}))
    return undoing.mark_undone(db, event, 'part_check:' + event['entity_id'], note, via=via, actor=actor)


undoing.register('part_check', 'save', _undo_save)
