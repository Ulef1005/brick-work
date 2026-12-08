"""End-card copy count formatting for the 3D model viewer (#1259)."""


def count_text(progress, figure_progress, consists, completeness):
    """Return the formatted part-count line for a set copy's progress."""
    if progress is None:
        return None
    total = progress['total'] or 0
    missing = progress['missing_pieces'] or 0
    damaged = progress['damaged_pieces'] or 0
    present = max(0, total - missing - damaged)

    fig_total = (figure_progress['total'] or 0) if figure_progress else 0
    fig_present = (figure_progress['present'] or 0) if figure_progress else 0
    fig_missing = max(0, fig_total - fig_present)
    fig_parts = any(
        line
        for line in (consists or ())
        if line.get('minifig_no')
        and (line.get('quantity') or 0) > (line.get('missing') or 0)
        and (line.get('parts_missing') or 0) > 0
    )

    if missing > 0 or damaged > 0 or fig_missing > 0 or fig_parts:
        parts = [f'{present} of {total} parts']
        if missing > 0:
            parts.append(f'{missing} missing')
        if damaged > 0:
            parts.append(f'{damaged} damaged')
        if fig_missing > 0:
            noun = 'minifigure' if fig_missing == 1 else 'minifigures'
            parts.append(f'{fig_missing} {noun} missing')
        if fig_parts:
            parts.append('minifigure parts missing')
        return ' · '.join(parts)

    if completeness == 'complete':
        return f'{total} of {total} parts · complete'
    return f'{total} parts'


def count_line(db, copy_id):
    """Return the formatted part-count line for a non-archived copy, or `None`."""
    if db is None or not copy_id or (isinstance(copy_id, str) and not copy_id.strip()):
        return None
    from brickwork.core import collection

    copy = collection.instance(db, 'copy', copy_id)
    if copy is None or copy['archived_at'] is not None:
        return None
    row = collection.detail(db, copy['item_id'], copy_id=copy_id)
    completeness = row['selected']['completeness'] if row['selected'] else copy['completeness']
    return count_text(row['progress'], row['figure_progress'], row['consists'], completeness)
