"""Compact display-only Collection records; no database reads or writes.

Positional fields avoid repeating keys thousands of times. Filter defaults are
omitted and restored by the shared browser decoder. Private instance metadata
never leaves the server; instance ids remain available for bulk actions.

4.0 (M.8b): a row is an item id (`item_id`), conditions and statuses are words (design 5.1), and a screen writes the
number as `core.items` says (Rebrickable number first, the BrickLink number beside it where it differs, a local BrickLink-born item marked):
`number`, `also` (the BrickLink number where it differs) and `source` (`bricklink` for a local BrickLink-born item, `custom` for a custom set), put together by the
browser; a search takes both numbers. An unidentified item has no number and shows its name.
"""
import json
from markupsafe import Markup
from . import build_state
from .collection import defects
from ..web.formatting import money, short_age

FIELDS = ('type number name colour color_id rgb ink category theme year quantity missing damaged in_sets image unresolved entity ids condition status storage place '
          'flags lot duplicates price lot_links defects price_basis missing_parts missing_figures pdf_available max_price subtheme tags item_id also source added in_sets_missing in_sets_damaged in_sets_defects bars via list still build_state copies').split()
DEFAULTS = {18: [''], 19: [''], 20: ['null'], 21: ['null'], 22: [], 23: ['null'], 43: [], 44: [], 46: ['']}   # what the browser decoder restores for an omitted field
KEYS = [str(i) for i in range(len(FIELDS))]
EMPTY = (None, '', False, 0, [])


def decode(records):
    """Packed records back to field-named rows with `id` and `index`; single place, use it rather than writing a copy."""
    return [dict(zip(FIELDS, [record.get(KEYS[i], DEFAULTS.get(i)) for i in range(len(FIELDS))]), id=str(i), index=i) for i, record in enumerate(records)]


def _head(r, wish, wanted, missing):
    """Fields 0-17: identity and counts; single place, use it rather than writing a copy."""
    return [r['item_type'], r.get('item_no') or '', r.get('name'), r.get('color_name'),
            r.get('color_id'), r.get('rgb'), r.get('ink'), r.get('category'),
            r.get('theme'), r.get('year'), wanted if wish else r.get('quantity') or 0,
            missing, r.get('damaged') or 0,
            r.get('in_sets') or 0, r.get('image'), r.get('unresolved') or False,
            r.get('entity'), [r['id']] if wish else r.get('ids', [])]


def _facets(r, wish):
    """Fields 18-24: instance facets; single place, use it rather than writing a copy."""
    return [r.get('conditions') or [r.get('condition') or ''],
            r.get('statuses') or ['incomplete' if r.get('lent') else r.get('completeness') or ''],
            r.get('storages') or [r.get('storage_id') or 'null'],
            r.get('places') or [r.get('place_id') or 'null'],
            r.get('flag_names') or [], r.get('lots') or [r.get('lot_id') or 'null'],
            (r.get('quantity') or 0) > 1 if r['item_type'] == 'S' and not wish else len(r.get('instances', [])) > 1]


def _price_group(r, p, wish, wanted, missing):
    """Fields 25-28: price, lot links, defects, price basis; single place, use it rather than writing a copy."""
    return [[p.get('currency') or 'Currency not recorded', p['price'], p['age'], p['stale'],
             money(p['price'], p.get('currency') or 'Currency not recorded', fixed=True),
             short_age(p['age'])] if p else None,
            [[i['lot_id'], i.get('lot_name') or i['lot_id']] for i in r.get('instances', []) if i.get('lot_id')],
            f'{wanted} wanted' if wish else defects(missing, r.get('damaged')),
            [p.get('condition'), p.get('guide'), p.get('source')] if p else None]


def _copies(r, wish):
    """Field 47, only for a set row with several copies: what the copy filters read of each, so one copy can be asked to meet them all (#2015)."""
    instances = r.get('instances', [])
    if wish or r['item_type'] != 'S' or (r.get('quantity') or 0) <= 1 or len(instances) <= 1:
        return []
    from .export_page import copy_entries   # not at the top: export_page imports this module
    return copy_entries(instances, r.get('copy_lists', {}))


def _rest(r, wish):
    """Fields 29-47: the rest; single place, use it rather than writing a copy."""
    return [r.get('missing_parts') or 0, r.get('missing_figures') or 0, r.get('pdf_available') or False,
            (money(r.get('max_price'), r.get('max_price_currency') or '', fixed=True) if wish and r.get('max_price') is not None else None),
            ((r.get('properties') or {}).get('subtheme') or {}).get('value') if r['item_type'] == 'S' and not wish else None,
            sorted({f['name'] for i in r.get('instances', []) for f in i.get('flags', []) if f.get('kind') == 'tag' and f.get('shown_on_grid') and f.get('name')}),
            r.get('item_id'), r.get('also'), r.get('number_source') if r.get('number_source') in ('bricklink', 'custom') else None,
            r.get('added'), r.get('in_sets_missing') or 0, r.get('in_sets_damaged') or 0, defects(r.get('in_sets_missing'), r.get('in_sets_damaged')),
            r.get('bars') or [], r.get('via') or [], r.get('list') or [],   # a set row's bars: [found, missing, total, figures missing] per copy (null: a copy with no part list), in the order of its statuses (core/collection.py `_copy_bars`)
            None if r.get('image') else r.get('still'),   # the 3D model still {url, credit}, only where there is no picture
            r.get('build_states') or [build_state.shown(r) or ''],   # #1819: one per copy, in the order of its statuses ('' = not set)
            _copies(r, wish)]


def _record(r):
    """One packed record from the four field groups in FIELDS order; new branches go into the group helpers, not back into this body."""
    wish = r.get('entity') == 'wish'
    wanted = r.get('quantity') or r.get('need') or 0
    missing = 0 if wish else r.get('missing') or r.get('need') or 0
    values = _head(r, wish, wanted, missing) + _facets(r, wish) + _price_group(r, r.get('price'), wish, wanted, missing) + _rest(r, wish)
    return {KEYS[i]: v for i, v in enumerate(values) if (i == 4 and v is not None) or (v != DEFAULTS.get(i) and v not in EMPTY)}


def payload(rows, query="", filters=None, sort="index", direction="asc"):
    """Display records of a list; new branches go into the record helpers, not back into this body."""
    from .listing import filter_rows
    records = [_record(r) for r in rows]
    if query or filters or sort != 'index' or direction != 'asc':
        # No query, filter or sort keeps every row in its order (`filter_rows` by index ascending): only another view decodes and orders.
        ordered = filter_rows(decode(records), query, filters, sort, direction)
        records = [records[int(row['id'])] for row in ordered]
    # The last field (`copies`) is named only when a record holds it: a list without such a row is written as before.
    fields = FIELDS if any(KEYS[-1] in record for record in records) else FIELDS[:-1]
    # Same script-safe escaping as Jinja tojson, with compact separators.
    encoded = json.dumps({'fields':fields, 'rows':records}, separators=(',', ':'), ensure_ascii=False)
    return Markup(encoded.replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e').replace("'", '\\u0027'))
