"""Share card data for a copy (#1260 slice 1, #1475)."""
from brickwork.core import endcard, models3d

_LINE_LIMIT = 12


def _picture_url(image_id):
    """Return the image URL for `image_id`, or `None` when absent."""
    if not image_id:
        return None
    from flask import url_for

    return url_for('web.bw_image', image_id=image_id)


def _line_entry(row):
    """Map a consists row to a share card missing/damaged part entry."""
    return {
        'picture_url': _picture_url(row.get('image')),
        'name': row.get('name') or row.get('item_no'),
        'colour': row.get('color_name'),
        'number': row.get('item_no'),
        'missing': row.get('missing') or 0,
        'damaged': row.get('damaged') or 0,
    }


def _credit(db, item_id):
    """Return attribution metadata for the set's hero 3D model, or `None`."""
    model = models3d.main(db, item_id)
    if model is None:
        return None
    triangles = model.get('triangles')
    if triangles is not None and triangles > models3d.HERO_MAX_TRIANGLES:
        return None
    return {
        'author': model.get('author'),
        'licence': model.get('licence'),
        'source': 'LDraw Official Model Repository',
        'parts': 'LDraw.org',
    }


def for_copy(db, copy_id):
    """Return the share card payload dict for a non-archived copy, or `None`."""
    if db is None or not copy_id or (isinstance(copy_id, str) and not copy_id.strip()):
        return None
    from brickwork.core import collection

    copy = collection.instance(db, 'copy', copy_id)
    if copy is None or copy['archived_at'] is not None:
        return None
    item_id = copy['item_id']
    try:
        detail = collection.detail(db, item_id, copy_id=copy_id)
    except ValueError:                                                  # the set or the copy is not readable (another kind, no store)
        return None

    gaps = [
        row
        for row in (detail.get('consists') or ())
        if not row.get('spare')
        and ((row.get('missing') or 0) > 0 or (row.get('damaged') or 0) > 0)
    ]
    gaps.sort(
        key=lambda row: (
            -(row.get('missing') or 0),
            -(row.get('damaged') or 0),
            row['item_id'],
        )
    )

    return {
        'title': detail.get('name'),
        'number': detail.get('item_no') or None,
        'line': endcard.count_line(db, copy_id),
        'lines': [_line_entry(row) for row in gaps[:_LINE_LIMIT]],
        'more': max(0, len(gaps) - _LINE_LIMIT),
        'credit': _credit(db, item_id),
        'app': 'Brick Work',
    }
