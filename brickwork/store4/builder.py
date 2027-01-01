"""The catalogue builder (design 3.1, 3.5, 6.1, 6.2): Rebrickable dump + seeds -> catalogue.db, built beside and swapped in.

M.2a loads the raw tables, ids, retired rows, kinds, build history and FTS. M.2b adds the mapping layers through LAYERS
(item_link / color_link rows, `bl_digest`, link keys in the FTS); nothing here writes the collection file."""
from collections import defaultdict, namedtuple
from contextlib import closing
import fcntl
import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid

from .sizekey import name_key as size_key_of
from .connect import _uri, create_catalogue
from .dump import Dump
from .errors import CatalogueMismatch, DumpError
from .bldigest import inventory_digest
from .bricklink_list import _stamp, carry_lists
from .kept import UNFIT, open_kept, used_marks, warn_missing, warn_not_kept
from .layers import DEFAULT_LAYERS, FTS_INSERT, _insert, _name_key, read_ldraw, shipped_version
from .lookup import REBRICKABLE_NAMESPACE
from .mappings import MAPPINGS_DIR, read_mapping
from .seeds import FIXED_COLORS, LOCAL_BASE, CollectionSeed, OldCatalogue, Seeds
from .set_facts import write_set_facts
from .swap import build_lock, check_new, new_path, publish, recheck_merged, remove_new

ITEM_COLS = ('id', 'kind', 'kind_source', 'name', 'name_key', 'size_key', 'year', 'num_parts', 'theme_id', 'category_id', 'material',
             'img_url', 'born_provider', 'born_namespace', 'born_key', 'adopted', 'build_id', 'digest', 'retired_at')
COLOR_COLS = ('id', 'name', 'rgb', 'is_trans', 'born_provider', 'born_key', 'build_id', 'retired_at')
BUILD_COLS = ('id', 'kind', 'seeded_from', 'started_at', 'finished_at', 'app_version', 'mapping_version', 'files_json', 'counts_json',
              'job_id', 'note')
NAMESPACE_KIND = {namespace: kind for kind, namespace in REBRICKABLE_NAMESPACE.items()}
BUILD_KINDS = ('rebrickable_dump', 'mapping', 'bricklink_list', 'bricklink_colors')
# callables layer(db, ctx), run after the raw tables are loaded. The BrickLink lists of the file being replaced are carried before
# bl_digest: the list's upgrades and kind corrections decide which links the digests project through.
LAYERS = [*DEFAULT_LAYERS[:-1], carry_lists, DEFAULT_LAYERS[-1]]


class Context:
    """What a mapping layer needs after the raw tables are loaded."""

    def __init__(self, build_id, item_ids, color_ids, retired, *, parts=(), set_ids=(), incomplete_inventories=(),
                 mappings_dir=MAPPINGS_DIR, local_dir=None, old=None):
        self.old = old                                        # the file being replaced (OldCatalogue) or None
        self.build_id, self.item_ids, self.color_ids, self.retired = build_id, item_ids, color_ids, retired   # every row of the new file
        self.parts = list(parts)                              # (part_num, name) of every part in the file, retired too: the leg rule's input
        self.part_num = {i: k[1] for k, i in self.item_ids.items() if k[0] == 'parts'}
        self.set_ids = list(set_ids)                          # (set_num, id) of items of kind 'set', retired too: the set-number rule's input
        self.incomplete_inventories = set(incomplete_inventories)   # new inventory ids that lost a dump line: no bl_digest
        self.mappings_dir, self.local_dir = Path(mappings_dir), Path(local_dir) if local_dir else None
        self.report = {}                                      # what the layers add to counts_json
        self.ldraw = None                                     # read_ldraw(dump): the optional LDraw rows, set by _load


Colours = namedtuple('Colours', 'colors color_ids live_color_ids new_colors retired_colors next_color')   # what _colours hands _load
Items = namedtuple('Items', 'items dump_keys zero_part adopted new_items live_items retired_items next_item item_ids live_ids')   # _items
Inventories = namedtuple('Inventories', 'inv_rows carried totals skipped incomplete retired_inventories old_lists remap')  # totals: collected rows; old_lists: the carried ones' old ids

# The dump's lines are held, summed and sorted by SQLite in temp tables of the build's connection, not in Python. Each key is the
# order the finished table is filled in (all integers), so its rows and rowids come out as a Python sort of the lines would give.
BATCH = 2000                                                  # inventory lines held in Python at a time
TEMP_TABLES = {
    'part_lines': ('tmp_part_line', 'inventory_id INTEGER, item_id INTEGER, color_id INTEGER, is_spare INTEGER, quantity INTEGER',
                   'inventory_id, item_id, color_id, is_spare'),
    'figure_lines': ('tmp_figure_line', 'inventory_id INTEGER, item_id INTEGER, quantity INTEGER', 'inventory_id, item_id'),
    'set_lines': ('tmp_set_line', 'inventory_id INTEGER, item_id INTEGER, quantity INTEGER', 'inventory_id, item_id'),
    'pictures': ('tmp_picture', 'item_id INTEGER, color_id INTEGER, url TEXT', 'item_id, color_id'),
}


def _digest(fields):
    return hashlib.sha256('\x1f'.join(fields).encode()).hexdigest()


def _sort_color_key(key):
    try:
        return (0, int(key), key)
    except ValueError:
        return (1, 0, key)


def theme_kinds(mappings_dir=MAPPINGS_DIR):
    """{rb theme id: kind} from the shipped theme_kinds.csv."""
    _, rows = read_mapping(Path(mappings_dir) / 'theme_kinds.csv')
    return {int(r['rb_theme_id']): r['kind'] for r in rows}


def _kind_of_theme(theme_id, parents, kinds):
    """The kind a zero-part set's theme gives: its own row, else the nearest ancestor's, else None."""
    seen = set()
    while theme_id is not None and theme_id not in seen:
        if theme_id in kinds:
            return kinds[theme_id]
        seen.add(theme_id)
        theme_id = parents.get(theme_id)
    return None


def _collection_item_row(row, build_id, retired_at):
    """A retired item known only from the collection: its own fields, no theme or category."""
    ns = row['born_namespace']
    kind, source = row['kind'], row['kind_source']
    if ns != 'sets':
        kind, source = NAMESPACE_KIND[ns], 'namespace'
    elif source not in ('namespace', 'theme', 'bricklink'):
        source = 'bricklink'                 # 'manual' is a person's decision; the closest catalogue word is a correction
    if source == 'namespace':
        kind = NAMESPACE_KIND[ns]
    digest = row['digest'] or _digest([ns, row['born_key'], row['name'], str(row['year']), str(row['num_parts'])])
    return dict(id=row['id'], kind=kind, kind_source=source, name=row['name'], name_key=_name_key(row['name']),
                size_key=size_key_of(row['name']), year=row['year'], num_parts=row['num_parts'], theme_id=None, category_id=None,
                material=None, img_url=None, born_provider='rebrickable', born_namespace=ns, born_key=row['born_key'],
                adopted=int(row['id'] >= LOCAL_BASE), build_id=build_id, digest=digest, retired_at=retired_at)


def _collection_color_row(row, build_id, retired_at):
    return dict(id=row['id'], name=row['name'], rgb=row['rgb'], is_trans=row['is_trans'], born_provider='rebrickable',
                born_key=row['born_key'], build_id=build_id, retired_at=retired_at)


def build(dump_dir, target, *, collection=None, app_version, now=None, mappings_dir=MAPPINGS_DIR, local_dir=None, locked=False,
          keep_from=None):
    """Build `target` (normally catalogue.db) from a Rebrickable dump directory and return the report dict.

    Seeds ids by born key from the existing `target` (the file being replaced) and from `collection` (read-only). The new
    file is built as `<target>.new`, checked, and swapped in; the replaced file stays as `<target>.prev`.

    `mappings_dir` holds the shipped mapping files; `local_dir` (optional, data/mappings/) the install's own layer.
    `keep_from` is the catalogue file a Rebuild moved aside: when there is no `target`, the data of retired items the collection
    references are kept from it (`kept.KeptCatalogue`), every item and colour of the dump keeps the id it had there, and no number
    it used is given to something else. An item does not keep its number when it was merged away in the collection (the number belongs
    to the merge), when the collection holds it as an item of its own (an adopted local item keeps the collection's number), or when
    the build had to go on without the old file's data."""
    target = Path(target)
    if locked:                                              # the caller holds `swap.build_lock(target)` already (one flock per process)
        return _build_locked(dump_dir, target, collection, app_version, now, mappings_dir, local_dir, keep_from)
    with build_lock(target):
        return _build_locked(dump_dir, target, collection, app_version, now, mappings_dir, local_dir, keep_from)


def _seeds(old, coll, marks):
    """The seeds of one build, numbering above `marks`."""
    seeds = Seeds(old, coll)
    seeds.start_above(marks)
    return seeds


def _seeds_with_kept(keep_from, coll, dump, marks):
    """(stand-in, its seeds), or (None, None) when it cannot be kept from."""
    _, build_id, _, known_builds = _build_history(None, coll)
    kept = open_kept(keep_from, coll, dump, known_builds, build_id)
    if kept is not None:
        try:
            return kept, _seeds(kept, coll, marks)
        except BaseException as exc:
            kept.close()
            if isinstance(exc, MemoryError) or not isinstance(exc, Exception):
                raise
            # ids in conflict: the Rebuild goes on without the old file
            warn_not_kept(UNFIT, exc_info=not isinstance(exc, CatalogueMismatch), collection=coll)
    return None, None


def _build_checked(*args):
    """`_build_new`, with a value it cannot read named as the dump's fault."""
    try:
        return _build_new(*args)
    except ValueError as exc:
        raise DumpError(f'the dump holds a value the builder cannot read: {exc}') from exc


def _build_locked(dump_dir, target, collection, app_version, now, mappings_dir, local_dir, keep_from=None):
    new, prev = new_path(target), target.with_name(target.name + '.prev')
    started = time.monotonic()
    started_at = _stamp(now)
    dump = Dump(dump_dir)
    old = OldCatalogue(target) if target.exists() else None
    kept = None
    try:
        coll = CollectionSeed(collection) if collection else None
        marks = (0, 0)
        if old is None and keep_from and coll:
            marks = used_marks(keep_from, coll)               # once: they hold for every try, with the stand-in or without
            kept, seeds = _seeds_with_kept(keep_from, coll, dump, marks)
        if kept is None:
            seeds = _seeds(old, coll, marks)
        remove_new(new)
        try:
            report = None
            try:
                report = _build_checked(dump, new, old, coll, seeds, app_version, started_at, now, mappings_dir, local_dir, kept)
            except (DumpError, OSError, MemoryError):
                raise
            except Exception:
                if kept is None:
                    raise
                warn_not_kept(UNFIT, exc_info=True, collection=coll)
            if report is None:                                # the kept data broke the build: once more without them
                kept.close()
                kept = seeds = dump = None                    # released before the second build needs the memory
                remove_new(new)                               # a fresh dump and fresh seeds: the first try consumed and changed them
                dump = Dump(dump_dir)
                report = _build_checked(dump, new, old, coll, _seeds(old, coll, marks), app_version, started_at, now, mappings_dir,
                                        local_dir, None)
            if coll:
                recheck_merged(new, collection)
            report['seconds'] = round(time.monotonic() - started, 1)
        except BaseException:
            remove_new(new)
            raise
        publish(new, target, keep_previous=bool(old))
    finally:
        if old:
            old.close()
        if kept:
            kept.close()
    if kept:                                                  # only a build that used the stand-in: a fallback has its own line
        warn_missing(kept.missing, coll)
    report.update(target=str(target), previous=str(prev) if old else None, bytes=target.stat().st_size)
    return report


def _build_pragmas(db):
    """How the building connection is set, before its transaction. One place, so the memory test builds as the build does."""
    db.execute('PRAGMA foreign_keys=OFF')
    db.execute('PRAGMA synchronous=OFF')
    db.execute('PRAGMA temp_store=FILE')                      # the collected lines spill to disk; cannot change inside a transaction
    db.execute('PRAGMA temp.cache_size=-8192')                # KiB


def _build_new(dump, new, old, coll, seeds, app_version, started_at, now, mappings_dir, local_dir, kept=None):
    db = create_catalogue(new)
    db.isolation_level = None
    try:
        _build_pragmas(db)
        db.execute('BEGIN')
        report = _load(db, dump, old, coll, seeds, app_version, started_at, now, mappings_dir, local_dir, kept)
        db.execute('COMMIT')
        check_new(db)
        return report
    finally:
        db.close()


def _build_history(old, coll):
    """The old file's builds plus a placeholder per collection build it lacks; the new build's id and where its seeds came from."""
    build_rows = [dict(r) for r in old.builds] if old else []
    if coll:
        have = {b['id'] for b in build_rows}
        for b in coll.builds:
            if b['id'] in have:
                continue
            build_rows.append(dict(id=b['id'], kind=b['kind'] if b['kind'] in BUILD_KINDS else 'rebrickable_dump', seeded_from=None,
                                   started_at=b['activated_at'], finished_at=b['activated_at'], app_version='unknown',
                                   mapping_version=b['mapping_version'], files_json='[]', counts_json='{}', job_id=None,
                                   note='placeholder: the catalogue lacks this build; the collection activated it'))
    build_id = max([b['id'] for b in build_rows] or [0]) + 1
    seeded_from = 'catalogue' if old else ('collection' if coll else 'none')
    known_builds = {b['id'] for b in build_rows}
    return build_rows, build_id, seeded_from, known_builds


def _themes_and_categories(dump, old, kinds, build_id, retired_at_default):
    """The dump's themes and part categories, then the old file's vanished ones carried retired; and how many were carried."""
    themes = {}
    for r in dump.rows('themes'):
        themes[int(r[0])] = dict(id=int(r[0]), name=r[1], parent_id=int(r[2]) if r[2] else None, item_kind=kinds.get(int(r[0])),
                                 build_id=build_id, retired_at=None)
    categories = {int(r[0]): dict(id=int(r[0]), name=r[1], build_id=build_id, retired_at=None) for r in dump.rows('part_categories')}
    carried_themes = carried_categories = 0
    for src, dst in ((old.themes if old else {}, themes), (old.categories if old else {}, categories)):
        for id_, row in src.items():
            if id_ not in dst:
                dst[id_] = dict(row, retired_at=row['retired_at'] or retired_at_default)
                if dst is themes:
                    carried_themes += 1
                else:
                    carried_categories += 1
    return themes, categories, carried_themes, carried_categories


def _numbered(from_file, last):
    """(id, last number in use, 1 when fresh) for a key that needs a number: the moved-aside file's, else the next one."""
    if from_file is not None:
        return from_file, last, 0
    if last + 1 >= LOCAL_BASE:                        # only a damaged high-water mark gets here; the next number would be a local item's
        raise CatalogueMismatch(f'the next catalogue number {last + 1} belongs to your own items; a high-water mark is damaged')
    return last + 1, last + 1, 1


def _colours(dump, old, coll, seeds, build_id, retired_at_default):
    """The dump's colours (new ones numbered by the seeds), then the seeded ones the dump lacks carried retired."""
    colors = {}
    dump_colors = sorted(dump.rows('colors'), key=lambda r: _sort_color_key(r[0]))
    dump_color_keys = {r[0] for r in dump_colors}
    next_color = seeds.color_hw
    new_colors = 0
    for r in dump_colors:
        key = r[0]
        id_ = seeds.colors.id_of(key)
        if id_ is None:
            id_, next_color, fresh = _numbered(seeds.file_color_id(key), next_color)
            seeds.colors.add(key, id_, 'build' if fresh else 'old catalogue')
            new_colors += fresh
        colors[key] = dict(id=id_, name=r[1], rgb=r[2] or None, is_trans=int(r[3] == 'True'), born_provider='rebrickable',
                           born_key=key, build_id=build_id, retired_at=None)
    retired_colors = 0
    old_colors = old.colors if old else {}
    coll_colors = {c['born_key']: c for c in (coll.colors if coll else []) if c['origin'] == 'catalogue'}
    for key in seeds.colors.by_key:
        if key in colors:
            continue
        if key in old_colors:
            colors[key] = dict(old_colors[key], retired_at=old_colors[key]['retired_at'] or retired_at_default)
        elif key in coll_colors:
            colors[key] = _collection_color_row(coll_colors[key], build_id, retired_at_default)
        else:
            continue                                          # a fixed id (1, 2) that no source has a row for
        retired_colors += 1
    color_ids = {k: c['id'] for k, c in colors.items()}
    live_color_ids = {k: color_ids[k] for k in dump_color_keys}
    return Colours(colors, color_ids, live_color_ids, new_colors, retired_colors, next_color)


def _items(dump, old, coll, seeds, build_id, kinds, parents, known_builds, retired_at_default):
    """The dump's items numbered by the seeds (a returning merged key gets an id of its own, an adoptable one its local id, a key only
    the moved-aside file knows the file's id), then the seeded keys the dump lacks carried retired. Mutates `seeds.items` with every id
    it takes, except the one of a returning merged key, which keeps its old seed entry."""
    override = {}
    for key, row in (old.items if old else {}).items():
        if row['kind_source'] == 'bricklink' and key[0] == 'sets':
            override[key] = (row['kind'], 'bricklink')
    for row in (coll.items if coll else []):                  # a correction only the collection holds (an older catalogue restored)
        key = (row['born_namespace'], row['born_key'])
        if row['origin'] == 'catalogue' and row['kind_source'] == 'bricklink' and key[0] == 'sets' and key not in override:
            override[key] = (row['kind'], 'bricklink')
    items, dump_keys = {}, set()
    zero_part = 0
    pending = []                                              # (namespace, key, built row without id)
    for r in sorted(dump.rows('sets')):
        key = ('sets', r[0])
        np = int(r[4])
        if key in override:
            kind, source = override[key]
        elif np > 0:
            kind, source = 'set', 'namespace'
        else:
            zero_part += 1
            guess = _kind_of_theme(int(r[3]), parents, kinds)
            kind, source = (guess, 'theme') if guess else ('set', 'namespace')
        pending.append((key, dict(kind=kind, kind_source=source, name=r[1], year=int(r[2]), num_parts=np, theme_id=int(r[3]),
                                  category_id=None, material=None, img_url=r[5] or None, digest=_digest(r))))
    for r in sorted(dump.rows('parts')):
        pending.append((('parts', r[0]), dict(kind='part', kind_source='namespace', name=r[1], year=None, num_parts=None, theme_id=None,
                                             category_id=int(r[2]), material=r[3] or None, img_url=None, digest=_digest(r))))
    for r in sorted(dump.rows('minifigs')):
        pending.append((('minifigs', r[0]), dict(kind='minifigure', kind_source='namespace', name=r[1], year=None, num_parts=int(r[2]),
                                                theme_id=None, category_id=None, material=None, img_url=r[3] or None, digest=_digest(r))))
    next_item = seeds.item_hw
    adopted = new_items = 0
    for key, fields in pending:
        dump_keys.add(key)
        id_ = seeds.items.id_of(key)
        if key in seeds.merged_catalogue and key not in seeds.replacement:
            # no catalogue row names a merged id (design 3.6, invariant 4): the id an earlier build gave the key, else a fresh one
            id_, next_item, fresh = _numbered(seeds.file_item_id(key), next_item)
            new_items += fresh
        elif id_ is None and key in seeds.adoptable:
            id_ = seeds.adoptable[key]
            seeds.items.add(key, id_, 'collection (adopted)')
        elif id_ is None:
            id_, next_item, fresh = _numbered(seeds.file_item_id(key), next_item)
            seeds.items.add(key, id_, 'build' if fresh else 'old catalogue')
            new_items += fresh
        if id_ >= LOCAL_BASE:
            adopted += 1
        items[key] = dict(fields, id=id_, name_key=_name_key(fields['name']), size_key=size_key_of(fields['name']),
                          born_provider='rebrickable', born_namespace=key[0], born_key=key[1], adopted=int(id_ >= LOCAL_BASE),
                          build_id=build_id, retired_at=None)
    live_items = len(items)
    retired_items = 0
    old_items = old.items if old else {}
    coll_items = {(r['born_namespace'], r['born_key']): r for r in (coll.items if coll else []) if r['origin'] == 'catalogue'}
    for key, (id_, _src) in seeds.items.by_key.items():
        if key in items:
            continue
        if key in old_items:
            row = old_items[key]
            items[key] = dict(row, id=id_, retired_at=row['retired_at'] or retired_at_default)
        elif key in coll_items:
            row = coll_items[key]
            kept = row['catalogue_build_id'] if row['catalogue_build_id'] in known_builds else build_id
            items[key] = _collection_item_row(row, kept, row['catalogue_retired_at'] or retired_at_default)
        else:
            continue                                          # an adopted key the dump did not have is not a catalogue row
        retired_items += 1
    # An id merged away in the collection is no seed, but when its key also left the dump the old file's row is carried
    # retired under that id (a retired row may name a merged id; only live rows may not), so its carried inventories keep a parent.
    for key, row in old_items.items():
        if key not in items and row['id'] in seeds.merged_ids:
            items[key] = dict(row, retired_at=row['retired_at'] or retired_at_default)
            retired_items += 1
    item_ids = {k: i['id'] for k, i in items.items()}
    live_ids = {k: item_ids[k] for k in dump_keys}
    return Items(items, dump_keys, zero_part, adopted, new_items, live_items, retired_items, next_item, item_ids, live_ids)


def _upsert_quantity(table, key):
    """The insert that sums the quantities of lines naming the same key."""
    marks = ','.join('?' * (len(key.split(',')) + 1))
    return f'INSERT INTO temp.{table} VALUES({marks}) ON CONFLICT({key}) DO UPDATE SET quantity=quantity+excluded.quantity'


def _collect_lines(db, dump, rb_to_new, live_ids, live_color_ids):
    """Read the dump's inventory lines into the temp tables; (skipped counts, inventories that lost a line)."""
    for table, columns, key in TEMP_TABLES.values():
        db.execute(f'CREATE TEMP TABLE {table}({columns}, PRIMARY KEY({key})) WITHOUT ROWID')
    skipped = defaultdict(int)
    incomplete = set()                                        # live inventories that lost a line to a missing item or colour

    def part_lines():
        for r in dump.rows('inventory_parts'):
            inv, part, col = rb_to_new.get(int(r[0])), live_ids.get(('parts', r[1])), live_color_ids.get(r[2])
            if inv is None or part is None or col is None:
                skipped['inventory_parts'] += 1
                if inv is not None:
                    incomplete.add(inv)
                continue
            yield (inv, part, col, int(r[4] == 'True'), int(r[3])), r[5]

    def item_lines(name, ns):
        for r in dump.rows(name):
            inv, item = rb_to_new.get(int(r[0])), live_ids.get((ns, r[1]))
            if inv is None or item is None:
                skipped[name] += 1
                if inv is not None:
                    incomplete.add(inv)
                continue
            yield inv, item, int(r[2])

    table, _, key = TEMP_TABLES['part_lines']
    sum_parts = _upsert_quantity(table, key)
    lines = part_lines()                                      # the file is read once: each batch feeds both lines and pictures
    while batch := list(islice(lines, BATCH)):
        db.executemany(sum_parts, (line for line, _ in batch))
        db.executemany('INSERT OR IGNORE INTO temp.tmp_picture VALUES(?,?,?)',        # the first address in dump row order stays
                       ((line[1], line[2], url) for line, url in batch if url))
    for name, ns, totals_key in (('inventory_minifigs', 'minifigs', 'figure_lines'), ('inventory_sets', 'sets', 'set_lines')):
        table, _, key = TEMP_TABLES[totals_key]
        db.executemany(_upsert_quantity(table, key), item_lines(name, ns))
    return skipped, incomplete


def _stamp_digests(db, inv_rows):
    """Set each inventory's digest and line counts, holding the lines of one inventory at a time."""
    queries = [f'SELECT {columns} FROM temp.{TEMP_TABLES[name][0]} WHERE inventory_id=?' for name, columns in (
        ('part_lines', 'item_id, color_id, is_spare, quantity'), ('figure_lines', 'item_id, quantity'), ('set_lines', 'item_id, quantity'))]
    for row in inv_rows:
        pl, fl, sl = (db.execute(sql, (row['id'],)).fetchall() for sql in queries)
        row['digest'] = inventory_digest(pl, fl, sl)
        row['part_lines'], row['figure_lines'], row['set_lines'] = len(pl), len(fl), len(sl)


def _write_lines(db):
    """Fill the line and picture tables from the temp tables, in key order, and drop those."""
    for totals_key, target in (('part_lines', 'inventory_part'), ('figure_lines', 'inventory_figure'), ('set_lines', 'inventory_set'),
                               ('pictures', 'picture_url')):
        table, _, key = TEMP_TABLES[totals_key]
        db.execute(f'INSERT INTO main.{target} SELECT * FROM temp.{table} ORDER BY {key}')
        db.execute(f'DROP TABLE temp.{table}')


def _inventories(db, dump, old, seeds, build_id, retired_at_default, items, live_color_ids):
    """The dump's inventories and their lines in Brick Work ids, then the old file's vanished versions carried retired, ordinals
    renumbered over both. `skipped` is the one counter _elements_and_relationships goes on filling."""
    dump_keys, item_ids, live_ids = items.dump_keys, items.item_ids, items.live_ids
    old_items = old.items if old else {}
    parent_of = {k[1]: i for k, i in live_ids.items() if k[0] in ('sets', 'minifigs')}
    by_parent = defaultdict(list)
    for r in dump.rows('inventories'):
        if r[2] in parent_of:
            by_parent[parent_of[r[2]]].append((int(r[1]), int(r[0])))
    rb_to_new, inv_rows, live_keys = {}, [], set()
    inv_id = 0
    for parent in sorted(by_parent):
        versions = sorted(by_parent[parent])
        for ordinal, (version, rb_id) in enumerate(versions, 1):
            inv_id += 1
            rb_to_new[rb_id] = inv_id
            live_keys.add((parent, version))
            inv_rows.append(dict(id=inv_id, item_id=parent, version=version, ordinal=ordinal, is_latest=int(ordinal == len(versions)),
                                 rb_inventory_id=rb_id, build_id=build_id, digest=None, bl_digest=None, part_lines=0, figure_lines=0,
                                 set_lines=0, retired_at=None))
    skipped, incomplete = _collect_lines(db, dump, rb_to_new, live_ids, live_color_ids)
    totals = {name: db.execute(f'SELECT count(*) FROM temp.{table}').fetchone()[0] for name, (table, _, _) in TEMP_TABLES.items()}
    _stamp_digests(db, inv_rows)
    latest_live = {r['item_id'] for r in inv_rows if r['is_latest']}
    carried, old_lists = [], []                               # vanished versions of the old file, with their lines; their old ids
    # A key whose id changed (a merged id, catalogue or adopted local, came back under a fresh id): what the old file said
    # about that key now names the new id. Merged catalogue ids the old file no longer holds are re-pointed as well.
    remap = {v[0]: item_ids[k] for k, v in seeds.merged_catalogue.items() if k in dump_keys}
    remap.update({row['id']: item_ids[k] for k, row in old_items.items() if k in dump_keys and row['id'] != item_ids[k]})
    for (old_item, version), row in sorted((old.inventories if old else {}).items()):
        item_id = remap.get(old_item, old_item)
        if (item_id, version) in live_keys:
            continue
        inv_id += 1
        old_lists.append(row['id'])
        pl, fl, sl = old.lines(row['id'])
        pl = [(remap.get(i, i), *rest) for i, *rest in pl]
        fl = [(remap.get(i, i), q) for i, q in fl]
        sl = [(remap.get(i, i), q) for i, q in sl]
        digest = inventory_digest(pl, fl, sl)
        carried.append((dict(row, id=inv_id, item_id=item_id, digest=digest,
                             is_latest=int(bool(row['is_latest']) and item_id not in latest_live),
                             retired_at=row['retired_at'] or retired_at_default), pl, fl, sl))
    retired_inventories = len(carried)
    per_item = defaultdict(list)                              # ordinals run over every version in the file, live and carried
    for row in inv_rows + [c[0] for c in carried]:
        per_item[row['item_id']].append(row)
    for versions in per_item.values():
        for ordinal, row in enumerate(sorted(versions, key=lambda r: r['version']), 1):
            row['ordinal'] = ordinal
    return Inventories(inv_rows, carried, totals, skipped, incomplete, retired_inventories, old_lists, remap)


def _carry_pictures(db, old, its, invs):
    """The picture addresses of what was carried from `old`: of the carried lists' part lines and of the parts the download lacks.
    Old ids are read and new ids written. The download's pictures are in already, so the download wins."""
    if old is None:
        return

    def found():
        for old_id in invs.old_lists:
            for item_id, color_id, url in old.pictures(inventory_id=old_id):
                yield invs.remap.get(item_id, item_id), color_id, url
        for key, row in old.items.items():
            if key[0] == 'parts' and key not in its.dump_keys and key in its.item_ids:
                for _, color_id, url in old.pictures(item_id=row['id']):
                    yield its.item_ids[key], color_id, url

    db.executemany('INSERT OR IGNORE INTO picture_url SELECT ?1, ?2, ?3 WHERE EXISTS(SELECT 1 FROM item WHERE id=?1) '
                   'AND EXISTS(SELECT 1 FROM color WHERE id=?2)', found())


def _load(db, dump, old, coll, seeds, app_version, started_at, now, mappings_dir, local_dir, kept=None):
    # The driver: new branches go into the section helpers, not back into this body.
    build_rows, build_id, seeded_from, known_builds = _build_history(old, coll)
    carry = kept or old                                       # rows are carried from here; history, lists and `.prev` from `old` only
    retired_at_default = started_at
    kinds = theme_kinds(mappings_dir)
    themes, categories, carried_themes, carried_categories = _themes_and_categories(dump, carry, kinds, build_id, retired_at_default)
    parents = {i: t['parent_id'] for i, t in themes.items()}
    colours = _colours(dump, carry, coll, seeds, build_id, retired_at_default)
    colors, color_ids, live_color_ids = colours.colors, colours.color_ids, colours.live_color_ids
    new_colors, retired_colors, next_color = colours.new_colors, colours.retired_colors, colours.next_color
    its = _items(dump, carry, coll, seeds, build_id, kinds, parents, known_builds, retired_at_default)
    items, dump_keys, item_ids, next_item = its.items, its.dump_keys, its.item_ids, its.next_item
    invs = _inventories(db, dump, carry, seeds, build_id, retired_at_default, its, live_color_ids)
    inv_rows, carried, totals = invs.inv_rows, invs.carried, invs.totals
    elements, relations = _elements_and_relationships(dump, its.live_ids, live_color_ids, invs.skipped)
    counts = dict(
        items=len(items), live_items=its.live_items, sets=sum(1 for k in dump_keys if k[0] == 'sets'),
        parts=sum(1 for k in dump_keys if k[0] == 'parts'), minifigs=sum(1 for k in dump_keys if k[0] == 'minifigs'),
        zero_part_sets=its.zero_part, colours=len(colors), inventories=len(inv_rows) + len(carried),
        lines=totals['part_lines'] + totals['figure_lines'] + totals['set_lines'],
        part_lines=totals['part_lines'], figure_lines=totals['figure_lines'], set_lines=totals['set_lines'], elements=len(elements),
        relationships=len(relations), pictures=totals['pictures'], themes=len(themes), part_categories=len(categories),
        retired=its.retired_items, retired_items=its.retired_items, retired_colours=retired_colors,
        retired_inventories=invs.retired_inventories, retired_themes=carried_themes, retired_part_categories=carried_categories,
        adopted=its.adopted, new=its.new_items, new_items=its.new_items, new_colours=new_colors, skipped=dict(invs.skipped),
        merged_local=[dict(namespace=k[0], born_key=k[1], local_id=v, catalogue_id=item_ids[k])
                      for k, v in sorted(seeds.merged_local.items()) if k in dump_keys],
        merged_returning=[dict(namespace=k[0], born_key=k[1], merged_id=v[0], merged_into=v[1], new_id=item_ids[k])
                          for k, v in sorted(seeds.merged_catalogue.items()) if k in dump_keys],
        shadowed_local=[dict(namespace=k[0], born_key=k[1], local_id=v, catalogue_id=seeds.items.id_of(k))
                        for k, v in sorted(seeds.shadowed.items())])
    catalogue_id = seeds.catalogue_id or str(uuid.uuid4())
    item_hw = max(seeds.item_hw, next_item)
    color_hw = max(seeds.color_hw, next_color)
    finished_at = _stamp(now)
    ldraw = read_ldraw(dump)                                  # optional files (#1098): read before files_json is taken, inserted by the ldraw_mappings layer
    build_row = dict(
        id=build_id, kind='rebrickable_dump', seeded_from=seeded_from, started_at=started_at, finished_at=finished_at,
        app_version=app_version, mapping_version=None, files_json=json.dumps(dump.files()), counts_json=json.dumps(counts),
        job_id=None, note=None)
    _write(db, build_rows + [build_row], themes, categories, colors, items, inv_rows, carried, elements, relations)
    _carry_pictures(db, carry, its, invs)
    ctx = Context(build_id, item_ids, color_ids, {k for k, i in items.items() if i['retired_at']}, parts=[(k[1], items[k]['name']) for k in item_ids if k[0] == 'parts'],
                  set_ids=[(k[1], i) for k, i in item_ids.items() if k[0] == 'sets' and items[k]['kind'] == 'set'
                           and not (items[k]['kind_source'] == 'bricklink' and items[k]['num_parts'] == 0)],   # a list-corrected zero-part set has no rule link, only its same_number candidate
                  # A carried version the old file gave no bl_digest stays without one: the file keeps no record of why (a
                  # line lost to a missing item, or an unmapped one), and its lines may be truncated, so never risk a false match.
                  incomplete_inventories=invs.incomplete | {row['id'] for row, *_ in carried if row.get('bl_digest') is None},
                  mappings_dir=mappings_dir, local_dir=local_dir, old=old)
    ctx.ldraw = ldraw
    for layer in LAYERS:
        layer(db, ctx)
    write_set_facts(db)
    if ctx.report:
        counts.update(ctx.report)
        mapping_version = shipped_version(ctx.mappings_dir)
        db.execute('UPDATE build SET counts_json=?, mapping_version=? WHERE id=?', (json.dumps(counts), mapping_version, build_id))
    db.execute(FTS_INSERT)
    db.executemany('INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)', [
        ('catalogue_id', catalogue_id), ('item_high_water', str(item_hw)), ('color_high_water', str(color_hw)), ('created_at', finished_at)])
    return dict(build_id=build_id, catalogue_id=catalogue_id, seeded_from=seeded_from, item_high_water=item_hw, color_high_water=color_hw,
                counts=counts, files=dump.files())


def _elements_and_relationships(dump, live_ids, live_color_ids, skipped):
    """The dump's elements and part relationships between live parts (and colours); a line naming anything else counts in `skipped`."""
    elements = []
    for r in dump.rows('elements'):
        p, c = live_ids.get(('parts', r[1])), live_color_ids.get(r[2])
        if p is None or c is None:
            skipped['elements'] += 1
            continue
        elements.append((r[0], p, c, r[3] or None))
    relations = set()
    for r in dump.rows('part_relationships'):
        c, p = live_ids.get(('parts', r[1])), live_ids.get(('parts', r[2]))
        if c is None or p is None:
            skipped['part_relationships'] += 1
            continue
        relations.add((r[0], c, p))
    return elements, relations


def _write(db, build_rows, themes, categories, colors, items, inv_rows, carried, elements, relations):
    """Insert every table in foreign-key order; the new build row goes in last in the dump's terms (its files are all read), but before everything that references it."""
    _insert(db, 'build', BUILD_COLS, build_rows)
    _insert(db, 'theme', ('id', 'name', 'parent_id', 'item_kind', 'build_id', 'retired_at'), themes.values())
    _insert(db, 'part_category', ('id', 'name', 'build_id', 'retired_at'), categories.values())
    _insert(db, 'color', COLOR_COLS, colors.values())
    _insert(db, 'item', ITEM_COLS, items.values())
    inv_cols = ('id', 'item_id', 'version', 'ordinal', 'is_latest', 'rb_inventory_id', 'build_id', 'digest', 'bl_digest', 'part_lines',
                'figure_lines', 'set_lines', 'retired_at')
    _insert(db, 'inventory', inv_cols, inv_rows + [c[0] for c in carried])
    _write_lines(db)                                          # the dump's lines and pictures, before the carried ones
    for row, pl, fl, sl in carried:
        db.executemany('INSERT INTO inventory_part VALUES(?,?,?,?,?)', [(row['id'], p, c, s, q) for p, c, s, q in pl])
        db.executemany('INSERT INTO inventory_figure VALUES(?,?,?)', [(row['id'], f, q) for f, q in fl])
        db.executemany('INSERT INTO inventory_set VALUES(?,?,?)', [(row['id'], s, q) for s, q in sl])
    db.executemany('INSERT INTO element VALUES(?,?,?,?)', sorted(elements))
    db.executemany('INSERT INTO part_relationship VALUES(?,?,?)', sorted(relations))

