"""Core tests for storing, reading, and listing 3D model still PNGs."""
from contextlib import closing
import io
from pathlib import Path

from PIL import Image, PngImagePlugin
import pytest

from brickwork.core import models3d
from brickwork.core.connect import connect
from brickwork.core.media import media_root
from brickwork.web import model_views
from tests.api2 import call, v2  # noqa: F401
from tests.app4 import app4, client, pair, world, coll  # noqa: F401
from tests.model3d_helpers import add_model
from tests.web_fixtures import logged_in


def _seed_item(db, name='model-still-set'):
    item_id = db.execute("SELECT coalesce(max(id), 999999999) + 1 FROM item WHERE id>=1000000000").fetchone()[0]
    db.execute(
        "INSERT INTO item(id,origin,kind,kind_source,name,born_provider,born_namespace,born_key,created_at,updated_at) "
        "VALUES(?,'local','set','bricklink',?,'bricklink','S',?,'a','a')",
        (item_id, name, f'{name}-{item_id}'),
    )
    return item_id


def _make_png(size=(1024, 1024), mode='RGBA', color=(10, 20, 30, 255), comment=None):
    img = Image.new(mode, size, color)
    info = PngImagePlugin.PngInfo()
    if comment is not None:
        info.add_text('Comment', comment)
    buf = io.BytesIO()
    img.save(buf, format='PNG', pnginfo=info)
    return buf.getvalue()


def _make_jpeg(size=(1024, 1024)):
    img = Image.new('RGB', size, (10, 20, 30))
    buf = io.BytesIO()
    img.save(buf, format='JPEG')
    return buf.getvalue()


def test_store_still_writes_reencoded_png_with_bw_key(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        body = _make_png(comment='browser-supplied')

        path = models3d.store_still(db, model['id'], body)

        assert isinstance(path, Path)
        assert path.is_absolute()
        assert path.is_file()
        assert path == Path(media_root(db)) / 'data' / 'models' / f"{model['id']}.still.png"
        assert models3d.still_path(db, model['id']) == path
        with Image.open(path) as saved:
            assert saved.size == (1024, 1024)
            assert saved.info.get('bw-key') == models3d.converted_digits(model)
            assert 'Comment' not in saved.info


def test_store_still_refuses_second_write_with_409(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        path = models3d.store_still(db, model['id'], _make_png(color=(1, 2, 3, 255)))
        before = path.read_bytes()

        with pytest.raises(models3d.StillRefused) as exc_info:
            models3d.store_still(db, model['id'], _make_png(color=(9, 8, 7, 255)))

        assert exc_info.value.status == 409
        assert path.read_bytes() == before


def test_stale_still_after_reconversion_can_be_replaced(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        models3d.store_still(db, model['id'], _make_png(color=(1, 2, 3, 255)))
        db.execute("UPDATE set_model SET converted_at='2026-12-05T12:34:56.000Z' WHERE id=?", (model['id'],))

        assert models3d.still_path(db, model['id']) is None

        new_path = models3d.store_still(db, model['id'], _make_png(color=(4, 5, 6, 255)))

        assert new_path.is_file()
        assert models3d.still_path(db, model['id']) == new_path
        with Image.open(new_path) as saved:
            assert saved.info.get('bw-key') == '20261205123456000'


@pytest.mark.parametrize(
    'bad_body',
    [
        _make_jpeg(),
        _make_png(size=(1023, 1024)),
        b'\x00' * (3 * 1024 * 1024 + 1),
    ],
)
def test_store_still_refuses_invalid_bodies_with_400(app4, pair, tmp_path, bad_body):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        expected_path = Path(media_root(db)) / 'data' / 'models' / f"{model['id']}.still.png"

        with pytest.raises(models3d.StillRefused) as exc_info:
            models3d.store_still(db, model['id'], bad_body)

        assert exc_info.value.status == 400
        assert not expected_path.exists()
        assert models3d.still_path(db, model['id']) is None


@pytest.mark.parametrize('state', ['pending', 'failed'])
def test_store_still_refuses_non_ready_model_with_404(app4, pair, tmp_path, state):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state=state, tmp_path=tmp_path)

        with pytest.raises(models3d.StillRefused) as exc_info:
            models3d.store_still(db, model['id'], _make_png())

        assert exc_info.value.status == 404
        assert models3d.still_path(db, model['id']) is None


def test_stills_returns_url_and_credit_and_skips_missing_or_stale(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_current = _seed_item(db, 'still-current')
        item_cc0 = _seed_item(db, 'still-cc0')
        item_no_lic = _seed_item(db, 'still-nolic')
        item_missing = _seed_item(db, 'still-missing')
        item_stale = _seed_item(db, 'still-stale')

        m_current = add_model(db, item_current, state='ready', author='Alice', licence='CC-BY-4.0', tmp_path=tmp_path)
        m_cc0 = add_model(db, item_cc0, state='ready', author='Bob', licence='CC0 1.0', tmp_path=tmp_path)
        m_no_lic = add_model(db, item_no_lic, state='ready', author='', licence=None, tmp_path=tmp_path)
        add_model(db, item_missing, state='ready', tmp_path=tmp_path)
        m_stale = add_model(db, item_stale, state='ready', tmp_path=tmp_path)

        models3d.store_still(db, m_current['id'], _make_png())
        models3d.store_still(db, m_cc0['id'], _make_png())
        models3d.store_still(db, m_no_lic['id'], _make_png())
        models3d.store_still(db, m_stale['id'], _make_png())
        db.execute("UPDATE set_model SET converted_at='2026-12-06T00:00:00.000Z' WHERE id=?", (m_stale['id'],))

        assert models3d.stills(db, []) == {}
        assert models3d.stills(db, [item_missing]) == {}
        assert models3d.stills(db, [item_stale]) == {}
        got = models3d.stills(db, [item_current, item_cc0, item_no_lic, item_missing, item_stale])
        assert set(got) == {item_current, item_cc0, item_no_lic}
        assert got[item_current] == {
            'url': f"/models/{m_current['id']}/still.png?v={models3d.converted_digits(m_current)}",
            'credit': '3D model by Alice, CC-BY-4.0, converted from the LDraw Official Model Repository; parts LDraw.org',
        }
        assert got[item_cc0] == {
            'url': f"/models/{m_cc0['id']}/still.png?v={models3d.converted_digits(m_cc0)}",
            'credit': '3D model by Bob, CC0, converted from the LDraw Official Model Repository; parts LDraw.org',
        }
        assert got[item_no_lic] == {
            'url': f"/models/{m_no_lic['id']}/still.png?v={models3d.converted_digits(m_no_lic)}",
            'credit': '3D model by Unknown, converted from the LDraw Official Model Repository; parts LDraw.org',
        }


def test_stills_queries_rows_once_for_multiple_items(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_a = _seed_item(db, 'still-batch-a')
        item_b = _seed_item(db, 'still-batch-b')
        model_a = add_model(db, item_a, state='ready', tmp_path=tmp_path)
        model_b = add_model(db, item_b, state='ready', tmp_path=tmp_path)
        models3d.store_still(db, model_a['id'], _make_png())
        models3d.store_still(db, model_b['id'], _make_png())

        queries = []
        db.set_trace_callback(queries.append)
        try:
            got = models3d.stills(db, [item_a, item_b])
        finally:
            db.set_trace_callback(None)

        assert set(got) == {item_a, item_b}
        row_queries = [sql for sql in queries if 'set_model' in sql]
        assert len(row_queries) == 1


def _auth_with_csrf(app, token='test-token'):
    auth_client = logged_in(app)
    with auth_client.session_transaction() as session:
        session['bw_add_csrf'] = token
    return auth_client


def test_post_and_get_still_route(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        expected_path = Path(media_root(db)) / 'data' / 'models' / f"{model['id']}.still.png"

    auth_client = _auth_with_csrf(app4)
    post_resp = auth_client.post(
        f"/models/{model['id']}/still",
        data=_make_png(),
        headers={'X-CSRF-Token': 'test-token'},
    )
    assert post_resp.status_code == 204
    assert expected_path.is_file()

    get_resp = auth_client.get(f"/models/{model['id']}/still.png")
    assert get_resp.status_code == 200
    assert get_resp.mimetype == 'image/png'
    assert get_resp.headers['ETag'] == f'"{models3d.converted_digits(model)}"'
    assert 'immutable' in get_resp.headers['Cache-Control']
    assert get_resp.data == expected_path.read_bytes()


def test_post_still_second_time_returns_409_and_keeps_bytes(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        expected_path = Path(media_root(db)) / 'data' / 'models' / f"{model['id']}.still.png"

    auth_client = _auth_with_csrf(app4)
    first = auth_client.post(
        f"/models/{model['id']}/still",
        data=_make_png(color=(1, 2, 3, 255)),
        headers={'X-CSRF-Token': 'test-token'},
    )
    assert first.status_code == 204
    before = expected_path.read_bytes()

    second = auth_client.post(
        f"/models/{model['id']}/still",
        data=_make_png(color=(9, 8, 7, 255)),
        headers={'X-CSRF-Token': 'test-token'},
    )
    assert second.status_code == 409
    assert expected_path.read_bytes() == before


def test_post_still_requires_valid_csrf_token(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        expected_path = Path(media_root(db)) / 'data' / 'models' / f"{model['id']}.still.png"

    auth_client = _auth_with_csrf(app4)
    assert auth_client.post(f"/models/{model['id']}/still", data=_make_png()).status_code == 400
    assert auth_client.post(
        f"/models/{model['id']}/still",
        data=_make_png(),
        headers={'X-CSRF-Token': 'wrong-token'},
    ).status_code == 400
    assert not expected_path.exists()


def test_post_still_unknown_or_pending_model_returns_404(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        pending = add_model(db, item_id, state='pending', tmp_path=tmp_path)
        models_dir = Path(media_root(db)) / 'data' / 'models'

    auth_client = _auth_with_csrf(app4)
    assert auth_client.post('/models/999999/still', data=_make_png(), headers={'X-CSRF-Token': 'test-token'}).status_code == 404
    assert auth_client.post(
        f"/models/{pending['id']}/still",
        data=_make_png(),
        headers={'X-CSRF-Token': 'test-token'},
    ).status_code == 404
    assert not (models_dir / f"{pending['id']}.still.png").exists()


@pytest.mark.parametrize(
    ('body', 'expected_status'),
    [
        (_make_jpeg(), 400),
        (_make_png(size=(1023, 1024)), 400),
        (b'\x00' * (4 * 1024 * 1024 + 1), 413),
    ],
)
def test_post_still_rejects_invalid_body_and_over_4mb(app4, pair, tmp_path, body, expected_status):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        expected_path = Path(media_root(db)) / 'data' / 'models' / f"{model['id']}.still.png"

    auth_client = _auth_with_csrf(app4)
    resp = auth_client.post(
        f"/models/{model['id']}/still",
        data=body,
        headers={'X-CSRF-Token': 'test-token'},
    )
    assert resp.status_code == expected_status
    assert not expected_path.exists()


def test_post_still_strips_comment_chunk(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        expected_path = Path(media_root(db)) / 'data' / 'models' / f"{model['id']}.still.png"

    auth_client = _auth_with_csrf(app4)
    resp = auth_client.post(
        f"/models/{model['id']}/still",
        data=_make_png(comment='browser-supplied'),
        headers={'X-CSRF-Token': 'test-token'},
    )
    assert resp.status_code == 204
    with Image.open(expected_path) as saved:
        assert 'Comment' not in saved.info
        assert saved.info.get('bw-key') == models3d.converted_digits(model)


def test_get_still_missing_returns_404_and_requires_login(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)

    assert logged_in(app4).get(f"/models/{model['id']}/still.png").status_code == 404
    assert app4.test_client().get(f"/models/{model['id']}/still.png").status_code in (302, 401)


def test_stale_still_route_returns_404_and_allows_repost(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)

    auth_client = _auth_with_csrf(app4)
    assert auth_client.post(
        f"/models/{model['id']}/still",
        data=_make_png(color=(1, 2, 3, 255)),
        headers={'X-CSRF-Token': 'test-token'},
    ).status_code == 204

    with closing(connect(pair)) as db, db:
        db.execute("UPDATE set_model SET converted_at='2026-12-05T12:34:56.000Z' WHERE id=?", (model['id'],))

    assert auth_client.get(f"/models/{model['id']}/still.png").status_code == 404
    assert auth_client.post(
        f"/models/{model['id']}/still",
        data=_make_png(color=(4, 5, 6, 255)),
        headers={'X-CSRF-Token': 'test-token'},
    ).status_code == 204


def test_set_models_carry_still_url(v2, coll, world, tmp_path):
    with_still = add_model(coll.db, world.keep, state='ready', position=0, tmp_path=tmp_path)
    without = add_model(coll.db, world.keep, state='ready', position=1, tmp_path=tmp_path)
    models3d.store_still(coll.db, with_still['id'], _make_png())
    coll.db.commit()

    response = call(v2, '/sets/by-number/1000-1/models')
    assert response.status_code == 200
    by_id = {m['id']: m for m in response.json['data']['models']}
    digits = models3d.converted_digits(with_still)
    assert by_id[with_still['id']]['still_url'] == f"/models/{with_still['id']}/still.png?v={digits}"
    assert by_id[without['id']]['still_url'] is None


def test_post_still_read_only_returns_403(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        expected_path = Path(media_root(db)) / 'data' / 'models' / f"{model['id']}.still.png"

    monkeypatch.setattr(model_views, 'read_only', lambda: True)
    auth_client = _auth_with_csrf(app4)
    resp = auth_client.post(
        f"/models/{model['id']}/still",
        data=_make_png(),
        headers={'X-CSRF-Token': 'test-token'},
    )
    assert resp.status_code == 403
    assert not expected_path.exists()
