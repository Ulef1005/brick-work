"""Build one real database per released tag for tests/test_upgrade_path.py (issue #917).

    python scripts/build_released_dbs.py [--tags v1.2.1 ...] [--out tests/fixtures/released] [--work DIR]

Each file is the database that release's OWN code wrote: the tag is extracted with `git archive` and its builder (`tests.store4_migrate_fixtures.
build_33`), its migration writer (`brickwork.store4.migrate_run.run`) and its write paths (orders, jobs, instruction search) run in a subprocess
with that tree on `sys.path`. Nothing in an old tree is patched. The rows are synthetic (the repo's own test fixtures); nothing comes from a real
collection. Every tag is migrated against the catalogue and mappings the test uses at run time (current `build_catalogue`).

v0.5.0 has no store4: its own `brickwork.core.connect` creates the 3.3 file (its schema and seed rows are checked identical to
tests/legacy33/schema-3.3.sql), and the rows are the current `build_33` data, because v0.5.0 ships no fixture builder.
The generator writes `manifest.json` beside the files: per tag the commit, the stored schema version, how it was built, the row counts and the
tables left empty. Run by hand; not part of any gate. The output is not byte-identical between runs (install id, timestamps)."""
import argparse
import json
from pathlib import Path
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TAGS = ['v0.5.0', 'v0.6.0', 'v0.7.0', 'v0.8.0', 'v0.8.1', 'v0.9.0', 'v1.0.0', 'v1.0.1', 'v1.1.0', 'v1.1.1', 'v1.2.0', 'v1.2.1']
SKIP_COUNTS = ('meta', 'storage_label_sequence')
NOTE = ('Synthetic rows only (the repo test fixtures); each file is the database that release own code wrote. left_empty lists the tables with no '
        'rows: job_owner (a claim exists only while a worker runs a job), synced_from (written by a provider sync, which needs a provider key and '
        'network) and the tables no upgrade step touches that need a user action or a provider (identification, picture, plan, exchange rates, '
        'fetched inventories, item merges and redirects, line receipts, stock transfers, budgets). v0.5.0 is a 3.3 file: it holds the 3.3 tables, '
        'and `migrate_run.run` of the tree under test carries it to the current schema.')
XML = ('<ORDER><ORDERID>917001</ORDERID><STORENAME>Synthetic Shop</STORENAME><CURRENCY>EUR</CURRENCY><COST>4.50</COST>'
       '<ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>3001</ITEMID><COLOR>5</COLOR><CONDITION>N</CONDITION><QTY>2</QTY><PRICE>0.10</PRICE></ITEM>'
       '<ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>unknown-917</ITEMID><COLOR>5</COLOR><CONDITION>U</CONDITION><QTY>1</QTY><PRICE>0.50</PRICE></ITEM></ORDER>')


def describe(path):
    """Stored schema version, rows per table and the empty tables of a file, read-only."""
    db = sqlite3.connect(f'{Path(path).resolve().as_uri()}?mode=ro&immutable=1', uri=True)   # immutable: a read-only open of a WAL file would create sidecars
    try:
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        if 'meta' in names:
            version = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
        else:
            version = db.execute('SELECT version FROM schema_meta').fetchone()[0]
        counts = {n: db.execute(f'SELECT COUNT(*) FROM main."{n}"').fetchone()[0] for n in names if n not in SKIP_COUNTS}
    finally:
        db.close()
    return version, counts, sorted(n for n, c in counts.items() if c == 0)


def child_store4(tree, catalogue, mappings, outdir):
    sys.path.insert(0, tree)
    os.chdir(tree)
    from tests.store4_migrate_fixtures import build_33
    from brickwork.store4.migrate_run import run
    from brickwork.store4.connect import connect
    from brickwork.store4 import jobs
    from brickwork.core import orders
    outdir = Path(outdir)
    build_33(outdir / '3.3.db')
    result = run(outdir / '3.3.db', Path(catalogue), Path(mappings), outdir / 'o' / 'brickwork.db', outdir / 'o' / 'report')
    assert result.published
    path = Path(result.out)
    built = 'build_33 + store4.migrate_run.run + core.orders.import_document + store4.jobs.queue'
    db = connect(path, Path(catalogue))
    try:
        placed = orders.import_document(db, 'xml', XML)
        assert placed['placed'] == 1 and placed['unplaced'] == 1, placed
        jobs.queue(db, 'rebrickable_set', payload='9999-1', via='cli')
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='instruction_search'").fetchone():
            from brickwork.core import instructions
            from brickwork.core.transaction import transaction
            from tests.instruction_fakes import registry
            sid = db.execute("SELECT id FROM item WHERE kind='set' AND merged_into IS NULL ORDER BY id LIMIT 1").fetchone()[0]
            with transaction(db):
                job_ids = instructions.queue_find(db, [sid], via='cli')
            reg, _ = registry()
            for job_id in job_ids:
                instructions.find(db, db.execute('SELECT * FROM job WHERE id=?', (job_id,)).fetchone(), registry=reg)
            for table in ('instruction_search', 'instruction_candidate'):
                assert db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] >= 1, table
            built += ' + core.instructions.queue_find/find'
        db.commit()
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    finally:
        db.close()
    for suffix in ('-wal', '-shm'):
        assert not Path(f'{path}{suffix}').exists(), suffix
    print(json.dumps({'built_with': built, 'database': str(path)}))


def child_core33(tree, catalogue, mappings, outdir):
    sys.path.insert(0, tree)
    os.chdir(tree)
    from brickwork.core.connect import connect
    path = Path(outdir) / '3.3.db'
    connect(path).close()
    print(json.dumps({'database': str(path)}))


def seeds(db, name):
    """The rows of a table with the time stamps blanked: the tag stamps a seed row with the time it was created."""
    stamp = re.compile(r'^\d{4}-\d\d-\d\dT[\d:.]+(Z|[+-]\d\d:\d\d)$')
    return sorted((tuple(None if isinstance(v, str) and stamp.match(v) else v for v in row) for row in db.execute(f'SELECT * FROM "{name}"')), key=repr)


def verify_core33(path):
    """The file v0.5.0 created has the schema and seed rows of tests/legacy33/schema-3.3.sql."""
    query = "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"
    expected = sqlite3.connect(':memory:')
    expected.executescript((ROOT / 'tests' / 'legacy33' / 'schema-3.3.sql').read_text())
    found = sqlite3.connect(path)
    try:
        if found.execute(query).fetchall() != expected.execute(query).fetchall():
            raise SystemExit('v0.5.0 creates a 3.3 schema that differs from tests/legacy33/schema-3.3.sql')
        for (name,) in expected.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            if seeds(found, name) != seeds(expected, name):
                raise SystemExit(f'v0.5.0 seeds different rows in {name} than tests/legacy33/schema-3.3.sql')
    finally:
        found.close()
        expected.close()


def fill_core33(path):
    from tests import store4_migrate_fixtures as fixtures

    def open_existing(target):
        db = sqlite3.connect(target)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA journal_mode=WAL')
        return db

    with mock.patch.object(fixtures, 'create_33', open_existing):
        fixtures.build_33(path)


def run_child(mode, tag, tree, catalogue, mappings, outdir):
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
    out = subprocess.run([sys.executable, '-I', str(Path(__file__).resolve()), '--child', mode, str(tree), str(catalogue), str(mappings), str(outdir)],
                         cwd=tree, env=env, capture_output=True, text=True)
    if out.returncode:
        raise SystemExit(f'{tag}: the build failed\n{out.stdout[-2000:]}\n{out.stderr[-4000:]}')
    return json.loads(out.stdout.strip().splitlines()[-1])


def parent(args):
    sys.path.insert(0, str(ROOT))
    from tests.store4_mint_fixtures import FIXTURES, build_catalogue
    work = Path(args.work).resolve() if args.work else Path(tempfile.mkdtemp(prefix='released-dbs-'))
    out = ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(work / 'cat', ignore_errors=True)                     # build_catalogue makes its folders without exist_ok: start from nothing on a rerun
    (work / 'cat').mkdir(parents=True, exist_ok=True)
    catalogue = build_catalogue(work / 'cat')
    mappings = work / 'maps'
    shutil.copytree(FIXTURES / 'mappings', mappings, dirs_exist_ok=True)
    manifest = out / 'manifest.json'
    entries = {e['tag']: e for e in json.loads(manifest.read_text())['releases']} if manifest.exists() else {}
    try:
        built = build_all(args, work, catalogue, mappings, entries)
        publish(built, out, manifest, entries)                            # only now: a failure at tag N leaves out/ and the manifest as they were (#1311)
    finally:
        if not args.work:
            shutil.rmtree(work, ignore_errors=True)


def publish(built, out, manifest, entries):
    """Move the built files into `out` and write the manifest, once every tag is built. A stale sidecar is refused before any file is copied."""
    for tag, path in built.items():
        target = out / f'{tag}.db'
        for suffix in ('-wal', '-shm'):                                   # checked before the copy: a stale sidecar must never meet a new file
            for side in (Path(f'{path}{suffix}'), Path(f'{target}{suffix}')):
                if side.exists():
                    raise SystemExit(f'{tag}: {side} exists; checkpoint or remove it, then build again')
    for tag, path in built.items():
        shutil.copyfile(path, out / f'{tag}.db')
    releases = [entries[t] for t in TAGS if t in entries]
    manifest.write_text(json.dumps({'generated_by': 'scripts/build_released_dbs.py', 'note': NOTE, 'releases': releases}, indent=1, sort_keys=True) + '\n')


def build_all(args, work, catalogue, mappings, entries):
    """Build every tag under `work` (a rerun with the same `work` is fine); returns {tag: built file}. Nothing is written to the output folder."""
    built_files = {}
    for tag in args.tags:
        commit = subprocess.run(['git', 'rev-parse', f'{tag}^{{commit}}'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        tree = work / 'src' / tag
        shutil.rmtree(tree, ignore_errors=True)                            # a rerun with the same work folder starts this tag from nothing
        tree.mkdir(parents=True, exist_ok=True)
        archive = subprocess.Popen(['git', 'archive', tag], cwd=ROOT, stdout=subprocess.PIPE)
        subprocess.run(['tar', '-x', '-C', str(tree)], stdin=archive.stdout, check=True)
        if archive.wait():
            raise SystemExit(f'{tag}: git archive failed')
        outdir = work / 'out' / tag
        shutil.rmtree(outdir, ignore_errors=True)
        outdir.mkdir(parents=True, exist_ok=True)
        if tag == 'v0.5.0':
            path = Path(run_child('core33', tag, tree, catalogue, mappings, outdir)['database'])
            verify_core33(path)
            fill_core33(path)
            built = ('core.connect of the tag creates the 3.3 file (schema and seed rows, time stamps aside, verified identical to tests/legacy33/schema-3.3.sql); rows from '
                     'tests.store4_migrate_fixtures.build_33 (current main), because v0.5.0 ships no fixture builder')
        else:
            answer = run_child('store4', tag, tree, catalogue, mappings, outdir)
            path, built = Path(answer['database']), answer['built_with']
        left = sorted(str(p.relative_to(outdir)) for p in outdir.rglob('*') if p.name.endswith(('-wal', '-shm', '-journal')))      # store4 builds in outdir/o/
        if left:                                                          # the child must close its file cleanly: a log beside it would not travel with the copy
            raise SystemExit(f'{tag}: the build left {", ".join(left)} in {outdir}; its database was not closed cleanly')
        target = work / 'built' / f'{tag}.db'
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        built_files[tag] = target
        version, counts, empty = describe(target)
        entries[tag] = dict(tag=tag, commit=commit, file=f'{tag}.db', schema_version=version, built_with=built, size=target.stat().st_size,
                            counts=counts, left_empty=empty)
        print(f'{tag}: schema {version}, {target.stat().st_size} bytes, {len(empty)} tables empty')
    return built_files


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--tags', nargs='+', default=TAGS, choices=TAGS)
    parser.add_argument('--out', default='tests/fixtures/released')
    parser.add_argument('--work')
    parser.add_argument('--child', nargs=5, metavar=('MODE', 'TREE', 'CATALOGUE', 'MAPPINGS', 'OUTDIR'))
    args = parser.parse_args()
    if args.child:
        mode, *rest = args.child
        {'store4': child_store4, 'core33': child_core33}[mode](*rest)
    else:
        parent(args)


if __name__ == '__main__':
    main()
