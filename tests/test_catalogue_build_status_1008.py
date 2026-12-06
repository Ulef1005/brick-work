"""status.catalogue_build returns one dict whose keys, key order and values are pinned in each state of the pair (P025 #1008)."""
from contextlib import closing
import sqlite3

from brickwork.store4 import status
from brickwork.store4.cli import Paths
from brickwork.store4.connect import connect
from tests.store4_fixtures import NOW, pair

KEYS = ['path', 'bytes', 'build_id', 'built_at', 'last_change_kind', 'last_change_at', 'mapping_version', 'items', 'colours', 'retired_items',
        'retired_colours', 'retired_inventories', 'previous', 'ldraw', 'ldraw_error', 'download_date', 'download_files', 'reconciled_at', 'reconciled',
        'builds_pending', 'last_reconcile', 'part_lists', 'reconcile_job']


def build(tmp_path):
    pair(tmp_path)
    paths = Paths(tmp_path)
    with closing(connect(paths.collection, paths.catalogue)) as db:
        db.execute('UPDATE catalogue_build SET reconciled_at=?', (NOW,))
        db.commit()
    return paths, status.catalogue_build(paths)


def test_the_reconciled_pair_gives_the_whole_dict(tmp_path):
    paths, got = build(tmp_path)
    assert list(got) == KEYS
    assert got == dict(path=str(paths.catalogue), bytes=paths.catalogue.stat().st_size, build_id=2, built_at=None, last_change_kind='mapping',
                       last_change_at=None, mapping_version=None, items=0, colours=0, retired_items=0, retired_colours=0,
                       retired_inventories=0, previous=False, ldraw=None, ldraw_error=None, download_date=None, download_files=0, reconciled_at=NOW, reconciled=True,
                       builds_pending=0, last_reconcile=None, part_lists=dict(copies=0, entries=0, gone=0, by_kind={}), reconcile_job=None)


def test_a_build_never_reconciled_is_pending(tmp_path):
    paths, _ = build(tmp_path)
    with closing(connect(paths.collection, paths.catalogue)) as db:
        db.execute('UPDATE catalogue_build SET reconciled_at=NULL')
        db.commit()
    got = status.catalogue_build(paths)
    assert list(got) == KEYS
    assert (got['reconciled_at'], got['reconciled'], got['builds_pending']) == (None, False, 2)


def test_a_build_only_in_the_catalogue_is_unactivated(tmp_path):
    paths, _ = build(tmp_path)
    with closing(sqlite3.connect(paths.catalogue)) as db:
        db.execute("INSERT INTO build(id, kind, started_at, finished_at, app_version, files_json, counts_json) "
                   "VALUES(3, 'mapping', ?, ?, '4.0', '[]', '{}')", (NOW, NOW))
        db.commit()
    got = status.catalogue_build(paths)
    assert list(got) == KEYS
    assert (got['build_id'], got['built_at'], got['last_change_at'], got['reconciled_at'], got['reconciled'], got['builds_pending']) \
        == (3, None, NOW, NOW, False, 1)


def test_a_queued_reconcile_job_is_reported_with_state_and_error(tmp_path):
    paths, _ = build(tmp_path)
    with closing(connect(paths.collection, paths.catalogue)) as db:
        db.execute("INSERT INTO job(source, kind, state, via, created_at, updated_at, error) VALUES('import', 'reconcile', 'queued', 'app', ?, ?, 'boom')",
                   (NOW, NOW))
        db.commit()
    assert status.catalogue_build(paths)['reconcile_job'] == dict(state='queued', error='boom')


def test_no_collection_file_leaves_the_defaults(tmp_path):
    paths, _ = build(tmp_path)
    paths.collection.unlink()
    got = status.catalogue_build(paths)
    assert list(got) == KEYS
    assert (got['reconciled_at'], got['reconciled'], got['builds_pending'], got['last_reconcile'], got['part_lists'], got['reconcile_job']) \
        == (None, None, 0, None, None, None)
    assert got['build_id'] == 2


def test_no_catalogue_file_gives_none(tmp_path):
    paths, _ = build(tmp_path)
    paths.catalogue.unlink()
    assert status.catalogue_build(paths) is None
