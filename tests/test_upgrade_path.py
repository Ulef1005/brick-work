"""The upgrade path of an install that started on 0.5.x (issue #80): a 3.3 collection through `migrate4`, then the in-place steps 4.0 to 4.1
(0.7.0), 4.1 to 4.2 (0.9.0), and 4.2 to 4.3 (storage labels), with the rows counted at every stage and the result held to the app's own `brickwork check`.

One gap, said plainly: `migrate4` of this tree writes the current schema (4.3), not the 4.0 it wrote in 0.6.0, so no real 4.0 file can be made
here. The 4.0 stage is the migrated file taken back to 4.0 shape: the tables of the 4.0 schema (today's `brickwork.sql` without the lines the 4.1
4.2 and 4.3 steps add, as `test_store4_upgrade` does) filled with every row of the migrated file. The steps themselves are the real ones. The 0.5.0
shape of the 3.3 file is `tests/legacy33` (the real 3.3 schema) filled by `store4_migrate_fixtures`. 0.7.0 to 0.8.1 changed no schema.

Released databases (issue #917): `tests/fixtures/released/` holds the database each release's own code wrote, 0.5.0 to 1.2.1, filled with synthetic
rows (`scripts/build_released_dbs.py` makes them from the tags; `manifest.json` names each file's tag, commit, stored schema version, builder, row
counts and empty tables). `test_a_released_database_reaches_the_current_schema` upgrades a copy of each store4 file through the real `UPGRADES`;
`test_a_released_050_database_migrates_to_the_current_schema` migrates the 3.3 file of 0.5.0. What is left: the tables the generator could not fill
through a release's own code (`left_empty` in the manifest: job claims, provider sync links, tables no step touches) are empty in every file, and the
0.5.0 file holds the rows of today's `build_33`, because 0.5.0 ships no fixture builder (its own `core.connect` made the empty 3.3 file, whose schema
and seed rows are checked identical to `tests/legacy33`). 1.2.1's file is current today: no step runs for it until the next schema bump."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3

import pytest

from brickwork.core.admin import check_all, check_ok
from brickwork.store4 import connect as connect_module, origins
from brickwork.store4.connect import SCHEMA_VERSION, UPGRADES, connect
from brickwork.store4.errors import CatalogueMismatch, SchemaMismatch, UpgradeFailed
from brickwork.store4.migrate_run import run
from tests.store4_migrate_fixtures import build_33
from tests.store4_mint_fixtures import FIXTURES, build_catalogue
from tests.test_store4_upgrade import old_sql

RELEASED = Path(__file__).parent / 'fixtures' / 'released'
RELEASES = json.loads((RELEASED / 'manifest.json').read_text())['releases']
STEPS = {'4.1': ('wish', ('max_price_boxed', 'max_price_boxed_currency')),
         '4.2': ('order_line', ('unplaced_reason',))}


@pytest.fixture
def catalogue(tmp_path):
    (tmp_path / 'cat').mkdir()
    return build_catalogue(tmp_path / 'cat')


@pytest.fixture
def mappings(tmp_path):
    shutil.copytree(FIXTURES / 'mappings', tmp_path / 'maps')
    return tmp_path / 'maps'


def counts(db):
    """Rows per table, for every collection table except `meta` and the monotonic label counter (the schema's own tables, not SQLite's)."""
    names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {name: db.execute(f'SELECT COUNT(*) FROM main."{name}"').fetchone()[0] for name in names if name not in ('meta', 'storage_label_sequence')}   # each step adds a meta row


def version(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]


def columns(path, table):
    with closing(sqlite3.connect(path)) as db:
        return [r[1] for r in db.execute(f'PRAGMA main.table_xinfo({table})')]


def take_back_to_40(migrated, out):
    """The 4.0 shape of a migrated file: the 4.0 tables with all its rows, the columns of the later steps left out."""
    with closing(sqlite3.connect(out)) as db:
        db.executescript(old_sql(drop_41=True))
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('ATTACH ? AS src', (f'file:{migrated}?mode=ro',))
        for (name,) in db.execute("SELECT name FROM main.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            db.execute(f'DELETE FROM main."{name}"')                  # the schema's own seed rows: the migrated file brings its copies
            shared = [r[1] for r in db.execute(f'PRAGMA main.table_xinfo({name})')
                      if r[1] in {s[1] for s in db.execute(f'PRAGMA src.table_xinfo({name})')} and not r[6]]   # r[6]: hidden/generated columns
            cols = ', '.join(f'"{c}"' for c in shared)
            db.execute(f'INSERT INTO main."{name}"({cols}) SELECT {cols} FROM src."{name}"')
        db.execute("UPDATE main.meta SET value='4.0' WHERE key='schema_version'")
        db.commit()
        db.execute('DETACH src')
        db.execute('PRAGMA journal_mode=WAL')
    return out


def test_a_050_collection_reaches_the_current_schema_step_by_step(tmp_path, catalogue, mappings, monkeypatch):
    # 0.5.0 (schema 3.3) to 4.x: migrate4 on a copy; the 3.3 file is never changed
    old = tmp_path / 'brickwork-3.3.db'
    build_33(old)
    with closing(sqlite3.connect(old)) as db:
        copies_33, stock_33, wishes_33 = (db.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ('copies', 'loose_stock', 'wishlist'))
    assert copies_33 and stock_33 and wishes_33
    digest = old.read_bytes()
    result = run(old, catalogue, mappings, tmp_path / 'out' / 'brickwork.db', tmp_path / 'out' / 'report')
    assert result.published and old.read_bytes() == digest

    migrated = result.out
    assert version(migrated) == SCHEMA_VERSION
    with closing(sqlite3.connect(migrated)) as db:
        carried = counts(db)
    assert carried['copy'] == copies_33 and carried['wish'] == wishes_33 and carried['stock'] >= stock_33 > 0
    assert carried['event'] >= 1 and carried['item'] and carried['copy_part']

    # 4.0: the migrated file in the shape 0.6.0 wrote
    (tmp_path / 'data').mkdir()
    live = take_back_to_40(migrated, tmp_path / 'data' / 'brickwork.db')
    assert version(live) == '4.0'
    for _, (table, added) in STEPS.items():
        assert not set(added) & set(columns(live, table))
    with closing(sqlite3.connect(live)) as db:
        at_40 = counts(db)
    later = {'instruction_candidate': 0, 'instruction_search': 0, 'origin': len(origins.ORIGINS), 'synced_from': 0, 'set_model': 0, 'copy_part_substitute': 0, 'copy_lending': 0,
             'custom_item': 0, 'custom_item_version': 0, 'custom_item_line': 0, 'instruction_folder_file': 0, 'saved_view': 0}   # 4.8 (#551) seeds `origin`
    assert at_40 | later == carried                                     # every row came across; only the later tables and columns are missing
    with pytest.raises(UpgradeFailed):                          # a read-only open never upgrades (the app's read-only instance)
        connect(live, catalogue, read_only=True)
    assert version(live) == '4.0'

    # 4.0 to 4.1 (0.7.0): the first step alone
    with monkeypatch.context() as patch:
        patch.setattr(connect_module, 'UPGRADES', {'4.0': connect_module.UPGRADES['4.0']})
        assert connect_module.upgrade(live) == '4.1'
    assert version(live) == '4.1'
    assert set(STEPS['4.1'][1]) <= set(columns(live, 'wish')) and not set(STEPS['4.2'][1]) & set(columns(live, 'order_line'))
    with closing(sqlite3.connect(live)) as db:
        assert counts(db) == at_40
        assert db.execute("SELECT COUNT(*) FROM meta WHERE key='upgraded_to_4.1'").fetchone()[0] == 1

    # Exercise 4.1 to 4.2 alone before the label identity upgrade.
    with monkeypatch.context() as patch:
        patch.setattr(connect_module, 'UPGRADES', {'4.1': connect_module.UPGRADES['4.1']})
        assert connect_module.upgrade(live) == '4.2'
    assert version(live) == '4.2'
    assert 'short_id' not in columns(live, 'storage')

    # 4.2 to 4.3: first read-write open backfills every storage and the counter.
    with closing(connect(live, catalogue)) as db:
        assert db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == SCHEMA_VERSION
        assert counts(db) == carried
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
        assert db.execute("SELECT COUNT(*) FROM meta WHERE key='upgraded_to_4.2'").fetchone()[0] == 1
        rows = db.execute('SELECT short_id FROM storage ORDER BY created_at,id').fetchall()
        assert [r[0] for r in rows] == [f'S-{n:04d}' for n in range(1,len(rows)+1)]
        assert db.execute('SELECT value FROM storage_label_sequence WHERE singleton=1').fetchone()[0] == len(rows)
        checked = check_all(db)                                 # what `brickwork check` runs
        assert check_ok(checked), checked
        assert checked['integrity_check'] == ['ok'] and checked['foreign_key_check'] == []
    assert version(live) == SCHEMA_VERSION
    for _, (table, added) in STEPS.items():
        assert set(added) <= set(columns(live, table))

    # the upgraded file has the tables and columns of a fresh current-schema file, and opening it again changes nothing
    (tmp_path / 'fresh').mkdir()
    with closing(connect(tmp_path / 'fresh' / 'brickwork.db', catalogue)) as fresh, closing(sqlite3.connect(live)) as db:
        for name in counts(db):
            assert set(columns(live, name)) == {r[1] for r in fresh.execute(f'PRAGMA main.table_xinfo({name})')}, name
    with closing(connect(live, catalogue)) as db:
        assert counts(db) == carried


def released_copy(entry, tmp_path, catalogue=None):
    """A copy of a released database in a folder of its own; the committed file is never opened in place.
    A store4 file is bound to the catalogue it was made with; the test builds its own catalogue, so the copy (and only the copy) is bound to it."""
    (tmp_path / 'data').mkdir()
    path = Path(shutil.copy(RELEASED / entry['file'], tmp_path / 'data' / 'brickwork.db'))
    if catalogue is not None:
        with closing(sqlite3.connect(catalogue)) as cat, closing(sqlite3.connect(path)) as db:
            bound = db.execute("UPDATE meta SET value=? WHERE key='catalogue_id'",
                               (cat.execute("SELECT value FROM meta WHERE key='catalogue_id'").fetchone()[0],))
            assert bound.rowcount == 1
            db.commit()
    return path


def expected_after_upgrade(entry, path):
    """Rows a released file must have once upgraded: its own counts plus what the later steps seed, worked out from the file's version."""
    before = tuple(map(int, entry['schema_version'].split('.')))
    expected = dict(entry['counts'])
    if before < (4, 8):
        expected['origin'] = len(origins.ORIGINS)                         # 4.8 (#551) seeds `origin`
    if before < (4, 9):                                                   # 4.9 (#690) adds the Brick Owl source unless the file has it
        with closing(sqlite3.connect(path)) as db:
            expected['source'] += 0 if db.execute("SELECT 1 FROM source WHERE id='brickowl'").fetchone() else 1
    for table in ('instruction_candidate', 'instruction_search', 'synced_from', 'set_model', 'copy_part_substitute', 'copy_lending',
                  'custom_item', 'custom_item_version', 'custom_item_line', 'instruction_folder_file',   # tables the later steps create, empty
                  'saved_view'):                                          # 4.17 (#2016)
        expected.setdefault(table, 0)
    return expected


@pytest.mark.parametrize('entry', [e for e in RELEASES if e['tag'] != 'v0.5.0'], ids=lambda e: e['tag'])
def test_a_released_database_reaches_the_current_schema(entry, tmp_path, catalogue):
    path = released_copy(entry, tmp_path, catalogue)
    assert version(path) == entry['schema_version']
    with closing(sqlite3.connect(path)) as db:
        assert counts(db) == entry['counts']                              # the file is what the manifest says
    digest = path.read_bytes()
    if entry['schema_version'] in UPGRADES:
        with pytest.raises(UpgradeFailed):                                # a read-only open never upgrades
            connect(path, catalogue, read_only=True)
    else:
        connect(path, catalogue, read_only=True).close()                  # the current version opens read-only
    assert path.read_bytes() == digest
    expected = expected_after_upgrade(entry, path)

    with closing(connect(path, catalogue)) as db:                         # the real, unpatched UPGRADES
        assert db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == SCHEMA_VERSION
        assert counts(db) == expected
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
        checked = check_all(db)
        assert check_ok(checked), checked
    assert version(path) == SCHEMA_VERSION

    (tmp_path / 'fresh').mkdir()
    with closing(connect(tmp_path / 'fresh' / 'brickwork.db', catalogue)) as fresh, closing(sqlite3.connect(path)) as db:
        for name in counts(db):
            assert set(columns(path, name)) == {r[1] for r in fresh.execute(f'PRAGMA main.table_xinfo({name})')}, name
    with closing(connect(path, catalogue)) as db:                         # a second open changes nothing
        assert counts(db) == expected


@pytest.mark.parametrize('entry', [e for e in RELEASES if e['tag'] != 'v0.5.0' and e['schema_version'] in UPGRADES], ids=lambda e: e['tag'])
def test_a_wrong_catalogue_is_refused_before_a_released_database_is_upgraded(entry, tmp_path, catalogue):
    """#938: the catalogue binding is judged before the upgrade; the refused file is byte for byte as it was, its side files too."""
    path = released_copy(entry, tmp_path)                                 # still bound to the catalogue it was made with, not to this one
    side = [Path(str(path) + suffix) for suffix in ('-wal', '-shm', '-journal')]
    before = (path.read_bytes(), [f.exists() and f.read_bytes() for f in side])
    with pytest.raises(CatalogueMismatch) as refused:
        connect(path, catalogue)
    assert (path.read_bytes(), [f.exists() and f.read_bytes() for f in side]) == before
    assert version(path) == entry['schema_version']
    assert 'was not changed' in str(refused.value) and 'restore brickwork.db' not in str(refused.value)


@pytest.mark.parametrize('entry', [e for e in RELEASES if e['tag'] != 'v0.5.0' and e['schema_version'] in UPGRADES][:1], ids=lambda e: e['tag'])
def test_a_wrong_catalogue_leaves_a_released_database_with_a_log_as_it_was(entry, tmp_path, catalogue):
    """#938 round 1: a read-write open of the refused file would checkpoint and delete a non-empty -wal when it closed."""
    path = released_copy(entry, tmp_path)
    (tmp_path / 'live').mkdir()
    live = tmp_path / 'live' / path.name
    holder = sqlite3.connect(path)
    try:
        holder.execute('PRAGMA journal_mode=WAL')
        holder.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('log_marker', '1')")
        holder.commit()
        shutil.copyfile(path, live)                                       # the log is still there while the holder is open
        shutil.copyfile(str(path) + '-wal', str(live) + '-wal')
    finally:
        holder.close()
    wal = Path(str(live) + '-wal')
    assert wal.stat().st_size > 0
    before = (live.read_bytes(), wal.read_bytes())
    shm = Path(str(live) + '-shm')
    assert not shm.exists()
    with pytest.raises(CatalogueMismatch):
        connect(live, catalogue)
    assert (live.read_bytes(), wal.read_bytes()) == before
    assert shm.exists()                                                   # a probe of a file with a log leaves its -shm (only an index of the log)


def test_a_shm_created_during_the_probe_is_never_unlinked(tmp_path, catalogue, monkeypatch):
    """Another opener may create -shm while an idle file is probed (immutable); unlinking it on exit would split the WAL index."""
    entry = next(e for e in RELEASES if e['tag'] != 'v0.5.0' and e['schema_version'] in UPGRADES)
    path = released_copy(entry, tmp_path)
    wal = Path(str(path) + '-wal')
    shm = Path(str(path) + '-shm')
    assert not wal.exists() and not shm.exists()
    marker = b'live-wal-index'

    def opener_creates_shm(probe):
        shm.write_bytes(marker)
        return SCHEMA_VERSION

    monkeypatch.setattr(connect_module, '_probe_version', opener_creates_shm)
    connect_module._check_binding_unchanged(path, catalogue)
    assert shm.exists() and shm.read_bytes() == marker


def test_a_locked_probe_is_refused_with_an_upgrade_failure_before_the_upgrade(tmp_path, catalogue, monkeypatch):
    """#938 round 1: a probe that cannot read the file says so in the upgrade failure's words, not as a bare sqlite error."""
    entry = next(e for e in RELEASES if e['tag'] != 'v0.5.0' and e['schema_version'] in UPGRADES)
    path = released_copy(entry, tmp_path)

    def locked(*args):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(connect_module, '_attach', locked)
    with pytest.raises(UpgradeFailed) as refused:
        connect(path, catalogue)
    assert 'another process holds the file' in str(refused.value)
    assert version(path) == entry['schema_version']


def test_a_file_with_a_hot_journal_is_not_judged_by_the_immutable_probe(tmp_path, catalogue):
    """#938 round 2: `immutable=1` ignores a hot -journal, so the pre-check steps aside and the open goes on as before (the attach after the upgrade judges)."""
    entry = next(e for e in RELEASES if e['tag'] != 'v0.5.0' and e['schema_version'] in UPGRADES)
    path = released_copy(entry, tmp_path)
    Path(str(path) + '-journal').write_bytes(b'\0' * 512)
    with pytest.raises(CatalogueMismatch):                                # as before the pre-check: the upgrade ran, then the attach refused
        connect(path, catalogue)
    assert version(path) == SCHEMA_VERSION


def test_a_probe_that_cannot_read_the_version_is_refused_not_skipped(tmp_path, catalogue, monkeypatch):
    """#938 round 2: a read error in the probe must not read as "no version" and skip the check."""
    entry = next(e for e in RELEASES if e['tag'] != 'v0.5.0' and e['schema_version'] in UPGRADES)
    path = released_copy(entry, tmp_path)

    def failing(probe):
        raise sqlite3.OperationalError('disk I/O error')

    monkeypatch.setattr(connect_module, '_probe_version', failing)
    with pytest.raises(UpgradeFailed):
        connect(path, catalogue)
    assert version(path) == entry['schema_version']


def test_a_released_050_database_migrates_to_the_current_schema(tmp_path, catalogue, mappings):
    entry = next(e for e in RELEASES if e['tag'] == 'v0.5.0')
    old = released_copy(entry, tmp_path)
    with closing(sqlite3.connect(old)) as db:
        assert db.execute('SELECT version FROM schema_meta').fetchone()[0] == entry['schema_version'] == '3.3'
        assert {t: db.execute(f'SELECT COUNT(*) FROM main."{t}"').fetchone()[0] for t in entry['counts']} == entry['counts']
    with pytest.raises(SchemaMismatch):                                   # a 3.3 file is migrated, never opened
        connect(old, catalogue, read_only=True)
    digest = old.read_bytes()
    result = run(old, catalogue, mappings, tmp_path / 'out' / 'brickwork.db', tmp_path / 'out' / 'report')
    assert result.published and old.read_bytes() == digest
    with closing(connect(result.out, catalogue)) as db:
        assert db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == SCHEMA_VERSION
        carried = counts(db)
        assert carried['copy'] == entry['counts']['copies'] and carried['wish'] == entry['counts']['wishlist']
        assert carried['stock'] >= entry['counts']['loose_stock'] > 0
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
        checked = check_all(db)
        assert check_ok(checked), checked
    (tmp_path / 'fresh').mkdir()
    with closing(connect(tmp_path / 'fresh' / 'brickwork.db', catalogue)) as fresh, closing(sqlite3.connect(result.out)) as db:
        for name in counts(db):
            assert set(columns(result.out, name)) == {r[1] for r in fresh.execute(f'PRAGMA main.table_xinfo({name})')}, name
    with closing(connect(result.out, catalogue)) as db:
        assert counts(db) == carried
