"""The 3D model's tutorial pictures (scripts/site_shots.py) and the gate's `real-demo` world they are made on. No browser."""
from contextlib import closing
import sqlite3

from brickwork.core import models3d
from brickwork.demo.showcase import uid
from scripts import screen_gate as gate
from scripts import site_shots

CASTLE_COPY = uid('copy', '6085-1', 'a')
STEMS = [f'tut-3d-{name}-{layout}-{width}' for name in ('set-page', 'steps', 'missing', 'share') for layout, width in (('desktop', 1024), ('phone', 390))]


def test_the_real_demo_world_has_the_castle_copy_with_a_model_and_four_missing_pieces(tmp_path):
    store = tmp_path / 'brickwork.db'
    gate.build_store('real-demo', store)
    with closing(sqlite3.connect(store)) as db:
        db.row_factory = sqlite3.Row
        copy = db.execute('SELECT item_id FROM copy WHERE id=?', (CASTLE_COPY,)).fetchone()
        assert copy is not None
        model = db.execute("SELECT id FROM set_model WHERE item_id=? AND state='ready'", (copy['item_id'],)).fetchone()
        assert model is not None
        state = models3d.copy_state(db, CASTLE_COPY, model['id'])
    assert state['missing_placed'] + state['missing_not_placed'] == 4


def test_the_real_world_has_no_castle_copy(tmp_path):
    store = tmp_path / 'brickwork.db'
    gate.build_store('real', store)
    with closing(sqlite3.connect(store)) as db:
        assert db.execute('SELECT 1 FROM copy WHERE id=?', (CASTLE_COPY,)).fetchone() is None


def test_the_3d_pictures_are_made_on_the_real_demo_world_and_the_other_tutorial_pictures_on_the_real_one():
    for stem in STEMS:
        assert stem in site_shots.PICTURES
        assert site_shots.WORLD_OF[stem] == 'real-demo'
    others = [stem for stem in site_shots.PICTURES if stem.startswith('tut-') and stem not in STEMS]
    assert others
    for stem in others:
        assert site_shots.WORLD_OF[stem] == 'real'


def test_every_3d_picture_waits_for_the_viewer_before_and_after_the_viewport_grows():
    for stem in STEMS:
        script = site_shots.PICTURES[stem][3]
        after = site_shots.EXTRAS[stem]['after']
        assert 'model_ready:' in script and 'throw' in script
        wait = 'share dialog:' if stem.startswith('tut-3d-share-') else 'model_ready:'
        assert wait in after and 'throw' in after


def test_the_share_picture_waits_for_the_missing_switch_before_clicking_share():
    for stem in ('tut-3d-share-desktop-1024', 'tut-3d-share-phone-390'):
        script = site_shots.PICTURES[stem][3]
        ready = script.index("!document.querySelector('[data-bm-missing-switch]').hidden")
        included = script.index("document.querySelector('[data-bm-missing-switch]').textContent.includes('Missing 4')")
        click = script.index("document.querySelector('[data-bm-share]').click()")
        assert ready < click and included < click
