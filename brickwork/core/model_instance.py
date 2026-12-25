"""Shared 3D model instance resolver (#1109)."""
from . import models3d
from ..store4 import ldraw


def _detail_attr(detail, name, default=None):
    if isinstance(detail, dict):
        return detail.get(name, default)
    return getattr(detail, name, default)


def _shown_copy(detail):
    """`(copy id, completeness)` of the copy the page shows; it reads incomplete while parts are lent (#1821)."""
    selected = _detail_attr(detail, 'selected')
    shown = None
    completeness = None
    if selected is not None and _detail_attr(selected, 'entity') == 'copy':
        if _detail_attr(selected, 'id') is not None:
            shown = str(_detail_attr(selected, 'id'))
        completeness = 'incomplete' if _detail_attr(selected, 'lent') else _detail_attr(selected, 'completeness')
    return shown, completeness


def _find_consists_line(set_detail, part_id, color_id):
    for line in set_detail.get('consists') or ():
        if line.get('spare'):
            continue
        if line.get('item_id') != part_id:
            continue
        if line.get('color_id') == color_id or (color_id is None and line.get('minifig_no')):
            return line
    return None


def instance(db, collection, item_id, model_id, pos, copy_id=None):
    """Resolve the facts of one 3D model instance, or return `None` when not found."""
    row = models3d.get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready' or row['item_id'] != item_id:
        return None
    placed = models3d.placements(db, model_id)
    if not placed or pos < 0 or pos >= len(placed):
        return None

    sc = models3d.sidecar(db, model_id)
    sc = sc if isinstance(sc, dict) else {}
    inst_rows = sc.get('inst') or []
    parts = sc.get('parts') or []
    if pos < len(inst_rows):
        inst_row = inst_rows[pos]
        part_index, colour_code = inst_row[0], inst_row[1]
        ldraw_id = parts[part_index] if 0 <= part_index < len(parts) else None
    else:
        colour_code = None
        ldraw_id = None

    try:
        set_detail = collection.detail(db, item_id, copy_id=copy_id)
    except ValueError:
        return None
    if set_detail.get('item_type') != 'S' or set_detail.get('wish'):
        return None

    inv = models3d.inventory_lines(db, item_id)
    within = {i for i, _ in inv['lines']} | {
        i for fig_lines in inv['figure_parts'].values() for i, _ in fig_lines
    }
    for line in set_detail.get('consists') or ():
        if line.get('item_id') is not None:
            within.add(line['item_id'])
    resolved = ldraw.Resolver(db).resolve(ldraw_id, colour_code, within=within) if ldraw_id is not None else None
    printed = bool(resolved and resolved.printed)

    entry = placed[pos]
    if entry is not None:
        part_id, color_id = entry[0], entry[1]
        line = _find_consists_line(set_detail, part_id, color_id)
        shown_copy = _shown_copy(set_detail)[0]
        quantity = line.get('quantity') if line else None
        raw_missing = (models3d.gap_count(line) or line.get('missing')) if (line and shown_copy is not None) else None      # #1821: lent is a gap too
        missing_recorded = shown_copy is not None and raw_missing is not None
        have = max(0, quantity - raw_missing) if (missing_recorded and quantity is not None) else None
        # every piece of this part and colour, for the highlight
        instances = [i for i, other in enumerate(placed) if other and other[:2] == entry[:2]]
        return {
            'tied': True,
            'item_id': part_id,
            'colour_id': color_id,
            'ldraw_id': ldraw_id,
            'colour_code': colour_code,
            'printed': printed,
            'cause': None,
            'name': None,
            'quantity': quantity,
            'show_copy': shown_copy is not None,
            'missing_recorded': missing_recorded,
            'missing': raw_missing if missing_recorded else None,
            'have': have,
            'instances': instances,
            'line': line,   # the set's part-list line, for a caller's fallbacks (the panel)
        }

    cause = (models3d.untied(db, model_id) or {}).get(pos)
    resolved_name = None
    resolved_item_id = None
    if resolved is not None and resolved.status != 'unmatched' and resolved.item_id is not None:
        resolved_item_id = resolved.item_id
        try:
            resolved_detail = collection.detail(db, resolved_item_id, colour=resolved.color_id)
            resolved_name = resolved_detail.get('name')
        except ValueError:
            resolved_name = None
        if not resolved_name:
            name_row = db.execute('SELECT name FROM item WHERE id = ?', (resolved_item_id,)).fetchone()
            resolved_name = name_row[0] if name_row else None
    return {
        'tied': False,
        'item_id': resolved_item_id,
        'colour_id': None,
        'ldraw_id': ldraw_id,
        'colour_code': colour_code,
        'printed': printed,
        'cause': cause,
        'name': resolved_name or ldraw_id,
        'quantity': None,
        'show_copy': False,
        'missing_recorded': False,
        'missing': None,
        'have': None,
        'instances': None,
    }
