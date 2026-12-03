"""#690 B2: Brickset's loose and wanted minifigures as rows of the Brickset fields plan (no write here)."""


def _sync():
    from .. import sync                                   # the package imports this module
    return sync


def _loose_count(db, item_id):
    row = db.execute(
        "SELECT COALESCE(sum(quantity), 0) FROM main.stock WHERE kind='minifigure' AND item_id=? AND archived_at IS NULL",
        (item_id,),
    ).fetchone()
    return row[0] if row else 0


def _live_wishes(db, item_id, wish_list):
    return db.execute(
        "SELECT id, quantity FROM main.wish WHERE kind='minifigure' AND item_id=? AND wishlist_id=? AND archived_at IS NULL ORDER BY id",
        (item_id, wish_list),
    ).fetchall()


def _row(kind, key, item_id, number, name, remote, here, state, default, tickable, *, table=None, target_id=None, **extra):
    return dict(
        key=key, kind=kind, table=table, target_id=target_id,
        item_id=item_id, number=number, name=name, flag=None,
        remote=remote, here=here, state=state, options=[],
        default=default, tickable=tickable, **extra,
    )


def _unlisted(fig):
    """Single place, use it rather than writing a copy: a figure keyed by item id that Brickset never listed."""
    return bool((fig or {}).get('unlisted') and 'number' in (fig or {}))


def _fold(figures, listed_numbers, translated, unlisted_items):
    """Single place, use it rather than writing a copy: the figures by item (listed numbers first, then unlisted ones) and the unmatched numbers."""
    unmatched = []
    by_item = {}
    for number in listed_numbers:
        item_id = translated.get(number)
        if item_id is None:
            unmatched.append(number)
            continue
        fig = figures[number] or {}
        loose = fig.get('loose')
        entry = by_item.get(item_id)
        if entry is None:
            by_item[item_id] = dict(
                number=number, name=fig.get('name') or '',
                loose=loose if loose is not None else 0,
                wanted=bool(fig.get('wanted')), unlisted=bool(fig.get('unlisted')),
                partial=bool(fig.get('partial')),
            )
        else:
            if not entry['name']:
                entry['name'] = fig.get('name') or ''
            if loose is not None:
                entry['loose'] += loose
            entry['wanted'] = entry['wanted'] or bool(fig.get('wanted'))
            entry['unlisted'] = entry['unlisted'] and bool(fig.get('unlisted'))
            entry['partial'] = entry['partial'] or bool(fig.get('partial'))
    for item_id, fig in sorted(unlisted_items, key=lambda kv: (str((kv[1] or {}).get('number') or ''), str(kv[0]))):
        fig = fig or {}
        if item_id in by_item:
            continue
        by_item[item_id] = dict(
            number=fig.get('number') or '', name=fig.get('name') or '',
            loose=fig.get('loose') if fig.get('loose') is not None else 0,
            wanted=bool(fig.get('wanted')), unlisted=True,
            partial=bool(fig.get('partial')),
        )
    return by_item, unmatched


def _figure_rows(db, item_id, fig, name, wish_list, complete):
    """Single place, use it rather than writing a copy: the loose, fewer, wish and remove rows of one figure, in that order."""
    out = []
    number = fig['number']
    remote = fig['loose']
    here = _loose_count(db, item_id)
    partial = (not complete) or bool(fig.get('partial'))
    if not fig.get('unlisted'):      # a figure Brickset never returned has no loose comparison at all: no false Fewer row
        if remote > here:
            out.append(_row(
                'minifig_loose', f'minifig:loose:{item_id}', item_id, number, name,
                remote, here, 'add', True, True, quantity=remote - here,
            ))
        elif remote < here and not partial:
            out.append(_row(
                'minifig_fewer', f'minifig:fewer:{item_id}', item_id, number, name,
                remote, here, 'info', None, False,
            ))
    wanted = bool(fig.get('wanted'))
    wishes = _live_wishes(db, item_id, wish_list)
    if wanted and not wishes:
        out.append(_row(
            'minifig_wish', f'minifig:wish:{item_id}', item_id, number, name,
            1, None, 'add', True, True,
        ))
    elif not wanted and wishes and not partial:
        for wish_id, wish_qty in wishes:
            out.append(_row(
                'minifig_remove', f'minifig:remove:{wish_id}', item_id, number, name,
                None, wish_qty, 'remove', False, True, table='wish', target_id=wish_id,
            ))
    return out


def rows(db, figures, wish_list='default', *, complete=True):
    """Build minifigure loose-stock and wish rows and unmatched numbers from Brickset's figures map. New branches go into the helpers above, not back into this body."""
    sync = _sync()
    if not figures:
        return [], []
    listed_numbers = sorted(k for k, fig in figures.items() if not _unlisted(fig))
    translated = sync.translate(db, listed_numbers, kinds=('minifigure',)) if listed_numbers else {}
    unlisted_items = [(k, fig) for k, fig in figures.items() if _unlisted(fig)]
    item_ids = sorted({iid for iid in translated.values() if iid is not None} | {k for k, _ in unlisted_items}, key=str)
    names = sync._names(db, item_ids) if item_ids else {}
    by_item, unmatched = _fold(figures, listed_numbers, translated, unlisted_items)
    out = []
    for item_id, fig in by_item.items():
        _, item_name = names.get(item_id, (fig['number'], ''))
        out.extend(_figure_rows(db, item_id, fig, fig['name'] or item_name, wish_list, complete))
    return out, unmatched
