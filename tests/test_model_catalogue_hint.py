"""Tests for the missing-LDraw catalogue hint flags and placements cache invalidation."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from flask import Blueprint, Flask
from flask_login import LoginManager

from brickwork.core import collection, models3d
from brickwork.core.media import media_root
from brickwork.web import model_views
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.model3d_helpers import add_model, add_ties_mapping
from tests.web_fixtures import logged_in


def _writable(pair):
    db = sqlite3.connect(':memory:', isolation_level=None)
    db.execute('ATTACH ? AS catalogue', (str(pair.parent / 'catalogue.db'),))
    return db


def _make_app():
    app = Flask(__name__)
    app.config['LOGIN_DISABLED'] = True
    app.secret_key = 'synthetic-session'
    LoginManager(app)
    web_bp = Blueprint('web', __name__)
    web_bp.add_url_rule('/models/copy-state/<copy_id>', 'bw_model_copy_state', lambda copy_id: '')
    web_bp.add_url_rule('/models/buildable/<int:item_id>', 'bw_model_buildable_state', lambda item_id: '')
    web_bp.add_url_rule('/collection/item/<int:item_id>', 'bw_collection_item', lambda item_id: '')
    web_bp.add_url_rule('/collection/item/<int:item_id>/3d', 'bw_model_full_view', lambda item_id: '')
    app.register_blueprint(web_bp)
    return app


def _clear_ldraw(pair):
    with closing(_writable(pair)) as cat:
        cat.execute('DELETE FROM catalogue.ldraw_part')
        cat.execute('DELETE FROM catalogue.ldraw_color')


def _add_ldraw_mapping(coll, pair):
    box_id = coll.item('parts', '3001')
    c4 = coll.colour('4')
    with closing(_writable(pair)) as cat:
        add_ties_mapping(cat, parts={'bwt-box': box_id}, colours={4: c4})


def test_set_page_model_catalogue_hint_and_read_only(coll, pair, monkeypatch):
    db = coll.db
    set_id = coll.item('sets', '1000-1')
    coll.project(set_id)
    add_model(db, set_id, state='ready', fixture='model3d_ties')
    db.commit()
    _clear_ldraw(pair)

    @contextmanager
    def _open_db():
        yield db

    monkeypatch.setattr(model_views, '_db', _open_db)
    app = _make_app()
    detail = SimpleNamespace(
        item_id=set_id,
        item_type='S',
        name='Test Set',
        item_no='1000-1',
        wish=False,
        selected=None,
        instances=[],
        progress=None,
        figure_progress=None,
        consists=[],
    )

    with app.test_request_context(f'/collection/item/{set_id}'):
        monkeypatch.setattr(model_views, 'read_only', lambda: False)
        model3d = model_views.set_page_model(detail, {})
        assert model3d['catalogue_hint'] is True
        assert model3d['read_only'] is False

        monkeypatch.setattr(model_views, 'read_only', lambda: True)
        model3d = model_views.set_page_model(detail, {})
        assert model3d['catalogue_hint'] is True
        assert model3d['read_only'] is True

        _add_ldraw_mapping(coll, pair)
        model3d = model_views.set_page_model(detail, {})
        assert model3d['catalogue_hint'] is False


def test_bw_model_full_view_and_part_catalogue_hint_and_read_only(coll, pair, monkeypatch):
    db = coll.db
    set_id = coll.item('sets', '1000-1')
    coll.project(set_id)
    model = add_model(db, set_id, state='ready', fixture='model3d_ties')
    db.commit()
    _clear_ldraw(pair)

    @contextmanager
    def _open_collection(read_only=True):
        yield db

    captured = []

    def _capture(template, **context):
        captured.append((template, context))
        return 'ok'

    monkeypatch.setattr(model_views, 'open_collection', _open_collection)
    monkeypatch.setattr(model_views, 'render_no_store', _capture)
    monkeypatch.setattr(
        collection,
        'detail',
        lambda _db, _item_id, copy_id=None: {
            'item_type': 'S',
            'wish': False,
            'item_no': '1000-1',
            'name': 'Test Set',
            'selected': None,
            'instances': [],
        },
    )
    monkeypatch.setattr(
        model_views.model_instance,
        'instance',
        lambda *_a, **_kw: {
            'tied': False,
            'item_id': None,
            'name': None,
            'ldraw_id': 'bwt-box',
            'colour_code': 4,
            'cause': 'no_mapping',
            'printed': False,
        },
    )

    app = _make_app()
    _setup_state(monkeypatch, writable=True)
    with app.test_request_context(f'/collection/item/{set_id}/3d'):
        model_views.bw_model_full_view(set_id)
    assert captured[-1][1]['catalogue_hint'] is True
    assert captured[-1][1]['read_only'] is False

    with app.test_request_context(f'/collection/item/{set_id}/3d/part?model={model["id"]}&inst=0'):
        model_views.bw_model_part(set_id)
    assert captured[-1][1]['catalogue_hint'] is True
    assert captured[-1][1]['read_only'] is False

    _setup_state(monkeypatch, writable=False)
    with app.test_request_context(f'/collection/item/{set_id}/3d'):
        model_views.bw_model_full_view(set_id)
    assert captured[-1][1]['read_only'] is True

    with app.test_request_context(f'/collection/item/{set_id}/3d/part?model={model["id"]}&inst=0'):
        model_views.bw_model_part(set_id)
    assert captured[-1][1]['read_only'] is True

    _mapping_added(monkeypatch, coll, pair)
    with app.test_request_context(f'/collection/item/{set_id}/3d'):
        model_views.bw_model_full_view(set_id)
    assert captured[-1][1]['catalogue_hint'] is False

    with app.test_request_context(f'/collection/item/{set_id}/3d/part?model={model["id"]}&inst=0'):
        model_views.bw_model_part(set_id)
    assert captured[-1][1]['catalogue_hint'] is False


def test_placements_cache_invalidated_on_new_catalogue_ldraw_build(coll, pair):
    db = coll.db
    set_id = coll.item('sets', '1000-1')
    inv_id = db.execute(
        'SELECT id FROM catalogue.inventory WHERE item_id=? AND is_latest=1 AND retired_at IS NULL',
        (set_id,),
    ).fetchone()[0]
    box_id = coll.item('parts', '3001')
    c4 = coll.colour('4')

    with closing(_writable(pair)) as cat:
        cat.execute('DELETE FROM catalogue.inventory_part WHERE inventory_id=?', (inv_id,))
        cat.execute(
            'INSERT INTO catalogue.inventory_part(inventory_id, item_id, color_id, is_spare, quantity) VALUES(?, ?, ?, 0, 3)',
            (inv_id, box_id, c4),
        )
        cat.execute('DELETE FROM catalogue.ldraw_part')
        cat.execute('DELETE FROM catalogue.ldraw_color')
        add_ties_mapping(cat, parts={}, colours={4: c4})

    coll.project(set_id)
    model = add_model(db, set_id, state='ready', fixture='model3d_ties')
    db.commit()

    cache_path = Path(media_root(db)) / 'data' / 'models' / f'{model["id"]}.place.json'
    first = models3d.placements(db, model['id'])
    assert first[0:3] == [None, None, None]
    assert cache_path.is_file()
    old_key = json.loads(cache_path.read_text(encoding='utf-8'))['key']

    with closing(_writable(pair)) as cat:
        old_build = cat.execute('SELECT max(id) FROM catalogue.build').fetchone()[0]
        next_build = (old_build or 1) + 1
        if old_build is not None:
            cols = [row[1] for row in cat.execute('PRAGMA catalogue.table_xinfo("build")').fetchall() if row[6] == 0]
            row = cat.execute(f'SELECT {", ".join(cols)} FROM catalogue.build WHERE id=?', (old_build,)).fetchone()
            vals = dict(zip(cols, row))
            vals['id'] = next_build
            if 'finished_at' in vals:
                vals['finished_at'] = '2026-12-08T10:00:00Z'
            cat.execute(
                f'INSERT INTO catalogue.build({", ".join(cols)}) VALUES({", ".join("?" for _ in cols)})',
                tuple(vals[c] for c in cols),
            )
        add_ties_mapping(cat, parts={'bwt-box': box_id}, colours={4: c4}, build_id=next_build)

    second = models3d.placements(db, model['id'])
    assert second[0:3] == [(box_id, c4)] * 3
    new_key = json.loads(cache_path.read_text(encoding='utf-8'))['key']
    assert new_key != old_key


_HINT_PREFIX = 'Missing parts cannot be shown in 3D yet: your catalogue has no LDraw part numbers.'
_READ_ONLY_SENTENCE = 'This installation is read-only, so it cannot be set up here.'


class _CopyDict(dict):
    def __missing__(self, _key):
        return None


def _setup_state(monkeypatch, *, writable):
    """The library state is real in these tests, so pin it: only the catalogue is missing."""
    monkeypatch.setattr('brickwork.web.models_setup.missing', lambda _paths: ['catalogue'])
    monkeypatch.setattr('brickwork.web.models_setup.show', lambda _paths: writable)
    monkeypatch.setattr(model_views, 'read_only', lambda: not writable)


def _mapping_added(monkeypatch, coll, pair):
    _add_ldraw_mapping(coll, pair)
    monkeypatch.setattr('brickwork.web.models_setup.missing', lambda _paths: [])


def test_set_page_renders_catalogue_hint(app4, coll, pair, monkeypatch):
    import brickwork.web.views as web_views

    db = coll.db
    set_id = coll.item('sets', '1000-1')
    coll.project(set_id)
    add_model(db, set_id, state='ready', fixture='model3d_ties')
    db.commit()
    _clear_ldraw(pair)

    orig_detail = collection.detail

    def _detail(d, iid, *args, **kwargs):
        copy_id = kwargs.pop('copy_id', None) or kwargs.pop('copy', None) or (args[0] if args else None)
        try:
            res = orig_detail(d, iid, **kwargs)
        except ValueError:
            res = {
                'item_id': iid,
                'item_type': 'S',
                'wish': False,
                'item_no': '1000-1',
                'name': 'Test Set',
                'selected': None,
                'instances': [],
                'consists': [],
            }
        if copy_id and iid == set_id:
            selected = _CopyDict({
                'entity': 'copy',
                'id': copy_id,
                'label': 'Set 1',
                'completeness': 'incomplete',
                'condition': 'used',
                'flags': [],
                'checked_by': None,
                'storage_name': None,
                'place_name': None,
                'storage_id': None,
                'place_id': None,
                'notes': '',
                'box': None,
                'instructions': None,
                'extras': None,
                'sealed': False,
                'instances': [],
            })
            res['selected'] = selected
            res['instances'] = [selected]
        return res

    monkeypatch.setattr(collection, 'detail', _detail)
    if hasattr(web_views, 'detail'):
        monkeypatch.setattr(web_views, 'detail', _detail)
    client = logged_in(app4)

    _setup_state(monkeypatch, writable=True)
    no_copy_body = client.get(f'/collection/item/{set_id}').get_data(as_text=True)
    assert _HINT_PREFIX not in no_copy_body

    copy_resp = client.get(f'/collection/item/{set_id}?copy=c1')
    assert copy_resp.status_code == 200
    copy_body = copy_resp.get_data(as_text=True)
    assert _HINT_PREFIX in copy_body
    assert 'data-setup3d-start' in copy_body
    assert 'name="action" value="setup3d"' in copy_body

    _setup_state(monkeypatch, writable=False)
    ro_body = client.get(f'/collection/item/{set_id}?copy=c1').get_data(as_text=True)
    assert _HINT_PREFIX in ro_body
    assert _READ_ONLY_SENTENCE in ro_body
    assert 'data-setup3d-start' not in ro_body

    _mapping_added(monkeypatch, coll, pair)
    with_ldraw_body = client.get(f'/collection/item/{set_id}?copy=c1').get_data(as_text=True)
    assert _HINT_PREFIX not in with_ldraw_body


def test_missing_tab_renders_catalogue_hint_and_hides_nothing_missing(app4, coll, pair, monkeypatch):
    db = coll.db
    set_id = coll.item('sets', '1000-1')
    coll.project(set_id)
    add_model(db, set_id, state='ready', fixture='model3d_ties')
    db.commit()
    _clear_ldraw(pair)

    monkeypatch.setattr(
        collection,
        'detail',
        lambda _db, item_id, copy_id=None: {
            'item_id': item_id,
            'item_type': 'S',
            'wish': False,
            'item_no': '1000-1',
            'name': 'Test Set',
            'selected': {'entity': 'copy', 'id': copy_id or 'c1', 'completeness': 'complete'},
            'consists': [],
        },
    )
    monkeypatch.setattr(models3d, 'placements', lambda _db, _model_id: [])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda _db, _model_id: [])

    client = logged_in(app4)

    _setup_state(monkeypatch, writable=True)
    body = client.get(f'/collection/item/{set_id}/3d?tab=missing&copy=c1').get_data(as_text=True)
    assert _HINT_PREFIX in body
    assert 'data-setup3d-start' in body
    assert 'name="action" value="setup3d"' in body
    assert 'Nothing missing' not in body

    _setup_state(monkeypatch, writable=False)
    ro_body = client.get(f'/collection/item/{set_id}/3d?tab=missing&copy=c1').get_data(as_text=True)
    assert _HINT_PREFIX in ro_body
    assert _READ_ONLY_SENTENCE in ro_body
    assert 'data-setup3d-start' not in ro_body
    assert 'Nothing missing' not in ro_body

    _mapping_added(monkeypatch, coll, pair)
    with_ldraw_body = client.get(f'/collection/item/{set_id}/3d?tab=missing&copy=c1').get_data(as_text=True)
    assert _HINT_PREFIX not in with_ldraw_body
    assert 'Nothing missing' in with_ldraw_body


def test_part_panel_renders_catalogue_hint(app4, coll, pair, monkeypatch):
    db = coll.db
    set_id = coll.item('sets', '1000-1')
    coll.project(set_id)
    model = add_model(db, set_id, state='ready', fixture='model3d_ties')
    db.commit()
    _clear_ldraw(pair)

    monkeypatch.setattr(
        model_views.model_instance,
        'instance',
        lambda *_a, **_kw: {
            'tied': False,
            'item_id': None,
            'name': '3001.dat',
            'ldraw_id': 'bwt-box',
            'colour_code': 4,
            'cause': 'no_mapping',
            'printed': False,
        },
    )

    client = logged_in(app4)
    url = f'/collection/item/{set_id}/3d/part?model={model["id"]}&inst=0'

    _setup_state(monkeypatch, writable=True)
    body = client.get(url).get_data(as_text=True)
    assert _HINT_PREFIX in body
    assert 'data-setup3d-start' in body
    assert 'name="action" value="setup3d"' in body

