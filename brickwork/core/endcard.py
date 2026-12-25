"""End-card copy count formatting for the 3D model viewer (#1259)."""


def count_text(progress, figure_progress, consists, completeness):
    """Return the formatted part-count line for a set copy's progress. `found` already leaves the lent pieces out; they are named apart (#1821)."""
    if progress is None:
        return None
    total = progress['total'] or 0
    missing = progress['missing_pieces'] or 0
    damaged = progress['damaged_pieces'] or 0
    present = progress['found'] or 0
    to_check = progress['to_check'] or 0
    lent = progress.get('lent', 0)
    if not (progress.get('checked_lines') or progress.get('counts_checked') or missing or lent or damaged):     # never checked, no gap: nothing is named as to check
        present, to_check = present + to_check, 0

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

    if to_check > 0 or missing > 0 or lent > 0 or damaged > 0 or fig_missing > 0 or fig_parts:
        # A copy with lent parts has the words of the end of its check (#1824): found, the damaged ones among them (on checked lines only, as `found`), missing, lent.
        among = progress.get('checked_damaged_pieces', 0) or 0
        parts = [f'{present} of {total} parts'] if not lent else [f'{present} found, {among} of them damaged' if among > 0 else f'{present} found']
        if to_check > 0:
            parts.append(f'{to_check} to check')
        if missing > 0:
            parts.append(f'{missing} missing')
        if lent > 0:
            parts.append(f'{lent} lent')
        if damaged > 0 and not lent:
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
    from brickwork.core.model_instance import _shown_copy

    copy = collection.instance(db, 'copy', copy_id)
    if copy is None or copy['archived_at'] is not None:
        return None
    row = collection.detail(db, copy['item_id'], copy_id=copy_id)
    completeness = _shown_copy(row)[1] if row['selected'] else copy['completeness']
    return count_text(row['progress'], row['figure_progress'], row['consists'], completeness)
