"""Browser route tests for serving a set's 3D model `.glb` file."""
from contextlib import closing
from pathlib import Path

import pytest

from brickwork.core.connect import connect
from brickwork.core.media import media_root
from tests.app4 import app4, client, pair, world, coll  # noqa: F401
from tests.model3d_helpers import add_model
from tests.web_fixtures import logged_in


def _seed_item(db, name='model3d-route-set'):
    item_id = db.execute("SELECT coalesce(max(id), 999999999) + 1 FROM item WHERE id>=1000000000").fetchone()[0]
    db.execute(
        "INSERT INTO item(id,origin,kind,kind_source,name,born_provider,born_namespace,born_key,created_at,updated_at) "
        "VALUES(?,'local','set','bricklink',?,'bricklink','S',?,'a','a')",
        (item_id, name, f'{name}-{item_id}'),
    )
    return item_id


def test_ready_model_serves_glb_with_cache_and_etag_headers(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        glb_bytes = (Path(media_root(db)) / model['glb_path']).read_bytes()

    auth_client = logged_in(app4)
    response = auth_client.get(f'/models/{model["id"]}.glb')

    assert response.status_code == 200
    assert response.data == glb_bytes
    assert response.headers['Content-Type'] == 'model/gltf-binary'
    assert response.headers['Cache-Control'] == 'private, max-age=31536000, immutable'
    digits = ''.join(ch for ch in str(model['converted_at']) if ch.isdigit())
    assert digits
    assert response.headers['ETag'] == f'"{digits}"'
    assert 'Accept-Encoding' in response.headers['Vary']
    assert 'Content-Encoding' not in response.headers


def test_ready_model_serves_gzip_only_when_accepted(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        target = Path(media_root(db)) / model['glb_path']
        glb_bytes = target.read_bytes()
        gz_path = target.with_name(target.name + '.gz')
        gz_bytes = gz_path.read_bytes()

    auth_client = logged_in(app4)

    plain = auth_client.get(f'/models/{model["id"]}.glb')
    assert plain.status_code == 200
    assert plain.data == glb_bytes
    assert 'Content-Encoding' not in plain.headers
    assert 'Accept-Encoding' in plain.headers['Vary']

    gzipped = auth_client.get(f'/models/{model["id"]}.glb', headers={'Accept-Encoding': 'gzip'})
    assert gzipped.status_code == 200
    assert gzipped.data == gz_bytes
    assert gzipped.headers['Content-Encoding'] == 'gzip'
    assert gzipped.headers['Content-Type'] == 'model/gltf-binary'
    assert 'Accept-Encoding' in gzipped.headers['Vary']

    gz_path.unlink()
    fallback = auth_client.get(f'/models/{model["id"]}.glb', headers={'Accept-Encoding': 'gzip'})
    assert fallback.status_code == 200
    assert fallback.data == glb_bytes
    assert 'Content-Encoding' not in fallback.headers


def test_ready_model_rejects_gzip_when_q_is_zero(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        target = Path(media_root(db)) / model['glb_path']
        glb_bytes = target.read_bytes()
        assert target.with_name(target.name + '.gz').is_file()

    auth_client = logged_in(app4)
    response = auth_client.get(f'/models/{model["id"]}.glb', headers={'Accept-Encoding': 'gzip;q=0'})

    assert response.status_code == 200
    assert response.data == glb_bytes
    assert 'Content-Encoding' not in response.headers


def test_symlink_gz_outside_media_root_falls_back_to_glb(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        root = Path(media_root(db)).resolve()
        target = root / model['glb_path']
        glb_bytes = target.read_bytes()
        gz = target.with_name(target.name + '.gz')
        outside = root.parent / f'outside-{model["id"]}.glb.gz'
        outside.write_bytes(b'secret-gz')
        assert not outside.resolve().is_relative_to(root)
        gz.unlink()
        gz.symlink_to(outside)

    try:
        auth_client = logged_in(app4)
        response = auth_client.get(f'/models/{model["id"]}.glb', headers={'Accept-Encoding': 'gzip'})

        assert response.status_code == 200
        assert response.data == glb_bytes
        assert 'Content-Encoding' not in response.headers
    finally:
        outside.unlink(missing_ok=True)


@pytest.mark.parametrize('state', ['pending', 'found', 'failed', 'none'])
def test_non_ready_models_return_404(app4, pair, tmp_path, state):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state=state, tmp_path=tmp_path)

    auth_client = logged_in(app4)
    assert auth_client.get(f'/models/{model["id"]}.glb').status_code == 404


def test_traversal_glb_path_outside_media_root_returns_404(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)
        root = Path(media_root(db)).resolve()
        outside = root.parent / f'outside-{model["id"]}.glb'
        outside.write_bytes(b'secret')
        db.execute('PRAGMA ignore_check_constraints=ON')
        db.execute('UPDATE set_model SET glb_path=? WHERE id=?', (f'data/models/../../../{outside.name}', model['id']))
        db.execute('PRAGMA ignore_check_constraints=OFF')

    try:
        auth_client = logged_in(app4)
        assert auth_client.get(f'/models/{model["id"]}.glb').status_code == 404
    finally:
        outside.unlink(missing_ok=True)


def test_unknown_model_id_returns_404(app4, pair):
    auth_client = logged_in(app4)
    assert auth_client.get('/models/999999999.glb').status_code == 404


def test_overflow_model_id_returns_404(app4, pair):
    auth_client = logged_in(app4)
    assert auth_client.get('/models/99999999999999999999.glb').status_code == 404


def test_model_route_requires_login(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)

    assert app4.test_client().get(f'/models/{model["id"]}.glb').status_code in (302, 401)
