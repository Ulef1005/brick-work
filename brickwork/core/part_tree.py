"""The tree of part groups (group, category, size or shape) read directly from `part_search.db`.

A print folds under its base part and counts under the base part's shelf (category and size) in the index.
A sticker or a print with no base counts as `prints` only, in its own category. The table `GROUPS` is owned
here so the browse tree stays separate from `part_groups`, which serves part lists and picking orders.
"""
from contextlib import closing
import logging
import re
import sqlite3

from . import part_search
from .read_only import read_only

logger = logging.getLogger(__name__)

GROUPS = {
    'Bricks': (
        'Bricks', 'Bricks Special', 'Bricks Round and Cones', 'Baseplates',
    ),
    'Slopes and curves': (
        'Bricks Sloped', 'Bricks Curved', 'Bricks Wedged',
    ),
    'Plates': (
        'Plates', 'Plates Special', 'Plates Round Curved and Dishes', 'Plates Wedged',
    ),
    'Tiles': (
        'Tiles', 'Tiles Round and Curved', 'Tiles Special',
    ),
    'Technic': (
        'Technic Axles', 'Technic Beams', 'Technic Beams Special', 'Technic Bricks', 'Technic Bushes',
        'Technic Connectors', 'Technic Gears', 'Technic Pins', 'Technic Special', 'Pneumatics',
        'Technic Panels', 'Technic Steering, Suspension and Engine',
    ),
    'Hinges, bars and connectors': (
        'Hinges, Arms and Turntables', 'Bars, Ladders and Fences', 'Tubes and Hoses',
        'String, Bands and Reels', 'Supports, Girders and Cranes',
    ),
    'Windows, doors and panels': (
        'Windows and Doors', 'Panels', 'Windscreens and Fuselage',
    ),
    'Wheels and vehicles': (
        'Wheels and Tyres', 'Transportation - Land', 'Transportation - Sea and Air',
    ),
    'Minifigure parts': (
        'Minifig Accessories', 'Minifig Heads', 'Minifig Headwear', 'Minifig Headwear Accessories',
        'Minifig Neckwear', 'Minifig Shields, Weapons, & Tools', 'Minifig Upper Body',
        'Large Buildable Figures', 'Tools', 'Minifig Hipwear', 'Minifig Lower Body', 'Minifigs',
        'Minidoll Heads', 'Minidoll Upper Body', 'Minidoll Lower Body',
    ),
    'Nature and creatures': (
        'Plants & Trees', 'Animal / Creature Accessories', 'Animal / Creature Body Parts',
        'Animals / Creatures', 'Rock',
    ),
    'Decoration and extras': (
        'Containers', 'Flags, Banners and Signs', 'Energy Effects', 'Projectiles / Launchers',
        'Stickers', 'Electronics', 'Magnets and Holders',
    ),
    'Duplo and other systems': (
        'Duplo, Quatro and Primo', 'Belville, Scala and Fabuland', 'Clikits', 'HO Scale',
        'Modulex', 'Non-Buildable Figures (Duplo, Fabuland, etc)', 'Non-System Parts', 'Znap',
    ),
    'Gear': (
        'Gear Parts', 'Pen & Watch',
    ),
    'Other': (
        'Other', 'Mechanical',
    ),
}

_CATEGORY_GROUP = {category: group for group, categories in GROUPS.items() for category in categories}
_CATEGORY_RANK = {category: index for categories in GROUPS.values() for index, category in enumerate(categories)}
_GROUP_KEY = re.compile(r'g-([a-z0-9-]+)')
_CAT_KEY = re.compile(r'c(0|[1-9][0-9]{0,17})')
_SIZE_KEY = re.compile(r'c(0|[1-9][0-9]{0,17})-(.+)')


def _slug(name):
    return re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')


_GROUP_BY_SLUG = {_slug(name): name for name in GROUPS}


def _away():
    return 'unavailable' if read_only() else 'preparing'


def _count(parts, prints, with_prints):
    return parts + prints if with_prints else parts


def _size_key(cat_id, size):
    return f'c{cat_id}-{size}' if size else f'c{cat_id}-none'


def _size_order(size):
    """Order sizes by dimension count then numeric dimensions, so 1x2 comes before 1x10."""
    if not size:
        return (1, 0, (), '')
    try:
        dims = tuple(float(value) for value in size.split('x'))
    except ValueError:
        return (0, 99, (), size)
    return (0, len(dims), dims, size)


def _parse_key(key):
    if not isinstance(key, str):
        return None
    match = _GROUP_KEY.fullmatch(key)
    if match:
        group = _GROUP_BY_SLUG.get(match[1])
        return ('group', group) if group is not None else None
    match = _CAT_KEY.fullmatch(key)
    if match:
        return ('category', int(match[1]))
    match = _SIZE_KEY.fullmatch(key)
    if match:
        cat_id, rest = int(match[1]), match[2]
        return ('size', (cat_id, '' if rest == 'none' else rest))
    return None


def _category_names(db):
    return {
        cat_id: name or ''
        for cat_id, name in db.execute(
            'SELECT category_id, category FROM part WHERE category_id IS NOT NULL GROUP BY category_id'
        )
    }


def _category_order(name):
    rank = _CATEGORY_RANK.get(name)
    if rank is not None:
        return (0, rank, '')
    return (1, 0, name.casefold(), name)


def _resolve_node(db, key):
    parsed = _parse_key(key)
    if parsed is None:
        return None
    kind, value = parsed
    if kind == 'group':
        names = _category_names(db)
        rows = db.execute('SELECT DISTINCT shelf_category_id FROM part WHERE shelf_category_id IS NOT NULL')
        categories = sorted(cat_id for (cat_id,) in rows if group_of(names.get(cat_id, '')) == value)
        return part_search.Node(categories=tuple(categories)) if categories else None
    if kind == 'category':
        found = db.execute('SELECT 1 FROM part WHERE shelf_category_id=? LIMIT 1', (value,)).fetchone()
        return part_search.Node(categories=(value,)) if found else None
    cat_id, size = value
    if size == '':
        found = db.execute(
            "SELECT 1 FROM part WHERE shelf_category_id=? AND (shelf_size IS NULL OR shelf_size='') LIMIT 1",
            (cat_id,),
        ).fetchone()
    else:
        found = db.execute(
            'SELECT 1 FROM part WHERE shelf_category_id=? AND shelf_size=? LIMIT 1',
            (cat_id, size),
        ).fetchone()
    return part_search.Node(categories=(cat_id,), size=size) if found else None


def _shape_rows(db, target, *, prints=False, limit=50, offset=0):
    marks = ','.join('?' * len(target.categories))
    clauses = [f'shelf_category_id IN ({marks})']
    params = list(target.categories)
    if target.size == '':
        clauses.append("(shelf_size IS NULL OR shelf_size='')")
    elif target.size is not None:
        clauses.append('shelf_size=?')
        params.append(target.size)
    if not prints:
        clauses.append('variant=0')
    else:
        clauses.append('(variant=0 OR (variant=1 AND base_item_id IS NULL))')
    where = ' AND '.join(clauses)
    total = db.execute(f'SELECT COUNT(*) FROM part WHERE {where}', params).fetchone()[0]
    limit, offset = max(limit, 0), max(offset, 0)
    rows = []
    if limit and offset < total:
        sql = (
            'SELECT item_id, number, name, colours, variant, '
            'CASE WHEN variant=0 THEN '
            '(SELECT COUNT(*) FROM part c WHERE c.variant=1 AND c.base_item_id=part.item_id) '
            'ELSE 0 END '
            f'FROM part WHERE {where} '
            'ORDER BY variant ASC, colours DESC, doc ASC LIMIT ? OFFSET ?'
        )
        rows = [
            dict(item_id=r[0], number=r[1], name=r[2], colours=r[3], prints=r[5], print=bool(r[4]))
            for r in db.execute(sql, (*params, limit, offset))
        ]
    return total, rows


def _empty_groups(state):
    return dict(state=state, groups=[], total=0, parts=0, prints=0, count=0)


def _empty_category(state, cat_id, key):
    return dict(state=state, group=None, name='', id=cat_id, key=key, parts=0, prints=0, count=0, by='shape', sizes=[], shapes=[])


def _empty_shapes(state):
    return dict(state=state, total=0, shapes=[])


def group_of(category) -> str:
    """The tree group for a category name; unknown names go under Other."""
    return _CATEGORY_GROUP.get(category, 'Other')


def groups(path, *, prints=False) -> dict:
    """All non-empty groups and their categories, counted over the index's shelf."""
    state, db = part_search.open_index(path)
    if db is None:
        return _empty_groups(state)
    try:
        with closing(db):
            names = _category_names(db)
            counts = {}
            for cat_id, variant, total in db.execute(
                'SELECT shelf_category_id, variant, COUNT(*) FROM part '
                'WHERE shelf_category_id IS NOT NULL GROUP BY shelf_category_id, variant'
            ):
                parts_n, prints_n = counts.get(cat_id, (0, 0))
                if variant:
                    prints_n += total
                else:
                    parts_n += total
                counts[cat_id] = (parts_n, prints_n)
    except sqlite3.DatabaseError:
        logger.warning('The part search file cannot be read for the part tree', exc_info=True)
        return _empty_groups(_away())

    grouped = {}
    for cat_id, (parts_n, prints_n) in counts.items():
        if parts_n + prints_n == 0:
            continue
        name = names.get(cat_id, '')
        group = group_of(name)
        grouped.setdefault(group, []).append(
            dict(key=f'c{cat_id}', id=cat_id, name=name, parts=parts_n, prints=prints_n, count=_count(parts_n, prints_n, prints))
        )

    out = []
    total_parts = total_prints = 0
    for group_name in GROUPS:
        categories = grouped.get(group_name)
        if not categories:
            continue
        categories.sort(key=lambda row: _category_order(row['name']))
        g_parts = sum(row['parts'] for row in categories)
        g_prints = sum(row['prints'] for row in categories)
        total_parts += g_parts
        total_prints += g_prints
        out.append(
            dict(
                key=f'g-{_slug(group_name)}',
                name=group_name,
                parts=g_parts,
                prints=g_prints,
                count=_count(g_parts, g_prints, prints),
                categories=categories,
            )
        )
    total = _count(total_parts, total_prints, prints)
    return dict(state='ready', groups=out, total=total, parts=total_parts, prints=total_prints, count=total)


def category(path, key, *, prints=False) -> dict | None:
    """One category with its sizes (most parts first, smaller sizes first, unsized last) or shapes."""
    parsed = _parse_key(key)
    if parsed is None or parsed[0] != 'category':
        return None
    cat_id = parsed[1]
    state, db = part_search.open_index(path)
    if db is None:
        return _empty_category(state, cat_id, key)
    try:
        with closing(db):
            size_counts = {}
            for raw_size, variant, total in db.execute(
                'SELECT shelf_size, variant, COUNT(*) FROM part '
                'WHERE shelf_category_id=? GROUP BY shelf_size, variant',
                (cat_id,),
            ):
                size = raw_size or ''
                parts_n, prints_n = size_counts.get(size, (0, 0))
                if variant:
                    prints_n += total
                else:
                    parts_n += total
                size_counts[size] = (parts_n, prints_n)
            if not size_counts:
                return None
            row = db.execute('SELECT category FROM part WHERE category_id=? LIMIT 1', (cat_id,)).fetchone()
            name = (row[0] or '') if row else ''
            parts_n = sum(p for p, _ in size_counts.values())
            prints_n = sum(pr for _, pr in size_counts.values())
            has_sizes = any(size for size in size_counts)
            if has_sizes:
                sizes = [
                    dict(key=_size_key(cat_id, size), size=size, parts=p, prints=pr, count=_count(p, pr, prints))
                    for size, (p, pr) in size_counts.items()
                    if p + pr > 0
                ]
                sizes.sort(key=lambda s: (s['size'] == '', -s['count'], _size_order(s['size'])))
                by, shape_list = 'size', []
            else:
                sizes = []
                by = 'shape'
                _, shape_list = _shape_rows(db, part_search.Node(categories=(cat_id,)), prints=prints, limit=50, offset=0)
    except sqlite3.DatabaseError:
        logger.warning('The part search file cannot be read for the part tree', exc_info=True)
        return _empty_category(_away(), cat_id, key)

    return dict(
        state='ready',
        group=group_of(name),
        name=name,
        id=cat_id,
        key=f'c{cat_id}',
        parts=parts_n,
        prints=prints_n,
        count=_count(parts_n, prints_n, prints),
        by=by,
        sizes=sizes,
        shapes=shape_list,
    )


def shapes(path, key, *, prints=False, limit=50, offset=0) -> dict:
    """The base parts of a node (most colours first, then popularity), with orphan variants after them when prints is true."""
    state, db = part_search.open_index(path)
    if db is None:
        return _empty_shapes(state)
    try:
        with closing(db):
            target = _resolve_node(db, key)
            if target is None:
                return _empty_shapes('ready')
            total, rows = _shape_rows(db, target, prints=prints, limit=limit, offset=offset)
            return dict(state='ready', total=total, shapes=rows)
    except sqlite3.DatabaseError:
        logger.warning('The part search file cannot be read for the part tree', exc_info=True)
        return _empty_shapes(_away())


def node(path, key) -> part_search.Node | None:
    """The search node matching a group, category or size key, or None when unknown or unavailable."""
    state, db = part_search.open_index(path)
    if db is None:
        return None
    try:
        with closing(db):
            return _resolve_node(db, key)
    except sqlite3.DatabaseError:
        logger.warning('The part search file cannot be read for the part tree', exc_info=True)
        return None
