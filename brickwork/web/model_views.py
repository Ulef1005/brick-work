"""3D model file view (#1101 slice 1: the 3D model file of a set, fetched by the set page's viewer)."""
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import quote

from flask import abort, current_app, flash, get_flashed_messages, jsonify, redirect, request, send_file, url_for
from flask_login import login_required
from werkzeug.routing import BuildError

from ..api import read_only
from ..core import build_scout, custom_items, drainer, endcard, errors, model_convert, model_fetch, model_instance, models3d, omr_source, own_models, pipeline, share_card, omr_list, site_builds, undo, workbench
from ..core.errors import StaleMatch
from ..core.media import media_root
from ..core.model_instance import _detail_attr, _shown_copy
from ..core.transaction import transaction
from ..store4 import ldraw
from . import catalogue_jobs, models_setup
from .admin_ops import open_collection, store4_paths
from .sync_common import _db, _guard
from .views import bw_add_csrf, bw_add_token, from_add, public, render_no_store, web_page

_LICENCE_URLS = {
    'CC BY 2.0': 'https://creativecommons.org/licenses/by/2.0/',
    'CC BY 4.0': 'https://creativecommons.org/licenses/by/4.0/',
}
_CC0_URL = 'https://creativecommons.org/publicdomain/zero/1.0/'
_FLAG_LABELS = (
    ('alternate', 'Alternate model'),
    ('missing_parts', 'Model has missing parts'),
)
_MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
_FULL_VIEW_TABS = (
    ('model', 'Model'),
    ('missing', 'Missing parts'),
    ('steps', 'Building instructions'),
)


def _is_read_only():
    try:
        return bool(read_only() if callable(read_only) else read_only)
    except RuntimeError:
        return False


@web_page.get('/models/<int:model_id>.glb')
@login_required
def bw_model_file(model_id):
    """Serve a ready set's 3D model `.glb` (or its pre-compressed `.glb.gz` when gzip is accepted)."""
    if model_id > 2**63 - 1:
        abort(404)

    with _db() as db:
        row = models3d.get(db, model_id, include_own=True)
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


@web_page.post('/models/<int:model_id>/still')
@login_required
def bw_model_still_save(model_id):
    """Store a client-rendered 1024x1024 PNG still for a ready 3D model."""
    if model_id > 2**63 - 1:
        abort(404)
    if _is_read_only():
        abort(403)
    bw_add_csrf({'csrf_token': request.headers.get('X-CSRF-Token', '')})
    if request.content_length is not None and request.content_length > models3d._STILL_MAX_BYTES:
        abort(400, 'still exceeds 3 MB limit')
    body = request.get_data(cache=False)
    try:
        with _db() as db:
            models3d.store_still(db, model_id, body, version=request.args.get('v'))
    except models3d.StillRefused as err:
        abort(err.status, err.message)
    return ('', 204)


@web_page.get('/models/<int:model_id>/still.png')
@login_required
def bw_model_still(model_id):
    """Serve a ready set's 3D model still PNG."""
    if model_id > 2**63 - 1:
        abort(404)

    with _db() as db:
        path = models3d.still_path(db, model_id)
        if path is None:
            abort(404)
        row = models3d.get(db, model_id)
        if row is None:
            abort(404)
        digits = models3d.converted_digits(row)

    response = send_file(path, mimetype='image/png', conditional=False)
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
        row = models3d.get(db, model_id, include_own=True)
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


@web_page.get('/models/buildable/<int:item_id>')
@login_required
def bw_model_buildable_state(item_id):
    """A ready model's state against all loose stock, for the 3D viewer (#1486): the buildable read."""
    raw_model = request.args.get('model')
    try:
        model_id = int(str(raw_model).strip())
    except (TypeError, ValueError):
        abort(404)
    if model_id <= 0 or model_id > 2**63 - 1:
        abort(404)

    with _db() as db:
        row = models3d.get(db, model_id, include_own=True)
        if row is None or row['state'] != 'ready' or row['item_id'] != item_id:
            abort(404)
        state = models3d.buildable(db, model_id)

    if state is None:
        abort(404)
    response = jsonify(state)
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.get('/models/copies/<copy_id>/share-card')
@login_required
def bw_copy_share_card(copy_id):
    """The copy's share card for the Share picture button (#1675): the API v2 card on the web session."""
    from ..api2.serializers import clean
    from ..core.secrets import secret_values

    with _db() as db:
        copy_row = db.execute('SELECT archived_at FROM copy WHERE id = ?', (copy_id,)).fetchone()
        if copy_row is None or copy_row[0] is not None:
            abort(404)
        card = share_card.for_copy(db, copy_id)

    if card is None:
        abort(404)
    response = jsonify(clean(dict(data=card), secret_values()))
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.get('/models/sets/<no>/share-card')
@login_required
def bw_set_share_card(no):
    """The set's buildability share card for Share picture on the set page (#1675): the API v2 card on the web session."""
    from ..api2.items import DEFAULT_PROVIDER, resolve, snapshot
    from ..api2.serializers import clean
    from ..core import errors
    from ..core.secrets import secret_values

    with _db() as db:
        with snapshot(db):
            try:
                set_item = resolve(db, DEFAULT_PROVIDER, 'set', no, None).get_json()['data']
            except errors.NotFound:
                abort(404)
            card = share_card.for_buildable(db, set_item['id'], request.args.get('model', type=int))

    if card is None:
        abort(404)
    response = jsonify(clean(dict(data=card), secret_values()))
    response.headers['Cache-Control'] = 'no-store'
    return response


def _converted_digits(row):
    stamp = '' if row['converted_at'] is None else str(row['converted_at'])
    return ''.join(ch for ch in stamp if ch.isdigit())


def _display_url(row):
    if row['state'] != 'ready':
        return None
    return f"/models/{row['id']}.glb?v={_converted_digits(row)}"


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


_UNPLACED_WORDS = {'other': 'The model uses another part', 'figure': 'The figure is not in the model'}


def _gap_row(line, kind='missing'):
    row = {key: line.get(key) for key in ('item_id', 'color_id', 'name', 'number_text', 'color_name', 'rgb', 'ink', 'image', 'missing', 'damaged', 'quantity')}
    row['kind'] = kind
    return row


def _placements_and_causes(db, model_id):
    placements_map = _model_placements_map(db, model_id)
    unplaced_causes = {}
    for item_id, color_id, cause in (models3d.unplaced_lines(db, model_id) or ()):
        unplaced_causes[(item_id, color_id)] = cause
    return placements_map, unplaced_causes


def _append_gap_entry(placements_map, unplaced_causes, gap_lines, unplaced, row_data, key, raw_key=None):
    positions = sorted(int(pos) for pos in placements_map.get(key, ()))
    if positions:
        gap_lines.append(dict(row_data, positions=positions))
        return positions
    cause = unplaced_causes.get(key)
    if cause is None and raw_key is not None and key != raw_key:
        cause = unplaced_causes.get(raw_key)
    unplaced.append(dict(row_data, cause=_UNPLACED_WORDS.get(cause)))
    return ()


def _colour_names(db):
    return {r[0]: r[1] for r in db.execute('SELECT id, name FROM main.color')}


def _colour_name(db, color_id):
    if color_id is None:
        return ''
    row = db.execute('SELECT name FROM main.color WHERE id=?', (color_id,)).fetchone()
    return row[0] if row and row[0] else ''


def _stand_in_offer(db, copy_part_id, room, colours=None, copy_id=None, model_id=None):
    alts = workbench.alternatives(db, copy_part_id)
    if not alts:
        return []
    colours = colours if colours is not None else _colour_names(db)
    item_ids = tuple({alt['item_id'] for alt in alts})
    ip = ','.join('?' for _ in item_ids)
    items = {r[0]: r[1] or '' for r in db.execute(f'SELECT id, name FROM main.item WHERE id IN ({ip})', item_ids)}
    storage_ids = tuple({alt['storage_id'] for alt in alts if alt['storage_id'] is not None})
    storages = {}
    if storage_ids:
        sp = ','.join('?' for _ in storage_ids)
        storages = {r[0]: r[1] for r in db.execute(f'SELECT id, name FROM main.storage WHERE id IN ({sp})', storage_ids)}
    offer = []
    for alt in alts:
        count = 1 if min(alt['have'], room) >= 1 else 0        # the Take button takes one piece, so the preview shows one
        if count < 1:
            continue
        storage_id = alt['storage_id']
        place = storages.get(storage_id) if storage_id is not None else None
        positions = []
        if copy_id is not None and model_id is not None:
            positions = models3d.stand_in_preview(db, copy_id, model_id, copy_part_id, alt['item_id'], alt['color_id'], count)
        offer.append({
            'stock_id': alt['stock_id'],
            'name': items.get(alt['item_id'], ''),
            'colour': colours.get(alt['color_id'], ''),
            'have': alt['have'],
            'place': place or 'no storage place',
            'item_id': alt['item_id'],
            'color_id': alt['color_id'],
            'preview': {
                'count': count,
                'positions': positions,
                'rgb': models3d._stand_in_rgbs(db, {alt['color_id']}).get(alt['color_id']),
            },
        })
    return offer


def _stand_rows(stands, colours):
    return [
        {'id': s['id'], 'item_id': s['item_id'], 'color_id': s['color_id'], 'quantity': s['quantity'], 'colour': colours.get(s['color_id'], '')}
        for s in stands
    ]


def _model_amounts(consists, model_gaps):
    """`{index in consists: gap}`: each gap of the model's own list goes to one line, the first with something missing if there is one."""
    gaps, figure_gaps = model_gaps
    wanted = {**gaps, **{(fig_id, None): gap for fig_id, gap in figure_gaps.items()}}
    found = {}
    for index, line in enumerate(consists):
        if line.get('spare'):
            continue
        key = (line.get('item_id'), None if line.get('minifig_no') else line.get('color_id'))
        lacks = bool(models3d.gap_count(line) or line.get('missing'))
        if key in wanted and (key not in found or (lacks and not found[key][1])):
            found[key] = (index, lacks)
    return {index: wanted[key] for key, (index, _lacks) in found.items()}


def _listed_line(line, index, amounts):
    """The line as the list shows it: the copy's own numbers, or those of the shown model's gaps when `amounts` is given."""
    if amounts is None:
        return line
    gap = amounts.get(index)
    if not gap:
        return dict(line, missing=0)
    return dict(line, missing=gap.get('missing'), quantity=gap.get('quantity'))


def _copy_missing_data(db, chosen, item_id, detail, *, kept=None):
    """`(_missing_parts_data, wanted list url, pieces not matched)` of the shown copy. An alternate model lists its own gaps, has a url when
    one is missing, and names its pieces that were not matched (`models3d.not_matched_of`); for the set's own model both are `None`."""
    copy_id = _shown_copy(detail)[0]
    model_gaps = unmatched = url = None
    if copy_id is not None and 'alternate' in (chosen.get('flags') or ()):
        unmatched = models3d.not_matched_of(db, chosen['id'])
        model_gaps = models3d.alternate_copy_gaps(db, chosen['id'], copy_id)
        if model_gaps is None and unmatched is not None:
            model_gaps = {}, {}      # no piece was matched: the list of pieces not matched is the answer, not the set's gaps
    if model_gaps and any(model_gaps):
        url = f"/workbench/build-scout/{item_id}/missing.xml?model={chosen['id']}&copy={quote(str(copy_id))}"
    return _missing_parts_data(db, chosen['id'], detail, model_gaps=model_gaps, kept=kept), url, unmatched


def _missing_parts_data(db, model_id, detail, *, model_gaps=None, kept=None):
    from ..core import stand_ins

    placements_map, unplaced_causes = _placements_and_causes(db, model_id)
    copy_id = _shown_copy(detail)[0]
    stand_ins_by_line = stand_ins.for_copy(db, copy_id) if copy_id is not None else {}
    colours = _colour_names(db)

    missing_lines = []
    damaged_lines = []
    stand_in_lines = []
    unplaced = []
    missing_positions = set()
    damaged_positions = set()

    consists = detail.get('consists') or ()
    amounts = _model_amounts(consists, model_gaps) if model_gaps is not None else None
    for index, line in enumerate(consists):
        if line.get('spare'):
            continue
        item_id = line.get('item_id')
        color_id = line.get('color_id')
        is_figure = bool(line.get('minifig_no'))
        key = (item_id, None if is_figure else color_id)
        copy_part_id = None if is_figure else line.get('id')
        stands = stand_ins_by_line.get(copy_part_id, []) if copy_part_id is not None else []
        missing = models3d.gap_count(line) or line.get('missing')      # a lent piece is a gap too; no gap keeps an unrecorded count None
        line = dict(line, missing=missing)
        listed = _listed_line(line, index, amounts)
        amount = listed['missing']
        if amount and amount > 0:
            row = _gap_row(listed, 'missing')
            row['copy_part_id'] = copy_part_id
            row['stand_in_count'] = stand_ins.covered(amount, stands)
            row['offer'] = None
            row['offer_note'] = ''
            if copy_part_id is not None:
                row['stands'] = _stand_rows(stands, colours)
                row['held'] = sum(s['quantity'] for s in stands)
                row['room'] = (missing or amount) - row['held']      # a stand-in fills the copy's gap, not only the model's
                row['offer_url'] = (
                    _full_view_url(detail.get('item_id'), model_id, copy_id, tab='missing', stand_in=copy_part_id, **(kept or {}))
                    if copy_id is not None and not _is_read_only()
                    else None
                )
            positions = _append_gap_entry(
                placements_map, unplaced_causes, missing_lines, unplaced, row, key, (item_id, color_id),
            )
            missing_positions.update(positions)
        if missing is not None and stand_ins.surplus(missing, stands) > 0:      # an unrecorded missing count is not 'no longer needed'
            row = _gap_row(line, 'missing')
            row['copy_part_id'] = copy_part_id
            row['stands'] = _stand_rows(stands, colours)           # a stand-in no longer needed can be given back from its group
            row['held'] = sum(s['quantity'] for s in stands)
            stand_in_lines.append(row)
        damaged = line.get('damaged')
        if damaged and damaged > 0:
            positions = _append_gap_entry(
                placements_map, unplaced_causes, damaged_lines, unplaced, _gap_row(line, 'damaged'), key, (item_id, color_id),
            )
            damaged_positions.update(positions)

    return missing_lines, damaged_lines, unplaced, json.dumps(sorted(missing_positions)), json.dumps(sorted(damaged_positions)), stand_in_lines


def _build_gap_data(db, model_id, item_id, buildable, *, detail=None):
    from ..core import collection

    gaps, figure_gaps = models3d.stock_gaps(db, model_id) or ({}, {})      # an alternate's own part list (#1584), else the set's
    placements_map, unplaced_causes = _placements_and_causes(db, model_id)
    if detail is None:
        try:
            detail = collection.detail(db, item_id)
        except ValueError:
            detail = {}
    consists_by_key = {}
    for line in detail.get('consists') or ():
        key = (line.get('item_id'), line.get('color_id'))
        if key not in consists_by_key or not line.get('spare'):
            consists_by_key[key] = line

    def _line_info(part_id, color_id):
        info = consists_by_key.get((part_id, color_id))
        if info is not None:
            return info
        try:
            return collection.detail(db, part_id, colour=color_id)
        except ValueError:
            return {}

    gap_lines = []
    unplaced = []
    entries = list(gaps.items()) + [((fig_id, None), gap) for fig_id, gap in figure_gaps.items()]
    for (part_id, color_id), gap in entries:
        if not gap or not gap.get('missing') or gap['missing'] <= 0:
            continue
        row = _gap_row({
            **_line_info(part_id, color_id),
            'item_id': part_id,
            'color_id': color_id,
            'missing': gap['missing'],
            'quantity': gap.get('quantity'),
        })
        _append_gap_entry(placements_map, unplaced_causes, gap_lines, unplaced, row, (part_id, color_id))

    return gap_lines, unplaced, json.dumps(sorted(int(pos) for pos in (buildable.get('missing') or ())))


def _items_with_own_photo(db, item_ids):
    """The ids among `item_ids` that have an own photo which is not archived and whose copy or stock row, if any, is not archived (one query)."""
    found = db.execute(
        'SELECT DISTINCT p.item_id FROM main.photo p LEFT JOIN main.copy c ON c.id = p.copy_id LEFT JOIN main.stock s ON s.id = p.stock_id '
        'WHERE p.archived_at IS NULL AND c.archived_at IS NULL AND s.archived_at IS NULL AND p.item_id IN (SELECT value FROM json_each(?))',
        (json.dumps(list(item_ids)),),
    )
    return {row[0] for row in found}


def attach_stills(db, rows, *, skip_photographed=True):
    """Set `row['still']` for each set row (item_type 'S') without a catalogue picture (`image`, the catalogue's only); one `models3d.stills` call for the page.

    `skip_photographed` is for list rows, which also get no still when the set has an own photo. The detail row passes False: its page shows
    one copy and its template prefers that copy's photos."""
    bare = [row for row in rows if row.get('item_type') == 'S' and not row.get('image') and not row.get('still')]
    if bare and skip_photographed:
        photographed = _items_with_own_photo(db, [row['item_id'] for row in bare])
        bare = [row for row in bare if row['item_id'] not in photographed]
    if bare:
        found = models3d.stills(db, [row['item_id'] for row in bare])
        for row in bare:
            row['still'] = found.get(row['item_id'])
    return rows


def _format_credit(author, licence, converted_date, *, own=False):
    parts = [f"Model: {author or ('builder not stated' if own else 'Unknown')}"]
    if licence:
        parts.append(licence)
    if not own:
        parts.append('LDraw Official Model Repository')
    if converted_date:
        parts.append(f'converted {converted_date}')
    parts.append('parts: LDraw.org')
    return ' · '.join(parts)


def _credit_fields(chosen, set_number):
    author = chosen.get('author')
    licence = chosen.get('licence')
    licence_url = _LICENCE_URLS.get(licence)
    own = chosen.get('origin') == 'own'
    link = chosen.get('link') if own else None
    if not own and licence and 'CC0' in licence:    # omr.read_header keeps a CC0 header line as written
        licence, licence_url = 'CC0', _CC0_URL
    return {
        'own': own,
        'link': link,
        'link_text': models3d.link_host(link) if link else None,
        'author': author,
        'licence': licence,
        'licence_url': licence_url,
        # The credit links to the repository's page of the set; `omr_url` is the model file itself, which a phone downloads.
        'omr_page': f'https://library.ldraw.org/omr/set/{quote(str(set_number))}' if chosen.get('omr_url') and set_number else None,
        'converted_date': _format_converted_date(chosen.get('converted_at')),
        'flags': _format_flags(chosen.get('flags')),
    }


def _full_view_url(item_id, model_id, copy, **extra):
    try:
        return url_for('web.bw_model_full_view', item_id=item_id, model=model_id, **({'copy': copy} if copy else {}), **extra)
    except (BuildError, RuntimeError):
        return None


def _other_model_view(entry, item_id, copy, set_number, *, kept=None):
    line, notes = models3d.other_model_text(entry)
    return {
        'id': entry['model_id'],
        'title': entry.get('title'),
        'url': _full_view_url(item_id, entry['model_id'], copy, **(kept or {})),
        'line': line,
        'notes': notes,
        **_credit_fields(entry, set_number),
    }


def setup3d_state(paths):
    """What the set page says about setting up 3D models: None when nothing is missing, else what is missing and the setup job's state."""
    need = models_setup.missing(paths)
    job = catalogue_jobs.read(paths)
    job = job if job and job.get('kind') == 'setup3d' else None
    state = job.get('state') if job else None
    if state == 'interrupted':
        state = 'failed'                                   # a killed job is a failed one: its step is named and the button comes back
    if not need and state not in ('running', 'failed'):
        return None
    steps = (job or {}).get('steps') or []
    index = (job or {}).get('step')
    step_name = steps[index] if isinstance(index, int) and 0 <= index < len(steps) else None
    step = step_name if state == 'running' else None
    failed_step = step_name if state == 'failed' else None
    ro = _is_read_only()
    try:
        can_start = models_setup.show(paths) or (state == 'failed' and models_setup.can_fetch())
        fetching_off = omr_source.adapter() is None and not ro
    except RuntimeError:
        can_start, fetching_off = False, False
    sizes = []
    if 'catalogue' in need:
        sizes.append(f'the Rebrickable files ({models_setup.SIZE_CATALOGUE})')
    if 'library' in need:
        sizes.append(f'the parts library ({models_setup.SIZE_LIBRARY})')
    return {
        'missing': need,
        'can_start': can_start,
        'running': state == 'running',
        'step': step,
        'failed': state == 'failed',
        'failed_step': failed_step,
        'read_only': ro,
        'fetching_off': fetching_off,
        'sizes': sizes,
    }


def _sections_sentence(sections):
    """Return the set page's summary sentence for incomplete sections, or `None`."""
    if not sections:
        return None
    incomplete = [s for s in sections if s.get('status') in ('missing', 'damaged')]
    if not incomplete:
        return None
    incomplete.sort(key=lambda s: -(s.get('missing') or 0))
    text = ' '.join(f"{s['label']}." for s in incomplete[:3])
    if len(incomplete) > 3:
        text += f' And {len(incomplete) - 3} more incomplete.'
    return text


def _stuck_summary(steps_result):
    """How far a copy can build, from the raw steps: `None` when nothing is stuck, else the numbers and the sentence."""
    if not steps_result:
        return None
    first_stuck_step = steps_result.get('first_stuck_step')
    raw_steps = steps_result.get('steps') or []
    if first_stuck_step is None:
        return None
    stuck_idx = next((i for i, entry in enumerate(raw_steps) if entry.get('step') == first_stuck_step), None)
    if stuck_idx is None:
        return None

    def pieces(entry):
        return sum(part.get('pieces', part.get('count')) or 0 for part in entry.get('parts') or ()) + (entry.get('untied') or 0)

    number = stuck_idx + 1
    last = number - 1 or None
    total = len(raw_steps)
    built = sum(pieces(entry) for entry in raw_steps[:stuck_idx])
    total_pieces = sum(pieces(entry) for entry in raw_steps)
    sentence = "Step 1 already lacks parts." if last is None else f"Step {last} of {total}, {built} of the model's {total_pieces} pieces."
    return {
        'number': number,
        'last': last,
        'total': total,
        'built': built,
        'total_pieces': total_pieces,
        'sentence': sentence,
    }


def model_fold_key(stuck, steps_total=None):
    """The folded key of In the 3D model (#1577, frames 158 and 168): "step S of N" for the last step a copy can build,
    "stuck at step 1" when step 1 already lacks parts, "all N steps" when nothing is missing, else `None`."""
    if stuck:
        return 'stuck at step 1' if stuck.get('last') is None else f"step {stuck['last']:,} of {stuck['total']:,}"
    if steps_total and steps_total > 1:
        return f'all {steps_total:,} steps'
    return None


@web_page.app_template_global()
def consists_fold_key(progress):
    """The folded key of Consists of (#1577, frames 158 and 168): "P parts · M missing", or "P parts" when nothing is missing.
    Damaged pieces count as found (#1575, D-01 to D-04), so a damaged-only gap reads "P parts". `None` while the parts are not
    checked (derived, not approved: nothing vouches for a count)."""
    if not progress or not _detail_attr(progress, 'known'):
        return None
    total = _detail_attr(progress, 'total')
    missing = _detail_attr(progress, 'missing_pieces') or 0      # `missing` is the gap of missing and damaged together
    if not total:
        return None
    count = f"{total:,} {'part' if total == 1 else 'parts'}"
    if missing:
        return f"{count} · {missing:,} missing"
    return count if _all_checked(progress) else None      # a partial check vouches for no whole count


def _all_checked(progress):
    """The page's own "all checked" (#1577): every line of the copy checked."""
    lines = _detail_attr(progress, 'lines')
    return bool(_detail_attr(progress, 'known') and lines and _detail_attr(progress, 'checked_lines') == lines)


BUILDER_APP_FIRST_YEAR = 2020           # product's call, 15.12.; the hand check of about ten sets follows the build (#1366)
BUILDER_APP_URL = 'https://www.lego.com/en-us/builder-app'


def _builder_app_hint(detail):
    """True when the no-model invitation also says the LEGO Builder app may have 3D instructions: an official set (a purely numeric set
    number, the rule that gives it a LEGO instructions page, `instruction_links`) released in `BUILDER_APP_FIRST_YEAR` or later. A link only."""
    number = re.fullmatch(r'([0-9]+)(?:-[0-9]+)?', _detail_attr(detail, 'item_no') or '')
    year = _detail_attr(detail, 'year')
    return bool(number) and isinstance(year, int) and not isinstance(year, bool) and year >= BUILDER_APP_FIRST_YEAR


def _cancelled_converts(db):
    """The set_model ids whose latest convert was cancelled in Jobs (one query); empty when the jobs table cannot be read."""
    try:
        return pipeline.cancelled_last(db, model_convert.STEP, model_convert._MODEL_SQL)
    except sqlite3.OperationalError:
        return set()


def _convert_again_url(item_id, **kept):
    if _is_read_only():
        return None
    try:
        return url_for('web.bw_model_convert_again', item_id=item_id, **kept)
    except (BuildError, RuntimeError):
        return None


def _start_worker():
    """Kick the background worker. The job is committed already: a failure here only delays it to the next start, so it never fails the request."""
    try:
        from .views import bw_start_worker
        bw_start_worker()
    except Exception:      # noqa: BLE001 - the queued job stays queued; the worker picks it up when it next runs
        current_app.logger.exception('Convert again: the worker did not start')


@web_page.post('/collection/item/<int:item_id>/3d/convert-again')
@login_required
def bw_model_convert_again(item_id):
    """Queue a new convert job for the set's pending models whose last convert was cancelled in Jobs (#1633)."""
    if item_id > 2**63 - 1:
        abort(404)
    if _is_read_only():
        abort(403)
    _guard()
    copy = request.form.get('copy') or None
    queued, failed = 0, False
    pending, cancelled = [], set()      # a failed first read leaves them empty for the checks below
    try:
        with open_collection() as db:
            pending = [row['id'] for row in models3d.for_item(db, item_id, include_own=True) if row['state'] == 'pending']
            cancelled = set(pending) & pipeline.cancelled_last(db, model_convert.STEP, model_convert._MODEL_SQL)      # a read failure is the error below
            batch = pipeline.new_batch('models')
            with transaction(db):
                for model_id in pending:
                    if model_id in cancelled and model_convert.queue(db, model_id, batch=batch) is not None:
                        queued += 1
        # Nothing to queue is not a failure when nothing was cancelled: a second click, or a resend after the first answer was lost,
        # finds the job already queued and the page is simply pending again. A cancelled model that did not queue is.
        failed = queued < len(cancelled)      # every cancelled model must be queued again, else the page offers it again with the error
    except (ValueError, sqlite3.Error):
        queued, failed = 0, True      # the transaction rolled back whatever was counted
    if queued or (pending and not failed):
        _start_worker()      # a repeated click kicks the worker too, in case the first answer was lost before it started
    extra = {}
    if copy:
        extra['copy'] = copy
    if failed:
        extra['convert_failed'] = 1
    if from_add(request.args):
        extra['from'] = 'add'
    return redirect(url_for('web.bw_collection_item', item_id=item_id, **extra))


@web_page.post('/collection/item/<int:item_id>/3d/look-up')
@login_required
def bw_model_look_up(item_id):
    """Look up and download the 3D model of one set, on a tap (#1979)."""
    _own_guard(item_id)
    extra = {}
    try:
        with open_collection() as db, transaction(db):
            outcome = model_fetch.start_lookup(db, item_id, via='app')
    except errors.NotFound:
        abort(404)
    except (ValueError, errors.BrickWorkError) as exc:
        abort(400, public(exc))
    except sqlite3.Error:
        current_app.logger.exception('The 3D model lookup could not be queued')
        extra['lookup_failed'] = 1
    else:
        if outcome in ('queued', 'looking'):
            _start_worker()      # after the commit; `looking` too: the worker may not have started the first time
    if from_add(request.args):
        extra['from'] = 'add'
    return redirect(url_for('web.bw_collection_item', item_id=item_id, **extra))


LOOK_UP_BUTTON = 'Find and download 3D model'
_LOOKING_LINE = 'Looking for a 3D model of this set. Reload the page to see the result.'
_MODEL_FAILED_LINE = 'The 3D model of this set could not be loaded or converted.'
_LOOKUP_UNFINISHED_LINE = 'The last search for a 3D model did not finish.'
_LOOKUP_CANCELLED_LINE = 'The last search for a 3D model was cancelled.'
_FOUND_LINE = 'A 3D model was found but not downloaded.'
_NO_NUMBER_LINE = 'This set has no set number, so no 3D model can be looked up.'
_ON_TAP_LINES = {
    'looking': _LOOKING_LINE,
    'failed': _MODEL_FAILED_LINE,
    'lookup_failed': _LOOKUP_UNFINISHED_LINE,
    'no_number': _NO_NUMBER_LINE,
    'lookup_cancelled': _LOOKUP_CANCELLED_LINE,
    'found': _FOUND_LINE,
}


def _on_tap(db, detail, item_id, args):
    """What a set page knows of the model of a set nobody owns or wishes (#1979), or `None` for any other set."""
    if _detail_attr(detail, 'wish'):
        return None
    try:
        if model_fetch.held(db, item_id):
            return None
        custom = custom_items.is_custom(db, item_id)
        state, may_ask = ('custom', False) if custom else model_fetch.model_state(db, item_id)
    except sqlite3.OperationalError:
        return None
    read_only_instance = _is_read_only()
    has_source = omr_source.adapter() is not None
    if state == 'not_asked' and read_only_instance:
        state = 'read_only'
    elif state in ('not_asked', 'none') and not has_source:
        state = 'no_source'      # without a source the page must not claim that there is no model
    offered = may_ask and state != 'no_number' and not read_only_instance and has_source      # without a number a tap can find nothing
    post_args = {'from': 'add'} if from_add(args) else {}
    post_url = _own_url('web.bw_model_look_up', item_id=item_id, **post_args) if offered else None
    return {
        'state': state,
        'sentence': _ON_TAP_LINES.get(state),
        'button': LOOK_UP_BUTTON if post_url else None,
        'post_url': post_url,
        'queue_failed': bool(args) and args.get('lookup_failed') == '1',
    }


_OWN_WRITE = {'via': 'app', 'actor': None}
_PREPARING_LINE = 'The 3D model is being prepared.'
_CANCELLED_LINE = 'Converting this 3D model was cancelled.'
_NO_STEPS_NOTE = 'This file has no building steps.'
_SITE_LINES = {'file': 'Studio file for a 3D model', 'pdf': 'Instructions on its page', 'none': 'No instructions yet'}
SITE_URL = f'https://{omr_source.SITE_HOST}/'
# The home page until #1975 sets the address of the site's submit form.
SUBMIT_URL = SITE_URL


def _own_guard(item_id):
    """The checks every route of a set's own models makes before it reads anything else."""
    if item_id > 2**63 - 1:
        abort(404)
    if _is_read_only():
        abort(403)
    _guard()


def _upload():
    """`(content, file name)` of the posted file: at most one byte more than the limit is read, enough to refuse a larger one."""
    upload = request.files.get('file')
    if upload is None:
        return b'', ''
    return upload.stream.read(own_models.MAX_UPLOAD_BYTES + 1), upload.filename or ''


def _own_fields():
    return {name: request.form.get(name) for name in ('name', 'builder', 'licence', 'link')}


def _own_set_url(item_id, **extra):
    copy = request.form.get('copy') or None
    if copy:
        extra['copy'] = copy
    return url_for('web.bw_collection_item', item_id=item_id, **extra, _anchor='bm-others-title')


def _own_answer(work):
    """The response of `work()`; a refusal is 400 with its sentence, something that is not there is 404."""
    try:
        return work()
    except errors.NotFound:
        abort(404)
    except (ValueError, errors.BrickWorkError) as exc:
        return jsonify(error=public(exc)), 400


@web_page.post('/collection/item/<int:item_id>/models/read')
@login_required
def bw_model_own_read(item_id):
    """What a chosen model file holds, before it is added. Nothing is stored."""
    _own_guard(item_id)

    def work():
        content, file_name = _upload()
        with open_collection() as db:
            return jsonify(own_models.inspect(db, item_id, content, file_name))

    return _own_answer(work)


@web_page.post('/collection/item/<int:item_id>/models')
@login_required
def bw_model_own_add(item_id):
    """Add a model file to a set and queue its conversion."""
    _own_guard(item_id)

    def work():
        content, file_name = _upload()
        with open_collection() as db:
            # Reading the file can take long, so it happens before `record` opens its transaction.
            prepared = own_models.prepare(db, media_root(db), item_id, content, file_name, **_own_fields())
            own_models.record(db, prepared, **_OWN_WRITE)
        _start_worker()
        return jsonify(url=_own_set_url(item_id))

    return _own_answer(work)


@web_page.post('/collection/item/<int:item_id>/models/site')
@login_required
def bw_model_site_load(item_id):
    """Load a build of Back of the Box Builds onto a set and queue its conversion (#1974). Only `page` says which."""
    _own_guard(item_id)

    def work():
        with open_collection() as db:
            try:
                site_builds.load(db, media_root(db), item_id, request.form.get('page'), **_OWN_WRITE)
            except errors.SiteBuildNoAnswer as exc:
                return jsonify(error=public(exc), retry=True), 400      # not a 5xx: the page does not read the body of one
        _start_worker()
        return jsonify(url=_own_set_url(item_id))

    return _own_answer(work)


@web_page.post('/collection/item/<int:item_id>/models/<int:model_id>/edit')
@login_required
def bw_model_own_edit(item_id, model_id):
    """Change an own model's name, builder, licence or link."""
    _own_guard(item_id)
    if model_id > 2**63 - 1:
        abort(404)

    def work():
        with open_collection() as db:
            own_models.change(db, item_id, model_id, **_own_fields(), **_OWN_WRITE)
        return jsonify(url=_own_set_url(item_id))

    return _own_answer(work)


@web_page.post('/collection/item/<int:item_id>/models/<int:model_id>/remove')
@login_required
def bw_model_own_remove(item_id, model_id):
    """Take an own model off its set; the set page then offers Undo."""
    _own_guard(item_id)
    if model_id > 2**63 - 1:
        abort(404)

    def work():
        with open_collection() as db:
            event_id = own_models.remove(db, item_id, model_id, **_OWN_WRITE)
        return jsonify(url=_own_set_url(item_id, removed=event_id))

    return _own_answer(work)


@web_page.post('/collection/item/<int:item_id>/models/undo')
@login_required
def bw_model_own_undo(item_id):
    """Undo the removal of an own model of this set."""
    _own_guard(item_id)
    event_id = _parse_plain_int(request.form.get('event_id'))
    if event_id is None or event_id > _SQLITE_MAX:
        abort(404)

    try:
        with open_collection() as db:
            found = db.execute(
                "SELECT 1 FROM main.event e JOIN main.set_model m ON m.id = e.entity_id WHERE e.id=? AND e.entity_kind='set_model' "
                "AND e.field='remove' AND m.item_id=? AND m.origin='own'",
                (event_id, item_id),
            ).fetchone()
            if found is None:
                abort(404)
            undo.undo_event(db, event_id, **_OWN_WRITE)
    except errors.NotFound:
        abort(404)
    except (ValueError, errors.BrickWorkError) as exc:
        abort(400, public(exc))      # a plain form post: the app's error page, not JSON
    _start_worker()
    return redirect(_own_set_url(item_id))


def _own_url(endpoint, **values):
    try:
        return url_for(endpoint, **values)
    except (BuildError, RuntimeError):
        return None


def _has_no_steps(db, model_id):
    try:
        result = models3d.steps(db, model_id)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return False             # as in models3d.other_models: a damaged sidecar never takes the page down
    if not result:
        return False
    steps = result.get('steps') or []
    return result.get('kind') == 'layers' or (len(steps) == 1 and steps[0].get('step') == 0)


def _unready_own_view(row, set_number, cancelled, retry_url):
    """An own model that has no 3D view yet, or whose conversion failed, as a line of the other models."""
    stopped = row['state'] == 'pending' and row['id'] in cancelled
    return {
        'id': row['id'],
        'title': row.get('title'),
        'url': None,
        'line': _CANCELLED_LINE if stopped else _PREPARING_LINE if row['state'] == 'pending' else model_convert.FAILED_MESSAGE,
        'retry_url': retry_url if stopped else None,
        'notes': [],
        **_credit_fields(row, set_number),
    }


def _removed_card(db, item_id, raw_event):
    """The card of a removal that can still be undone: `None` for any other value of `?removed=`."""
    event_id = _parse_plain_int(raw_event)
    if event_id is None or event_id > _SQLITE_MAX:
        return None
    row = db.execute(
        "SELECT m.title FROM main.event e JOIN main.set_model m ON m.id = e.entity_id WHERE e.id=? AND e.entity_kind='set_model' "
        "AND e.field='remove' AND m.item_id=? AND m.origin='own' AND m.removed_at IS NOT NULL",
        (event_id, item_id),
    ).fetchone()
    if row is None:
        return None
    return {'name': row['title'], 'event_id': event_id, 'undo_url': _own_url('web.bw_model_own_undo', item_id=item_id)}


def _loaded_build(page, view, name=None, builder=None):
    """The row of a build that is an own model of the set. Without its view (should not happen) it reads as pending."""
    return {
        'page': page,
        'name': (view['title'] or f"Model {view['id']}") if view else name,
        'builder': view['author'] if view else builder,
        'state': 'loaded',
        'line': None if view else _PREPARING_LINE,
        'can_load': False,
        'view': view,
        'credit': site_builds.CREDIT,
    }


def _site_rows(db, item_id, on_site, can_add):
    """The rows of the site's builds of a set (#1974). `on_site` is `{model id: view}` of the own models that link to the site.

    First the loaded ones (those of the list in its order, then the own models whose build is not in it), then those with a file, then the
    rest, in the list's order."""
    if omr_list.stored(db, site_builds.LIST) is None:
        found = []      # no list, no lookup
    else:
        try:
            found = site_builds.for_set(db, item_id)
        except errors.NotFound:
            found = []
    on_site = dict(on_site)
    may_load = can_add and site_builds.loading_allowed()
    loaded, files, rest = [], [], []
    for build in found:
        state = build['state']
        if state == 'loaded':
            loaded.append(_loaded_build(build['page'], on_site.pop(build['model_id'], None), build['name'], build['builder']))
            continue
        if state == 'locked':
            line = site_builds.LOCKED_WITH_PDF if build['pdf'] else site_builds.LOCKED
        else:
            line = site_builds.GONE if state == 'gone' else _SITE_LINES[state]
        (files if state == 'file' else rest).append({
            'page': build['page'], 'name': build['name'], 'builder': build['builder'], 'state': state, 'line': line,
            'can_load': state == 'file' and may_load,
        })
    loaded += [_loaded_build(view['link'], view) for view in on_site.values()]
    return loaded + files + rest


def set_page_model(detail, args):
    """Return the template dict for a set page's 3D model hero, or `None` when none applies."""
    if not detail or _detail_attr(detail, 'item_type') != 'S':
        return None
    item_id = _detail_attr(detail, 'item_id')
    if item_id is None:
        return None

    raw_copy = args.get('copy') if args else None
    copy = str(raw_copy) if raw_copy else None
    kept = {'from': 'add'} if from_add(args) else {}
    # The state is that of the copy the page shows, not of whatever the address names.
    shown, completeness = _shown_copy(detail)

    with _db() as db:
        if drainer.enabled() and site_builds.is_due(db):
            _start_worker()      # the drainer fetches the list of site builds; the page does not wait for it
        rows = models3d.for_item(db, item_id)
        ready_rows = [row for row in rows if row['state'] == 'ready']
        chosen = _pick_ready_model(db, item_id, ready_rows, args.get('model') if args else None) if ready_rows else None
        # An own model is only ever listed here: the rows, the choice and the state are the repository's.
        others = []
        all_rows = models3d.for_item(db, item_id, include_own=True)
        if any(row['state'] == 'ready' and 'alternate' in (row.get('flags') or []) for row in all_rows):
            others = models3d.other_models(db, item_id, copy_id=shown, shown=chosen['id'] if chosen else None)
        set_number = _detail_attr(detail, 'item_no')
        other_views = [_other_model_view(entry, item_id, copy, set_number, kept=kept) for entry in others]
        for view in other_views:
            if view['own'] and _has_no_steps(db, view['id']):
                view['notes'] = [*view['notes'], _NO_STEPS_NOTE]
        can_add = not _is_read_only() and not _detail_attr(detail, 'wish')      # a wish has no copy to compare with, and the forms lead back to the set's page
        unready = [row for row in all_rows if row.get('origin') == 'own' and row['state'] in ('pending', 'failed')]
        # A build whose 3D files cannot be read has no view: it reads as not converted and can be removed and loaded again.
        seen = {view['id'] for view in other_views}
        unready += [row for row in all_rows if row.get('origin') == 'own' and row['state'] == 'ready' and row['id'] not in seen
                    and own_models._has_fixed_credit(row)]
        cancelled = _cancelled_converts(db) if any(row['state'] == 'pending' for row in unready) else set()
        retry_url = _convert_again_url(item_id, **kept) if can_add else None
        other_views += [_unready_own_view(row, set_number, cancelled, retry_url) for row in unready]
        if can_add:
            for view in other_views:
                if view['own']:
                    view['edit_url'] = _own_url('web.bw_model_own_edit', item_id=item_id, model_id=view['id'])
                    view['remove_url'] = _own_url('web.bw_model_own_remove', item_id=item_id, model_id=view['id'])
        # An own model that links to the site stands with the site's builds only.
        on_site = {view['id']: view for view in other_views if view['own'] and own_models._has_fixed_credit(view)}
        other_views = [view for view in other_views if view['id'] not in on_site]
        builds = _site_rows(db, item_id, on_site, can_add)
        # What every state of the dict says of the other models. `copy` is always there: a template asking a dict for a missing
        # 'copy' would get the dict's own method.
        listed = {
            'copy': copy,
            'kept': kept,
            'other_models': other_views,
            'can_add': can_add,
            'read_url': _own_url('web.bw_model_own_read', item_id=item_id) if can_add else None,
            'add_url': _own_url('web.bw_model_own_add', item_id=item_id) if can_add else None,
            'convert_failed': bool(args) and args.get('convert_failed') == '1',
            'not_a_model': own_models.NOT_A_MODEL,
            'too_large': own_models.TOO_LARGE,
            'own_setup': setup3d_state(store4_paths()) if can_add else None,
            'removed': _removed_card(db, item_id, args.get('removed')) if can_add and args else None,
            'builds': builds,
            'load_url': _own_url('web.bw_model_site_load', item_id=item_id) if any(build['can_load'] for build in builds) else None,
            'site_url': SITE_URL,
            'submit_url': SUBMIT_URL,
        }
        on_tap = _on_tap(db, detail, item_id, args)
        if on_tap is not None:
            listed['on_tap'] = on_tap
        if not ready_rows:
            pending_ids = [row['id'] for row in rows if row['state'] == 'pending']
            if pending_ids:
                queue_failed = (args.get('convert_failed') == '1') if args else False
                if set(pending_ids) & _cancelled_converts(db):      # any cancelled model offers Convert again; the others stay queued
                    return {
                        'state': 'cancelled',
                        'url': None,
                        'retry_url': _convert_again_url(item_id, **kept),
                        'queue_failed': queue_failed,
                        **listed,
                    }
                return {
                    'state': 'pending',
                    'url': None,
                    'setup3d': setup3d_state(store4_paths()),
                    'queue_failed': queue_failed,
                    **listed,
                }
            if any(row['state'] == 'none' for row in rows):
                return {'state': 'none', 'url': None, 'builder_app': _builder_app_hint(detail), **listed}
            return {'state': 'unknown', 'url': None, **listed} if other_views or can_add or builds or on_tap else None
        triangles = chosen.get('triangles')
        under_cap = triangles is None or triangles <= models3d.HERO_MAX_TRIANGLES
        url = _display_url(chosen) if under_cap else None
        still_post_url = None
        main_row = models3d.main(db, item_id)
        if main_row is not None and main_row['id'] == chosen['id'] and url is not None and not _is_read_only():
            try:
                candidate = url_for('web.bw_model_still_save', model_id=chosen['id'], v=models3d.converted_digits(chosen))
            except (BuildError, RuntimeError):
                candidate = None
            if candidate is not None and models3d.still_path(db, chosen['id']) is None:
                still_post_url = candidate
        state_url = url_for('web.bw_model_copy_state', copy_id=shown, model=chosen['id']) if url and shown else None
        instances = _model_placements_map(db, chosen['id']) if state_url else {}
        catalogue_hint = ldraw.hint_due(db)
        build = None
        secs = None
        stuck = None
        steps_total = None
        if url is not None:
            secs = models3d.sections(db, chosen['id'], copy_id=shown)
            progress_now = _detail_attr(detail, 'progress')
            if shown and progress_now and (_detail_attr(progress_now, 'missing') or _detail_attr(progress_now, 'lent')):      # a copy with nothing missing or lent is never stuck: skip the steps read
                stuck = _stuck_summary(models3d.steps(db, chosen['id'], copy_id=shown))
            elif shown and progress_now and _all_checked(progress_now):      # all checked, nothing missing: the folded key counts the steps ("all N steps", frame 168)
                steps_total = len((models3d.steps(db, chosen['id'], copy_id=shown) or {}).get('steps') or [])
        live = db.execute('SELECT 1 FROM copy WHERE item_id = ? AND archived_at IS NULL LIMIT 1', (item_id,)).fetchone()
        b = None if live is not None else models3d.buildable(db, chosen['id'])
        if b is not None:
            complete, whole = build_scout.build_answer(b)
            build = {
                'complete': complete,
                'percent': whole,
                'missing_lines': b['missing_lines'],
                'parts_available': b['parts_available'],
                'parts_total': b['parts_total'],
                'missing_parts': b['missing_parts'],
                'not_matched': b['not_matched'],
                'not_matched_lines': b['not_matched_lines'],
                'export_url': b['export_url'],
                'state_url': url_for('web.bw_model_buildable_state', item_id=item_id, model=chosen['id']),
            }

    credit = _credit_fields(chosen, _detail_attr(detail, 'item_no'))
    progress = _detail_attr(detail, 'progress')
    figure_progress = _detail_attr(detail, 'figure_progress')
    consists = _detail_attr(detail, 'consists') or []
    sections = {'sentence': _sections_sentence(secs['sections']) if shown else None} if secs and secs.get('sections') else None

    return {
        'state': 'ready',
        'id': chosen['id'],
        'title': chosen.get('title'),
        'url': url,
        'still_post_url': still_post_url,
        'state_url': state_url,
        'instances': instances,
        'build': build,
        'triangles': triangles if url else None,
        'catalogue_hint': catalogue_hint,
        'setup3d': setup3d_state(store4_paths()) if (not url or catalogue_hint) else None,
        'read_only': _is_read_only(),
        **credit,
        'full_url': _full_view_url(item_id, chosen['id'], copy, **kept),
        'sections': sections,
        'stuck': {
            'sentence': stuck['sentence'],
            'url': _full_view_url(item_id, chosen['id'], copy, tab='steps', step=stuck['last'] or 1, **kept),
        } if stuck is not None and shown else None,
        'fold_key': model_fold_key(stuck, steps_total) if shown else None,
        'card': {
            'name': _detail_attr(detail, 'name') or _detail_attr(detail, 'item_no'),
            'count': endcard.count_text(progress, figure_progress, consists, completeness),
            'credit': _format_credit(credit['author'], credit['licence'], credit['converted_date'], own=credit['own']),
            'set_number': _detail_attr(detail, 'item_no'),
        },
        'models': [
            {
                'id': row['id'],
                'title': row.get('title'),
            }
            for row in ready_rows
        ],
        **listed,
    }


def _full_view_counts(sc):
    """The numbers of the Model tab panel: pieces, steps and sub-models; a count that is zero is None and not shown."""
    inst = [row for row in (sc.get('inst') or []) if isinstance(row, (list, tuple)) and len(row) > 2]
    steps = [row[2] for row in inst if isinstance(row[2], int) and not isinstance(row[2], bool)]
    return {
        'pieces': len(inst) or None,
        'steps': (max(steps) + 1) if steps else None,                # inst rows are [part, colour, step, sub, ...], steps count from 0
        'subs': len(sc.get('subs') or ['main']) - 1 or None,           # the picker lists every sub-model except main
    }


def _steps_part_info_map(db, collection, steps_result):
    """`{(item_id, color_id): row}` with the fields a step line shows (#1579): one batched `decorate`, not a full `detail` per part."""
    keys = {}
    for entry in steps_result.get('steps') or ():
        for part in entry.get('parts') or ():
            keys[(part.get('item_id'), part.get('color_id'))] = None
    pairs = [key for key in keys if key[0] is not None]
    if not pairs:
        return {key: {} for key in keys}
    decorated = collection.decorate(db, [{'item_id': i, 'color_id': c} for i, c in pairs], collection.priorities(db))
    info = {key: {} for key in keys}
    for key, row in zip(pairs, decorated):
        info[key] = row
    return info


_PART_PARAM_RE = re.compile(r'\A(\d{1,18})(?::(\d{1,18}))?\Z', re.ASCII)


def _parse_part_param(raw):
    if not isinstance(raw, str) or not raw:
        return None
    match = _PART_PARAM_RE.match(raw)
    if not match:
        return None
    item_id = int(match.group(1))
    if item_id <= 0:
        return None
    color_id = int(match.group(2)) if match.group(2) is not None else None
    return item_id, color_id


def _first_matching_step(step_list, target_set):
    for idx, entry in enumerate(step_list):
        if any(pos in target_set for pos in (entry.get('positions') or ())):
            return idx + 1
    return None


def _part_opening_step(part_places_res, part_copy_state, steps_result, sc):
    if not part_places_res or part_places_res['count'] == 0:
        return 1
    step_list = steps_result.get('steps') if steps_result else None
    if not step_list:
        return 1
    positions = part_places_res['positions']
    pos_set = set(positions)
    if isinstance(part_copy_state, dict):
        target = sorted(pos for pos in (part_copy_state.get('missing') or ()) if pos in pos_set)
        if not target:
            target = sorted(pos for pos in (part_copy_state.get('damaged') or ()) if pos in pos_set)
        if target:
            found = _first_matching_step(step_list, set(target))
            if found is not None:
                return found
    first_step = part_places_res['first_step']
    _kind, numbers = models3d.step_numbers(sc.get('inst') or [])     # `first_step` is a layer in a model without step markers
    target_set = set() if numbers is None else {pos for pos in positions if 0 <= pos < len(numbers) and numbers[pos] == first_step}
    found = _first_matching_step(step_list, target_set)
    return found if found is not None else 1


def _build_steps_view_data(
    steps_result,
    part_info_map,
    *,
    has_copy,
    raw_step,
    item_id,
    link_args,
    form_hidden,
    choice,
    part_param=None,
    stock=False,
):
    raw_steps = steps_result.get('steps') if steps_result else None
    if not raw_steps:
        return None

    total_steps = len(raw_steps)
    step_entries = []
    for idx, entry in enumerate(raw_steps):
        lines = []
        missing_any = False
        piece_count = 0
        for part in entry.get('parts') or ():
            key = (part.get('item_id'), part.get('color_id'))
            info = part_info_map.get(key, {})
            count = part['count']
            piece_count += part.get('pieces', count)
            if not count:
                continue        # only second halves of split parts in this step: their pieces count, the part has its row elsewhere
            row = _gap_row({
                **info,
                'item_id': key[0],
                'color_id': key[1],
                'missing': part.get('missing', 0) if has_copy else None,
                'quantity': count,
            })
            if row.get('name') is None:
                row['name'] = ''
            row['count'] = count
            row['untied'] = False
            if has_copy:
                row['have'] = part['have']
                row['missing'] = part['missing']
                if part['missing'] > 0:
                    missing_any = True
            lines.append(row)
        untied = entry.get('untied') or 0
        if untied > 0:
            piece_count += untied
            lines.append({
                'name': f"{untied} {'piece' if untied == 1 else 'pieces'} not on this set's list",
                'image': None,
                'untied': True,
            })
        step_entries.append({
            'number': idx + 1,
            'step': entry['step'],
            'positions': list(entry.get('positions') or ()),
            'untied': untied,
            'lines': lines,
            'line_count': len(lines),
            'piece_count': piece_count,
            'missing_any': missing_any if has_copy else False,
        })

    # The first shown step with a part the loose stock lacks: read from the shown (filtered) steps, so a sub-model view marks its own step.
    stock_idx = (
        next((i for i, e in enumerate(raw_steps) if any((p.get('missing') or 0) > 0 for p in e.get('parts') or ())), None)
        if stock and not has_copy
        else None
    )
    step_num = None
    if raw_step is not None:
        try:
            step_num = int(str(raw_step).strip())
        except ValueError:
            step_num = None
    if step_num is None:
        if has_copy:
            step_num = next((e['number'] for e in step_entries if e['missing_any']), 1)
        elif stock_idx is not None:
            step_num = step_entries[stock_idx]['number']
        else:
            step_num = 1
    else:
        step_num = max(1, min(total_steps, step_num))
    current_idx = step_num - 1

    strip = []
    for idx, entry in enumerate(step_entries):
        if idx == current_idx:
            state = 'this'
        elif has_copy and entry['missing_any']:
            state = 'missing'
        elif idx < current_idx:
            state = 'built'
        else:
            state = 'todo'
        strip.append({'number': entry['number'], 'state': state})

    first_missing_idx = next((i for i, e in enumerate(step_entries) if e['missing_any']), None) if has_copy else None
    first_stuck_step = steps_result.get('first_stuck_step') if has_copy else None
    stuck_idx = (
        next((i for i, e in enumerate(step_entries) if e['step'] == first_stuck_step), None)
        if first_stuck_step is not None
        else None
    )
    stuck_lacking = []
    if stuck_idx is not None:
        stuck_lacking = [line for line in step_entries[stuck_idx]['lines'] if not line['untied'] and (line.get('missing') or 0) > 0]
        if not stuck_lacking:
            stuck_idx = None        # the stuck step of the whole model has nothing missing in the part shown (a sub-model view)
    stuck = _stuck_summary(steps_result) if has_copy and choice == 'whole' else None      # a sub-model's steps are a filtered list: its step numbers are not the model's
    for idx, entry in enumerate(step_entries):
        callout = None
        if has_copy and entry['missing_any'] and idx == first_missing_idx:
            first_lack = next(line for line in entry['lines'] if not line['untied'] and (line.get('missing') or 0) > 0)
            part_name = first_lack['name'] or 'part'
            callout = {
                'kind': 'first_missing',
                'title': f"First missing part, here at step {entry['number']}.",
                'body': f"This copy has {first_lack['have']} of the {first_lack['count']} {part_name} this step needs.",
            }
        elif stuck is not None and stuck_idx is not None and idx == stuck_idx - 1:
            stuck_entry = step_entries[stuck_idx]
            callout = {
                'kind': 'before_stuck',
                'title': 'You can build up to here.',
                'body': stuck['sentence'],
                'lacks_head': f"STEP {stuck_entry['number']} LACKS · {len(stuck_lacking)} {'LINE' if len(stuck_lacking) == 1 else 'LINES'}",
                'lacking': stuck_lacking,
            }
        if stock_idx is not None and idx == stock_idx and choice == 'whole':      # its sentence names step numbers
            callout = {
                'kind': 'stock_stuck',
                'title': f"First missing part, here at step {entry['number']}.",
            }
            if entry['number'] > 1:
                callout['body'] = f"Up to step {entry['number'] - 1} your loose parts are enough."
        entry['callout'] = callout

    step_form_hidden = list(form_hidden)
    if choice != 'whole':
        step_form_hidden.append(('sub', str(choice)))

    step_link_args = dict(link_args)
    if part_param is not None:
        step_link_args['part'] = part_param

    prev_url = url_for('web.bw_model_full_view', item_id=item_id, tab='steps', **step_link_args, step=step_num - 1) if step_num > 1 else None
    next_url = url_for('web.bw_model_full_view', item_id=item_id, tab='steps', **step_link_args, step=step_num + 1) if step_num < total_steps else None
    show_all_url = url_for('web.bw_model_full_view', item_id=item_id, tab='steps', **link_args, step=step_num) if part_param is not None else None

    stuck_data = None
    if stuck is not None and stuck_idx is not None:
        stuck_data = {
            **stuck,
            'lacking': stuck_lacking,
            'button': stuck['last'] is not None,
            'url': (
                url_for('web.bw_model_full_view', item_id=item_id, tab='steps', **step_link_args, step=stuck['last'])
                if stuck['last'] is not None
                else None
            ),
        }

    return {
        'has_copy': has_copy,
        'stuck': stuck_data,
        'total': total_steps,
        'current_number': step_num,
        'current_index': current_idx,
        'steps': step_entries,
        'strip': strip,
        'prev_url': prev_url,
        'next_url': next_url,
        'show_all_url': show_all_url,
        'form_hidden': step_form_hidden,
        'steps_json': [
            {'step': entry['step'], 'positions': entry['positions'], 'missing': entry['missing_any']}
            for entry in step_entries
        ],
    }


@web_page.get('/collection/item/<int:item_id>/3d')
@login_required
def bw_model_full_view(item_id):
    """The full 3D view of a set's model (#1101 slice 5)."""
    from ..core import collection

    if item_id > 2**63 - 1:
        abort(404)
    copy = request.args.get('copy') or None
    kept = {'from': 'add'} if from_add(request.args) else {}
    build = request.args.get('build')
    build_on = build == 'stock' and not copy
    tab = request.args.get('tab')
    if tab not in ('model', 'missing', 'steps'):
        tab = 'model'
    show = request.args.get('show')
    if show not in ('missing', 'damaged', 'both'):
        show = 'both'
    raw_part = request.args.get('part')
    parsed_part = _parse_part_param(raw_part)
    part_param = raw_part if parsed_part is not None else None
    if parsed_part is not None:
        tab = 'steps'

    with open_collection(read_only=True) as db:
        try:
            detail = collection.detail(db, item_id, copy_id=copy)
        except ValueError:
            abort(404)
        if detail.get('item_type') != 'S' or detail.get('wish'):
            abort(404)
        requested_id = _parse_plain_int(request.args.get('model'))
        own = next(
            (r for r in models3d.for_item(db, item_id, include_own=True)
             if r['id'] == requested_id and r['state'] == 'ready' and r.get('origin') == 'own'),
            None,
        )
        ready_rows = [r for r in models3d.for_item(db, item_id) if r['state'] == 'ready']
        if own is None and not ready_rows:
            redirect_args = {k: request.args[k] for k in ('copy', 'model') if k in request.args}
            redirect_args.update(kept)
            return redirect(url_for('web.bw_collection_item', item_id=item_id, **redirect_args))
        chosen = own if own is not None else _pick_ready_model(db, item_id, ready_rows, request.args.get('model'))
        sc = models3d.sidecar(db, chosen['id'])
        sc = sc if isinstance(sc, dict) else {}
        subs = sc.get('subs') or ['main']
        choice = models3d.parse_sub(request.args.get('sub'), subs) if sc.get('inst') else 'whole'
        secs = models3d.sections(db, chosen['id'], copy_id=_shown_copy(detail)[0])
        if _shown_copy(detail)[0] is not None:
            build_on = False        # a set with a live copy shows that copy's state, with or without ?copy=
        buildable = models3d.buildable(db, chosen['id']) if build_on else None
        if buildable is None:
            build_on = False
        # the copy the page shows decides, with or without ?copy= in the address
        missing_tab_offered = _shown_copy(detail)[0] is not None or build_on
        if tab == 'missing' and not missing_tab_offered:
            tab = 'model'
        wanted_url = copy_unmatched = None
        if tab == 'missing':
            if build_on:
                wanted_url = buildable.get('export_url')
                gap_lines, unplaced, gap_positions = _build_gap_data(db, chosen['id'], item_id, buildable, detail=detail)
                damaged_lines, damaged_positions = [], '[]'
                stand_in_lines = []
                stand_in_messages = []
            else:
                data, wanted_url, copy_unmatched = _copy_missing_data(db, chosen, item_id, detail, kept=kept)
                gap_lines, damaged_lines, unplaced, gap_positions, damaged_positions, stand_in_lines = data
                stand_in_open = _parse_plain_int(request.args.get('stand_in'))
                offer_copy_id = _shown_copy(detail)[0]
                if stand_in_open is not None and not _is_read_only() and offer_copy_id is not None:
                    open_row = next((r for r in gap_lines if r.get('copy_part_id') == stand_in_open), None)
                    if open_row is not None:
                        if open_row['room'] <= 0:
                            open_row['offer'] = []
                            open_row['offer_note'] = 'Give one back to try another. The copy stays incomplete until the exact parts are there.'
                        else:
                            open_row['offer'] = _stand_in_offer(
                                db, stand_in_open, open_row['room'], copy_id=offer_copy_id, model_id=chosen['id'],
                            )
                stand_in_messages = get_flashed_messages(category_filter=['bw-stand-in'])
            has_missing_kind = bool(gap_lines) or any(row.get('kind') == 'missing' for row in unplaced)
            has_damaged_kind = bool(damaged_lines) or any(row.get('kind') == 'damaged' for row in unplaced)
            show_switch = has_missing_kind and has_damaged_kind
            if not show_switch:
                show = 'both'        # one kind only: nothing to choose, a stale ?show= must not hide it
            missing_lines_any = bool(gap_lines)
            if show == 'missing':
                damaged_lines, damaged_positions = [], '[]'
                unplaced = [row for row in unplaced if row.get('kind') == 'missing']
            elif show == 'damaged':
                gap_lines, gap_positions = [], '[]'
                stand_in_lines = []
                unplaced = [row for row in unplaced if row.get('kind') == 'damaged']
            shown_copy_id = _shown_copy(detail)[0]
            label = collection.copy_labels(db, [shown_copy_id]).get(shown_copy_id) if shown_copy_id is not None else None
            label_parts = label.split() if label else ()
            copy_no = label_parts[-1] if label_parts and label_parts[-1].isdigit() else None
        else:
            gap_lines, damaged_lines, unplaced, gap_positions, damaged_positions, stand_in_lines = [], [], [], '[]', '[]', []
            stand_in_messages = []
            show_switch = False
            missing_lines_any = False
            copy_no = None
        steps_result = (
            models3d.steps(
                db,
                chosen['id'],
                copy_id=_shown_copy(detail)[0],
                sub=choice,
                with_positions=True,
                **({'state': buildable} if build_on else {}),
            )
            if tab == 'steps'
            else None
        )
        steps_part_info = _steps_part_info_map(db, collection, steps_result) if steps_result and steps_result.get('steps') else {}
        part_places_res = None
        part_copy_state = None
        if parsed_part is not None:
            part_places_res = models3d.part_places(db, chosen['id'], *parsed_part)
            shown_copy_id = _shown_copy(detail)[0]
            if shown_copy_id is not None and part_places_res['count'] > 0:
                part_copy_state = models3d.copy_state(db, shown_copy_id, chosen['id'])
        catalogue_hint = ldraw.hint_due(db)

    shown_copy, completeness = _shown_copy(detail)
    progress = detail.get('progress')
    if build_on:
        state_url = url_for('web.bw_model_buildable_state', item_id=item_id, model=chosen['id'])
        show_missing = True
        missing_count = buildable['missing_parts']
    else:
        state_url = url_for('web.bw_model_copy_state', copy_id=shown_copy, model=chosen['id']) if shown_copy else None
        # `missing` counts damaged pieces too (#1575), but not the lent ones, which the view draws as gaps (#1821)
        missing_pieces = (progress.get('missing') or 0) - (progress.get('damaged_pieces') or 0) + (progress.get('lent') or 0) if progress else None
        show_missing = bool(state_url) and bool(missing_pieces) and completeness != 'complete'
        missing_count = missing_pieces if show_missing else None
    build = None
    if build_on:
        complete, percent = build_scout.build_answer(buildable)
        build = {**buildable, 'complete': complete, 'percent': percent}
    url = _display_url(chosen)
    shown_positions = models3d.sub_mask(sc, choice)
    shown = json.dumps(shown_positions) if shown_positions is not None else None
    set_no = detail.get('item_no') or ''
    sub_options = models3d.sub_choices(sc, set_no)

    link_args_without_build = {'model': chosen['id']}
    if copy:
        link_args_without_build['copy'] = copy
    link_args_without_build.update(kept)
    if choice != 'whole':
        link_args_without_build['sub'] = str(choice)
    if show != 'both':
        link_args_without_build['show'] = show
    link_args = dict(link_args_without_build)
    if build_on:
        link_args['build'] = 'stock'
    build_url = url_for(
        'web.bw_model_full_view',
        item_id=item_id,
        tab=tab,
        **{**link_args_without_build, **({} if build_on else {'build': 'stock'})},
    )
    tab_links = [
        {
            'label': label,
            'url': url_for('web.bw_model_full_view', item_id=item_id, tab=value, **link_args),
            'active': value == tab,
        }
        for value, label in _FULL_VIEW_TABS
        if value != 'missing' or missing_tab_offered
    ]
    switch_base = {k: v for k, v in link_args.items() if k != 'show'}
    show_links = (
        [
            {
                'label': label,
                'value': value,
                'url': url_for('web.bw_model_full_view', item_id=item_id, tab='missing', **switch_base, show=value),
                'active': value == show,
            }
            for value, label in (('missing', 'Missing'), ('damaged', 'Damaged'), ('both', 'Both'))
        ]
        if show_switch
        else []
    )

    credit = _credit_fields(chosen, set_no)
    credit['triangles'] = chosen.get('triangles')
    card = {
        'name': detail.get('name') or set_no,
        'count': endcard.count_text(progress, detail.get('figure_progress'), detail.get('consists') or [], completeness),
        'credit': _format_credit(credit['author'], credit['licence'], credit['converted_date'], own=credit['own']),
        'set_number': set_no,
    }
    form_hidden = []
    if copy:
        form_hidden.append(('copy', copy))
    form_hidden.extend(kept.items())
    if build_on:
        form_hidden.append(('build', 'stock'))
    if show != 'both':
        form_hidden.append(('show', show))
    form_hidden.append(('model', str(chosen['id'])))
    form_hidden.append(('tab', tab))   # choosing a sub-model stays on the tab
    if part_param is not None:
        form_hidden.append(('part', part_param))   # ... and keeps the part
    raw_step = request.args.get('step')
    if parsed_part is not None and not raw_step:
        raw_step = str(_part_opening_step(part_places_res, part_copy_state, steps_result, sc))
    highlight = (
        part_places_res['positions']
        if parsed_part is not None and part_places_res and part_places_res['count'] > 0
        else None
    )
    part_not_in_model = parsed_part is not None and (not part_places_res or part_places_res['count'] == 0)
    steps_data = (
        _build_steps_view_data(
            steps_result,
            steps_part_info,
            has_copy=shown_copy is not None,
            raw_step=raw_step,
            item_id=item_id,
            link_args=link_args,
            form_hidden=form_hidden,
            choice=choice,
            part_param=part_param,
            stock=build_on,
        )
        if tab == 'steps' and steps_result
        else None
    )
    back_args = {k: request.args[k] for k in ('copy',) if k in request.args}
    back_args.update(kept)
    if not credit['own']:
        back_args['model'] = chosen['id']      # the set page shows repository models only
    raw_sections = secs['sections'] if secs and secs.get('sections') else []
    has_sections = bool(raw_sections)
    section_args = {
        'model': chosen['id'],
        **({'copy': copy} if copy else {}),
        **kept,
        **({'build': 'stock'} if build_on else {}),
        **({'show': show} if show != 'both' else {}),
    }
    sections_whole_url = url_for('web.bw_model_full_view', item_id=item_id, **section_args)
    sections_list = [
        {
            'label': s['label'],
            'status': s['status'],
            'current': str(choice) == str(s['sub']),
            'url': url_for('web.bw_model_full_view', item_id=item_id, **section_args, sub=str(s['sub'])),
        }
        for s in raw_sections
    ]
    # The viewer indexes section_of by piece position.
    section_of = (
        [
            secs['section_of'][row[3]] if 0 <= row[3] < len(secs['section_of']) else None
            for _, row in enumerate(sc.get('inst') or [])
        ]
        if has_sections
        else []
    )
    sections_data = (
        json.dumps({
            'sections': [{'sub': s['sub'], 'status': s['status'], 'label': s['label']} for s in raw_sections],
            'section_of': section_of,
        })
        if has_sections
        else None
    )

    return render_no_store(
        'web/toni/web/bw_model_full.html',
        title=detail.get('name') or set_no,
        set_number=set_no,
        tab=tab,
        tab_links=tab_links,
        model_url=url,
        state_url=state_url,
        shown=shown,
        gap_lines=gap_lines,
        damaged_lines=damaged_lines,
        stand_in_lines=stand_in_lines,
        stand_in_messages=stand_in_messages,
        unplaced=unplaced,
        gap_positions=gap_positions,
        damaged_positions=damaged_positions,
        show=show,
        missing_lines_any=missing_lines_any,
        wanted_url=wanted_url,
        copy_unmatched=copy_unmatched,
        show_switch=show_switch,
        show_links=show_links,
        copy_no=copy_no,
        sub_options=sub_options,
        sub_choice=str(choice),
        model_id=chosen['id'],
        copy=copy,
        shown_copy=shown_copy,
        build_on=build_on,
        build=build,
        build_url=build_url,
        credit=credit,
        flags=credit['flags'],
        form_hidden=form_hidden,
        item_id=item_id,
        back_url=url_for('web.bw_collection_item', item_id=item_id, **back_args),
        form_action=url_for('web.bw_model_full_view', item_id=item_id),
        catalogue_hint=catalogue_hint,
        setup3d=setup3d_state(store4_paths()) if catalogue_hint else None,
        read_only=_is_read_only(),
        csrf_token=bw_add_token(),
        show_missing=show_missing,
        missing_count=missing_count,
        counts=_full_view_counts(sc),
        card=card,
        sections_list=sections_list,
        sections_whole_url=sections_whole_url,
        sections_data=sections_data,
        has_sections=has_sections,
        steps_data=steps_data,
        highlight=highlight,
        part_not_in_model=part_not_in_model,
    )


def _stand_in_flash(amount, colour, verb):
    lead = f'{amount} {colour}' if colour else str(amount)
    return f'{lead} {verb}'


@web_page.post('/collection/item/<int:item_id>/3d/stand-in/<action>')
@login_required
def bw_model_stand_in(item_id, action):
    """The Missing parts tab's writes: take a loose part as a stand-in, or give a stand-in back (#1560 slice 2)."""
    if action not in ('take', 'give-back') or item_id > 2**63 - 1:
        abort(404)
    _guard()
    copy = request.form.get('copy') or ''
    if not copy:
        abort(400)
    part = _parse_plain_int(request.form.get('part'))
    amount = _parse_plain_int(request.form.get('amount'))
    if part is None or amount is None or part > _SQLITE_MAX or amount < 1 or amount > _SQLITE_MAX:
        abort(400)
    model = request.form.get('model') or None

    if action == 'take':
        stock = request.form.get('stock') or ''
        if not stock:
            abort(400)
    else:
        item = _parse_plain_int(request.form.get('item'))
        color_raw = request.form.get('color')
        color = None if color_raw in (None, '', 'none') else _parse_plain_int(color_raw)
        if item is None or item > _SQLITE_MAX or (color_raw not in (None, '', 'none') and (color is None or color > _SQLITE_MAX)):
            abort(400)

    with open_collection() as db:
        if db.execute('SELECT 1 FROM copy WHERE id=? AND item_id=? AND archived_at IS NULL', (copy, item_id)).fetchone() is None:
            abort(404)                                         # the copy must be a copy of the set the address names
        if action == 'take':
            row = db.execute('SELECT color_id FROM main.stock WHERE id=?', (stock,)).fetchone()
            colour = _colour_name(db, row[0] if row is not None else None)
            try:
                workbench.take_substitute(db, copy, part, stock, amount)
                flash(_stand_in_flash(amount, colour, 'taken as a stand-in'), 'bw-stand-in')
            except StaleMatch:
                flash('That part is no longer in loose stock. Nothing was moved.', 'bw-stand-in')
            except ValueError as exc:
                flash(str(exc), 'bw-stand-in')
        else:
            colour = _colour_name(db, color)
            try:
                workbench.give_back_substitute(db, copy, part, item, color, amount)
                flash(_stand_in_flash(amount, colour, 'is back in loose stock, without a storage place'), 'bw-stand-in')
            except StaleMatch as exc:
                flash(str(exc), 'bw-stand-in')
            except ValueError as exc:
                flash(str(exc), 'bw-stand-in')

    return redirect(url_for('web.bw_model_full_view', item_id=item_id, copy=copy, tab='missing', **({'model': model} if model else {})))


_SQLITE_MAX = 2**63 - 1
_PLAIN_INT_RE = re.compile(r'^\d+$', re.ASCII)
_HEX_COLOUR_RE = re.compile(r'^#?[0-9a-fA-F]{3,8}$')


def _parse_plain_int(raw):
    if raw is None:
        return None
    stripped = str(raw).strip()
    if not _PLAIN_INT_RE.match(stripped):
        return None
    if len(stripped) > len(str(_SQLITE_MAX)):  # int() raises ValueError past 4300 digits
        return None
    return int(stripped)


@web_page.get('/collection/item/<int:item_id>/3d/part')
@login_required
def bw_model_part(item_id):
    """Return the tapped 3D instance's part detail fragment (#1109 part 1)."""
    from ..core import collection, collection_prices

    if item_id <= 0 or item_id > 2**63 - 1:
        abort(404)
    model_id = _parse_plain_int(request.args.get('model'))
    pos = _parse_plain_int(request.args.get('inst'))
    if model_id is None or model_id <= 0 or model_id > 2**63 - 1 or pos is None:
        abort(404)
    copy = request.args.get('copy') or None

    with open_collection(read_only=True) as db:
        info = model_instance.instance(db, collection, item_id, model_id, pos, copy_id=copy)
        if info is None:
            abort(404)
        catalogue_hint = ldraw.hint_due(db)
        if info['tied']:
            part_id = info['item_id']
            color_id = info['colour_id']
            try:
                part_detail = collection.detail(db, part_id, colour=color_id)
            except ValueError:
                abort(404)

            loose_stock = [
                {
                    'quantity': inst.get('quantity'),
                    'storage_name': inst.get('storage_name'),
                    'place_name': inst.get('place_name'),
                }
                for inst in (part_detail.get('instances') or ())
                if inst.get('entity') == 'stock'
                and (color_id is None or 'color_id' not in inst or inst.get('color_id') == color_id)
            ]

            price_rows = collection.prices(db, pairs=[(part_id, color_id)]).get((part_id, color_id), [])
            sold_rows = [r for r in price_rows if r.get('guide') == 'sold' and r.get('slot') != 'boxed']
            kind = part_detail.get('kind') or {'P': 'part', 'M': 'minifig', 'S': 'set'}.get(part_detail.get('item_type'), 'part')
            price_priority = collection_prices.priority(db)
            price = collection_prices.choose(sold_rows, kind, price_priority, 'used')

            line = info['line'] or {}

            def field(name):
                return part_detail.get(name) if part_detail.get(name) is not None else line.get(name)

            raw_rgb = field('rgb')
            clean_rgb = raw_rgb.strip().lstrip('#') if isinstance(raw_rgb, str) and _HEX_COLOUR_RE.match(raw_rgb.strip()) else None

            part = {
                'tied': True,
                'item_id': part_id,
                'color_id': color_id,
                'image': part_detail.get('image') or line.get('image'),
                'name': part_detail.get('name') or line.get('name'),
                'color_name': part_detail.get('color_name') or line.get('color_name'),
                'rgb': clean_rgb,
                'ink': field('ink'),
                'number_text': part_detail.get('number_text') or line.get('number_text'),
                'quantity': info['quantity'],
                'show_copy': info['show_copy'],
                'missing_recorded': info['missing_recorded'],
                'missing': info['missing'],
                'have': info['have'],
                'loose_stock': loose_stock,
                'price': price,
                'printed': info['printed'],
                'url': url_for('web.bw_collection_item', item_id=part_id),
                'instances': info['instances'],
            }
        else:
            part = {
                'tied': False,
                'item_id': info['item_id'],
                'name': info['name'],
                'ldraw_id': info['ldraw_id'],
                'colour_code': info['colour_code'],
                'cause': info['cause'],
                'printed': info['printed'],
                'url': None,
            }

    return render_no_store(
        'web/toni/web/bw_model_part.html',
        item_id=item_id,
        model_id=model_id,
        pos=pos,
        part=part,
        catalogue_hint=catalogue_hint,
        setup3d=setup3d_state(store4_paths()) if catalogue_hint else None,
        read_only=_is_read_only(),
        csrf_token=bw_add_token(),
    )
