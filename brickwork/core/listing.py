"""Shared collection filtering and stable keyset pagination, without database reads. Conditions and statuses are words (design 5.1);
a search takes the Rebrickable number and the BrickLink number (`also`)."""
import base64
from decimal import Decimal
import hashlib
import json
import re

from . import build_state
from .errors import BadRequest, UnknownFilter

FILTERS = set('type condition status build_state storage place flag flags tag has stock lot problem duplicates theme category year colour inventory item_no archived under_max since color_id source guide currency kind state entity field copy_id source_id item_type completes has_file owned spare parent bricklink_order_id via undoable failed list missing_over'.split())
SORTS = set('number name year quantity missing damaged used_price colour index ranking added build_state'.split())


def natural(value):
    return [(1, int(v)) if v.isdigit() else (0, v.casefold()) for v in re.split(r'(\d+)', str(value or ''))]


def number_key(value):
    """The sort key of an item number: numbers with digits first, by their digit runs as numbers (7286-2 before 7286-10), a number
    starting with a digit before one starting with anything else; then numbers without digits, alphabetically without regard to case;
    then empty numbers."""
    text = str(value or '')
    if not text:
        return (2, 0, ())
    parts = re.split(r'([0-9]+)', text.casefold())
    if len(parts) == 1:
        return (1, 0, (parts[0],))
    return (0, 0 if parts[0] == '' else 1, tuple(int(p) if i % 2 else p for i, p in enumerate(parts)))


def _build_states(r):
    """The build states of a row's copies ('' = not set): a list row holds them as a list, a single copy's record is asked as a screen asks it (#1819)."""
    held = r.get('build_state')
    return (held or ['']) if isinstance(held, list) else [build_state.shown(r) or '']


def _value(r, key):
    if key == 'ranking':
        rank = r.get('ranking', [0, 0, '0', '0', 0, '', ''])
        return (rank[0], rank[1], Decimal(rank[2]), Decimal(rank[3]), rank[4], rank[5], rank[6])
    if key == 'used_price':
        p = r.get('price')
        return (p[0], float(p[1])) if p else ('', 0)
    if key == 'missing':
        return float(r.get('missing') or 0) + float(r.get('damaged') or 0)
    if key in ('quantity', 'year', 'damaged', 'index'):
        return float(r.get(key) or 0)
    if key == 'added':                          # #226: an ISO time, the newest copy's on a list row, a record's own on the API
        return str(r.get('added') or r.get('created_at') or '')
    if key == 'number':
        return number_key(r.get('number'))
    if key == 'build_state':                    # #1819: the row's copy that comes first in the order
        return min(build_state.ORDER.index(state) for state in _build_states(r))
    return natural(r.get(key))


def compare(a, b, key):
    x, y = _value(a, key), _value(b, key)
    return (x > y) - (x < y)


def ordered(rows, sort, direction, group=''):
    """`rows` in `comparator`'s order, by keys: each row's values are computed once, not once per comparison.

    Stable sorts from the least significant key to the most: the tie-breaks (number, then id, read only where numbers tie), the sort
    key (reversed where the comparator negates it), rows with a price first for `used_price`, then the group. Python's sort is stable,
    also with `reverse`, so the order is the comparator's."""
    rows = list(rows)
    numbers = [_value(r, 'number') for r in rows]
    order = sorted(range(len(rows)), key=numbers.__getitem__)
    start = 0
    while start < len(order):                          # equal numbers: the id breaks the tie
        end = start + 1
        while end < len(order) and numbers[order[end]] == numbers[order[start]]:
            end += 1
        if end - start > 1:
            order[start:end] = sorted(order[start:end], key=lambda k: _value(rows[k], 'id'))
        start = end
    primary = numbers if sort == 'number' else [_value(r, sort) for r in rows]
    order.sort(key=primary.__getitem__, reverse=direction == 'desc' or sort == 'missing')
    if sort == 'used_price':
        order.sort(key=lambda k: not rows[k].get('price'))
    if group:
        grouped = [_value(r, group) for r in rows]
        order.sort(key=grouped.__getitem__)
    return [rows[k] for k in order]


def comparator(sort, direction, group=''):
    def order(a, b):
        grouped = compare(a, b, group) if group else 0
        absent = (not a.get('price')) - (not b.get('price')) if sort == 'used_price' else 0
        return grouped or absent or compare(a, b, sort) * (-1 if direction == 'desc' or sort == 'missing' else 1) or compare(a, b, 'number') or compare(a, b, 'id')
    return order


def _haystack(r):
    # single place, use it rather than writing a copy: the text a search reads
    return ' '.join(str(r.get(k) or '') for k in ('name', 'number', 'also', 'colour', 'category', 'theme', 'year')).casefold()


def _text_matches(r, query, full, partial, rest):
    # single place, use it rather than writing a copy: #41, a size in the query matches by size key; the remaining words match the text as before
    if full or partial:
        from .size_search import matches as size_matches
        if not size_matches(r.get('name') or '', full, partial):
            return False
        text = _haystack(r)
        return not any(word.casefold() not in text for word in rest.split())
    return query.strip().casefold() in _haystack(r)


def _inventory(r, key, value, filters):
    types = ('M', '?') if value == 'figures' else ('M', '?', 'I', 'O') if value == 'parts' else ('I', 'O')
    return (r.get('type') in types) == (value != 'parts')


def _problem(r, key, value, filters):
    held = 'in_sets_' + value if str(filters.get('stock')) == 'sets' and 'in_sets_' + value in r else value     # #463: the pieces inside sets under In sets
    return not float(r.get(held) or 0) <= 0                     # as the old arm: a NaN count keeps the row


def _is_flag(r, key, value, filters):
    return str(bool(r.get(key))).lower() == value


def _archived(r, key, value, filters):
    return value != 'only' or bool(r.get('archived_at'))


def _since(r, key, value, filters):
    return str(r.get('updated_at') or r.get('created_at') or r.get('at') or r.get('added_at') or '') >= value


def _under_max(r, key, value, filters):
    if 'max_state' in r:
        return r['max_state'] == ('under' if value == 'true' else 'over')
    if not r.get('price') or r.get('max_price') is None:
        return False
    from .planning import max_comparison                 # no rates here, so amounts in different or unrecorded currencies pass neither
    state, _ = max_comparison(r, price=dict(currency=r['price'][0], price=r['price'][1]))
    return state == ('under' if value == 'true' else 'over')


def _entity(r, key, value, filters):
    return str(r.get('entity') or '').startswith(value)


def _build_state(r, key, value, filters):
    wanted = build_state.BACKLOG if value == 'backlog' else ('',) if value == 'not_set' else (value,)
    return any(state in wanted for state in _build_states(r))


MISSING_OVER_MAX = 1000000


def _missing_over_value(value):
    """`missing_over` is a whole number from 0 to MISSING_OVER_MAX, written in ASCII digits; anything else is refused."""
    if not re.fullmatch(r'[0-9]{1,7}', value) or int(value) > MISSING_OVER_MAX:
        raise UnknownFilter('Unknown filter value')
    return int(value)


def _missing_over(r, key, value, filters):
    return float(r.get('missing_parts') or 0) > int(value)     # parts only, never figures


_PREDICATES = {'missing_over': _missing_over, 'build_state': _build_state, 'inventory': _inventory, 'problem': _problem, 'duplicates': _is_flag, 'archived': _archived, 'since': _since,
               'under_max': _under_max, 'entity': _entity, **{k: _is_flag for k in ('completes', 'has_file', 'owned', 'spare', 'undoable', 'failed')}}


def _filter_passes(r, key, value, filters):
    # single place, use it rather than writing a copy: one filter against one row; the guarded arms fall through to the membership test
    if key in _PREDICATES:
        return _PREDICATES[key](r, key, value, filters)
    if key == 'lot' and value == 'any':
        lots = r.get('lot', [])
        return any(str(x) != 'null' for x in (lots if isinstance(lots, list) else [lots]))
    if key == 'colour' and '_api_colour_id' in r:
        return r['_api_colour_id'] == value
    target = 'flags' if key in ('tag', 'has') else 'flag_ids' if key == 'flag' else 'number' if key == 'item_no' else 'type' if key == 'item_type' else key
    actual = r.get(target, '')
    actual = actual if isinstance(actual, list) else [actual]
    value = '' if key == 'status' and value == 'unknown' else value               # words are stored and served (design 5.1)
    return value in [str(x) for x in actual]


def filter_rows(rows, query='', filters=None, sort='number', direction='asc', group=''):
    filters = filters or {}
    if set(filters) - FILTERS or sort not in SORTS or direction not in ('asc', 'desc') or group and group not in SORTS:
        raise UnknownFilter('Unknown filter, sort or direction')
    choices = {'inventory': {'parts', 'figures', 'instructions'}, 'problem': {'missing', 'damaged'},
               'duplicates': {'true', 'false'}, 'archived': {'include', 'only'},
               'under_max': {'true', 'false'}, 'build_state': {*filter(None, build_state.ORDER), 'backlog', 'not_set'},
               **{k: {'true', 'false'} for k in ('completes', 'has_file', 'owned', 'spare', 'undoable', 'failed')}}
    if any(filters.get(key) not in (None, '') and str(filters[key]) not in values for key, values in choices.items()):
        raise UnknownFilter('Unknown filter value')
    if filters.get('missing_over') not in (None, ''):
        _missing_over_value(str(filters['missing_over']))
    from .size_search import parse
    full, partial, rest = parse(query)
    # New branches go into the helpers above, not back into this body.
    return ordered((r for r in rows if _text_matches(r, query, full, partial, rest) and all(
        _filter_passes(r, key, str(v), filters) for key, v in filters.items() if v is not None and v != '')
        and (filters.get('archived') in ('include', 'only') or not r.get('archived_at'))), sort, direction, group)


def paginate(rows, *, cursor=None, limit=50, sort='number', direction='asc', signature=''):
    try:
        if isinstance(limit, bool): raise ValueError()
        limit = int(limit)
        if not 1 <= limit <= 200: raise ValueError()
    except (TypeError, ValueError):
        raise BadRequest('Limit must be between 1 and 200') from None
    stamp = hashlib.sha256(json.dumps([sort, direction, signature]).encode()).hexdigest()
    total = len(rows)
    if cursor:
        try:
            decoded = json.loads(base64.urlsafe_b64decode(cursor + '=' * (-len(cursor) % 4)))
            if decoded['signature'] != stamp or not isinstance(decoded['after'], dict): raise ValueError()
            order = comparator(sort, direction)
            rows = [r for r in rows if order(r, decoded['after']) > 0]
        except (ValueError, TypeError, KeyError):
            raise BadRequest('Invalid cursor') from None
    selected = rows[:limit]
    after = None
    if len(rows) > limit:
        anchor = {k: selected[-1].get(k) for k in ('id', 'number', sort, 'price', 'damaged')}
        if sort == 'build_state':                     # a sealed copy's own record says so in completeness, which the cursor does not hold
            anchor[sort] = _build_states(selected[-1])
        after = base64.urlsafe_b64encode(json.dumps({'signature': stamp, 'after': anchor}).encode()).decode().rstrip('=')
    return {'data': selected, 'page': {'next_cursor': after, 'limit': limit, 'total': total}}
