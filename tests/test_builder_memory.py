"""The builder keeps the inventory lines in SQLite: the same rows, rowids and digests as the old in-memory way, at a lower peak."""
from contextlib import closing
import gc
import random
import sqlite3
import tracemalloc

from brickwork.store4 import builder
from brickwork.store4.bldigest import inventory_digest
from brickwork.store4.connect import create_catalogue
from brickwork.store4.dump import Dump
from tests.store4_dump import FIGS, write_dump, write_mappings

TABLES = ('inventory_part', 'inventory_figure', 'inventory_set', 'picture_url')
SETS, PARTS, LINES = 150, 300, 40_000


def generated(seed=11):
    """Invented tables with duplicate lines, several versions, spares, figures, sets in sets, pictures differing between rows."""
    rng = random.Random(seed)
    sets = [(f'{n}-1', f'Set {n}', '2000', '186', '1', '') for n in range(1, SETS + 1)]
    parts = [(f'p{n}', f'Part {n}', '14', 'Plastic') for n in range(PARTS)]
    inventories = []
    for n, s in enumerate(sets):
        for version in range(1, n % 3 + 2):
            inventories.append((len(inventories) + 1, version, s[0]))
    ids = [i[0] for i in inventories]
    rng.shuffle(inventories)
    lines = []
    for n in range(LINES):
        url = rng.choice(['', f'https://img/{n}.jpg'])
        lines.append((rng.choice(ids), f'p{rng.randrange(PARTS)}', rng.choice([0, 4, 15]), rng.randint(1, 9),
                      rng.choice(['False', 'False', 'True']), url))
    lines += [(line[0], line[1], line[2], 2, line[4], 'https://img/later.jpg') for line in rng.sample(lines, 2000)]     # duplicates
    lines += [(1, 'no-part', 0, 1, 'False', ''), (2, 'p1', 777, 1, 'False', ''), (99999, 'p1', 0, 1, 'False', '')]
    figures = [(rng.choice(ids), rng.choice(FIGS)[0], rng.randint(1, 3)) for _ in range(600)]
    subsets = [(rng.choice(ids), rng.choice(sets[:10])[0], rng.randint(1, 3)) for _ in range(600)]
    return dict(sets=sets, parts=parts, inventories=inventories, inventory_parts=lines, inventory_minifigs=figures,
                inventory_sets=subsets, elements=[], part_relationships=[])


def old_way(dump, rb_to_new, live_ids, color_ids):
    """The former in-memory algorithm: ({table: sorted rows}, {inventory id: (digest, part, figure, set line counts)})."""
    lines, pictures, fig_lines, set_lines = {}, {}, {}, {}
    for r in dump.rows('inventory_parts'):
        inv, part, col = rb_to_new.get(int(r[0])), live_ids.get(('parts', r[1])), color_ids.get(r[2])
        if inv is None or part is None or col is None:
            continue
        k = (inv, part, col, int(r[4] == 'True'))
        lines[k] = lines.get(k, 0) + int(r[3])
        if r[5]:
            pictures.setdefault((part, col), r[5])
    for name, ns, target in (('inventory_minifigs', 'minifigs', fig_lines), ('inventory_sets', 'sets', set_lines)):
        for r in dump.rows(name):
            inv, item = rb_to_new.get(int(r[0])), live_ids.get((ns, r[1]))
            if inv is not None and item is not None:
                target[(inv, item)] = target.get((inv, item), 0) + int(r[2])
    per = [{}, {}, {}]
    for held, source in zip(per, (lines, fig_lines, set_lines)):
        for (inv, *rest), q in source.items():
            held.setdefault(inv, []).append((*rest, q))
    digests = {}
    for inv in rb_to_new.values():
        found = [held.get(inv, []) for held in per]
        digests[inv] = (inventory_digest(*found), *map(len, found))
    written = {
        'inventory_part': sorted((*k, q) for k, q in lines.items()),
        'inventory_figure': sorted((*k, q) for k, q in fig_lines.items()),
        'inventory_set': sorted((*k, q) for k, q in set_lines.items()),
        'picture_url': sorted((*k, u) for k, u in pictures.items()),
    }
    return written, digests


def insert(db, written):
    for table, rows in written.items():
        db.executemany(f'INSERT INTO {table} VALUES({",".join("?" * len(rows[0]))})', rows)


def contents(db, table):
    """The table's rows with their rowids, where it has any."""
    sql = db.execute('SELECT sql FROM sqlite_master WHERE name=?', (table,)).fetchone()[0]
    columns = '*' if 'WITHOUT ROWID' in sql.upper() else 'rowid, *'
    return sorted(tuple(r) for r in db.execute(f'SELECT {columns} FROM {table}'))


def empty_catalogue(path):
    db = create_catalogue(path)
    db.isolation_level = None
    builder._build_pragmas(db)
    db.execute('BEGIN')
    return db


def temp_tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_temp_master WHERE type='table'")}


def test_the_build_writes_what_the_in_memory_way_wrote(tmp_path):
    dump = write_dump(tmp_path / 'dump', **generated())
    target = tmp_path / 'catalogue.db'
    report = builder.build(dump, target, app_version='x', mappings_dir=write_mappings(tmp_path / 'maps'))
    with closing(sqlite3.connect(target)) as db:
        rb_to_new = dict(db.execute('SELECT rb_inventory_id, id FROM inventory'))
        live_ids = {(ns, key): i for i, ns, key in db.execute('SELECT id, born_namespace, born_key FROM item')}
        color_ids = dict(db.execute('SELECT born_key, id FROM color'))
        written, digests = old_way(Dump(dump), rb_to_new, live_ids, color_ids)
        with closing(empty_catalogue(tmp_path / 'reference.db')) as reference:
            insert(reference, written)
            for table in TABLES:
                assert written[table] and contents(db, table) == contents(reference, table), table
        stored = {r[0]: tuple(r[1:]) for r in db.execute('SELECT id, digest, part_lines, figure_lines, set_lines FROM inventory')}
        assert stored == digests
        counts = report['counts']
        assert (counts['part_lines'], counts['figure_lines'], counts['set_lines'], counts['pictures']) == tuple(
            len(written[t]) for t in TABLES)
        assert counts['lines'] == counts['part_lines'] + counts['figure_lines'] + counts['set_lines']
        assert counts['skipped'] == {'inventory_parts': 3}
        assert not [r[0] for r in db.execute('SELECT name FROM sqlite_master') if r[0].startswith('tmp_')]


def peak_of(work):
    gc.collect()
    tracemalloc.start()
    try:
        work()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_collecting_and_writing_needs_at_most_half_the_memory(tmp_path):
    tables = generated()
    directory = write_dump(tmp_path / 'dump', **tables)
    rb_to_new = {rb_id: n for n, (rb_id, _, _) in enumerate(sorted(tables['inventories']), 1)}
    live_ids = {(ns, row[0]): n for n, (ns, row) in enumerate(
        [(ns, row) for ns in ('sets', 'parts') for row in tables[ns]] + [('minifigs', row) for row in FIGS], 1)}
    color_ids = {'0': 1, '4': 2, '15': 3}
    old_dump, new_dump = Dump(directory), Dump(directory)       # the file bytes are loaded before the measuring starts
    with closing(empty_catalogue(tmp_path / 'old.db')) as old_db, closing(empty_catalogue(tmp_path / 'new.db')) as new_db:
        inv_rows = [dict(id=i) for i in sorted(rb_to_new.values())]

        def in_memory():
            written, _digests = old_way(old_dump, rb_to_new, live_ids, color_ids)
            insert(old_db, written)

        collected = set()

        def in_sqlite():
            builder._collect_lines(new_db, new_dump, rb_to_new, live_ids, color_ids)
            collected.update(temp_tables(new_db))
            builder._stamp_digests(new_db, inv_rows)
            builder._write_lines(new_db)

        old_peak, new_peak = peak_of(in_memory), peak_of(in_sqlite)
        assert collected == {table for table, _, _ in builder.TEMP_TABLES.values()}
        assert temp_tables(new_db) == set()                     # `_write_lines` drops each one once it is written
        assert all(contents(new_db, t) == contents(old_db, t) for t in TABLES)
    assert new_peak * 2 <= old_peak, (new_peak, old_peak)
