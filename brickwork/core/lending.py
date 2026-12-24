"""The shared lending rule (#1821): what of a copy is lent right now, and what a donor copy still has to give. Reads only."""
import json


def lent_sql(alias='p'):
    """The one SQL fragment for "open lent pieces of a copy_part line" (`alias` = the copy_part alias), use it rather than writing a copy."""
    return f"(SELECT coalesce(sum(l.quantity),0) FROM copy_lending l WHERE l.copy_part_id={alias}.id AND l.ended_at IS NULL)"


def open_by_line(db, copy_ids):
    """`{copy_part_id: lent}` for the lines of these copies, the only place in Python that sums open lendings. A line with no open
    lending is absent: read it with `.get(id, 0)`."""
    ids = sorted({i for i in copy_ids if i is not None})
    if not ids:
        return {}
    return {r['copy_part_id']: r['lent'] for r in db.execute('''SELECT l.copy_part_id, sum(l.quantity) AS lent
                         FROM copy_lending l JOIN copy_part p ON p.id=l.copy_part_id
                         WHERE l.ended_at IS NULL AND p.retired_at IS NULL AND p.copy_id IN (SELECT value FROM json_each(?))
                         GROUP BY l.copy_part_id''', (json.dumps(ids),))}


def donor_lines(db, wanted=None, states=('parted_out',), copy_ids=None):
    """The lines live copies in one of `states` can give from: live, checked, required set lines with `have` above 0, ordered by copy and
    line. `wanted` narrows them to an iterable of `(item_id, color_id)` pairs, `copy_ids` to those copies; None means all. The only place that works out `have`,
    what a donor line still has: use it rather than repeating the arithmetic."""
    rows = db.execute(f'''SELECT p.id AS copy_part_id, p.copy_id, p.item_id, p.color_id,
                                 max(p.quantity - p.missing - p.damaged - {lent_sql('p')}, 0) AS have, c.storage_id
                          FROM copy_part p JOIN copy c ON c.id=p.copy_id
                          WHERE p.retired_at IS NULL AND p.is_spare=0 AND p.copy_figure_id IS NULL AND p.checked=1
                          AND c.archived_at IS NULL AND c.build_state IN (SELECT value FROM json_each(?))
                          {'' if copy_ids is None else 'AND c.id IN (SELECT value FROM json_each(?))'}
                          ORDER BY c.id, p.id''', (json.dumps(list(states)), *([] if copy_ids is None else [json.dumps(sorted(copy_ids))])))
    pairs = None if wanted is None else {tuple(pair) for pair in wanted}
    return [dict(r) for r in rows if r['have'] > 0 and (pairs is None or (r['item_id'], r['color_id']) in pairs)]
