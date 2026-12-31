"""The picks of "Try one tonight" (#2055): owned sets that wait to be checked or built, and the setting that switches the suggestions.

Read only: nothing is written and no network is used. The number of SQL statements does not grow with the collection."""

KEY = 'try_one_tonight'                                   # in main.setting: 'on' or 'off'
PLACES = 3                                                # sets suggested at a time
NEARLY = 10                                               # the largest gap a checked copy of group 1 may have


def enabled(db):
    """On unless someone switched it off, so a collection that never stored the setting shows the suggestions."""
    row = db.execute('SELECT value FROM main.setting WHERE key=?', (KEY,)).fetchone()
    return row is None or row[0] != 'off'


def _rank(bar):
    """`(group, gap)` of a copy from its entry of `collection._copy_bars` (None: no parts list).

    Group 1: checked to the end with a small gap. Group 2: never checked (gap None). Group 3: the rest."""
    if bar is None:
        return 2, None
    found, missing, total, figures, damaged = bar[:5]
    lent = bar[6] if len(bar) > 6 else 0                  # lent pieces are not found, but they do not make a check incomplete
    gap = missing + damaged + figures                     # lent pieces are no gap: they come back
    checked = found + missing + lent == total
    if checked and gap <= NEARLY:
        return 1, gap
    if not checked and not (found or missing or damaged or figures):
        return 2, None
    return 3, gap


def candidates(db):
    """One `{copy_id, item_id, group, gap}` per set, in the fixed order, so the best copy stands for its set.

    Sealed, built and parted-out copies do not wait for anything. Group 1 goes smallest gap first; ties and the other groups go oldest first."""
    from . import collection                              # not at the top: admin imports this module for the setting alone
    rows = db.execute("""SELECT id, item_id, created_at FROM main.copy WHERE archived_at IS NULL AND coalesce(completeness,'')!='sealed'
                         AND (build_state IS NULL OR build_state NOT IN ('built','parted_out'))""").fetchall()
    bars = collection._copy_bars(db, [r['id'] for r in rows])
    ranked = []
    for row in rows:
        group, gap = _rank(bars.get(row['id']))
        ranked.append(((group, gap if group == 1 else 0, row['created_at'], row['id']),
                       dict(copy_id=row['id'], item_id=row['item_id'], group=group, gap=gap)))
    picks = {}
    for _, pick in sorted(ranked, key=lambda entry: entry[0]):
        picks.setdefault(pick['item_id'], pick)
    return list(picks.values())


def first(db):
    """What shows before anyone asks for other sets: the same on every call."""
    return candidates(db)[:PLACES]


def shuffle(db, shown, rng):
    """Other sets at random, every group alike; `shown` are the item ids on screen, taken again only when too few others exist.

    `rng` is the caller's `random.Random`, so a pick can be repeated."""
    seen = set(shown)
    others, again = [], []
    for pick in candidates(db):
        (again if pick['item_id'] in seen else others).append(pick)
    picks = rng.sample(others, min(PLACES, len(others)))
    return picks + rng.sample(again, min(PLACES - len(picks), len(again)))
