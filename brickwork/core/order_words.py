"""What each save of an order did, in plain words (#1801). `ACTIONS` is the single place for these words.

A sentence comes from the facts of the event's receipt; a receipt that lacks one gets the plain sentence of its action. Item numbers and the
line counts of saved documents are read in bulk, so 200 saves take as many queries as one.
"""
import json

from . import ledger

TABLES = ('purchase_order', 'order_document', 'order_line', 'allocation')
SOURCES = dict(email='Email', xml='XML', api='BrickLink order')
NOUNS = dict(part='part', set='set', minifigure='minifigure')


def _count(number, one):
    return f'{number} {one}' if number == 1 else f'{number} {one}s'


# ---------- the words ----------

def _imported(f):
    if not f:
        return 'Order imported'
    return f"{f['source']} imported · {_count(f['lines'], 'line')}" + (f" · {f['unplaced']} to match" if f['unplaced'] > 0 else '')


def _matched(f):
    if not f:
        return 'Line matched'
    return f"Line {f['line']} matched" + (f" to {f['thing']}" if f['thing'] else '')


def _saved(f):
    return f"{_count(f['lines'], 'line')} saved" if f and f['lines'] else 'Lines saved'


def _counted(f):
    if not f or not f['quantity']:
        return 'Count saved'
    return f"{_count(f['quantity'], 'piece')} counted" if f['quantity'] > 0 else f"Count lowered by {_count(-f['quantity'], 'piece')}"


def _allocated(f):
    if not f:
        return 'Pieces allocated'
    parts = [f"{_count(f['copies'] + f['loose'], 'piece')} allocated"]
    if f['copies']:
        parts.append(f"{f['copies']} to {_count(f['sets'], 'set')}")
    if f['loose']:
        parts.append(f"{f['loose']} to loose stock")
    return ' · '.join(parts)


def _held(f):
    if not f:
        return 'Line put on hold'
    return f"Line {f['line']} put on hold" + (f" · {f['thing']}" if f['thing'] else '')


def _released(f):
    if not f:
        return 'Line released'
    return f"Line {f['line']} released" + (f" · {f['thing']}" if f['thing'] else '')


ACTIONS = {
    'import': ('Import and review', _imported),
    'match': ('Import and review', _matched),
    'review': ('Import and review', lambda f: 'Line review finished'),
    'reopen': ('Import and review', lambda f: 'Line review reopened'),
    'save': ('Import and review', _saved),
    'received': ('Counted', _counted),
    'allocate': ('Allocated', _allocated),
    'hold': ('On hold', _held),
    'release': ('On hold', _released),
    'reconcile': ('Order changed', lambda f: 'Order marked reconciled'),
    'currency': ('Order changed', lambda f: f"Currency set to {f['currency']}" if f else 'Currency set'),
}
UNKNOWN = ('Order changed', lambda f: 'Order changed')                        # never the internal name


# ---------- the facts ----------

def _int(value):
    if type(value) is not int:
        raise ValueError('not a whole number')
    return value


def _row(rows, wanted):
    return next(now for table, _, now in rows if table == wanted)


def _import_facts(rows, context):
    return dict(source=SOURCES[_row(rows, 'order_document')['source']], lines=_int(context['lines']), unplaced=_int(context['unplaced']))   # a revived document was there before


def _line_facts(rows, context):
    row = _row(rows, 'order_line')
    item, colour = (None if row[k] is None else _int(row[k]) for k in ('item_id', 'color_id'))
    return dict(line=_int(row['line_no']), item=None if item is None else (item, colour), thing=None)


def _allocation_facts(rows, context):
    made = [now for table, was, now in rows if table == 'allocation' and was is None]
    if not made or any(r['target_kind'] not in ('copy', 'stock') for r in made):
        raise ValueError('no allocation')
    copies = [r for r in made if r['target_kind'] == 'copy']
    return dict(copies=sum(_int(r['qty']) for r in copies), sets=len({r['copy_id'] for r in copies}), loose=sum(_int(r['qty']) for r in made if r['target_kind'] == 'stock'))


def _currency_facts(rows, context):
    currency = _row(rows, 'purchase_order')['currency']
    if not isinstance(currency, str) or not currency:
        raise ValueError('no currency')
    return dict(currency=currency)


READERS = {
    'import': _import_facts,
    'match': _line_facts,
    'save': lambda rows, context: dict(document=_int(context['document_id']), lines=0),
    'received': lambda rows, context: dict(quantity=_int(context['quantity'])),
    'allocate': _allocation_facts,
    'hold': _line_facts,
    'release': _line_facts,
    'currency': _currency_facts,
}


def _facts(event):
    """What the receipt of an order save records, or None when a fact is missing in it (or the action needs none)."""
    read = READERS.get(event['field'])
    if read is None:
        return None
    try:
        rows = ledger._receipt_rows(event, TABLES)
        context = next((r for t in json.loads(event['new_value']) if t['table'] == 'context' for r in t['rows']), {})
        return read(rows, context)
    except (AttributeError, KeyError, StopIteration, TypeError, ValueError):
        return None


def sentences(db, ids):
    """`{event id: dict(group, sentence)}` of the order saves among these events."""
    from . import items
    events = db.execute("SELECT id,field,old_value,new_value FROM main.event WHERE entity_kind='orders' AND id IN (SELECT value FROM json_each(?))",
                        (json.dumps(list(ids)),)).fetchall()
    facts = {e['id']: _facts(e) for e in events}
    found = [f for f in facts.values() if f]
    documents = sorted({f['document'] for f in found if 'document' in f})
    counts = dict(db.execute('''SELECT document_id,count(*) FROM main.order_line WHERE paired_line_id IS NULL AND document_id IN (SELECT value FROM json_each(?))
                                GROUP BY document_id''', (json.dumps(documents),)).fetchall())
    wanted = {f['item'] for f in found if f.get('item')}
    labels = items.labels(db, wanted) if wanted else {}
    for f in found:
        if 'document' in f:
            f['lines'] = counts.get(f['document'], 0)
        label = labels.get(f.get('item'))
        if label and (label.number or label.name):
            f['thing'] = f"{NOUNS.get(label.kind, 'item')} {label.number or label.name}"
    words = {e['id']: ACTIONS.get(e['field'], UNKNOWN) for e in events}
    return {i: dict(group=group, sentence=say(facts[i])) for i, (group, say) in words.items()}


def worded(db, rows):
    """An order's history rows with their words (`ledger.worded`)."""
    return ledger.worded(rows, sentences(db, [r['id'] for r in rows]))
