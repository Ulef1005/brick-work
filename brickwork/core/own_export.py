"""Brick Work's own portable zip export (ADR 0040, #524)."""
import io
import json
import zipfile

from . import errors, lending
from .known_secrets import known_secrets
from .sources.base import redact, stamp

FORMAT = 'brickwork-export'
FORMAT_VERSION = 1
SECTIONS = ('places', 'flags', 'collection', 'wishes')
OPTIONAL_SECTIONS = ('views',)
ALL_SECTIONS = SECTIONS + OPTIONAL_SECTIONS


def live_view_count(db):
    return db.execute('SELECT count(*) FROM main.saved_view WHERE archived_at IS NULL').fetchone()[0]


def _parse_sections(sections):
    if sections is None:
        return list(SECTIONS)
    raw = [s.strip() for s in sections.split(',')] if isinstance(sections, str) else [str(s).strip() for s in sections]
    if not raw or any(not s for s in raw):
        raise errors.ValidationFailed('Choose sections from: ' + ', '.join(ALL_SECTIONS))
    unknown = [s for s in raw if s not in ALL_SECTIONS]
    if unknown:
        raise errors.ValidationFailed('Unknown export section: ' + ', '.join(unknown))
    wanted = set(raw)
    return [s for s in ALL_SECTIONS if s in wanted]


def _note(text, secrets):
    return None if text is None else redact(text, secrets)


def _item_key(ref):
    if ref is None:
        return ('', '', '', '', '')
    return (ref['provider'] or '', ref['namespace'] or '', ref['key'] or '', ref['kind'] or '', ref['name'] or '')


def _color_key(ref):
    if ref is None:
        return ('', '', '')
    return (ref['provider'] or '', ref['key'] or '', ref['name'] or '')


def _schema_version(db):
    row = db.execute("SELECT value FROM main.meta WHERE key='schema_version'").fetchone()
    return row[0] if row else None


def _items(db):
    out = {}
    for r in db.execute('SELECT id, origin, kind, name, born_provider, born_namespace, born_key FROM main.item'):
        out[r['id']] = {
            'provider': r['born_provider'],
            'namespace': r['born_namespace'],
            'key': r['born_key'],
            'local': r['origin'] == 'local',
            'kind': r['kind'],
            'name': r['name'],
        }
    for r in db.execute('SELECT item_id, number FROM main.custom_item WHERE archived_at IS NULL'):
        out[r['item_id']]['custom_number'] = r['number']     # #1878: only a live custom set's reference has this key
    return out


def _colors(db):
    return {
        r['id']: {'provider': r['born_provider'], 'key': r['born_key'], 'name': r['name']}
        for r in db.execute('SELECT id, name, born_provider, born_key FROM main.color')
    }


def _flag_links(db, table, owner_col):
    links = {}
    for r in db.execute(f'''SELECT l.{owner_col} AS owner_id, f.name FROM main.{table} l
                            JOIN main.flag f ON f.id=l.flag_id
                            WHERE f.archived_at IS NULL
                            ORDER BY f.name, f.id'''):
        links.setdefault(r['owner_id'], []).append(r['name'])
    return links


def _storage_rows(db, secrets):
    rows = db.execute('''SELECT id, name, type, parent_id, note, created_at
                         FROM main.storage WHERE archived_at IS NULL ORDER BY id''').fetchall()
    by_id = {r['id']: r for r in rows}
    ordered, done = [], set()
    remaining = sorted(by_id)
    while remaining:
        ready = [i for i in remaining if by_id[i]['parent_id'] not in by_id or by_id[i]['parent_id'] in done]
        breaker = None
        if not ready:
            cur, seen = remaining[0], set()
            while cur not in seen:
                seen.add(cur)
                cur = by_id[cur]['parent_id']
            breaker = cur                                # repeated id is on the cycle; break only that row
            ready = [breaker]
        for i in ready:
            r = by_id[i]
            ordered.append({
                'id': r['id'],
                'name': r['name'],
                'type': r['type'],
                'parent_id': None if i == breaker else r['parent_id'],
                'note': _note(r['note'], secrets),
                'created_at': r['created_at'],
            })
            done.add(i)
        remaining = [i for i in remaining if i not in done]
    return ordered


def _place_rows(db):
    return [
        {'id': r['id'], 'name': r['name'], 'kind': r['kind'], 'created_at': r['created_at']}
        for r in db.execute('SELECT id, name, kind, created_at FROM main.place WHERE archived_at IS NULL ORDER BY id')
    ]


def _flag_rows(db, include_ids=()):
    extra = sorted(set(include_ids))
    if extra:
        marks = ','.join('?' for _ in extra)
        rows = db.execute(f'''SELECT f.id, f.name, f.kind, f.shown_on_grid, f.system, f.created_at
                              FROM main.flag f
                              WHERE f.archived_at IS NULL AND (
                                  f.id IN ({marks})
                                  OR EXISTS(SELECT 1 FROM main.copy_flag cf JOIN main.copy c ON c.id=cf.copy_id
                                            WHERE cf.flag_id=f.id AND c.archived_at IS NULL)
                                  OR EXISTS(SELECT 1 FROM main.stock_flag sf JOIN main.stock s ON s.id=sf.stock_id
                                            WHERE sf.flag_id=f.id AND s.archived_at IS NULL)
                                  OR EXISTS(SELECT 1 FROM main.wish_flag wf JOIN main.wish w ON w.id=wf.wish_id
                                            JOIN main.wishlist wl ON wl.id=w.wishlist_id
                                            WHERE wf.flag_id=f.id AND w.archived_at IS NULL AND wl.archived_at IS NULL))
                              ORDER BY f.id''', tuple(extra))
    else:
        rows = db.execute('''SELECT f.id, f.name, f.kind, f.shown_on_grid, f.system, f.created_at
                             FROM main.flag f
                             WHERE f.archived_at IS NULL AND (
                                 EXISTS(SELECT 1 FROM main.copy_flag cf JOIN main.copy c ON c.id=cf.copy_id
                                        WHERE cf.flag_id=f.id AND c.archived_at IS NULL)
                                 OR EXISTS(SELECT 1 FROM main.stock_flag sf JOIN main.stock s ON s.id=sf.stock_id
                                           WHERE sf.flag_id=f.id AND s.archived_at IS NULL)
                                 OR EXISTS(SELECT 1 FROM main.wish_flag wf JOIN main.wish w ON w.id=wf.wish_id
                                           JOIN main.wishlist wl ON wl.id=w.wishlist_id
                                           WHERE wf.flag_id=f.id AND w.archived_at IS NULL AND wl.archived_at IS NULL))
                             ORDER BY f.id''')
    return [
        {
            'id': r['id'],
            'name': r['name'],
            'kind': r['kind'],
            'shown_on_grid': bool(r['shown_on_grid']),
            'system': bool(r['system']),
            'created_at': r['created_at'],
        }
        for r in rows
    ]


def _lot_rows(db, secrets):
    rows = db.execute('''SELECT id, name, note, storage_id, place_id, purchase_date,
                                purchase_price, purchase_currency, created_at, updated_at
                         FROM main.lot WHERE archived_at IS NULL ORDER BY id''')
    return [
        {
            'id': r['id'], 'name': r['name'], 'note': _note(r['note'], secrets),
            'storage_id': r['storage_id'], 'place_id': r['place_id'],
            'purchase_date': r['purchase_date'], 'purchase_price': r['purchase_price'],
            'purchase_currency': r['purchase_currency'],
            'created_at': r['created_at'], 'updated_at': r['updated_at'],
        }
        for r in rows
    ]


def _copy_rows(db, items, colors, secrets):
    flags = _flag_links(db, 'copy_flag', 'copy_id')
    figures, fig_items = {}, {}
    for r in db.execute('''SELECT cf.id, cf.copy_id, cf.item_id, cf.quantity, cf.missing
                           FROM main.copy_figure cf
                           JOIN main.copy c ON c.id=cf.copy_id
                           WHERE c.archived_at IS NULL AND cf.retired_at IS NULL'''):
        ref = items[r['item_id']]
        fig_items[r['id']] = ref
        figures.setdefault(r['copy_id'], []).append({'item': ref, 'quantity': r['quantity'], 'missing': r['missing']})
    substitutes = {}
    for r in db.execute('''SELECT cps.copy_part_id, cps.item_id, cps.color_id, cps.quantity
                           FROM main.copy_part_substitute cps
                           JOIN main.copy_part cp ON cp.id=cps.copy_part_id
                           JOIN main.copy c ON c.id=cp.copy_id
                           LEFT JOIN main.copy_figure cf ON cf.id=cp.copy_figure_id
                           WHERE c.archived_at IS NULL AND cp.retired_at IS NULL
                             AND (cp.copy_figure_id IS NULL OR cf.retired_at IS NULL)'''):
        substitutes.setdefault(r['copy_part_id'], []).append({
            'item': items[r['item_id']], 'color': colors[r['color_id']], 'quantity': r['quantity'],
        })
    for group in substitutes.values():
        group.sort(key=lambda r: (_item_key(r['item']), _color_key(r['color'])))
    lent = lending.open_by_line(db, [r['id'] for r in db.execute('SELECT id FROM main.copy WHERE archived_at IS NULL')])
    parts = {}
    for r in db.execute('''SELECT cp.id, cp.copy_id, cp.copy_figure_id, cp.item_id, cp.color_id,
                                  cp.is_spare, cp.quantity, cp.missing, cp.damaged, cp.checked
                           FROM main.copy_part cp
                           JOIN main.copy c ON c.id=cp.copy_id
                           LEFT JOIN main.copy_figure cf ON cf.id=cp.copy_figure_id
                           WHERE c.archived_at IS NULL AND cp.retired_at IS NULL
                             AND (cp.copy_figure_id IS NULL OR cf.retired_at IS NULL)'''):
        parts.setdefault(r['copy_id'], []).append({
            'item': items[r['item_id']], 'color': colors[r['color_id']],
            'figure': fig_items[r['copy_figure_id']] if r['copy_figure_id'] is not None else None,
            'quantity': r['quantity'], 'missing': r['missing'], 'damaged': r['damaged'],
            'checked': bool(r['checked']), 'spare': bool(r['is_spare']),
            'substitutes': substitutes.get(r['id'], []),
            **({'lent': lent[r['id']]} if lent.get(r['id'], 0) > 0 else {}),      # #1821: only on a line with lent parts
        })
    for group in figures.values():
        group.sort(key=lambda r: _item_key(r['item']))
    for group in parts.values():
        group.sort(key=lambda r: (_item_key(r['figure']), _item_key(r['item']), _color_key(r['color']), r['spare']))
    rows = db.execute('''SELECT id, item_id, inventory_source, condition, completeness, completeness_source,
                                storage_id, place_id, purchase_date, purchase_price, purchase_currency, note,
                                current_value, current_value_currency, pinned, added_via, checked_by, rating, build_state, kept_copies, created_at, updated_at,
                                (SELECT v.seq FROM main.custom_item_version v WHERE v.id=copy.custom_version_id) AS custom_seq
                         FROM main.copy WHERE archived_at IS NULL ORDER BY id''')
    return [
        {
            'id': r['id'], 'item': items[r['item_id']], 'list_source': r['inventory_source'],
            'condition': r['condition'], 'completeness': r['completeness'],
            'completeness_source': r['completeness_source'],
            'storage_id': r['storage_id'], 'place_id': r['place_id'],
            'purchase_date': r['purchase_date'], 'purchase_price': r['purchase_price'],
            'purchase_currency': r['purchase_currency'], 'note': _note(r['note'], secrets),
            'current_value': r['current_value'], 'current_value_currency': r['current_value_currency'],
            'pinned': bool(r['pinned']), 'added_via': r['added_via'], 'checked_by': r['checked_by'], 'rating': r['rating'],
            'build_state': None if r['completeness'] == 'sealed' else r['build_state'],      # #1819: sealed is in completeness already
            'created_at': r['created_at'], 'updated_at': r['updated_at'],
            'flags': flags.get(r['id'], []),
            'lines': {'figures': figures.get(r['id'], []), 'parts': parts.get(r['id'], [])},
            **({'custom_version': r['custom_seq']} if 'custom_number' in items[r['item_id']] else {}),
            **({'kept_copies': r['kept_copies']} if r['kept_copies'] is not None else {}),
        }
        for r in rows
    ]


def custom_set_rows(db, items, colors):
    """Every live custom set with all its versions and their lines (#1878): the export writes these and the import compares with them."""
    lines = {}
    for r in db.execute('''SELECT l.version_id, l.position, l.raw_provider, l.raw_type, l.raw_no, l.raw_color, l.raw_name, l.quantity,
                                  l.is_spare, l.state, l.item_id, l.color_id
                           FROM main.custom_item_line l
                           JOIN main.custom_item_version v ON v.id=l.version_id
                           JOIN main.custom_item c ON c.item_id=v.item_id
                           WHERE c.archived_at IS NULL ORDER BY l.version_id, l.position'''):
        lines.setdefault(r['version_id'], []).append({
            'position': r['position'], 'raw_provider': r['raw_provider'], 'raw_type': r['raw_type'], 'raw_no': r['raw_no'],
            'raw_color': r['raw_color'], 'raw_name': r['raw_name'], 'quantity': r['quantity'], 'is_spare': bool(r['is_spare']),
            'state': r['state'],
            'item': items[r['item_id']] if r['item_id'] is not None else None,
            'color': colors[r['color_id']] if r['color_id'] is not None else None,
        })
    versions = {}
    for r in db.execute('''SELECT v.id, v.item_id, v.seq, v.is_latest, v.made_from, v.format, v.file_name, v.digest, v.created_at
                           FROM main.custom_item_version v
                           JOIN main.custom_item c ON c.item_id=v.item_id
                           WHERE c.archived_at IS NULL ORDER BY v.item_id, v.seq'''):
        versions.setdefault(r['item_id'], []).append({
            'seq': r['seq'], 'is_latest': bool(r['is_latest']), 'made_from': r['made_from'], 'format': r['format'],
            'file_name': r['file_name'], 'digest': r['digest'], 'created_at': r['created_at'], 'lines': lines.get(r['id'], []),
        })
    rows = db.execute('''SELECT item_id, number, is_own, designer, link, licence, created_at FROM main.custom_item
                         WHERE archived_at IS NULL ORDER BY number COLLATE NOCASE, item_id''')
    return [
        {
            'number': r['number'], 'name': items[r['item_id']]['name'], 'is_own': bool(r['is_own']), 'designer': r['designer'],
            'link': r['link'], 'licence': r['licence'], 'created_at': r['created_at'], 'versions': versions.get(r['item_id'], []),
        }
        for r in rows
    ]


def _stock_rows(db, items, colors, secrets):
    flags = _flag_links(db, 'stock_flag', 'stock_id')
    parts = {}
    for r in db.execute('''SELECT sp.stock_id, sp.item_id, sp.color_id,
                                  sp.is_spare, sp.quantity, sp.missing, sp.damaged, sp.checked
                           FROM main.stock_part sp
                           JOIN main.stock s ON s.id=sp.stock_id
                           WHERE s.archived_at IS NULL AND sp.retired_at IS NULL'''):
        parts.setdefault(r['stock_id'], []).append({
            'item': items[r['item_id']], 'color': colors[r['color_id']],
            'quantity': r['quantity'], 'missing': r['missing'], 'damaged': r['damaged'],
            'checked': bool(r['checked']), 'spare': bool(r['is_spare']),
        })
    for group in parts.values():
        group.sort(key=lambda r: (_item_key(r['item']), _color_key(r['color']), r['spare']))
    rows = db.execute('''SELECT id, kind, item_id, color_id, quantity, condition, storage_id, lot_id, place_id,
                                purchase_date, purchase_price, purchase_currency, note, missing, damaged, checked,
                                inventory_source, added_via, created_at, updated_at
                         FROM main.stock WHERE archived_at IS NULL ORDER BY id''')
    return [
        {
            'id': r['id'], 'kind': r['kind'], 'item': items[r['item_id']],
            'color': colors[r['color_id']] if r['color_id'] is not None else None,
            'quantity': r['quantity'], 'condition': r['condition'],
            'storage_id': r['storage_id'], 'lot_id': r['lot_id'], 'place_id': r['place_id'],
            'purchase_date': r['purchase_date'], 'purchase_price': r['purchase_price'],
            'purchase_currency': r['purchase_currency'], 'note': _note(r['note'], secrets),
            'missing': r['missing'], 'damaged': r['damaged'], 'checked': r['checked'],
            'list_source': r['inventory_source'], 'added_via': r['added_via'],
            'created_at': r['created_at'], 'updated_at': r['updated_at'],
            'flags': flags.get(r['id'], []), 'lines': parts.get(r['id'], []),
        }
        for r in rows
    ]


def _wishlist_rows(db, secrets):
    rows = db.execute('''SELECT id, name, note, sort, created_at
                         FROM main.wishlist WHERE archived_at IS NULL ORDER BY id''')
    return [
        {
            'id': r['id'], 'name': r['name'], 'note': _note(r['note'], secrets),
            'sort': r['sort'], 'created_at': r['created_at'],
        }
        for r in rows
    ]


def _wish_rows(db, items, colors, secrets):
    flags = _flag_links(db, 'wish_flag', 'wish_id')
    rows = db.execute('''SELECT w.id, w.wishlist_id, w.kind, w.item_id, w.color_id, w.quantity, w.condition,
                                w.max_price, w.max_price_currency, w.qty_filled_manual, w.note,
                                w.max_price_boxed, w.max_price_boxed_currency, w.priority, w.added_via, w.added_at, w.updated_at
                         FROM main.wish w
                         JOIN main.wishlist wl ON wl.id=w.wishlist_id
                         WHERE w.archived_at IS NULL AND wl.archived_at IS NULL
                         ORDER BY w.id''')
    return [
        {
            'id': r['id'], 'wishlist_id': r['wishlist_id'], 'kind': r['kind'],
            'item': items[r['item_id']],
            'color': colors[r['color_id']] if r['color_id'] is not None else None,
            'quantity': r['quantity'], 'condition': r['condition'],
            'max_price': r['max_price'], 'max_price_currency': r['max_price_currency'],
            'qty_filled_manual': r['qty_filled_manual'], 'note': _note(r['note'], secrets),
            'max_price_boxed': r['max_price_boxed'],
            'max_price_boxed_currency': r['max_price_boxed_currency'], 'priority': r['priority'],
            'added_via': r['added_via'], 'added_at': r['added_at'], 'updated_at': r['updated_at'],
            'flags': flags.get(r['id'], []),
        }
        for r in rows
    ]


VIEW_TARGETS = {'storage': 'storage', 'place': 'place', 'lot': 'lot', 'flag': 'flag', 'flags': 'flag', 'tag': 'flag'}


def storage_paths(rows):
    """For each storage row id, the names of its parents, outermost first: what tells two storages of one name apart."""
    by_id = {r['id']: r for r in rows if isinstance(r.get('id'), str)}
    out = {}
    for ident, row in by_id.items():
        names, seen, parent = [], {ident}, row.get('parent_id')
        while isinstance(parent, str) and parent in by_id and parent not in seen:
            seen.add(parent)
            names.append(by_id[parent].get('name'))
            parent = by_id[parent].get('parent_id')
        out[ident] = names[::-1]
    return out


def _view_rows(db):
    """Live saved views with id-based filter values translated to their live target's name,
    plus the live storage, place, lot and flag ids those views need. `hints` carries a storage's parent path and a flag's kind."""
    raw = db.execute('''SELECT name, query, filters, sort, direction
                        FROM main.saved_view
                        WHERE archived_at IS NULL
                        ORDER BY name COLLATE NOCASE, id''').fetchall()
    needed = {'storage': set(), 'place': set(), 'lot': set(), 'flag': set()}
    if not raw:
        return [], needed
    live = {
        'storage': {r['id']: r['name'] for r in db.execute('SELECT id, name FROM main.storage WHERE archived_at IS NULL')},
        'place': {r['id']: r['name'] for r in db.execute('SELECT id, name FROM main.place WHERE archived_at IS NULL')},
        'lot': {r['id']: r['name'] for r in db.execute('SELECT id, name FROM main.lot WHERE archived_at IS NULL')},
        'flag': {r['id']: r['name'] for r in db.execute('SELECT id, name FROM main.flag WHERE archived_at IS NULL')},
    }
    special = {'storage': ('null',), 'place': ('null',), 'lot': ('null', 'any')}
    paths = storage_paths([dict(r) for r in db.execute('SELECT id, name, parent_id FROM main.storage WHERE archived_at IS NULL')])
    kinds = {r['id']: r['kind'] for r in db.execute('SELECT id, kind FROM main.flag WHERE archived_at IS NULL')}
    out = []
    for r in raw:
        try:
            raw_filters = json.loads(r['filters']) if r['filters'] else {}
        except (TypeError, ValueError):
            raw_filters = {}
        filters, hints = {}, {}
        if isinstance(raw_filters, dict):
            for key, value in raw_filters.items():
                if key in VIEW_TARGETS and isinstance(value, str) and value not in special.get(key, ()):
                    table = VIEW_TARGETS[key]
                    if value in live[table]:
                        filters[key] = live[table][value]
                        needed[table].add(value)
                        if table == 'storage':
                            hints[key] = {'path': paths[value]}
                        elif table == 'flag':
                            hints[key] = {'kind': kinds[value]}
                    else:
                        filters[key] = value
                else:
                    filters[key] = value
        out.append({
            'name': r['name'],
            'query': r['query'],
            'filters': filters,
            'sort': r['sort'],
            'direction': r['direction'],
            'hints': hints,
        })
    return out, needed


def _add_view_support(db, tables, needed, secrets):
    """Add live storage, place, lot and flag rows that exported views need and the chosen sections left out."""
    existing = dict(tables)
    if 'flag' in existing and needed['flag']:
        have_flags = {r['id'] for r in existing['flag']}
        missing_flags = needed['flag'] - have_flags
        if missing_flags:
            extra = [r for r in _flag_rows(db, missing_flags) if r['id'] in missing_flags]
            existing['flag'].extend(extra)
            existing['flag'].sort(key=lambda r: r['id'])
    support = []
    if 'storage' not in existing and needed['storage']:
        every = _storage_rows(db, secrets)
        by_id = {r['id']: r for r in every}
        wanted = set()
        for ident in needed['storage']:
            while ident in by_id and ident not in wanted:       # with its parents: the path tells same-named storages apart
                wanted.add(ident)
                ident = by_id[ident]['parent_id']
        rows = [r for r in every if r['id'] in wanted]
        if rows:
            support.append(('storage', rows))
    if 'place' not in existing and needed['place']:
        rows = [r for r in _place_rows(db) if r['id'] in needed['place']]
        if rows:
            support.append(('place', rows))
    if 'flag' not in existing and needed['flag']:
        rows = [r for r in _flag_rows(db, needed['flag']) if r['id'] in needed['flag']]
        if rows:
            support.append(('flag', rows))
    if 'lot' not in existing and needed['lot']:
        rows = [r for r in _lot_rows(db, secrets) if r['id'] in needed['lot']]
        if rows:
            support.append(('lot', rows))
    if support:
        support_names = {name for name, _ in support}
        combined = dict(tables)
        combined.update(support)
        for table, column, parent in REFERENCES:
            if table not in support_names:
                continue
            known = {r['id'] for r in combined[parent]} if parent in combined else set()
            for r in combined[table]:
                if r.get(column) is not None and r[column] not in known:
                    r[column] = None
        tables.extend(support)


def _own_model_rows(db, items):
    """#1866: the live models a person added to a set, by name only: no file, path or checksum goes into the export."""
    rows = db.execute('''SELECT item_id, title, author, licence, link, file_name FROM main.set_model
                         WHERE origin='own' AND removed_at IS NULL ORDER BY position, id''').fetchall()
    return [
        {
            'item': items[r['item_id']], 'name': r['title'], 'builder': r['author'],
            'licence': r['licence'], 'link': r['link'], 'file_name': r['file_name'],
        }
        for r in sorted(rows, key=lambda r: _item_key(items[r['item_id']]))      # stable: position and id stay within a set
    ]


REFERENCES = (('storage', 'parent_id', 'storage'), ('lot', 'storage_id', 'storage'), ('lot', 'place_id', 'place'),
              ('copy', 'storage_id', 'storage'), ('copy', 'place_id', 'place'), ('stock', 'storage_id', 'storage'),
              ('stock', 'place_id', 'place'), ('stock', 'lot_id', 'lot'))


def _drop_dangling(tables):
    """A parent that is archived, or in a section left out, is not in the file: its id names nothing there, so it is written as null."""
    rows = dict(tables)
    for table, column, parent in REFERENCES:
        if table not in rows:
            continue
        known = {r['id'] for r in rows[parent]} if parent in rows else set()
        for r in rows[table]:
            if r.get(column) is not None and r[column] not in known:
                r[column] = None


# Columns whose values come from a closed list the store enforces (brickwork.sql CHECKs, store4 origins): an exact
# member is system text, never a credential, so a password such as "rebrickable" does not refuse every export.
# Any other value in these columns is still scanned. tests/test_own_export.py pins the lists to the schema.
LIST_SOURCES = frozenset({'rebrickable', 'bricklink', 'rebrickable_api', 'migrated', 'none'})
PROVIDERS = frozenset({'rebrickable', 'bricklink'})
BUILD_STATES = frozenset({'built', 'in_progress', 'disassembled', 'parted_out'})
RAW_PROVIDERS = frozenset({'bricklink', 'rebrickable', 'ldraw', 'hand'})
MADE_FROM = frozenset({'file', 'edit'})
LINE_STATES = frozenset({'matched', 'inferred', 'unmatched'})
PARTS_FORMATS = frozenset({'ldr', 'mpd', 'io', 'bricklink_xml', 'rebrickable_csv'})


def _vocabulary(column):
    if column == 'added_via':
        from ..store4.origins import ORIGINS
        return ORIGINS
    return {'list_source': LIST_SOURCES, 'provider': PROVIDERS, 'build_state': BUILD_STATES, 'raw_provider': RAW_PROVIDERS,
            'made_from': MADE_FROM, 'state': LINE_STATES, 'format': PARTS_FORMATS}.get(column, ())


def _credential_hit(value, secrets, column=None):
    if isinstance(value, str):
        if value in _vocabulary(column):
            return False
        return any(s and s in value for s in secrets)
    if isinstance(value, dict):
        return any(_credential_hit(item, secrets, key) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(_credential_hit(item, secrets, column) for item in value)
    return False


def build(db, sections=None):
    """Build the portable export zip for the selected sections."""
    chosen = _parse_sections(sections)
    secrets = known_secrets(db)
    need_refs = 'collection' in chosen or 'wishes' in chosen
    items = _items(db) if need_refs else {}
    colors = _colors(db) if need_refs else {}
    tables = []
    if 'places' in chosen:
        tables.extend([('storage', _storage_rows(db, secrets)), ('place', _place_rows(db))])
    if 'flags' in chosen:
        tables.append(('flag', _flag_rows(db)))
    if 'collection' in chosen:
        tables.append(('lot', _lot_rows(db, secrets)))
        custom_sets = custom_set_rows(db, items, colors)
        if custom_sets:                                  # #1878: as set_model below
            tables.append(('custom_set', custom_sets))
        tables.extend([
            ('copy', _copy_rows(db, items, colors, secrets)),
            ('stock', _stock_rows(db, items, colors, secrets)),
        ])
        own_models = _own_model_rows(db, items)
        if own_models:                                   # #1866: without one, the zip has no such member and no such count
            tables.append(('set_model', own_models))
    if 'wishes' in chosen:
        tables.extend([
            ('wishlist', _wishlist_rows(db, secrets)),
            ('wish', _wish_rows(db, items, colors, secrets)),
        ])
    _drop_dangling(tables)
    if sections is None or 'views' in chosen:
        view_rows, view_needed = _view_rows(db)
        if view_rows:
            if 'views' not in chosen:
                chosen.append('views')
            _add_view_support(db, tables, view_needed, secrets)
            tables.append(('saved_view', view_rows))
        elif 'views' in chosen:
            chosen = [s for s in chosen if s != 'views']
            if not chosen:                                  # a file with no section could not be imported
                raise errors.ValidationFailed('There are no views to export')
    counts = {name: len(rows) for name, rows in tables}
    manifest = {
        'format': FORMAT,
        'format_version': FORMAT_VERSION,
        'schema': _schema_version(db),
        'created_at': stamp(),
        'sections': chosen,
        'counts': counts,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('manifest.json', json.dumps(manifest, sort_keys=True, ensure_ascii=False, indent=2) + '\n')
        while tables:
            name, rows = tables.pop(0)                   # one table at a time, each freed once written
            with archive.open(f'data/{name}.jsonl', 'w') as member:
                for row in rows:
                    if secrets and _credential_hit(row, secrets):
                        raise errors.Conflict('Export contains credential material')
                    member.write((json.dumps(row, sort_keys=True, ensure_ascii=False) + '\n').encode('utf-8'))
    return {'content': buf.getvalue(), 'counts': counts, 'sections': chosen}
