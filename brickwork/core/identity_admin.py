"""Identity admin on the 4.0 store (M.8i part 2, issue #110; design 3.2, 3.5, 3.6, 3.8): what needs a decision, and the decisions.

The Unresolved screen lists items, each with why it is there:

- `merge`: a local item that may be an item the catalogue knows: it carries `to_check` Rebrickable links (the migration's candidates), or it
  is BrickLink-born and a confirmed BrickLink link on another item names the same number (the rule-4 tie, 8.3). Resolved by `merge_item`.
- `link`: an item with a `to_check` link that is not such a candidate (a composition match of a figure, a same-number guess). `confirm_link`
  makes it the user's (`manual`), `reject_link` removes it.
- `status`: an `item_provider_status` of `to_check` (no candidate, migration, kind differs). A kind difference is resolved by
  `move_item_kind`; the others by `settle_status` (the user looked: it stays unmatched) or by a link or merge.
- `unidentified`: an item with no number from any provider that something references. Resolved by `add_link` (a typed BrickLink number) or a merge.
- `colour`: a loose part held in a colour the catalogue does not know for it, or in [Unknown]. Resolved by `change_stock_colour`.

An item that nothing references and that has no candidate is not listed (a catalogue item with a `to_check` guess nobody owns, an undone
Add's leftover). Every decision is one transaction and one event with a receipt, and has an Undo (`core/undo`)."""
import json
import re
import sqlite3
from contextlib import contextmanager

from ..store4 import identity, merge as moves, variant
from ..store4.connect import has_catalogue, now
from ..store4.errors import CatalogueError, MergeRefused
from ..store4.rowlog import RowLog
from . import add, collection, custom_items, errors, items
from . import undo as undoing
from .admin import OPERATION_KEY, origin
from .transaction import transaction

CONFIRMED = identity.CONFIRMED
REFERENCED = ' OR '.join(f'EXISTS(SELECT 1 FROM main.{table} WHERE item_id=i.id)'
                         for table in ('copy', 'copy_figure', 'copy_part', 'stock', 'stock_part', 'wish'))
REASONS = ('merge', 'link', 'status', 'unidentified', 'colour')
UNKNOWN_COLOUR = 2


def is_guess(db, letter, number):
    """Whether a `to_check` BrickLink link names this number: the only numbers the Unresolved screen may fetch a guess picture for."""
    return any(db.execute(f"SELECT 1 FROM {store}.item_link WHERE provider='bricklink' AND provider_kind=? AND provider_key=? AND status='to_check' LIMIT 1",
                          (letter, number)).fetchone() for store in items.stores(db))


def _candidates(db, item):
    """Items a local item may be: `[dict(item_id, how)]`, one per item, same kind, never a merged item.

    `how` is `to_check` (a Rebrickable candidate link of the migration) or `same_number` (a confirmed BrickLink link on the item names this
    item's BrickLink number). A catalogue item not yet in the collection counts (it is projected when the merge needs it)."""
    found = {}
    for link in db.execute("SELECT provider_key, provider_kind FROM main.item_link WHERE item_id=? AND status='to_check' AND provider='rebrickable' ORDER BY id", (item['id'],)):
        for store in items.stores(db):
            row = db.execute(f'SELECT id FROM {store}.item WHERE born_provider=\'rebrickable\' AND born_namespace=? AND born_key=? AND kind=?',
                             (link['provider_kind'], link['provider_key'], item['kind'])).fetchone()
            if row:
                found.setdefault(row['id'], 'to_check')
                break
    if item['born_provider'] == 'bricklink' and item['born_key'] is not None:
        for store in items.stores(db):
            for row in db.execute(f'''SELECT DISTINCT k.item_id FROM {store}.item_link k WHERE k.provider='bricklink' AND k.provider_kind=? AND k.provider_key=?
                                      AND k.status IN ({",".join("?" * len(CONFIRMED))}) AND k.item_id!=? ORDER BY k.item_id''',
                                  (item['born_namespace'], item['born_key'], *CONFIRMED, item['id'])):
                found.setdefault(row['item_id'], 'same_number')
    result = []
    for item_id, how in sorted(found.items()):
        other = db.execute('SELECT kind, merged_into FROM main.item WHERE id=?', (item_id,)).fetchone()
        if other is None and has_catalogue(db):
            other = db.execute('SELECT kind, NULL AS merged_into FROM catalogue.item WHERE id=?', (item_id,)).fetchone()
        if other is not None and other['merged_into'] is None and other['kind'] == item['kind']:
            result.append(dict(item_id=item_id, how=how))
    return result


def _scan(db):
    """`{item id: dict(item, reasons, candidates, links, statuses, stock_rows)}` for every item that needs a decision, without names or pictures."""
    table = {}

    def entry(row):
        return table.setdefault(row['id'], dict(item=row, reasons=[], candidates=[], links=[], statuses=[], stock_rows=[]))

    local = db.execute('''SELECT i.* FROM main.item i WHERE i.origin='local' AND i.merged_into IS NULL ORDER BY i.id''').fetchall()
    for item in local:
        candidates = _candidates(db, item)
        if candidates:
            entry(item)['candidates'] = candidates
            entry(item)['reasons'].append('merge')
    # to_check links: on a local item the Rebrickable ones are its merge candidates (listed under `candidates`); every other one asks to be
    # confirmed or rejected
    merging = {i for i, e in table.items() if e['candidates']}
    for link in db.execute(f'''SELECT l.*, i.origin AS item_origin FROM main.item_link l JOIN main.item i ON i.id=l.item_id
                               WHERE l.status='to_check' AND i.merged_into IS NULL AND (i.origin='local' OR {REFERENCED}) ORDER BY l.id'''):
        if link['item_origin'] == 'local' and link['provider'] == 'rebrickable' and link['item_id'] in merging:
            continue
        e = entry(db.execute('SELECT * FROM main.item WHERE id=?', (link['item_id'],)).fetchone())
        e['links'].append(dict(link))
        if 'link' not in e['reasons']:
            e['reasons'].append('link')
    for status in db.execute(f'''SELECT s.*, i.origin AS item_origin FROM main.item_provider_status s JOIN main.item i ON i.id=s.item_id
                                 WHERE s.status='to_check' AND i.merged_into IS NULL AND (i.origin='local' OR {REFERENCED}) ORDER BY s.item_id, s.reason'''):
        e = entry(db.execute('SELECT * FROM main.item WHERE id=?', (status['item_id'],)).fetchone())
        e['statuses'].append(dict(status))
        if 'status' not in e['reasons']:
            e['reasons'].append('status')
    for item in db.execute(f'''SELECT i.* FROM main.item i WHERE i.origin='local' AND i.born_key IS NULL AND i.merged_into IS NULL
                               AND NOT {items.identified_sql('i')} AND ({REFERENCED}) ORDER BY i.id'''):
        e = entry(item)
        e['reasons'].append('unidentified')
    unknown_pair = ('' if not has_catalogue(db) else
                    " OR (i.origin!='local' AND NOT EXISTS(SELECT 1 FROM catalogue.inventory_part ip JOIN catalogue.inventory inv ON inv.id=ip.inventory_id"
                    " WHERE inv.retired_at IS NULL AND ip.item_id=s.item_id AND ip.color_id=s.color_id))")
    for stock in db.execute(f'''SELECT s.* FROM main.stock s JOIN main.item i ON i.id=s.item_id
                                WHERE s.archived_at IS NULL AND s.color_id IS NOT NULL AND s.kind!='minifigure' AND i.merged_into IS NULL
                                AND (s.color_id=?{unknown_pair}) ORDER BY s.id''', (UNKNOWN_COLOUR,)):
        e = entry(db.execute('SELECT * FROM main.item WHERE id=?', (stock['item_id'],)).fetchone())
        e['stock_rows'].append(dict(stock))
        if 'colour' not in e['reasons']:
            e['reasons'].append('colour')
    if table:                                   # no provider can answer for a custom set, so nothing about it needs a decision
        for item_id in custom_items.numbers(db, list(table)):
            del table[item_id]
    return table


def count_unresolved(db):
    """How many items `unresolved` lists."""
    return len(_scan(db))


def reason_counts(db):
    """`{reason: items}` over the list (an item with two reasons counts under both)."""
    counts = dict.fromkeys(REASONS, 0)
    for e in _scan(db).values():
        for reason in e['reasons']:
            counts[reason] += 1
    return counts


def _evidence(status):
    try:
        value = json.loads(status['evidence_json'] or '{}')
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _guess_name(db, letter, number):
    """What the catalogue knows a BrickLink item by: its name in the BrickLink list when one is loaded, else the name of an item a confirmed link
    names with that number. None when neither knows it."""
    if has_catalogue(db):
        row = db.execute('SELECT name FROM catalogue.bricklink_item WHERE item_type=? AND item_no=?', (letter, number)).fetchone()
        if row:
            return row[0]
    for store in items.stores(db):
        row = db.execute(f"SELECT i.name FROM {store}.item_link k JOIN {store}.item i ON i.id=k.item_id WHERE k.provider='bricklink' AND k.provider_kind=? "
                         f"AND k.provider_key=? AND k.status!='to_check' AND i.name IS NOT NULL LIMIT 1", (letter, number)).fetchone()
        if row:
            return row[0]
    return None


def _guess(db, link, colours, root):
    """A `to_check` link as the guess card shows it: the BrickLink number, its name when known, its colour chip and where its picture is."""
    from . import guess_pictures
    guess = dict(link, name=None, colour=colours.get(link['color_id']), picture=None)
    if link['provider'] != 'bricklink':
        return guess
    letter = (link['provider_kind'] or '').upper()
    guess['name'] = _guess_name(db, letter, link['provider_key'])
    colour = int(items._colour_key(db, link['color_id']) or 0) if letter == 'P' and link['color_id'] is not None else 0
    if guess_pictures.valid(letter, link['provider_key'], colour):
        guess['picture'] = dict(letter=letter, number=link['provider_key'], colour=colour,
                                state=guess_pictures.lookup(root, letter, link['provider_key'], colour)[0] if root is not None else 'missing')
    return guess


def colours_by_item(db, item_ids):
    """`{item id: [dict(name, rgb, ink, color_id)]}`: the colours the collection holds each part in (copy lines, loose stock, loose figures' parts,
    wishes), from one query over all the ids, ordered by colour id."""
    if not item_ids:
        return {}
    sources = (('copy_part', 'retired_at'), ('stock', 'archived_at'), ('stock_part', 'retired_at'), ('wish', 'archived_at'))
    sql = ' UNION '.join(f'SELECT item_id, color_id FROM main.{t} WHERE {live} IS NULL AND color_id IS NOT NULL AND item_id IN (SELECT value FROM json_each(:ids))'
                         for t, live in sources) + ' ORDER BY 1, 2'
    rows = db.execute(sql, {'ids': json.dumps(sorted(item_ids))}).fetchall()
    known = _colours(db, {r['color_id'] for r in rows})
    found = {}
    for r in rows:
        if r['color_id'] in known:
            found.setdefault(r['item_id'], []).append(dict(known[r['color_id']], color_id=r['color_id']))
    return found


def colours_for_parts(db, item_ids):
    """`{item id: [dict(color_id, name, rgb, ink, lines)]}`: the colours the catalogue knows each part in, most common first (excluding [Unknown])."""
    if not item_ids or not has_catalogue(db):
        return {}
    rows = db.execute('''SELECT ip.item_id, ip.color_id, count(*) AS lines
                         FROM catalogue.inventory_part ip
                         JOIN catalogue.inventory inv ON inv.id=ip.inventory_id
                         WHERE inv.retired_at IS NULL AND ip.color_id!=? AND ip.item_id IN (SELECT value FROM json_each(?))
                         GROUP BY ip.item_id, ip.color_id
                         ORDER BY ip.item_id, lines DESC, ip.color_id ASC''',
                      (UNKNOWN_COLOUR, json.dumps(sorted(item_ids)))).fetchall()
    known = _colours(db, {r['color_id'] for r in rows})
    found = {}
    for r in rows:
        if r['color_id'] in known:
            found.setdefault(r['item_id'], []).append(dict(known[r['color_id']], color_id=r['color_id'], lines=r['lines']))
    return found


def _candidate_cards(db, entry, decorated):
    # The single place that builds the candidate cards of one Unresolved row: use it, do not write a copy.
    cards = []
    for c in entry['candidates']:
        other = decorated.get(c['item_id'], {})
        cards.append(dict(c, name=other.get('name'), number_text=other.get('number_text'), item_no=other.get('number_text') or '', image=other.get('image'),
                          lines=db.execute('SELECT count(*) FROM main.copy_part WHERE item_id=? AND retired_at IS NULL', (c['item_id'],)).fetchone()[0],
                          uses=uses(db, c['item_id'])))
    return cards


def _reference_counts(db, ids):
    # The single place that counts the collection rows naming items (one query per table): use it, do not write a copy.
    references = {}
    for table in ('copy', 'copy_figure', 'copy_part', 'stock', 'stock_part', 'wish'):
        for r in db.execute(f'SELECT item_id, count(*) AS n FROM main.{table} WHERE item_id IN (SELECT value FROM json_each(?)) GROUP BY item_id',
                            (json.dumps(sorted(ids)),)):
            references[r['item_id']] = references.get(r['item_id'], 0) + r['n']
    return references


def unresolved(db, root=None):
    """The list the Unresolved screen shows: one dict per item, ordered by kind and name.

    `item_id`, `kind`, `name`, `number_text`, `image`, `local`, `reasons`, `facets` (what the screen filters by: the reasons, with `status` replaced by
    the status reasons `no_candidate`, `kind_differs`, `migration`), `candidates` (with name, number, picture and `uses`: what the user's copies
    hold of that candidate), `links` (the `to_check` links to confirm or reject), `statuses`, `references` (collection rows that name the item)
    and `uses`. With a media `root`, a BrickLink guess in `links` says whether its picture is cached (`picture.state`: ready, none or missing; nothing is
    fetched here). A part carries `colours`: the colours the collection holds it in; an item with the `colour` reason carries `stock_rows`."""
    # New branches go into the helpers, not back into this body.
    scan = _scan(db)
    if not scan:
        return []
    chips = colours_by_item(db, [i for i, e in scan.items() if e['item']['kind'] == 'part'])
    suggestions = colours_for_parts(db, [i for i, e in scan.items() if e['stock_rows']])
    stock_colours = _colours(db, {r['color_id'] for e in scan.values() for r in e['stock_rows']})
    link_colours = _colours(db, {l['color_id'] for e in scan.values() for l in e['links']})
    wanted = list(scan) + [c['item_id'] for e in scan.values() for c in e['candidates']]
    decorated = {r['item_id']: r for r in collection.decorate(db, [dict(item_id=i) for i in dict.fromkeys(wanted)])}
    references = _reference_counts(db, scan)
    result = []
    for item_id, e in scan.items():
        row = decorated[item_id]
        candidates = _candidate_cards(db, e, decorated)
        statuses = [dict(s, to=_evidence(s).get('to')) for s in e['statuses']]
        stock_rows = [dict(id=r['id'], quantity=r['quantity'], condition=r['condition'],
                           colour=stock_colours.get(r['color_id']) or dict(name='[Unknown]', rgb=None, ink=None),
                           color_id=r['color_id'],
                           suggestions=[s for s in suggestions.get(item_id, ()) if s['color_id'] != r['color_id']])
                      for r in sorted(e['stock_rows'], key=lambda r: r['id'])]
        result.append(dict(item_id=item_id, kind=e['item']['kind'], name=row.get('name'), number_text=row.get('number_text'), item_no=row.get('number_text') or '',
                           image=row.get('image'), local=e['item']['origin'] == 'local', reasons=e['reasons'], candidates=candidates, links=[_guess(db, l, link_colours, root) for l in e['links']], statuses=statuses, colours=chips.get(item_id, []),
                           stock_rows=stock_rows, references=references.get(item_id, 0), uses=uses(db, item_id),
                           facets=list(dict.fromkeys([r for r in e['reasons'] if r != 'status'] + [x['reason'] for x in statuses]))))
    result.sort(key=lambda r: (r['kind'], (r['name'] or '').lower(), r['item_id']))
    return result


def colour_choices(db):
    """Colours a loose part may be moved to: `[dict(color_id, name)]` from `main.color` and live `catalogue.color` (main wins on a name),
    excluding [No Color/Any Color] and [Unknown], ordered by name then id."""
    sql = 'SELECT id, name FROM main.color WHERE id NOT IN (1, ?)'
    params = (UNKNOWN_COLOUR,)
    if has_catalogue(db):
        sql = (f'SELECT id, name FROM ({sql} UNION ALL '
               'SELECT c.id, c.name FROM catalogue.color c WHERE c.retired_at IS NULL AND c.id NOT IN (1, ?) '
               'AND NOT EXISTS (SELECT 1 FROM main.color m WHERE m.id=c.id)) '
               'ORDER BY name COLLATE NOCASE, id')
        params = (UNKNOWN_COLOUR, UNKNOWN_COLOUR)
    else:
        sql += ' ORDER BY name COLLATE NOCASE, id'
    return [dict(color_id=r['id'], name=r['name']) for r in db.execute(sql, params)]


def uses(db, item_id):
    """What the user's rows hold of an item: `dict(copies, lines, stock, wishes)` (copies that hold it, live part lines, loose stock rows, live wishes).

    On a merge row's candidates this says which candidate the user's copies already use (the M.10 note: the migrated part lists name it)."""
    one = lambda sql: db.execute(sql, (item_id,)).fetchone()[0]
    return dict(copies=one('SELECT count(DISTINCT copy_id) FROM main.copy_part WHERE item_id=? AND retired_at IS NULL')
                + one('SELECT count(*) FROM main.copy WHERE item_id=?'),
                lines=one('SELECT count(*) FROM main.copy_part WHERE item_id=? AND retired_at IS NULL')
                + one('SELECT count(*) FROM main.copy_figure WHERE item_id=? AND retired_at IS NULL'),
                stock=one('SELECT count(*) FROM main.stock WHERE item_id=? AND archived_at IS NULL'),
                wishes=one('SELECT count(*) FROM main.wish WHERE item_id=? AND archived_at IS NULL'))


def find_target(db, loser, text):
    """The one item a typed number means for `loser` (same kind, not itself); a ValidationFailed says when it is none or several."""
    row = db.execute('SELECT kind FROM main.item WHERE id=?', (loser,)).fetchone()
    if row is None:
        raise errors.NotFound(f'No item {loser}')
    found = [f for f in items.find(db, row['kind'], text) if f['item_id'] != loser]
    if not found:
        raise errors.ValidationFailed(f'No {row["kind"]} has the number {text!r}')
    if len(found) > 1:
        raise errors.ValidationFailed(f'{text!r} names several items ({", ".join(str(f["item_id"]) for f in found[:5])}) · pick one of the candidates')
    return found[0]['item_id']


# ---------- decisions ----------

def _run(db, function, *args, **kwargs):
    via, actor = origin()
    try:
        with transaction(db):
            return function(db, *args, via=via, actor=actor, operation_key=OPERATION_KEY.get(), **kwargs)
    except MergeRefused as exc:
        raise errors.Conflict(str(exc)) from None
    except CatalogueError:
        raise errors.Conflict(NOT_ACTIVATED) from None
    except sqlite3.OperationalError as exc:
        if _not_attached(exc):                                    # the catalogue file is not attached: the same answer as the preview's
            raise errors.Conflict(NOT_ACTIVATED) from None
        raise


def merge_item(db, loser, survivor):
    """Merge the local item `loser` into `survivor` (one transaction, one event, one receipt). Returns `{merge_id, event_id, counts}`."""
    return _run(db, moves.merge_in, int(loser), int(survivor))


def unmerge_item(db, merge_id):
    return _run(db, moves.unmerge_in, int(merge_id))


def move_item_kind(db, item_id, kind):
    """Change an item's kind with its rows (design 3.5). Returns `{event_id, from, to, counts}`, plus `warnings` when the move dropped a value (#1248)."""
    return _run(db, moves.move_kind_in, int(item_id), kind)


def change_item_variant(db, from_id, to_id):
    """Change an item's variant: everything owned moves from `from_id` to `to_id` (same kind), and BrickLink's number becomes `to_id`'s (issue #151).
    One transaction, one event, one receipt. Returns `{event_id, from, to, number, counts}`."""
    return _run(db, variant.change_variant_in, int(from_id), int(to_id))


def _logged(db, entity, ident, field, old, new, log, *, via, actor, operation_key):
    """Write the event of a logged change; its `new_value` is the receipt (`{changes: [...], ...}`)."""
    return moves._event(db, via, actor, operation_key, entity, ident, field, old, dict(new, changes=log.changes))


def _to_check_link(db, log, link_id, refuse_candidate):
    # The single place for the opening of a link decision: use it, do not write a copy.
    rows = log.select('item_link', 'id=?', (link_id,))
    if not rows or rows[0]['status'] != 'to_check':
        raise errors.Conflict('This link is no longer to check')
    link = rows[0]
    if refuse_candidate:
        item = db.execute('SELECT origin FROM main.item WHERE id=?', (link['item_id'],)).fetchone()
        if link['provider'] == 'rebrickable' and item['origin'] == 'local':
            raise errors.ValidationFailed('This says the local item is a catalogue item · merge it into that item instead')
    return link


def _refuse_custom_link(db, item_id):
    if custom_items.is_custom(db, item_id):
        raise errors.Conflict(custom_items.REFUSED['link'])


def _refuse_custom_link_id(db, link_id):
    row = db.execute('SELECT item_id FROM main.item_link WHERE id=?', (link_id,)).fetchone()
    if row is not None:
        _refuse_custom_link(db, row['item_id'])


def confirm_link(db, link_id):
    """A `to_check` link becomes the user's (`manual`). A Rebrickable candidate of a local item is not confirmed: that is a merge."""
    def action(db, *, via, actor, operation_key):
        _refuse_custom_link_id(db, link_id)
        log = RowLog(db)
        link = _to_check_link(db, log, link_id, True)
        log.update('item_link', link, status='manual', method='user', origin='user', decided_at=now(), decided_by='user')
        return dict(event_id=_logged(db, 'item_link', link_id, 'confirm', 'to_check', dict(item=link['item_id']), log, via=via, actor=actor,
                                     operation_key=operation_key), item_id=link['item_id'])
    return _in(db, action)


def reject_link(db, link_id):
    """Remove a `to_check` link (Undo puts it back)."""
    def action(db, *, via, actor, operation_key):
        log = RowLog(db)
        link = _to_check_link(db, log, link_id, False)
        log.delete('item_link', link)
        return dict(event_id=_logged(db, 'item_link', link_id, 'reject', 'to_check', dict(item=link['item_id']), log, via=via, actor=actor,
                                     operation_key=operation_key), item_id=link['item_id'])
    return _in(db, action)


def _listed_links(db, item_id):
    """The `to_check` links of an item the Unresolved screen lists as guesses: a Rebrickable link of a local item that has merge candidates is a
    candidate (a merge), not a guess."""
    item = db.execute('SELECT * FROM main.item WHERE id=?', (item_id,)).fetchone()
    rows = [dict(r) for r in db.execute("SELECT * FROM main.item_link WHERE item_id=? AND status='to_check' ORDER BY id", (item_id,))]
    if item is not None and item['origin'] == 'local' and any(r['provider'] == 'rebrickable' for r in rows) and _candidates(db, item):
        rows = [r for r in rows if r['provider'] != 'rebrickable']
    return rows


def choose_link(db, link_id):
    """"This one": a `to_check` link becomes the user's (`manual`) and the item's other guesses of the same colour scope are rejected, in one
    transaction and one event, so one Undo puts all of it back. Returns `{event_id, item_id, rejected}`."""
    def action(db, *, via, actor, operation_key):
        _refuse_custom_link_id(db, link_id)
        log = RowLog(db)
        link = _to_check_link(db, log, link_id, True)
        others = [r for r in _listed_links(db, link['item_id']) if r['id'] != link_id and r['color_id'] == link['color_id']]
        log.update('item_link', link, status='manual', method='user', origin='user', decided_at=now(), decided_by='user')
        for other in others:
            log.delete('item_link', log.select('item_link', 'id=?', (other['id'],))[0])
        return dict(event_id=_logged(db, 'item_link', link_id, 'choose', 'to_check', dict(item=link['item_id'], rejected=[o['id'] for o in others]), log,
                                     via=via, actor=actor, operation_key=operation_key), item_id=link['item_id'], rejected=len(others))
    return _in(db, action)


def reject_links(db, item_id):
    """"None of these": every guess the screen lists for the item is removed, in one transaction and one event (one Undo)."""
    def action(db, *, via, actor, operation_key):
        log = RowLog(db)
        rows = _listed_links(db, item_id)
        if not rows:
            raise errors.Conflict('This item has no guess to reject')
        for row in rows:
            log.delete('item_link', log.select('item_link', 'id=?', (row['id'],))[0])
        return dict(event_id=_logged(db, 'item_link', rows[0]['id'], 'reject_all', 'to_check', dict(item=item_id, rejected=[r['id'] for r in rows]), log,
                                     via=via, actor=actor, operation_key=operation_key), item_id=item_id, rejected=len(rows))
    return _in(db, action)


def add_link(db, item_id, number, color_id=None):
    """Link an item to a typed BrickLink number (`manual`), for every colour or (`color_id`, a Brick Work colour) for one. Refused when the item has
    that number in that scope already, or another item holds it (for one colour: holds it for that colour): that is a merge. (A number scoped to a
    colour may sit beside another item's unscoped link of it: the lookup tells them apart by the colour, design 3.2.)"""
    _refuse_custom_link(db, item_id)
    number = (number or '').strip()
    if not number or len(number) > 40 or any(c.isspace() for c in number):
        raise errors.ValidationFailed('Type a BrickLink number without spaces')

    def action(db, *, via, actor, operation_key):
        item = db.execute('SELECT * FROM main.item WHERE id=? AND merged_into IS NULL', (item_id,)).fetchone()
        if item is None:
            raise errors.NotFound(f'No item {item_id}')
        if color_id is not None and not db.execute('SELECT 1 FROM main.color WHERE id=?', (color_id,)).fetchone():
            raise errors.ValidationFailed('Unknown colour')
        letter = items.type_of_kind(item['kind'])
        if db.execute("SELECT 1 FROM main.item_link WHERE item_id=? AND provider='bricklink' AND provider_kind=? AND provider_key=? AND coalesce(color_id,0)=?",
                      (item_id, letter, number, color_id or 0)).fetchone():
            raise errors.Conflict(f'The item has the BrickLink number {number} already')
        scope = '' if color_id is None else ' AND coalesce(color_id,0)=?'              # an unscoped number is held by any link of it; a scoped one by that scope's
        others = [r['item_id'] for store in items.stores(db) for r in db.execute(
            f"SELECT item_id FROM {store}.item_link WHERE provider='bricklink' AND provider_kind=? AND provider_key=? AND status IN ({items.CONFIRMED_SQL}) "
            f"AND item_id!=?{scope}", (letter, number, item_id, *([] if color_id is None else [color_id])))]
        if others:
            raise errors.Conflict(f'BrickLink {number} belongs to item {others[0]} already · merge into it instead')
        log = RowLog(db)
        log.insert('item_link', item_id=item_id, color_id=color_id, provider='bricklink', provider_kind=letter, provider_key=number, status='manual',
                   method='user', origin='user', preferred=0, evidence_digest=None, evidence_json=None, catalogue_build_id=None, decided_at=now(), decided_by='user')
        return dict(event_id=_logged(db, 'item_link', item_id, 'add', None, dict(item=item_id, number=number, **({'colour': color_id} if color_id is not None else {})),
                                     log, via=via, actor=actor, operation_key=operation_key), item_id=item_id)
    return _in(db, action)


def _preferred_scope(db, link, link_id, color_id, item_id):
    # The single place that refuses a choice of the preferred link and returns its colour scope: use it, do not write a copy.
    if item_id is not None and link['item_id'] != item_id:
        raise errors.NotFound(f'Link {link_id} does not belong to item {item_id}')
    if link['status'] == 'to_check':
        raise errors.Conflict('Confirm this link before choosing it')
    scope = color_id if color_id is not None else link['color_id']
    if color_id is None and link['color_id'] is not None:
        raise errors.ValidationFailed('This link holds for one colour only · choose it for that colour')
    item = db.execute('SELECT id FROM main.item WHERE id=? AND merged_into IS NULL', (link['item_id'],)).fetchone()
    if item is None:
        raise errors.NotFound(f'No item {link["item_id"]}')
    if scope is not None and not db.execute('SELECT 1 FROM main.color WHERE id=?', (scope,)).fetchone():
        raise errors.ValidationFailed('Unknown colour')
    return scope


def _apply_preferred(log, link, scope):
    # The single place that writes the preferred link of a scope: use it, do not write a copy.
    same = [r for r in log.select('item_link', 'item_id=? AND provider=? AND coalesce(color_id,0)=?', (link['item_id'], link['provider'], scope or 0))]
    target = next((r for r in same if r['provider_kind'] == link['provider_kind'] and r['provider_key'] == link['provider_key']), None)
    for other in same:
        if other['preferred'] and (target is None or other['id'] != target['id']):
            log.update('item_link', other, preferred=0)
    if target is not None:
        sets = {} if target['preferred'] else dict(preferred=1, decided_at=now(), decided_by='user')
        if scope is not None and (target['status'] != 'manual' or target['origin'] != 'user'):
            sets.update(status='manual', method='user', origin='user', decided_at=now(), decided_by='user')       # the choice is the user's, as an insert's is
        if sets:
            log.update('item_link', target, **sets)
    else:
        log.insert('item_link', item_id=link['item_id'], color_id=scope, provider=link['provider'], provider_kind=link['provider_kind'],
                   provider_key=link['provider_key'], status='manual', method='user', origin='user', preferred=1, evidence_digest=None,
                   evidence_json=None, catalogue_build_id=None, decided_at=now(), decided_by='user')


def set_preferred(db, link_id, color_id=None, item_id=None):
    """Make a link the preferred one of its item and provider: for every colour (`color_id` None; the link must hold for every colour), or for
    one colour (design 3.2: a new colour-scoped `manual` row, or the item's scoped row of that key made preferred). The previous preferred link
    of that scope loses the mark. `item_id`, when given, must be the link's item (the item page names its own). One logged change, Undo puts
    every row back."""
    def action(db, *, via, actor, operation_key):
        # New branches go into the helpers, not back into this body.
        log = RowLog(db)
        rows = log.select('item_link', 'id=?', (link_id,))
        if not rows:
            raise errors.NotFound(f'No link {link_id}')
        link = rows[0]
        _refuse_custom_link(db, link['item_id'])
        scope = _preferred_scope(db, link, link_id, color_id, item_id)
        _apply_preferred(log, link, scope)
        return dict(event_id=_logged(db, 'item_link', link['item_id'], 'prefer', None, dict(item=link['item_id'], key=link['provider_key'], colour=scope),
                                     log, via=via, actor=actor, operation_key=operation_key), item_id=link['item_id'])
    return _in(db, action)


def settle_status(db, item_id, provider, reason):
    """The user looked and the item stays unmatched: a `to_check` status becomes `unmatched`."""
    def action(db, *, via, actor, operation_key):
        log = RowLog(db)
        rows = log.select('item_provider_status', 'item_id=? AND provider=? AND reason=?', (item_id, provider, reason))
        if not rows or rows[0]['status'] != 'to_check':
            raise errors.Conflict('This is no longer to check')
        log.update('item_provider_status', rows[0], status='unmatched', checked_at=now())
        return dict(event_id=_logged(db, 'item_provider_status', item_id, 'settle', 'to_check', dict(item=item_id, provider=provider, reason=reason),
                                     log, via=via, actor=actor, operation_key=operation_key), item_id=item_id)
    return _in(db, action)


def change_stock_colour(db, stock_id, color_id):
    """Move a loose stock row to another colour, merging into a live twin row when one exists (one transaction, one event, undoable)."""
    color_id = int(color_id)

    def action(db, *, via, actor, operation_key):
        log = RowLog(db)
        rows = log.select('stock', 'id=?', (stock_id,))
        if not rows or rows[0]['archived_at'] is not None or rows[0]['color_id'] is None:
            raise errors.Conflict('This row is no longer in the list')
        row = rows[0]
        if color_id in (1, UNKNOWN_COLOUR):
            raise errors.ValidationFailed('Choose a known colour')
        if not any(r['id'] == stock_id for e in _scan(db).values() for r in e['stock_rows']):
            raise errors.Conflict('This row is no longer in the list')
        if row['color_id'] == color_id:
            raise errors.Conflict('That row is in that colour already')
        if not _colours(db, [color_id]):
            raise errors.ValidationFailed('Unknown colour')
        if not db.execute('SELECT 1 FROM main.color WHERE id=?', (color_id,)).fetchone():
            identity.project_color(db, color_id)
        twins = log.select('stock', "item_id=? AND color_key=coalesce(?,0) AND condition_key=coalesce(?,'') AND lot_key=coalesce(?,'') AND storage_key=coalesce(?,'') AND archived_at IS NULL AND kind!='minifigure' AND id!=?",
                           (row['item_id'], color_id, row['condition'], row['lot_id'], row['storage_id'], stock_id))
        stamp = now()
        merged_into = None
        if twins:
            target = twins[0]
            merged_into = target['id']
            null_sum = lambda a, b: None if a is None and b is None else (a or 0) + (b or 0)
            log.update('stock', target, quantity=target['quantity'] + row['quantity'],
                       missing=null_sum(target['missing'], row['missing']),
                       damaged=null_sum(target['damaged'], row['damaged']),
                       updated_at=stamp)
            for lending in log.select('copy_lending', 'to_stock_id=? AND ended_at IS NULL ORDER BY id', (stock_id,)):      # #1822: lent parts follow their pieces
                log.update('copy_lending', lending, to_stock_id=target['id'])
            log.update('stock', row, color_id=color_id, archived_at=stamp, updated_at=stamp)
        else:
            log.update('stock', row, color_id=color_id, updated_at=stamp)
        event_id = _logged(db, 'item', row['item_id'], 'colour', str(row['color_id']),
                           dict(stock=stock_id, colour=color_id, merged_into=merged_into),
                           log, via=via, actor=actor, operation_key=operation_key)
        return dict(event_id=event_id, item_id=row['item_id'], merged_into=merged_into)
    return _in(db, action)


def _in(db, action):
    via, actor = origin()
    with transaction(db):
        return action(db, via=via, actor=actor, operation_key=OPERATION_KEY.get())


# ---------- Undo ----------

def _undo_merge(db, event, via, actor):
    row = db.execute('SELECT id FROM main.item_merge WHERE event_id=?', (event['id'],)).fetchone()
    if row is None:
        raise errors.UndoBlocked('This merge has no record')
    return moves.unmerge_in(db, row['id'], via=via, actor=actor, operation_key=OPERATION_KEY.get())


def _undo_kind_move(db, event, via, actor):
    return moves.undo_kind_move_in(db, event['id'], via=via, actor=actor, operation_key=OPERATION_KEY.get())


def _undo_change_variant(db, event, via, actor):
    return variant.undo_change_variant_in(db, event['id'], via=via, actor=actor, operation_key=OPERATION_KEY.get())


def _undo_logged(db, event, via, actor):
    """Put a logged decision back: refused when any row it changed differs now."""
    receipt = json.loads(event['new_value'])
    log = RowLog(db, receipt['changes'])
    changed = log.verify()
    if changed is not None:
        raise errors.UndoBlocked(f'{changed["t"]} changed since this decision · undo the later change first')
    db.execute('PRAGMA defer_foreign_keys=ON')
    try:
        log.restore()
    except sqlite3.IntegrityError:
        raise errors.UndoBlocked('A matching row was added after this change. Undo that one first.') from None
    undo = moves._event(db, via, actor, OPERATION_KEY.get(), event['entity_kind'], event['entity_id'], event['field'] + '_undo', None, dict(undoes=event['id']))
    undoing.link_undone(db, event['id'], undo)
    return dict(event_id=undo)


undoing.register('item', 'merge', _undo_merge)
undoing.register('item', moves.KIND_FIELD, _undo_kind_move)
undoing.register('item', variant.FIELD, _undo_change_variant)
for _entity, _field in (('item_link', 'confirm'), ('item_link', 'reject'), ('item_link', 'choose'), ('item_link', 'reject_all'), ('item_link', 'add'), ('item_link', 'prefer'), ('item_provider_status', 'settle'), ('item', 'colour')):
    undoing.register(_entity, _field, _undo_logged)


def undo_save(db, event_id, *, via='app', actor=None):
    """Revert every identity decision saved in the same batch as `event_id` (one transaction; a single change outside a batch, or an event of
    another kind, delegates to `undo_event`). The keyed batch result also carries `undo_event_id` (the first undo event id, or None)."""
    event = db.execute('SELECT * FROM event WHERE id=?', (event_id,)).fetchone()
    if event is None:
        raise errors.NotFound(f'No event {event_id}')
    if event['entity_kind'] not in ('item', 'item_link', 'item_provider_status'):
        return undoing.undo_event(db, event_id, via=via, actor=actor)
    key = event['operation_key']
    if key is None:
        return undoing.undo_event(db, event_id, via=via, actor=actor)
    with transaction(db):
        rows = db.execute(
            "SELECT id FROM event WHERE operation_key=? AND entity_kind IN ('item','item_link','item_provider_status') ORDER BY id DESC",
            (key,),
        ).fetchall()
        undone_ids = []
        undo_ids = []
        for row in rows:
            eid = row['id']
            result = undoing.undo_event(db, eid, via=via, actor=actor)
            if not result.get('already_undone'):
                undone_ids.append(eid)
            if result.get('undo_event_id') is not None:
                undo_ids.append(result['undo_event_id'])
    return dict(undone_event_id=event_id, undone_event_ids=undone_ids,
                already_undone=not undone_ids, undo_event_ids=undo_ids,
                undo_event_id=(undo_ids[0] if undo_ids else None))


# ---------- reads for the item page (design 3.2, 3.6, 3.8; M.10 batch B) ----------

PROVIDERS = (('bricklink', 'BrickLink'), ('rebrickable', 'Rebrickable'))      # LEGO numbers matter for colours only; item links of that provider stay in the data, not on the page
STATUS_WORDS = {'matched': 'matched', 'inferred': 'inferred', 'manual': 'manual', 'to_check': 'to check', 'born': 'catalogue number', 'own': 'own number'}
REASON_WORDS = {'no_match': 'No match found', 'no_candidate': 'To check · no candidate', 'kind_differs': 'To check · the kind differs',
                'migration': 'To check · from the migration'}
REASON_NOTES = {'no_match': 'Looked, and the provider has nothing under this number.',
                'no_candidate': 'Nothing could be placed for it yet. Add a link, or merge it into a catalogue item.',
                'kind_differs': 'The catalogue and the provider disagree on what kind of item this is.',
                'migration': 'Carried over from Brick Work 3 without a match. Add a link, or merge it into a catalogue item.'}
TABLE_WORDS = {'copy': 'copies', 'copy_figure': 'figure lines', 'copy_part': 'part lines', 'stock': 'loose stock rows', 'stock_part': 'figure part lines',
               'wish': 'wishes', 'price_observation': 'prices', 'price_current': 'current prices', 'price_watch': 'price watches', 'item_link': 'links',
               'item_provider_status': 'provider notes', 'item_property': 'properties', 'picture': 'pictures', 'photo': 'photos',
               'instruction_file': 'instruction files', 'order_line': 'order lines', 'allocation': 'allocations', 'job': 'jobs',
               'fetched_inventory_part': 'fetched part list lines', 'fetched_inventory_figure': 'fetched figure lines', 'fetched_inventory': 'fetched part lists',
               'set_preference': 'part list choices', 'identification_action': 'identification notes', 'stock_transfer': 'stock transfers', 'set_model': '3D models',
               'copy_part_substitute': 'stand-ins', 'custom_item_line': 'lines of custom parts lists'}
CONFIRMED_STATUS = identity.CONFIRMED
PREVIEW_WAIT_MS = 1500
NOT_ACTIVATED = "The catalogue isn't activated yet, so this item cannot be brought into your collection. Activate it in Tools & Admin › Catalogues & keys."


# The single place for the busy answer of a preview: use it, do not write a copy.
_BUSY = 'Brick Work is busy with something else, such as a sync or a job. Try again in a moment.'


def _is_busy(exc):
    # The single place that tells a locked or busy database: use it, do not write a copy.
    return 'locked' in str(exc) or 'busy' in str(exc)


def _not_attached(exc):
    # The single place that tells a catalogue file that is not attached: use it, do not write a copy.
    return 'no such table' in str(exc) or 'unable to open' in str(exc)


@contextmanager
def _short_wait(db):
    # The single place for the short busy timeout of a preview: use it, do not write a copy.
    wait = db.execute('PRAGMA busy_timeout').fetchone()[0]
    db.execute(f'PRAGMA busy_timeout={PREVIEW_WAIT_MS}')            # a screen must not hang behind a sync or a job that holds the write lock
    try:
        yield
    finally:
        db.execute(f'PRAGMA busy_timeout={wait}')


def _store_of(db, item_id):
    return 'main' if db.execute('SELECT 1 FROM main.item WHERE id=?', (item_id,)).fetchone() else 'catalogue'


def _colours(db, ids):
    """`{colour id: dict(name, rgb, ink)}` from the collection's colours, else the catalogue's."""
    from . import add
    found = {}
    for store in items.stores(db):
        left = [i for i in ids if i is not None and i not in found]
        for r in db.execute(f'SELECT id, name, rgb FROM {store}.color WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(left),)):
            found.setdefault(r['id'], dict(name=r['name'], rgb=r['rgb'], ink=add.colour_ink(r['rgb'])))
    return found


def merge_blocker(db, item_id):
    """Why an item cannot be merged away, in plain words, or None (design 3.6: a local item, or one the catalogue has retired)."""
    row = db.execute('SELECT origin, catalogue_retired_at, merged_into FROM main.item WHERE id=?', (item_id,)).fetchone()
    if row is None:
        return 'This item is in the catalogue and not in your collection yet, so it stays as it is.'
    if custom_items.is_custom(db, item_id):
        return custom_items.REFUSED['merge']
    if row['merged_into'] is not None:
        return 'This item is merged into another one already.'
    if row['origin'] == 'catalogue' and row['catalogue_retired_at'] is None:
        return 'This item is part of the catalogue, so it stays. Only items you added yourself, or ones the catalogue has retired, can be merged into another.'
    return None


def _provider_card(item, origin_of, provider, label, rows, statuses, colours, colour):
    # The single place that builds the Links card entries of one provider: use it, do not write a copy.
    from ..store4 import identity as ident
    mine = [r for r in rows if r['provider'] == provider]
    confirmed = [r for r in mine if r['status'] in CONFIRMED_STATUS]
    used = ident.best_item_link(confirmed, colour) if confirmed else None
    entries = []
    if item['born_provider'] == provider and item['born_key'] is not None and not any(r['provider_key'] == item['born_key'] for r in mine):
        entries.append(dict(id=None, key=item['born_key'], kind=item['born_namespace'], status='born' if origin_of == 'catalogue' else 'own', preferred=False,
                            color_id=None, scope=None, in_use=used is None))
    for r in mine:
        scope = dict(id=r['color_id'], **colours[r['color_id']]) if r['color_id'] is not None and r['color_id'] in colours else None
        entries.append(dict(id=r['id'], key=r['provider_key'], kind=r['provider_kind'], status=r['status'], method=r['method'], origin=r['origin'],
                            preferred=bool(r['preferred']), color_id=r['color_id'], scope=scope, in_use=used is not None and used['provider_key'] == r['provider_key']
                            and used['color_id'] == r['color_id'] and used['provider_kind'] == r['provider_kind']))
    for entry in entries:
        entry['status_word'] = STATUS_WORDS[entry['status']]
    unscoped = [e for e in entries if e['color_id'] is None and e['status'] in CONFIRMED_STATUS]
    return dict(provider=provider, label=label, links=entries, choose=len(unscoped) > 1,
                statuses=[dict(s, word=REASON_WORDS[s['reason']], note=REASON_NOTES[s['reason']], to=_evidence(s).get('to'))
                          for s in statuses if s['provider'] == provider])


def links(db, item_id, colour=None):
    """The Links card of an item page: per provider the keys with status, colour scope, preferred and which one answers for `colour`, plus the
    provider status rows that have no key. `editable` is False for an item that is only in the catalogue (nothing to write to yet)."""
    # New branches go into the helpers, not back into this body.
    store = _store_of(db, item_id)
    item = db.execute(f'SELECT * FROM {store}.item WHERE id=?', (item_id,)).fetchone()
    if item is None:
        raise errors.NotFound(f'No item {item_id}')
    origin_of = item['origin'] if 'origin' in item.keys() else 'catalogue'
    rows = [dict(r) for r in db.execute(f'SELECT * FROM {store}.item_link WHERE item_id=? ORDER BY color_id IS NOT NULL, provider_key', (item_id,))]
    statuses = [dict(r) for r in db.execute('SELECT * FROM main.item_provider_status WHERE item_id=? ORDER BY provider, reason', (item_id,))] if store == 'main' else []   # the catalogue file has no such table
    colours = _colours(db, {r['color_id'] for r in rows} | {colour})
    result = []
    for provider, label in PROVIDERS:
        result.append(_provider_card(item, origin_of, provider, label, rows, statuses, colours, colour))
    return dict(item_id=item_id, kind=item['kind'], editable=store == 'main', colour=colour, colour_name=(colours.get(colour) or {}).get('name'),
                providers=result, to_check=sum(1 for r in rows if r['status'] == 'to_check') + sum(1 for s in statuses if s['status'] == 'to_check'),
                local=origin_of == 'local', unidentified=not _identified(db, item_id, store, item) and not custom_items.is_custom(db, item_id),
                merge_blocker=merge_blocker(db, item_id), variant_blocker=variant_blocker(db, item_id))


def _identified(db, item_id, store, item):
    if item['born_key'] is not None:
        return True
    return bool(db.execute(f"SELECT 1 FROM {store}.item_link WHERE item_id=? AND provider='bricklink' AND status IN ({items.CONFIRMED_SQL})", (item_id,)).fetchone())


def _item_row(db, item_id):
    for store in items.stores(db):
        row = db.execute(f'SELECT name, born_key, kind FROM {store}.item WHERE id=?', (item_id,)).fetchone()
        if row:
            return row
    return None


def _item_name(db, item_id):
    # The single place for an item's name in a refusal sentence: use it, do not write a copy.
    row = _item_row(db, item_id)
    return (row['name'] or row['born_key'] or f'item {item_id}') if row else f'item {item_id}'


def _both_items_sentence(text, closing):
    # The single place that turns the 'holds ... for both items' refusal into words: use it, do not write a copy.
    sentence = re.sub(r'^copy \S+ holds', 'One of your copies holds', text.split(' · ')[0])
    sentence = re.sub(r'^loose figure \S+ holds', 'One of your loose figures holds', sentence)
    sentence = re.sub(r'^fetched (part|figure) list \S+ holds', r'A fetched \1 list holds', sentence)
    return sentence + closing


def _job_wait(text, then):
    """The refusal for a job in flight: names the job (from `store4.merge._refuse_active_jobs`' text) and says to wait. A BrickLink or
    Rebrickable fetch job has no cancel. Two cancels exist: Jobs' Cancel for a bulk action not started yet (a batched `item` job, queued or
    waiting for budget) and an instruction download's own Cancel (not while it runs); every other job just finishes."""
    found = re.match(r'job (\d+) \((\w+), ([^,)]+)(, batched)?\)(?: and (\d+) more)?', text)
    if not found:
        return f'A job for one of these items is still running. Wait for it to finish, then {then}.'
    number, kind, state, batched, more = found.group(1), found.group(2), found.group(3), bool(found.group(4)), found.group(5)
    hint = ''
    if kind == 'item' and batched and state in ('queued', 'waiting_for_budget'):
        hint = ', or cancel the bulk action in Jobs'
    elif kind == 'instruction_download' and state != 'running' and not more:
        hint = ', or cancel the download where you started it'
    if more:                                                   # #1250: every job in flight is counted, not only the first
        jobs = f'job {number} and {more} more'
        return f'Jobs for these items are still in flight ({jobs}). Wait for them to finish{hint}, then {then}.'
    what = {'waiting to retry': 'is waiting to retry', 'queued': 'is queued', 'waiting_for_budget': "is waiting for the day's budget"}.get(state, 'is still running')
    return f'A job for one of these items {what} (job {number}). Wait for it to finish{hint}, then {then}.'


def explain_refusal(db, text, loser=None, survivor=None):
    """A `MergeRefused` message in plain words for the merge screen (the refusals of design 3.6)."""
    name = lambda item_id: _item_name(db, item_id)
    if 'live catalogue item' in text:
        return f'{name(loser)} is part of the catalogue, so it cannot be merged into another item. Only items you added yourself, or ones the catalogue has retired, can be.'
    if 'merged itself' in text:
        return f'{name(survivor)} was merged into another item already. Pick the item it was merged into.'
    if 'merged already' in text:
        return f'{name(loser)} is merged into another item already.'
    if 'into itself' in text:
        return 'An item cannot be merged into itself. Pick another item.'
    if ' is a ' in text and 'merges only into one of its own kind' in text:
        a, b = _item_row(db, loser), _item_row(db, survivor)
        return f'{name(loser)} is a {a["kind"]} and {name(survivor)} is a {b["kind"]}. An item merges only into one of its own kind; change the kind first.'
    if 'still in flight' in text or 'in flight' in text:
        return _job_wait(text, 'merge')
    if ' holds ' in text and 'for both items' in text:
        return _both_items_sentence(text, '. Correct that line by hand first, then merge again.')
    if 'dangling' in text:
        return 'The merge would leave a row pointing at nothing, so nothing was changed.'
    return text[0].upper() + text[1:]


def merge_preview(db, loser, survivor):
    """What `merge_in` would do, without doing it: runs the merge in a transaction and rolls it back (a write connection is needed).

    `dict(ok, refusal, rows, dropped, counts)`: `rows` = `[(table words, rows changed)]` biggest first; `dropped` = rows the survivor already
    has (kept as they are, the loser's go); `refusal` = plain-words reason, or None."""
    via, actor = origin()
    out = dict(ok=False, refusal=None, busy=False, rows=[], dropped=0, counts={})
    with _short_wait(db):
        try:
            db.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as exc:
            if not _is_busy(exc):
                raise
            out['busy'] = True
            out['refusal'] = _BUSY
            return out
    try:
        try:
            counts = moves.merge_in(db, int(loser), int(survivor), via=via, actor=actor, operation_key=None)['counts']
        except MergeRefused as exc:
            out['refusal'] = explain_refusal(db, str(exc), int(loser), int(survivor))
        except CatalogueError:
            out['refusal'] = NOT_ACTIVATED
        else:
            rows = [(TABLE_WORDS.get(t, t.replace('_', ' ')), c.get('moved', 0) + c.get('inserted', 0)) for t, c in counts.items() if t != 'item']
            out.update(ok=True, counts=counts, rows=sorted([r for r in rows if r[1]], key=lambda r: (-r[1], r[0])),
                       dropped=sum(c.get('deleted', 0) for c in counts.values()))
    finally:
        db.execute('ROLLBACK')
    return out


# ---------- change variant (issue #151): the screen's reads; the change itself is `change_item_variant` ----------

VARIANT_KINDS = ('minifigure', 'part')


def variant_blocker(db, item_id):
    """Why an item has no Change variant screen, in plain words, or None: a live catalogue figure or part of the collection that is not merged.
    (The rules of the change itself, such as a set, stay with the preview; a set, an item of yours or a retired one is merged or left alone here.)"""
    row = db.execute('SELECT kind, origin, catalogue_retired_at, merged_into FROM main.item WHERE id=?', (item_id,)).fetchone()
    if row is None:
        return 'This item is in the catalogue and not in your collection yet, so there is nothing to change.'
    if custom_items.is_custom(db, item_id):
        return custom_items.REFUSED['variant']
    if row['merged_into'] is not None:
        return 'This item is merged into another one already.'
    if row['kind'] not in VARIANT_KINDS:
        return 'Only a figure or a part changes variant.'
    if not variant.live_catalogue_item(row):
        return 'Only an item of the live catalogue changes variant. An item you added yourself, or one the catalogue has retired, is merged into the item it is.'
    return None


def _live_variant(db, item_id, kind):
    """True when `item_id` is a live catalogue item of `kind` that is not merged (in the collection or only in the catalogue)."""
    row = db.execute('SELECT kind, origin, catalogue_retired_at, merged_into FROM main.item WHERE id=?', (item_id,)).fetchone()
    if row is not None:
        return row['kind'] == kind and row['origin'] == 'catalogue' and row['catalogue_retired_at'] is None and row['merged_into'] is None
    if has_catalogue(db):
        row = db.execute('SELECT kind, retired_at FROM catalogue.item WHERE id=?', (item_id,)).fetchone()
        return row is not None and row['kind'] == kind and row['retired_at'] is None
    return False


def _shown(db, found):
    # The single place that decorates found items for the merge and variant screens: use it, do not write a copy.
    decorated = {r['item_id']: r for r in collection.decorate(db, [dict(item_id=f['item_id']) for f in found])}
    return [dict(f, name=decorated[f['item_id']].get('name'), number_text=decorated[f['item_id']].get('number_text'), image=decorated[f['item_id']].get('image'),
                 kind=decorated[f['item_id']].get('kind'), year=decorated[f['item_id']].get('year')) for f in found]


def variants(db, item_id, text, limit=12):
    """The items this one may change to, `[dict(item_id, name, number_text, image, kind, year, how)]`: live catalogue items of the same kind, never itself.

    With no text, the suggestions: items that hold one of this item's BrickLink numbers (any colour scope; `how` = `same_number`) and items named by
    one of its links to check (`to_check`). With text, the number or name search of the merge page, narrowed to live catalogue items of the kind."""
    row = db.execute('SELECT * FROM main.item WHERE id=?', (item_id,)).fetchone()
    if row is None:
        raise errors.NotFound(f'No item {item_id}')
    text = (text or '').strip()
    if text:
        found = [dict(item_id=r['item_id'], how=r['how']) for r in survivors(db, item_id, text, limit=limit * 4)]
    else:
        keys = {r[0] for r in db.execute("SELECT provider_key FROM main.item_link WHERE item_id=? AND provider='bricklink'", (item_id,))}
        if row['born_provider'] == 'bricklink' and row['born_key'] is not None:
            keys.add(row['born_key'])
        found = {}
        for store in items.stores(db):
            for other in db.execute(f"""SELECT item_id FROM {store}.item_link WHERE provider='bricklink' AND item_id!=? AND provider_key IN (SELECT value FROM json_each(?))
                                        UNION SELECT id FROM {store}.item WHERE born_provider='bricklink' AND id!=? AND born_key IN (SELECT value FROM json_each(?)) ORDER BY 1""",
                                    (item_id, json.dumps(sorted(keys)), item_id, json.dumps(sorted(keys)))):
                found.setdefault(other[0], 'same_number')
        for link in db.execute("SELECT provider, provider_kind, provider_key FROM main.item_link WHERE item_id=? AND status='to_check' ORDER BY id", (item_id,)):
            for store in items.stores(db):
                named = db.execute(f'SELECT id FROM {store}.item WHERE born_provider=? AND born_namespace=? AND born_key=?', (link['provider'], link['provider_kind'], link['provider_key'])).fetchone()
                if named:
                    found.setdefault(named['id'], 'to_check')
                    break
        found = [dict(item_id=i, how=how) for i, how in sorted(found.items(), key=lambda kv: (kv[1] != 'same_number', kv[0]))]
    found = [f for f in found if f['item_id'] != item_id and _live_variant(db, f['item_id'], row['kind'])][:limit]
    return _shown(db, found)


def explain_variant_refusal(db, text, from_id, to_id):
    """A `MergeRefused` message of the change of a variant in plain words for its screen (the refusals of issue #151)."""
    name = lambda item_id: _item_name(db, item_id)
    live = re.match(r'item (\d+) is not a live catalogue item', text)
    if live:
        return (f'{name(int(live.group(1)))} is not a live catalogue item: you added it yourself, or the catalogue has retired it. '
                'Only live catalogue items change variant. Merge it into the item it is instead.')
    since = re.match(r'item (\d+) was merged \(into (\d+)\) since the change of variant', text)
    if since:
        return f'{name(int(since.group(1)))} was merged into {name(int(since.group(2)))} since the variant was changed. Undo that merge first, then undo this change.'
    if 'become itself' in text:
        return 'An item cannot change to itself. Pick the other variant.'
    if 'is merged already' in text:
        return f'{name(from_id)} is merged into another item already.'
    if 'is merged (into' in text:
        return f'{name(to_id)} was merged into another item already. Pick the item it was merged into.'
    if 'its own kind' in text:
        return f'{name(from_id)} and {name(to_id)} are not the same kind. A variant changes only to one of its own kind.'
    if 'set cannot change variant' in text:
        return 'A set cannot change variant: the part list of a copy belongs to its set.'
    if 'in flight' in text:
        return _job_wait(text, 'change the variant')
    if ' holds ' in text and 'for both items' in text:
        return _both_items_sentence(text, '. Correct that line by hand first, then change the variant.')
    if ' would meet ' in text:
        what = 'loose stock row' if text.startswith('stock') else 'wish'
        return (f'One of your {what}s would meet a {what} you already have of {name(to_id)} (the same colour, condition, lot and storage, or the same wishlist and colour). '
                'Rows are never added up silently: change or archive one of them first, then change the variant.')
    if 'holds a fetched part list' in text:
        return 'A row holds a fetched part list of this item. Switch its part list first, then change the variant.'
    if 'is in neither the collection nor the catalogue' in text or 'not in this collection' in text:
        return 'That item is not in your collection or the catalogue.'
    if 'dangling' in text:
        return 'The change would leave a row pointing at nothing, so nothing was changed.'
    return text[0].upper() + text[1:]


def variant_preview(db, from_id, to_id):
    """What `change_item_variant` would do, without doing it (a write connection is needed, as for `merge_preview`).

    `dict(ok, refusal, busy, rows, photos, number, counts)`: `rows` = `[(label, n)]` for the rows that move, zeros included (loose stock, the lines of
    figures or parts in copies, wishes); `photos` = the photos that go with the stock; `number` = BrickLink's number that follows, or None."""
    out = dict(ok=False, refusal=None, busy=False, rows=[], photos=0, number=None, counts={})
    with _short_wait(db):
        try:
            counts = variant.preview_change_variant(db, int(from_id), int(to_id))
        except sqlite3.OperationalError as exc:
            if _not_attached(exc):
                out['refusal'] = NOT_ACTIVATED                       # the catalogue file is gone or unreadable
            elif not _is_busy(exc):
                raise
            else:
                out.update(busy=True, refusal=_BUSY)
        except MergeRefused as exc:
            out['refusal'] = explain_variant_refusal(db, str(exc), int(from_id), int(to_id))
        except CatalogueError:
            out['refusal'] = NOT_ACTIVATED
        else:
            moved = lambda table: sum(counts['counts'].get(table, {}).get(op, 0) for op in ('changed', 'inserted'))
            kind = (db.execute('SELECT kind FROM main.item WHERE id=?', (int(from_id),)).fetchone() or ['part'])[0]
            rows = [('Loose figures' if kind == 'minifigure' else 'Loose parts', moved('stock'))]
            rows += [('Figure lines in copies', moved('copy_figure'))] if kind == 'minifigure' else [('Part lines in copies', moved('copy_part')), ('Part lines in figures', moved('stock_part'))]
            out.update(ok=True, rows=rows + [('Wishes', moved('wish'))], photos=moved('photo'), number=counts['number'], counts=counts['counts'])
    return out


def unmerge_blocker(db, merge_id):
    """Why a merge cannot be taken back, in plain words, or None: the checks of `unmerge_in`, read-only."""
    merge = db.execute('SELECT * FROM main.item_merge WHERE id=?', (merge_id,)).fetchone()
    if merge is None or merge['undone_at'] is not None:
        return 'This merge was undone already.'
    loser, survivor = merge['merged_id'], merge['survivor_id']
    row = db.execute('SELECT merged_into FROM main.item WHERE id=?', (loser,)).fetchone()
    redirect = db.execute('SELECT new_id FROM main.item_redirect WHERE old_id=?', (loser,)).fetchone()
    if row is None or row['merged_into'] != survivor or redirect is None or redirect['new_id'] != survivor:
        return 'The item is not merged into this one any more.'
    try:
        moves._refuse_active_jobs(db, loser, survivor)
    except MergeRefused as exc:
        return _job_wait(str(exc), 'unmerge')
    receipt = json.loads(merge['receipt_json'])
    log = RowLog(db, receipt['changes'] if isinstance(receipt, dict) else receipt)
    changed = log.verify()
    if changed is not None:
        return (f'The {TABLE_WORDS.get(changed["t"], changed["t"].replace("_", " "))} it moved changed after the merge, so they cannot be put back safely. '
                'Undo the later change first, then unmerge.')
    known = receipt.get('dependents', {}) if isinstance(receipt, dict) else {}
    for table, keys in moves._dependents(db, log).items():
        if set(keys) - set(known.get(table, ())):
            return (f'New {TABLE_WORDS.get(table, table.replace("_", " "))} were added to rows the merge moved, so they cannot be put back safely. '
                    'Undo the later change first, then unmerge.')
    return None


def merged_into(db, item_id):
    """The merges still standing into an item: `[dict(merge_id, merged_id, name, number_text, at, via, blocker, counts)]`, newest first."""
    result = []
    for m in db.execute('SELECT * FROM main.item_merge WHERE survivor_id=? AND undone_at IS NULL ORDER BY id DESC', (item_id,)):
        shown = collection.decorate(db, [dict(item_id=m['merged_id'])])[0]
        counts = {}
        try:
            receipt = json.loads(m['receipt_json'])
            for change in receipt['changes']:
                counts[change['t']] = counts.get(change['t'], 0) + 1
        except (ValueError, KeyError, TypeError):
            pass
        rows = sorted(((TABLE_WORDS.get(t, t), n) for t, n in counts.items() if t != 'item'), key=lambda r: (-r[1], r[0]))
        result.append(dict(merge_id=m['id'], merged_id=m['merged_id'], name=shown.get('name'), number_text=shown.get('number_text'), image=shown.get('image'),
                           at=m['at'], via=m['via'], blocker=unmerge_blocker(db, m['id']), rows=rows[:4]))
    return result


def _typed_survivors(db, row, loser, text, limit):
    # The single place that finds the merge targets a typed text names: use it, do not write a copy.
    found = [dict(item_id=f['item_id'], how=f['matched_by']) for f in items.find(db, row['kind'], text, limit=limit + 1)]      # exact numbers first
    try:                                                        # then the Add search: names and sizes (without an active catalogue it cannot run)
        found += [dict(item_id=h['item_id'], how='search') for h in add.search(db, row['kind'], text)['items'] if h['item_id'] is not None]   # a box pick not made yet is no merge target
    except errors.CatalogueNotLoaded:
        pass
    tokens = re.findall(r'[^\W_]+', text.lower())              # local items by name or number, which the size search leaves out
    if tokens:
        clause, args = add._name_clause(tokens)
        found += [dict(item_id=r[0], how='search') for r in db.execute(
            f"SELECT id FROM main.item WHERE origin='local' AND kind=? AND merged_into IS NULL AND {clause} ORDER BY name, id LIMIT 20", (row['kind'], *args))]
    if not add.catalogue_is_active(db):          # nothing can be projected: offer only what is in the collection
        kept = {r[0] for r in db.execute('SELECT id FROM main.item WHERE id IN (SELECT value FROM json_each(?))', (json.dumps([f['item_id'] for f in found]),))}
        found = [f for f in found if f['item_id'] in kept]
    seen = {loser, *custom_items.numbers(db, [f['item_id'] for f in found])}                  # a custom set is never merged into
    return [f for f in found if not (f['item_id'] in seen or seen.add(f['item_id']))][:limit]


def survivors(db, loser, text, limit=12):
    """Items the user may merge `loser` into: those a typed number finds, or (with no text) the candidates the Unresolved list names.
    `[dict(item_id, name, number_text, image, kind, how)]`, same kind as the loser, never the loser."""
    # New branches go into the helpers, not back into this body.
    row = db.execute('SELECT * FROM main.item WHERE id=?', (loser,)).fetchone()
    if row is None:
        raise errors.NotFound(f'No item {loser}')
    text = (text or '').strip()
    if text:
        found = _typed_survivors(db, row, loser, text, limit)
    else:
        found = [dict(item_id=c['item_id'], how=c['how']) for c in _candidates(db, row)]
    return _shown(db, found)
