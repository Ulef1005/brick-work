"""The shared derived-copy completeness rule; callers own writes and receipts."""
import json

from ..store4 import copies


# User docs: docs/reference/metrics.md#completeness
def derived_state(db, copy_id):
    """`complete` or `incomplete` for a copy whose completeness is derived, else None: the 4.0 rule is `store4.copies`'s
    (live, non-spare, non-figure lines; retired lines are no lines)."""
    return copies.derived_completeness(db, copy_id)


def shown_sql(alias):
    """`shown` as one SQL expression, for lists and filters (`alias` = the copy table alias). Damaged parts do not count: a hand mark
    stays unless parts are lent."""
    return f"""CASE WHEN EXISTS(SELECT 1 FROM copy_part p JOIN copy_lending l ON l.copy_part_id=p.id AND l.ended_at IS NULL
               WHERE p.copy_id={alias}.id AND p.retired_at IS NULL) THEN 'incomplete' ELSE {alias}.completeness END"""


def shown(db, copy_ids):
    """The shown completeness: `incomplete` while anything of the copy is lent, else the stored value (one rule, two forms: shown_sql for lists and filters)."""
    ids = sorted({i for i in copy_ids if i is not None})
    if not ids:
        return {}
    return {r['id']: r['shown'] for r in db.execute(f'''SELECT c.id, {shown_sql('c')} AS shown FROM copy c
                         WHERE c.id IN (SELECT value FROM json_each(?))''', (json.dumps(ids),))}
