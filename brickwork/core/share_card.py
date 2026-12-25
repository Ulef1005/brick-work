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


def _not_matched_entry(line):
    """Map a not matched line to a share card entry."""
    return {
        'picture_url': _picture_url(line.get('image')),
        'name': line.get('name'),
        'colour': line.get('color_name'),
        'number': line.get('number'),
        'quantity': line.get('quantity'),
    }


def _credit(db, item_id, model_id=None):
    """Return attribution metadata for the 3D model shown (`model_id` when it is a ready model of the set, else the set's hero model), or `None`. An own model has no `source`."""
    model = models3d.get(db, model_id, include_own=True) if model_id is not None else None
    if model is None or model['item_id'] != item_id or model['state'] != 'ready':
        model = models3d.main(db, item_id)
    if model is None:
        return None
    triangles = model.get('triangles')
    if triangles is not None and triangles > models3d.HERO_MAX_TRIANGLES:
        return None
    if model['origin'] == 'own':
        return {'author': model['author'] or 'builder not stated', 'licence': model['licence'], 'source': None, 'parts': 'LDraw.org'}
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


def for_buildable(db, set_item_id, model_id=None, *, donors=False, disassembled=False):
    """Return the buildability share card payload dict for a set from loose stock (and the copies switched on), or `None`. `model_id` is the model
    the page shows: an alternate model of the set answers with its own parts, as the page does (#1846), and gives no card when it has no answer
    (#1619); any other value answers for the set. `line` and `count_line` are worded as on the page; with not matched pieces, an incomplete
    answer's `line` says "at least"."""
    if db is None or set_item_id is None or isinstance(set_item_id, bool):
        return None
    if isinstance(set_item_id, str) and not set_item_id.strip():
        return None
    from brickwork.core import build_scout, collection, models3d

    try:
        detail = build_scout.set_detail(db, set_item_id, donors=donors, disassembled=disassembled)     # all loose stock, as the set page counts it (#1846)
    except (TypeError, ValueError):
        return None
    item_id = detail['set_item_id']
    own = models3d.alternate_gaps(db, model_id, item_id, donors=donors, disassembled=disassembled)
    if own is None and models3d.alternate_of(db, model_id, item_id) is not None:
        return None                                                     # the set's answer is not this model's (#1619)

    numbers = own[2] if own else detail
    complete, whole = build_scout.build_answer(numbers)
    if complete:
        line = 'I can build all of this from my loose parts'
        lines = []
        more = 0
    else:
        at_least = 'at least ' if numbers.get('not_matched', 0) > 0 else ''
        line = f"I can build {at_least}{whole} % of this from my loose parts"
        part_gaps, figure_gaps = own[:2] if own else build_scout.set_gaps(db, item_id, donors=donors, disassembled=disassembled)
        gaps = [
            {
                'item_id': gap_item_id,
                'color_id': color_id,
                'missing': entry['missing'],
                'damaged': entry['damaged'],
            }
            for (gap_item_id, color_id), entry in part_gaps.items()
        ] + [
            {
                'item_id': fig_item_id,
                'color_id': None,
                'missing': entry['missing'],
                'damaged': entry['damaged'],
            }
            for fig_item_id, entry in figure_gaps.items()
        ]
        gaps.sort(key=lambda row: (-row['missing'], -row['damaged'], row['item_id']))
        capped = gaps[:_LINE_LIMIT]
        more = max(0, len(gaps) - _LINE_LIMIT)
        decorated = (
            [{**s, **row} for row, s in zip(capped, collection.decorate(db, capped))]
            if capped
            else []
        )
        lines = [_line_entry(row) for row in decorated]

    count_line = f"{numbers['parts_available']:,} of {numbers['parts_total']:,} parts"
    if numbers['missing_parts'] > 0:
        plural = '' if numbers['missing_lines'] == 1 else 's'
        count_line += f" · {numbers['missing_parts']:,} missing in {numbers['missing_lines']:,} line{plural}"
    if numbers.get('not_matched', 0) > 0:
        count_line += f" · {numbers['not_matched']:,} not matched"

    named = collection.decorate(db, [dict(item_id=item_id, color_id=None)])
    return {
        'title': named[0].get('name'),
        'number': named[0].get('item_no') or None,
        'line': line,
        'count_line': count_line,
        'lines': lines,
        'more': more,
        'not_matched': numbers.get('not_matched', 0),
        'not_matched_lines': [_not_matched_entry(row) for row in numbers.get('not_matched_lines', ())],
        'credit': _credit(db, item_id, model_id),
        'app': 'Brick Work',
    }
