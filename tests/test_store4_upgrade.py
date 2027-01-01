"""In-place upgrades of older collections: 4.0 to 4.1 (#131: a wish's max price with box) and 4.1 to 4.2 (#167: the owner identity of a job claim;
#155: why an order line is not placed), with invented files."""
from contextlib import closing
import fcntl
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time

import pytest

from brickwork.store4 import backup_file, upgrade_copy
from brickwork.store4.connect import HERE, SCHEMA_VERSION, UPGRADES, bring_up_to_date, connect, upgrade
from brickwork.store4.errors import UpgradeFailed

ROOT = Path(__file__).resolve().parents[1]
OLD_STAMP = '20200101T000000000000Z'
TWO_STARTS = '''
import sys, time
from pathlib import Path
from brickwork.store4 import upgrade_copy
from brickwork.store4.connect import bring_up_to_date
path, go, calls, ready = (Path(a) for a in sys.argv[1:])
real = upgrade_copy.backup_file.fill

def fill(source, part):
    with calls.open('a') as file:
        file.write('fill\\n')
    time.sleep(1)
    real(source, part)

upgrade_copy.backup_file.fill = fill
ready.touch()
while not go.exists():
    time.sleep(0.01)
print(bring_up_to_date(path))
'''
NEW = ('max_price_boxed', 'max_price_boxed_currency')
TABLES = ('wish', 'job_owner', 'order_line', 'copy', 'stock', 'origin', 'synced_from', 'set_model')


def _strip_410(sql):
    return re.sub(r'-- 3D set models[^\n]*\n.*\Z', '', sql, flags=re.S)


def old_sql(*, drop_41):
    """Today's schema without what the later steps add: the 4.2 lines (marked `-- 4.2`), and with `drop_41` the 4.1 ones too."""
    lines = _strip_410((HERE / 'brickwork.sql').read_text().split('-- Storage label identities')[0]).splitlines(keepends=True)
    kept = ''.join(line for line in lines if '-- 4.2' not in line and not (drop_41 and 'max_price_boxed' in line))
    assert len(kept) < sum(map(len, lines))
    return re.sub(r',(\s*\n\))', r'\1', kept)                  # the last column of job_owner lost its successor: no comma before the paren


def make_old(path, version):
    """A file as an older Brick Work made it, with one wish with a max, a job with its owner and an order line."""
    with closing(sqlite3.connect(path)) as db:
        db.executescript('BEGIN;\n' + old_sql(drop_41=version == '4.0'))
        db.executemany('INSERT INTO meta(key, value) VALUES(?, ?)', [('schema_version', version), ('install_id', 'x'), ('created_at', 'y')])
        db.execute("INSERT INTO item(id,origin,kind,born_provider,born_namespace,born_key,name,kind_source,created_at,updated_at)"
                   " VALUES(1000000001,'local','set',NULL,NULL,NULL,'Syn set','manual','2026-10-26T12:00:00.000Z','2026-10-26T12:00:00.000Z')")
        db.execute("INSERT INTO wish(id,kind,item_id,max_price,max_price_currency,added_at,updated_at)"
                   " VALUES('w1','set',1000000001,'40.00','EUR','2026-10-26T12:00:00.000Z','2026-10-26T12:00:00.000Z')")
        db.execute("INSERT INTO job(id,source,kind,state,via,created_at,updated_at)"
                   " VALUES(1,'import','item','running','app','2026-10-26T12:00:00.000Z','2026-10-26T12:00:00.000Z')")
        db.execute("INSERT INTO job_owner(job_id,pid,claimed_at) VALUES(1,4242,'2026-10-26T12:00:00.000Z')")
        db.execute("INSERT INTO purchase_order(id,created_at,updated_at) VALUES(1,'2026-10-26T12:00:00.000Z','2026-10-26T12:00:00.000Z')")
        db.execute("INSERT INTO order_document(id,order_id,source,digest,phase,created_at,updated_at)"
                   " VALUES(1,1,'email','d','draft','2026-10-26T12:00:00.000Z','2026-10-26T12:00:00.000Z')")
        db.execute("INSERT INTO order_line(id,order_id,document_id,line_no,state,qty,updated_at)"
                   " VALUES(1,1,1,1,'held',2,'2026-10-26T12:00:00.000Z')")
        db.commit()
    return path


def make_40(path):
    return make_old(path, '4.0')


def make_41(path):
    return make_old(path, '4.1')


def shape(db, table='wish'):
    return [tuple(r)[1:] for r in db.execute(f'PRAGMA main.table_xinfo({table})')]


def test_the_version_is_42_and_the_steps_chain_from_40():
    assert SCHEMA_VERSION == '4.18' and list(UPGRADES) == ['4.0', '4.1', '4.2', '4.3', '4.4', '4.5', '4.6', '4.7', '4.8', '4.9', '4.10', '4.11', '4.12', '4.13', '4.14', '4.15', '4.16', '4.17']
    assert UPGRADES['4.0'][0] == '4.1' and UPGRADES['4.1'][0] == '4.2' and UPGRADES['4.9'][0] == '4.10'
    assert UPGRADES['4.10'][0] == '4.11'
    assert UPGRADES['4.11'][0] == '4.12'
    assert UPGRADES['4.12'][0] == '4.13'


def test_a_40_file_is_upgraded_on_open_and_keeps_its_wishes(tmp_path):
    path = make_40(tmp_path / 'brickwork.db')
    with closing(connect(path, tmp_path / 'catalogue.db')) as db:
        meta = dict(db.execute('SELECT key, value FROM meta').fetchall())
        assert meta['schema_version'] == '4.18' and meta['upgraded_to_4.1'].endswith('Z') and meta['upgraded_to_4.2'].endswith('Z')
        assert meta['upgraded_to_4.10'].endswith('Z') and meta['upgraded_to_4.11'].endswith('Z')
        row = db.execute('SELECT * FROM wish').fetchone()
        assert (row['max_price'], row['max_price_currency'], row['max_price_boxed'], row['max_price_boxed_currency']) == ('40.00', 'EUR', None, None)
        with pytest.raises(sqlite3.IntegrityError):                       # the pair rule holds on an upgraded file too
            db.execute("UPDATE wish SET max_price_boxed='55.00'")
        db.execute("UPDATE wish SET max_price_boxed='55.00', max_price_boxed_currency='EUR'")


def test_a_41_file_is_upgraded_and_keeps_its_claims_and_order_lines(tmp_path):
    path = make_41(tmp_path / 'brickwork.db')
    with closing(connect(path, tmp_path / 'catalogue.db')) as db:
        meta = dict(db.execute('SELECT key, value FROM meta').fetchall())
        assert meta['schema_version'] == '4.18' and meta['upgraded_to_4.2'].endswith('Z') and 'upgraded_to_4.1' not in meta
        assert tuple(db.execute('SELECT job_id, pid, claimed_at, boot_id, start_ticks FROM job_owner').fetchone()) == (1, 4242, '2026-10-26T12:00:00.000Z', None, None)
        assert tuple(db.execute('SELECT id, state, qty, unplaced_reason FROM order_line').fetchone()) == (1, 'held', 2, None)


@pytest.mark.parametrize('make', [make_40, make_41])
def test_an_upgraded_table_matches_a_new_one(tmp_path, make):
    with closing(connect(make(tmp_path / 'old.db'), tmp_path / 'catalogue.db')) as upgraded, \
            closing(connect(tmp_path / 'new.db', tmp_path / 'catalogue.db')) as new:
        assert [shape(upgraded, t) for t in TABLES] == [shape(new, t) for t in TABLES]
        assert [r[0] for r in shape(new)][-4:] == [*NEW, 'added_via', 'priority']          # 4.8 (#551) adds added_via and 4.9 (#690) priority after the 4.1 pair
        assert [r[0] for r in shape(new, 'job_owner')][-2:] == ['boot_id', 'start_ticks'] and shape(new, 'order_line')[-1][0] == 'unplaced_reason'
        sql = [db.execute("SELECT sql FROM sqlite_master WHERE name='wish'").fetchone()[0] for db in (upgraded, new)]
        assert all(s.count('CHECK((max_price_boxed IS NULL) = (max_price_boxed_currency IS NULL))') == 1 for s in sql)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_a_read_only_open_never_writes_and_a_write_open_upgrades_once(tmp_path):
    path = make_40(tmp_path / 'brickwork.db')
    before = digest(path)
    with pytest.raises(UpgradeFailed, match='open it read-write once'):
        connect(path, tmp_path / 'catalogue.db', read_only=True)
    assert digest(path) == before                                         # refused, and left exactly as it was
    connect(path, tmp_path / 'catalogue.db').close()
    with closing(connect(path, tmp_path / 'catalogue.db', read_only=True)) as db:
        assert {r[1] for r in db.execute('PRAGMA table_xinfo(wish)')} >= set(NEW)
    assert upgrade(path) == '4.18'                                      # nothing left to do: no second ALTER
    with closing(sqlite3.connect(path)) as raw:
        assert raw.execute("SELECT count(*) FROM pragma_table_xinfo('wish') WHERE name LIKE 'max_price_boxed%'").fetchone()[0] == 2


def test_app_start_upgrades_and_a_read_only_instance_refuses(tmp_path, monkeypatch):
    from brickwork.core.connect import OldStore, upgrade as start_upgrade
    path = make_40(tmp_path / 'brickwork.db')
    start_upgrade(path)
    with closing(sqlite3.connect(path)) as raw:
        assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '4.18'
    start_upgrade(path)                                                   # current: a no-op
    old = make_40(tmp_path / 'other.db')
    monkeypatch.setenv('BW_READ_ONLY', '1')
    monkeypatch.setenv('BW_DB_PATH', str(old))
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '0')
    from flask import Flask
    from brickwork.app import setup_app
    before = digest(old)
    with pytest.raises(OldStore, match='open it read-write once'):
        setup_app(Flask('read-only-start'))
    assert digest(old) == before


def test_a_failed_step_leaves_the_file_at_40(tmp_path, monkeypatch):
    path = make_40(tmp_path / 'brickwork.db')
    broken = ('4.1', (UPGRADES['4.0'][1][0], 'ALTER TABLE no_such_table ADD COLUMN x TEXT'))
    monkeypatch.setitem(UPGRADES, '4.0', broken)
    with pytest.raises(sqlite3.OperationalError):
        upgrade(path)
    with closing(sqlite3.connect(path)) as raw:
        assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '4.0'
        assert 'max_price_boxed' not in {r[1] for r in raw.execute('PRAGMA table_xinfo(wish)')}


def test_a_failed_second_step_leaves_the_file_at_41(tmp_path, monkeypatch):
    path = make_40(tmp_path / 'brickwork.db')
    monkeypatch.setitem(UPGRADES, '4.1', ('4.2', (UPGRADES['4.1'][1][0], 'ALTER TABLE no_such_table ADD COLUMN x TEXT')))
    with pytest.raises(sqlite3.OperationalError):
        upgrade(path)
    with closing(sqlite3.connect(path)) as raw:
        assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '4.1'
        assert 'max_price_boxed' in {r[1] for r in raw.execute('PRAGMA table_xinfo(wish)')}
        assert 'boot_id' not in {r[1] for r in raw.execute('PRAGMA table_xinfo(job_owner)')}


def test_a_stale_40_file_is_refused_before_anything_writes_to_it(tmp_path):
    from brickwork.store4.errors import StaleSchema
    path = make_40(tmp_path / 'brickwork.db')
    with closing(sqlite3.connect(path)) as raw:                          # rebuild item_link as before #124: no AUTOINCREMENT
        sql = raw.execute("SELECT sql FROM sqlite_master WHERE name='item_link'").fetchone()[0]
        raw.executescript('PRAGMA foreign_keys=OFF; DROP TABLE item_link; ' + sql.replace('AUTOINCREMENT', '') + ';')
    with pytest.raises(StaleSchema):
        connect(path, tmp_path / 'catalogue.db')
    with closing(sqlite3.connect(path)) as raw:
        assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '4.0'
        assert 'max_price_boxed' not in {r[1] for r in raw.execute('PRAGMA table_xinfo(wish)')}


@pytest.mark.parametrize('error,hint', [('attempt to write a readonly database', 'make it writable'),
                                         ('database is locked', 'another process holds the file')])
def test_a_failed_upgrade_says_open_again_never_migrate(tmp_path, monkeypatch, error, hint):
    from brickwork.core.connect import OldStore, connect as core_connect
    from brickwork.store4 import connect as store4_connect
    path = make_40(tmp_path / 'brickwork.db')

    def failing(path):
        raise sqlite3.OperationalError(error)
    monkeypatch.setattr(store4_connect, 'upgrade', failing)
    with pytest.raises(UpgradeFailed, match=hint):
        connect(path, tmp_path / 'catalogue.db')
    with pytest.raises(OldStore) as refused:
        core_connect(path, require_catalogue=False)
    assert 'could not be upgraded' in str(refused.value) and 'migrate' not in str(refused.value)


def test_undo_of_a_change_recorded_before_the_upgrade(tmp_path):
    """A receipt and a RowLog written on 4.0 lack the added columns; after the upgrade they undo like new ones."""
    from brickwork.core import collection
    from brickwork.store4.rowlog import RowLog
    path = make_40(tmp_path / 'brickwork.db')
    raw = sqlite3.connect(path)                                           # the 4.0 app: no upgrade, rows without the new columns
    raw.row_factory = sqlite3.Row
    event = collection.save(raw, 'wish', ['w1'], dict(max_price='45'))
    raw.commit()
    log = RowLog(raw)
    log.update('wish', log.select('wish', 'id=?', ('w1',))[0], note='Logged on 4.0')
    raw.commit()
    changes = log.changes
    assert 'max_price_boxed' not in changes[0]['a']
    raw.close()
    with closing(connect(path, tmp_path / 'catalogue.db')) as db:
        log = RowLog(db, changes)
        assert log.verify() is None
        log.restore()
        db.commit()
        assert db.execute("SELECT note, max_price_boxed FROM wish WHERE id='w1'").fetchone()[:] == (None, None)
        collection.undo(db, event)
        db.commit()
        assert db.execute("SELECT max_price, max_price_currency FROM wish WHERE id='w1'").fetchone()[:] == ('40.00', 'EUR')


def test_43_instruction_upgrade_matches_fresh_schema(tmp_path):
    """Alex's existing collection gains the same candidate tables as Sam's fresh one."""
    old = tmp_path / 'alex.db'
    with closing(sqlite3.connect(old)) as db:
        sql = _strip_410((HERE / 'brickwork.sql').read_text().split('-- Instruction discovery, schema 4.4')[0])
        db.executescript(sql)
        db.execute("INSERT INTO meta(key,value) VALUES('schema_version','4.3')")
        db.commit()
    with closing(connect(old, tmp_path / 'catalogue.db')) as upgraded, \
            closing(connect(tmp_path / 'sam.db', tmp_path / 'catalogue.db')) as fresh:
        for table in ('instruction_search', 'instruction_candidate'):
            assert shape(upgraded, table) == shape(fresh, table)
            definitions = [db.execute('SELECT sql FROM sqlite_master WHERE name=?', (table,)).fetchone()[0]
                           for db in (upgraded, fresh)]
            assert definitions[0] == definitions[1]
        assert upgraded.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '4.18'
        assert upgraded.execute("SELECT value FROM meta WHERE key='upgraded_to_4.4'").fetchone()[0].endswith('Z')
        assert upgraded.execute("SELECT value FROM meta WHERE key='upgraded_to_4.11'").fetchone()[0].endswith('Z')
    assert upgrade(old) == '4.18'


def make_42(path):
    with closing(sqlite3.connect(path)) as db:
        db.executescript(_strip_410((HERE / 'brickwork.sql').read_text().split('-- Storage label identities')[0]))
        db.execute("INSERT INTO meta(key,value) VALUES('schema_version','4.2')")
        db.commit()
    return path


def master(db):
    return sorted(db.execute('SELECT type, name, sql FROM sqlite_master').fetchall(), key=lambda r: (r[0], r[1]))


def test_42_upgrade_to_46_has_the_same_schema_as_a_fresh_file(tmp_path):
    """The whole sqlite_master (tables, indexes, the 4.4 to 4.5 guard triggers, the 4.5 to 4.6 instruction_file columns) matches a fresh 4.6 file.
    Compared exactly: ALTER TABLE keeps the added column text verbatim, so no whitespace tolerance was needed."""
    old = make_42(tmp_path / 'old.db')
    with closing(connect(old, tmp_path / 'catalogue.db')) as upgraded, \
            closing(connect(tmp_path / 'fresh.db', tmp_path / 'catalogue.db')) as fresh:
        up, new = master(upgraded), master(fresh)
        assert {r[1] for r in up if r[0] == 'trigger'} >= {'item_instruction_merge_guard', 'item_instruction_kind_guard'}
        assert 'thumbnail_state' in {r[1] for r in upgraded.execute('PRAGMA main.table_xinfo(instruction_file)')}
        assert [r[:2] for r in up] == [r[:2] for r in new]
        for a, b in zip(up, new):
            assert a[2] == b[2], a[:2]


def test_a_failed_later_step_leaves_the_file_at_the_earlier_version_and_it_finishes_next_open(tmp_path, monkeypatch):
    path = make_42(tmp_path / 'brickwork.db')
    with monkeypatch.context() as patch:
        patch.setitem(UPGRADES, '4.4', ('4.5', (UPGRADES['4.4'][1][0], 'ALTER TABLE no_such_table ADD COLUMN x TEXT')))
        with pytest.raises(sqlite3.OperationalError):
            upgrade(path)
    with closing(sqlite3.connect(path)) as raw:
        assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '4.4'
        assert raw.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert raw.execute("SELECT name FROM sqlite_master WHERE name='instruction_candidate'").fetchone()
        assert not raw.execute("SELECT name FROM sqlite_master WHERE name='item_instruction_merge_guard'").fetchone()
    with closing(connect(path, tmp_path / 'catalogue.db')) as db:
        assert db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '4.18'
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'


def test_an_upgraded_file_has_the_same_sources_as_a_fresh_one_and_keeps_a_switched_off_source(tmp_path):
    """#522: the `brickowl` source row comes with the 4.9 step (INSERT OR IGNORE); a person's `enabled=0` survives a repeat."""
    old = make_42(tmp_path / 'old.db')
    rows = 'SELECT * FROM source ORDER BY id'
    with closing(connect(old, tmp_path / 'catalogue.db')) as upgraded, \
            closing(connect(tmp_path / 'fresh.db', tmp_path / 'catalogue.db')) as fresh:
        assert upgraded.execute(rows).fetchall() == fresh.execute(rows).fetchall()
        assert tuple(upgraded.execute("SELECT name, kind FROM source WHERE id='brickowl'").fetchone()) == ('Brick Owl', 'api')
        upgraded.execute("UPDATE source SET enabled=0 WHERE id='brickowl'")
        upgraded.commit()
        for statement in (s for s in UPGRADES['4.8'][1] if 'brickowl' in s):
            upgraded.execute(statement)
        assert upgraded.execute("SELECT enabled FROM source WHERE id='brickowl'").fetchone()[0] == 0


def test_49_set_model_upgrade_matches_fresh_schema(tmp_path):
    """#1099: upgrading from 4.9 creates set_model and its indexes identically to a fresh 4.11 file."""
    old = tmp_path / 'v49.db'
    with closing(sqlite3.connect(old)) as db:
        db.executescript(_strip_410((HERE / 'brickwork.sql').read_text()))
        db.executemany('INSERT INTO meta(key,value) VALUES(?,?)', [('schema_version', '4.9'), ('install_id', 'x'), ('created_at', 'y')])
        db.commit()
    with closing(connect(old, tmp_path / 'catalogue.db')) as upgraded, \
            closing(connect(tmp_path / 'fresh.db', tmp_path / 'catalogue.db')) as fresh:
        assert upgraded.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '4.18'
        assert upgraded.execute("SELECT value FROM meta WHERE key='upgraded_to_4.10'").fetchone()[0].endswith('Z')
        assert upgraded.execute("SELECT value FROM meta WHERE key='upgraded_to_4.11'").fetchone()[0].endswith('Z')
        assert master(upgraded) == master(fresh)
        assert 'set_model' in {r[1] for r in master(upgraded) if r[0] == 'table'}
        assert {'set_model_omr', 'set_model_none', 'set_model_item'} <= {r[1] for r in master(upgraded) if r[0] == 'index'}
    assert upgrade(old) == '4.18'


# ---------- the copy before an upgrade (#2043) ----------

def copies(path):
    return sorted(path.parent.glob(path.name + '.before-upgrade-*'))


def read(path, sql):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        return db.execute(sql).fetchall()


def version_of(path):
    return read(path, "SELECT value FROM meta WHERE key='schema_version'")[0][0]


def old_copy(path, name=None):
    file = path.with_name(name or f'{path.name}.before-upgrade-4.0-{OLD_STAMP}')
    file.write_bytes(b'an older copy')
    return file


def warnings(caplog):
    return [r.getMessage() for r in caplog.records if r.levelname == 'WARNING']


def break_first_step(patch):
    patch.setitem(UPGRADES, '4.0', ('4.1', (UPGRADES['4.0'][1][0], 'ALTER TABLE no_such_table ADD COLUMN x TEXT')))


def test_the_copy_holds_the_old_version_and_the_rows_still_in_the_wal(tmp_path, caplog):
    path = make_40(tmp_path / 'brickwork.db')
    path.chmod(0o640)
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute('PRAGMA journal_mode=WAL')
        other.execute("UPDATE wish SET note='only in the wal'")
        assert path.with_name(path.name + '-wal').stat().st_size > 0
        assert bring_up_to_date(path) == SCHEMA_VERSION
        (copy,) = copies(path)
    assert re.fullmatch(r'brickwork\.db\.before-upgrade-4\.0-\d{8}T\d{12}Z', copy.name)
    assert read(copy, 'PRAGMA integrity_check') == [('ok',)] and version_of(copy) == '4.0'
    assert read(copy, 'SELECT id, max_price, note FROM wish') == [('w1', '40.00', 'only in the wal')]
    assert not list(tmp_path.glob('*.part*'))
    assert copy.stat().st_mode & 0o777 == 0o640
    assert any(str(copy.resolve()) in message for message in warnings(caplog))


def test_failed_upgrades_keep_one_copy_per_state_until_one_succeeds(tmp_path, monkeypatch):
    path = make_40(tmp_path / 'brickwork.db')
    with monkeypatch.context() as patch:
        break_first_step(patch)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
        (first,) = copies(path)
        assert version_of(first) == version_of(path) == '4.0'
        kept = digest(first)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
        assert copies(path) == [first] and digest(first) == kept
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE wish SET note='changed'")
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
        assert len(copies(path)) == 2 and first in copies(path)
    (second,) = set(copies(path)) - {first}
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert copies(path) == [second]


def test_a_copy_that_is_used_again_is_never_wider_than_the_database(tmp_path, monkeypatch):
    path = make_40(tmp_path / 'brickwork.db')
    path.chmod(0o640)
    break_first_step(monkeypatch)
    with pytest.raises(UpgradeFailed):
        bring_up_to_date(path)
    (first,) = copies(path)
    assert first.stat().st_mode & 0o777 == 0o640
    path.chmod(0o600)
    with pytest.raises(UpgradeFailed):
        bring_up_to_date(path)
    assert copies(path) == [first] and first.stat().st_mode & 0o777 == 0o600


def test_no_copy_is_made_of_a_file_that_is_already_upgraded(tmp_path):
    path = tmp_path / 'brickwork.db'
    connect(path, tmp_path / 'catalogue.db').close()
    older = old_copy(path)
    assert upgrade_copy.make(path) is None
    assert copies(path) == [older] and not list(tmp_path.glob('*.part*'))


def test_two_processes_that_start_together_make_one_copy(tmp_path):
    path = make_40(tmp_path / 'brickwork.db')
    go, calls = tmp_path / 'go', tmp_path / 'calls'
    ready = [tmp_path / f'ready{n}' for n in range(2)]
    children = []
    try:
        for flag in ready:
            children.append(subprocess.Popen([sys.executable, '-c', TWO_STARTS, str(path), str(go), str(calls), str(flag)],
                                             cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        deadline = time.monotonic() + 60
        while not all(flag.exists() for flag in ready):
            assert time.monotonic() < deadline and all(child.poll() is None for child in children)
            time.sleep(0.01)
        go.touch()
        errors = []
        for child in children:
            out, err = child.communicate(timeout=60)
            assert child.returncode == 0, err
            assert out.strip() == SCHEMA_VERSION
            errors.append(err)
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=60)
    assert len(copies(path)) == 1 and calls.read_text().splitlines() == ['fill']
    # Only the process that made the copy says something: the other one read the version again under the lock and left.
    quiet, loud = sorted(errors, key=len)
    assert quiet == '' and 'is copied to' in loud


def test_only_older_copies_of_this_database_are_removed(tmp_path):
    path = make_40(tmp_path / 'brickwork.db')
    older = old_copy(path)
    kept = [old_copy(path, name) for name in (
        f'brickwork.db.before-price-trim-{OLD_STAMP}',
        f'x-brickwork.db.before-upgrade-4.0-{OLD_STAMP}',
        f'brickwork.db.before-upgrade-4.0-{OLD_STAMP}.bak',
        'brickwork.db.before-upgrade-4.0-20200101T000000Z',
        f'brickworkXdb.before-upgrade-4.0-{OLD_STAMP}',
        f'other.db.before-upgrade-4.0-{OLD_STAMP}')]
    target = old_copy(path, 'target')
    link = tmp_path / f'brickwork.db.before-upgrade-4.1-{OLD_STAMP}'
    link.symlink_to(target)
    folder = tmp_path / f'brickwork.db.before-upgrade-4.2-{OLD_STAMP}'
    folder.mkdir()
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert not older.exists()
    assert all(file.read_bytes() == b'an older copy' for file in [*kept, target])
    assert link.is_symlink() and folder.is_dir()
    made = [f for f in copies(path) if f not in (link, folder, *kept)]
    assert len(made) == 1 and version_of(made[0]) == '4.0'


def test_an_older_copy_stays_until_an_upgrade_succeeds(tmp_path, monkeypatch):
    path = make_40(tmp_path / 'brickwork.db')
    older = old_copy(path)
    with monkeypatch.context() as patch:
        break_first_step(patch)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
        assert older.exists() and len(copies(path)) == 2
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert not older.exists() and len(copies(path)) == 1


def test_a_clean_up_that_fails_is_a_log_line(tmp_path, monkeypatch, caplog):
    path = make_40(tmp_path / 'brickwork.db')
    older = old_copy(path)
    real = os.unlink

    def unlink(file, *args, **kwargs):
        if Path(file).name == older.name:
            raise PermissionError('not allowed')
        real(file, *args, **kwargs)

    monkeypatch.setattr(os, 'unlink', unlink)
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert older.exists() and len(copies(path)) == 2
    assert any('was not removed' in message and older.name in message for message in warnings(caplog))


def test_too_little_space_does_not_stop_the_upgrade(tmp_path, monkeypatch, caplog):
    path = make_40(tmp_path / 'brickwork.db')
    older = old_copy(path)
    monkeypatch.setattr(upgrade_copy, '_free', lambda folder: 0)
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert copies(path) == [older] and not list(tmp_path.glob('*.part*'))
    assert any(re.search(r'needs \d+ bytes', message) for message in warnings(caplog))


def test_a_copy_that_fails_its_check_is_removed_and_the_upgrade_goes_on(tmp_path, monkeypatch, caplog):
    path = make_40(tmp_path / 'brickwork.db')

    def failing(source, part):
        part.write_bytes(b'half a copy')
        raise backup_file.CopyFailed('the backup fails its integrity check (invented)')

    monkeypatch.setattr(upgrade_copy.backup_file, 'fill', failing)
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert copies(path) == [] and not list(tmp_path.glob('*.part*'))
    assert any(re.search(r'needs \d+ bytes', message) for message in warnings(caplog))


@pytest.mark.skipif(os.geteuid() == 0, reason='root writes into every folder')
def test_a_folder_that_cannot_be_written_does_not_stop_the_upgrade(tmp_path, caplog):
    folder = tmp_path / 'data'
    folder.mkdir()
    path = make_40(folder / 'brickwork.db')
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute('PRAGMA journal_mode=WAL')
        other.execute("UPDATE wish SET note='x'")                      # the -wal and -shm exist from here on
        folder.chmod(0o500)
        try:
            assert bring_up_to_date(path) == SCHEMA_VERSION
            assert copies(path) == []
        finally:
            folder.chmod(0o700)
    assert any(re.search(r'needs \d+ bytes', message) for message in warnings(caplog))


def test_the_unfinished_file_of_a_killed_start_is_replaced(tmp_path):
    path = make_40(tmp_path / 'brickwork.db')
    part = tmp_path / 'brickwork.db.before-upgrade.part'
    part.write_bytes(b'unfinished')
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert not part.exists() and len(copies(path)) == 1


def test_a_link_with_the_name_of_the_unfinished_file_stays(tmp_path):
    path = make_40(tmp_path / 'brickwork.db')
    target = tmp_path / 'target'
    target.write_bytes(b'not ours')
    part = tmp_path / 'brickwork.db.before-upgrade.part'
    part.symlink_to(target)
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert part.is_symlink() and target.read_bytes() == b'not ours' and copies(path) == []


def test_a_current_file_and_a_read_only_open_make_no_copy(tmp_path):
    current = tmp_path / 'brickwork.db'
    connect(current, tmp_path / 'catalogue.db').close()
    assert bring_up_to_date(current) == SCHEMA_VERSION
    old = make_40(tmp_path / 'old.db')
    with pytest.raises(UpgradeFailed):
        connect(old, tmp_path / 'catalogue.db', read_only=True)
    assert not list(tmp_path.glob('*.before-upgrade*')) and not list(tmp_path.glob('*.upgrade.lock'))


def lock_file(path):
    return path.with_name(path.name + '.upgrade.lock')


def break_second_step(patch):
    patch.setitem(UPGRADES, '4.1', ('4.2', (UPGRADES['4.1'][1][0], 'ALTER TABLE no_such_table ADD COLUMN x TEXT')))


def change(path, note):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('UPDATE wish SET note=?', (note,))


def break_step(patch, version):
    target, statements = UPGRADES[version]
    patch.setitem(UPGRADES, version, (target, (statements[0], 'ALTER TABLE no_such_table ADD COLUMN x TEXT')))


def integrity(file):
    """Over a normal connection: over mode=ro SQLite does not report CHECK violations."""
    with closing(sqlite3.connect(file)) as db:
        return db.execute('PRAGMA integrity_check').fetchall()


def record_of(copy, target=SCHEMA_VERSION):
    return f'{copy.name}\n{target}\n'


def halfway(path, monkeypatch):
    """A 4.0 file whose upgrade stopped at 4.1; returns the recorded 4.0 copy."""
    make_40(path)
    with monkeypatch.context() as patch:
        break_second_step(patch)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
    (first,) = copies(path)
    assert version_of(path) == '4.1' and lock_file(path).read_text() == record_of(first)
    return first


def test_the_copy_of_the_version_the_user_came_from_survives_a_halfway_upgrade(tmp_path, monkeypatch):
    path = make_40(tmp_path / 'brickwork.db')
    older = old_copy(path)
    with monkeypatch.context() as patch:
        break_second_step(patch)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
    assert version_of(path) == '4.1'
    (first,) = set(copies(path)) - {older}
    assert lock_file(path).read_text() == f'{first.name}\n{SCHEMA_VERSION}\n'
    assert bring_up_to_date(path) == SCHEMA_VERSION
    left = copies(path)
    assert first in left and len(left) == 2 and not older.exists()
    (second,) = set(left) - {first}
    assert version_of(first) == '4.0' and version_of(second) == '4.1'
    assert integrity(first) == [('ok',)]
    assert read(first, 'SELECT id, max_price, max_price_currency FROM wish') == [('w1', '40.00', 'EUR')]
    assert lock_file(path).read_bytes() == b''

    path.unlink()                                                       # the next upgrade: another old file at the same path
    make_40(path)
    change(path, 'another collection')
    assert bring_up_to_date(path) == SCHEMA_VERSION
    (own,) = copies(path)
    assert own not in left


def test_the_newer_copy_of_the_same_version_is_the_recorded_one(tmp_path, monkeypatch):
    path = make_40(tmp_path / 'brickwork.db')
    with monkeypatch.context() as patch:
        break_first_step(patch)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
        (first,) = copies(path)
        change(path, 'changed at 4.0')
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
    (second,) = set(copies(path)) - {first}
    assert lock_file(path).read_text() == record_of(first) + record_of(second)       # appended: the last one counts
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert copies(path) == [second]


def test_a_record_whose_target_was_reached_is_not_kept(tmp_path):
    path = make_41(tmp_path / 'brickwork.db')
    done = old_copy(path)
    lock_file(path).write_text(f'{done.name}\n4.1\n')
    assert bring_up_to_date(path) == SCHEMA_VERSION
    (made,) = copies(path)
    assert made != done and version_of(made) == '4.1' and lock_file(path).read_bytes() == b''


@pytest.mark.parametrize('fails', [False, True])
@pytest.mark.parametrize('content', ['text', 'bytes', 'relative', 'absolute', 'other database', 'no last newline', 'missing file'])
def test_foreign_contents_of_the_lock_file_are_ignored(tmp_path, monkeypatch, content, fails):
    folder = tmp_path / 'data'
    folder.mkdir()
    path = make_41(folder / 'brickwork.db')
    older = old_copy(path)                              # were it accepted as the record of a 4.0 copy, it would stay
    other = old_copy(path, f'other.db.before-upgrade-4.0-{OLD_STAMP}')
    lock_file(path).write_bytes({
        'text': b'hello',
        'bytes': b'\xff\xfe\n4.17\n',
        'relative': f'../{folder.name}/{older.name}\n4.17\n'.encode(),
        'absolute': f'{older.resolve()}\n4.17\n'.encode(),
        'other database': f'{other.name}\n4.17\n'.encode(),
        'no last newline': f'{older.name}\n4.17'.encode(),
        'missing file': f'brickwork.db.before-upgrade-4.0-20210101T000000000000Z\n{SCHEMA_VERSION}\n'.encode(),
    }[content])
    if fails:
        break_second_step(monkeypatch)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
        (made,) = set(copies(path)) - {older}
        assert older.exists() and other.exists() and lock_file(path).read_bytes().endswith(record_of(made.resolve()).encode())
        return
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert other.exists() and not older.exists()
    (made,) = copies(path)
    assert version_of(made) == '4.1' and lock_file(path).read_bytes() == b''


@pytest.mark.parametrize('no_copy', [False, True])
def test_the_first_copy_stays_when_another_release_goes_on_with_the_upgrade(tmp_path, monkeypatch, no_copy):
    path = make_40(tmp_path / 'brickwork.db')
    with monkeypatch.context() as patch:
        patch.setattr(upgrade_copy, 'SCHEMA_VERSION', '4.2')
        break_second_step(patch)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
    (first,) = copies(path)
    assert version_of(path) == '4.1' and lock_file(path).read_text() == record_of(first, '4.2')
    with monkeypatch.context() as patch:
        break_step(patch, '4.3')
        if no_copy:
            patch.setattr(upgrade_copy, 'make', lambda path: None)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
    assert version_of(path) == '4.3' and lock_file(path).read_text().endswith(record_of(first))
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert first in copies(path) and len(copies(path)) == 2
    assert version_of(first) == '4.0' and integrity(first) == [('ok',)]


@pytest.mark.parametrize('cut', ['in the name', 'after the name', 'after the first line', 'in the target', 'before the last newline'])
def test_a_record_is_appended_and_a_cut_off_one_does_not_hide_the_earlier_one(tmp_path, monkeypatch, cut):
    path = tmp_path / 'brickwork.db'
    first = halfway(path, monkeypatch)
    older = old_copy(path)
    whole = record_of(older, '4.17')
    size = len(older.name)
    part = whole[:{'in the name': 5, 'after the name': size, 'after the first line': size + 1, 'in the target': size + 4,
                   'before the last newline': size + 5}[cut]]
    before = record_of(first, '4.12') + part
    lock_file(path).write_text(before)
    with monkeypatch.context() as patch:
        break_second_step(patch)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
        expected = before + ('' if part.endswith('\n') else '?\n') + record_of(first)
        assert lock_file(path).read_text() == expected
        with lock_file(path).open('a+b') as file:
            assert upgrade_copy._recorded(file, path.resolve()) == (first.resolve(), '4.0', SCHEMA_VERSION)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
        assert lock_file(path).read_text() == expected                  # nothing changed: nothing written
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert first in copies(path)


@pytest.mark.parametrize('lines', [500, 200_000])
def test_foreign_text_after_a_record_does_not_hide_it(tmp_path, monkeypatch, lines):
    path = tmp_path / 'brickwork.db'
    first = halfway(path, monkeypatch)
    older = old_copy(path)
    with lock_file(path).open('a') as file:
        file.write('some text\n' * lines)
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert first in copies(path)
    assert (older in copies(path)) == (lines == 200_000)                # too long to be read: nothing is removed


def test_a_long_lock_file_keeps_its_last_record_when_writing_a_new_one_fails(tmp_path, monkeypatch):
    path = tmp_path / 'brickwork.db'
    first = halfway(path, monkeypatch)
    older = old_copy(path)
    before = record_of(older, '4.12') * 200 + record_of(first, '4.12')
    lock_file(path).write_text(before)
    assert lock_file(path).stat().st_size > 2 * 4096

    def fail(descriptor):
        raise OSError('synthetic')

    with monkeypatch.context() as patch:
        break_second_step(patch)
        with monkeypatch.context() as broken:
            broken.setattr(upgrade_copy.os, 'fsync', fail)
            with pytest.raises(UpgradeFailed):
                bring_up_to_date(path)
        assert lock_file(path).read_text().startswith(before)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
        assert lock_file(path).read_text() == before + record_of(first)
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert first in copies(path) and older not in copies(path) and lock_file(path).read_bytes() == b''


@pytest.mark.parametrize('failing', ['read', 'write'])
def test_a_record_that_cannot_be_read_or_written_removes_no_copy(tmp_path, monkeypatch, caplog, failing):
    path = tmp_path / 'brickwork.db'
    first = halfway(path, monkeypatch)
    older = old_copy(path)
    lock_file(path).write_text(record_of(first, '4.12'))               # another target: the record has to be written
    if failing == 'read':
        def recorded(file, path):
            raise OSError('invented')
        monkeypatch.setattr(upgrade_copy, '_recorded', recorded)
    else:
        inode, real = lock_file(path).stat().st_ino, os.fsync

        def fsync(descriptor):
            if os.fstat(descriptor).st_ino == inode:
                raise OSError('invented')
            real(descriptor)
        monkeypatch.setattr(os, 'fsync', fsync)
    caplog.clear()
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert first.exists() and older.exists() and len(copies(path)) == 3
    (message,) = [m for m in warnings(caplog) if 'older copies stay' in m]
    assert 'invented' in message


def test_a_lock_file_that_is_a_link_is_not_written(tmp_path, caplog):
    path = make_40(tmp_path / 'brickwork.db')
    target = tmp_path / 'target'
    target.write_text('my text')
    lock_file(path).symlink_to(target)
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert target.read_text() == 'my text' and copies(path) == []
    assert any('lock file cannot be used' in message for message in warnings(caplog))


def test_a_lock_file_with_another_hard_link_is_not_written(tmp_path, caplog):
    path = make_40(tmp_path / 'brickwork.db')
    target = tmp_path / 'target'
    target.write_text('my text')
    os.link(target, lock_file(path))
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert target.read_text() == 'my text' and copies(path) == []
    assert len([m for m in warnings(caplog) if 'lock file cannot be used' in m]) == 1


def test_files_with_another_hard_link_stay_and_are_not_used_again(tmp_path, monkeypatch):
    path = make_40(tmp_path / 'brickwork.db')
    with monkeypatch.context() as patch:
        break_first_step(patch)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
        (first,) = copies(path)
        os.link(first, tmp_path / 'elsewhere')
        itself = tmp_path / f'brickwork.db.before-upgrade-4.0-{OLD_STAMP}'
        os.link(path, itself)
        assert upgrade_copy._copies(path.resolve()) == []
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
        assert len(copies(path)) == 3                                   # a new copy: the linked one was not used again
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert first.exists() and itself.exists() and len(copies(path)) == 3


def test_a_removed_copy_is_named_in_the_log(tmp_path, caplog):
    path = make_40(tmp_path / 'brickwork.db')
    older = old_copy(path)
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert [m for m in warnings(caplog) if 'was removed' in m] == [f'The older copy {older.resolve()} was removed']


def test_a_long_wait_for_the_lock_is_one_warning(tmp_path, monkeypatch, caplog):
    path = make_40(tmp_path / 'brickwork.db')
    with lock_file(path).open('a') as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        calls = []

        def sleep(seconds):
            calls.append(seconds)
            assert len(calls) < 100
            if len(calls) == 3:
                fcntl.flock(holder, fcntl.LOCK_UN)

        monkeypatch.setattr(upgrade_copy, 'WAIT_WARNING', 0)
        monkeypatch.setattr(upgrade_copy.time, 'sleep', sleep)
        assert bring_up_to_date(path) == SCHEMA_VERSION
    (message,) = [m for m in warnings(caplog) if lock_file(path).name in m]
    assert 'another process is upgrading' in message and len(calls) == 3


def test_damage_found_by_the_integrity_check_means_no_copy(tmp_path, caplog):
    path = make_40(tmp_path / 'brickwork.db')
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE damaged(x INTEGER CHECK(x>0))')       # no upgrade step alters it: ADD COLUMN would look at its CHECK
        db.execute('PRAGMA ignore_check_constraints=ON')
        db.execute('INSERT INTO damaged VALUES(-1)')
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert copies(path) == [] and not list(tmp_path.glob('*.part*'))
    assert any('integrity check' in message for message in warnings(caplog))


def test_a_copy_with_another_version_is_removed(tmp_path, monkeypatch, caplog):
    path = make_40(tmp_path / 'brickwork.db')
    other = make_41(tmp_path / 'other.db')
    real = backup_file.fill

    def fill(source, part):
        with closing(sqlite3.connect(other.resolve().as_uri() + '?mode=ro', uri=True, isolation_level=None)) as wrong:
            real(wrong, part)

    monkeypatch.setattr(upgrade_copy.backup_file, 'fill', fill)
    assert bring_up_to_date(path) == SCHEMA_VERSION
    assert copies(path) == [] and not list(tmp_path.glob('*.part*'))
    assert any('does not hold schema version 4.0' in message for message in warnings(caplog))


def test_a_wider_database_does_not_widen_a_copy_that_is_used_again(tmp_path, monkeypatch):
    path = make_40(tmp_path / 'brickwork.db')
    path.chmod(0o640)
    break_first_step(monkeypatch)
    with pytest.raises(UpgradeFailed):
        bring_up_to_date(path)
    (first,) = copies(path)
    for narrowed, expected in ((0o600, 0o600), (0o604, 0o600), (0o400, 0o400)):
        first.chmod(narrowed)
        with pytest.raises(UpgradeFailed):
            bring_up_to_date(path)
        assert copies(path) == [first] and first.stat().st_mode & 0o777 == expected
