"""3D model file view (#1101 slice 1: the 3D model file of a set, fetched by the set page's viewer)."""
from datetime import datetime
from pathlib import Path

from flask import abort, jsonify, request, send_file, url_for
from flask_login import login_required

from ..core import endcard, models3d
from ..core.media import media_root
from .sync_common import _db
from .views import web_page

_LICENCE_URLS = {
    'CC BY 2.0': 'https://creativecommons.org/licenses/by/2.0/',
    'CC BY 4.0': 'https://creativecommons.org/licenses/by/4.0/',
}
_CC0_URL = 'https://creativecommons.org/publicdomain/zero/1.0/'
_FLAG_LABELS = (
    ('alternate', 'Alternate build'),
    ('missing_parts', 'Model has missing parts'),
)
_MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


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

    digits = _converted_digits(row)
    response.set_etag(digits)
    response.headers['Cache-Control'] = 'private, max-age=31536000, immutable'
    return response


@web_page.get('/models/copy-state/<copy_id>')
@login_required
def bw_model_copy_state(copy_id):
    """Return a copy's missing/damaged state mapped onto a ready 3D model's instances."""
    raw_model = request.args.get('model')
    try:
        model_id = int(str(raw_model).strip())
    except (TypeError, ValueError):
        abort(404)
    if model_id <= 0 or model_id > 2**63 - 1:
        abort(404)

    with _db() as db:
        row = models3d.get(db, model_id)
        if row is None or row['state'] != 'ready':
            abort(404)
        copy_row = db.execute('SELECT archived_at FROM copy WHERE id = ?', (copy_id,)).fetchone()
        if copy_row is None or copy_row[0] is not None:
            abort(404)
        state = models3d.copy_state(db, copy_id, model_id)

    if state is None:
        abort(404)
    response = jsonify(state)
    response.headers['Cache-Control'] = 'no-store'
    return response


def _converted_digits(row):
    stamp = '' if row['converted_at'] is None else str(row['converted_at'])
    return ''.join(ch for ch in stamp if ch.isdigit())


def _display_url(row):
    if row['state'] != 'ready':
        return None
    return f"/models/{row['id']}.glb?v={_converted_digits(row)}"


def _detail_attr(detail, name, default=None):
    if isinstance(detail, dict):
        return detail.get(name, default)
    return getattr(detail, name, default)


def _format_flags(raw_flags):
    flags_set = set(raw_flags or ())
    labels = [label for key, label in _FLAG_LABELS if key in flags_set]
    if 'patterns' in flags_set or 'stickers' in flags_set:
        labels.append('Patterns or stickers missing')
    return labels


def _format_converted_date(value):
    if not value:
        return None
    text = str(value).strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        if len(text) < 10:
            return None
        try:
            dt = datetime.strptime(text[:10], '%Y-%m-%d')
        except ValueError:
            return None
    return f'{dt.day} {_MONTHS[dt.month - 1]} {dt.year}'


def _pick_ready_model(db, item_id, ready_rows, raw_model):
    if raw_model is not None:
        try:
            requested_id = int(str(raw_model).strip())
        except (TypeError, ValueError):
            requested_id = None
        if requested_id is not None and 0 < requested_id <= 2**63 - 1:
            match = next((row for row in ready_rows if row['id'] == requested_id), None)
            if match is not None:
                return match
    main_row = models3d.main(db, item_id)
    return main_row if main_row is not None else ready_rows[0]


def _model_placements_map(db, model_id):
    raw = models3d.placements(db, model_id)
    if not raw:
        return {}
    by_part = {}
    for pos, entry in enumerate(raw):
        if not entry or len(entry) < 2 or entry[0] is None:
            continue
        by_part.setdefault((entry[0], entry[1]), []).append(pos)
    return by_part


def _format_credit(author, licence, converted_date):
    parts = [f"Model: {author or 'Unknown'}"]
    if licence:
        parts.append(licence)
    parts.append('LDraw Official Model Repository')
    if converted_date:
        parts.append(f'converted {converted_date}')
    parts.append('parts: LDraw.org')
    return ' · '.join(parts)


def set_page_model(detail, args):
    """Return the template dict for a set page's 3D model hero, or `None` when none applies."""
    if not detail or _detail_attr(detail, 'item_type') != 'S' or _detail_attr(detail, 'wish'):
        return None
    item_id = _detail_attr(detail, 'item_id')
    if item_id is None:
        return None

    raw_copy = args.get('copy') if args else None
    copy = str(raw_copy) if raw_copy else None
    # The state is that of the copy the page shows, not of whatever the address names.
    selected = _detail_attr(detail, 'selected')
    shown = None
    completeness = None
    if selected is not None and _detail_attr(selected, 'entity') == 'copy':
        if _detail_attr(selected, 'id') is not None:
            shown = str(_detail_attr(selected, 'id'))
        completeness = _detail_attr(selected, 'completeness')

    with _db() as db:
        rows = models3d.for_item(db, item_id)
        ready_rows = [row for row in rows if row['state'] == 'ready']
        if not ready_rows:
            if any(row['state'] == 'pending' for row in rows):
                return {'state': 'pending', 'url': None}
            if any(row['state'] == 'none' for row in rows):
                return {'state': 'none', 'url': None}
            return None
        chosen = _pick_ready_model(db, item_id, ready_rows, args.get('model') if args else None)
        triangles = chosen.get('triangles')
        under_cap = triangles is None or triangles <= models3d.HERO_MAX_TRIANGLES
        url = _display_url(chosen) if under_cap else None
        state_url = url_for('web.bw_model_copy_state', copy_id=shown, model=chosen['id']) if url and shown else None
        instances = _model_placements_map(db, chosen['id']) if state_url else {}

    author = chosen.get('author')
    licence = chosen.get('licence')
    licence_url = _LICENCE_URLS.get(licence)
    if licence and 'CC0' in licence:                # omr.read_header keeps a CC0 header line as written
        licence, licence_url = 'CC0', _CC0_URL
    converted_date = _format_converted_date(chosen.get('converted_at'))
    progress = _detail_attr(detail, 'progress')
    figure_progress = _detail_attr(detail, 'figure_progress')
    consists = _detail_attr(detail, 'consists') or []

    return {
        'state': 'ready',
        'id': chosen['id'],
        'title': chosen.get('title'),
        'url': url,
        'state_url': state_url,
        'instances': instances,
        'triangles': triangles if url else None,
        'author': author,
        'licence': licence,
        'licence_url': licence_url,
        'omr_url': chosen.get('omr_url'),
        'converted_date': converted_date,
        'flags': _format_flags(chosen.get('flags')),
        'copy': copy,
        'card': {
            'name': _detail_attr(detail, 'name') or _detail_attr(detail, 'item_no'),
            'count': endcard.count_text(progress, figure_progress, consists, completeness),
            'credit': _format_credit(author, licence, converted_date),
            'set_number': _detail_attr(detail, 'item_no'),
        },
        'models': [
            {
                'id': row['id'],
                'title': row.get('title'),
            }
            for row in ready_rows
        ],
    }
