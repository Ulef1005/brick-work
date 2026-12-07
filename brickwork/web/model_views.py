"""3D model file view (#1101 slice 1: the 3D model file of a set, fetched by the set page's viewer)."""
from pathlib import Path

from flask import abort, request, send_file
from flask_login import login_required

from ..core import models3d
from ..core.media import media_root
from .sync_common import _db
from .views import web_page


@web_page.get('/models/<int:model_id>.glb')
@login_required
def bw_model_file(model_id):
    """Serve a ready set's 3D model `.glb` (or its pre-compressed `.glb.gz` when gzip is accepted)."""
    if model_id > 2**63 - 1:
        abort(404)

    with _db() as db:
        row = models3d.get(db, model_id)
        if row is None or row['state'] != 'ready' or not row['glb_path']:
            abort(404)
        root = Path(media_root(db)).resolve()

    target = (root / row['glb_path']).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        abort(404)

    gz = target.with_name(target.name + '.gz').resolve()
    use_gzip = request.accept_encodings.quality('gzip') > 0 and gz.is_relative_to(root) and gz.is_file()
    serve_path = gz if use_gzip else target

    response = send_file(serve_path, mimetype='model/gltf-binary', conditional=False)
    if use_gzip:
        response.headers['Content-Encoding'] = 'gzip'
    else:
        response.headers.pop('Content-Encoding', None)
    response.vary.add('Accept-Encoding')

    digits = ''.join(ch for ch in str(row['converted_at'] or '') if ch.isdigit())
    response.set_etag(digits)
    response.headers['Cache-Control'] = 'private, max-age=31536000, immutable'
    return response
