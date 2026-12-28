"""Frame 162 (#1586): the 'frames-set-not-owned' world keeps 6085-1 unowned and unwished, with its picture, ready 3D model and loose part coverage."""
import pytest

from brickwork.core import models3d
from brickwork.core.admin import database
from brickwork.demo import frames, real
from scripts import frame_check, screen_gate


@pytest.fixture(scope='module')
def store(tmp_path_factory):
    path = tmp_path_factory.mktemp('not-owned') / 'brickwork.db'
    screen_gate.build_store('frames-set-not-owned', path)
    return path


def _castle_id(db):
    return db.execute("SELECT id FROM item WHERE born_namespace='sets' AND born_key=?", (real.CASTLE,)).fetchone()[0]


def test_castle_is_neither_owned_nor_wished(store):
    with database(store) as db:
        item_id = _castle_id(db)
        assert db.execute('SELECT count(*) FROM copy WHERE item_id=? AND archived_at IS NULL', (item_id,)).fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM wish WHERE item_id=? AND archived_at IS NULL', (item_id,)).fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM wish WHERE id=?', (frames.CASTLE_TEMP_WISH,)).fetchone()[0] == 0


def test_castle_has_one_picture(store):
    with database(store) as db:
        item_id = _castle_id(db)
        assert db.execute('SELECT count(*) FROM picture WHERE item_id=?', (item_id,)).fetchone()[0] == 1


@pytest.mark.skipif(not real.MODELS_FOLDER.is_dir(), reason='not-mit/models is not present')
def test_castle_has_ready_model_and_loose_part_coverage(store):
    with database(store) as db:
        item_id = _castle_id(db)
        rows = db.execute('SELECT id, state FROM set_model WHERE item_id=?', (item_id,)).fetchall()
        assert len(rows) == 1
        assert rows[0]['state'] == 'ready'
        result = models3d.buildable(db, rows[0]['id'])
        assert result['parts_available'] == 517
        assert result['parts_total'] == 631
        assert result['missing_parts'] == 114
        assert result['missing_lines'] == 13


def test_frame_check_target():
    assert '162-set-not-owned' in frame_check.TARGETS
    assert frame_check.TARGETS['162-set-not-owned'] == ('/collection/item/set/6085-1', 'frames-set-not-owned')


def test_add_search_frame_check_target():
    assert '161-add-search-open-set' in frame_check.TARGETS
    assert frame_check.TARGETS['161-add-search-open-set'] == ('/manage/add', 'frames-set-not-owned')
    assert '161-add-search-open-set' in frame_check.SCRIPT
    assert frame_check.SCRIPT['161-add-search-open-set'].strip()
