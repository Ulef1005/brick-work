"""3D model file view (#1101 slice 1: the 3D model file of a set, fetched by the set page's viewer)."""
from datetime import datetime
import json
from pathlib import Path
import re

from flask import abort, jsonify, redirect, request, send_file, url_for
from flask_login import login_required
from werkzeug.routing import BuildError

from ..core import endcard, models3d
from ..core.media import media_root
from .admin_ops import open_collection
from .sync_common import _db
from .views import render_no_store, web_page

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
_FULL_VIEW_TABS = (
    ('model', 'Model'),
    ('missing', 'Missing parts'),
    ('steps', 'Building instructions'),
)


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


_UNPLACED_WORDS = {'other': 'The model uses another part', 'figure': 'The figure is not in the model'}


def _gap_row(line):
    return {key: line.get(key) for key in ('item_id', 'color_id', 'name', 'number_text', 'color_name', 'rgb', 'ink', 'image', 'missing', 'quantity')}


def _missing_parts_data(db, model_id, detail):
    placements_map = _model_placements_map(db, model_id)
    unplaced_causes = {}
    for item_id, color_id, cause in (models3d.unplaced_lines(db, model_id) or ()):
        unplaced_causes[(item_id, color_id)] = cause

    gap_lines = []
    unplaced = []
    all_positions = set()

    for line in detail.get('consists') or ():
        if line.get('spare'):
            continue
        missing = line.get('missing')
        if not missing or missing <= 0:
            continue
        item_id = line.get('item_id')
        color_id = line.get('color_id')
        key = (item_id, None if line.get('minifig_no') else color_id)
        positions = sorted(int(pos) for pos in placements_map.get(key, ()))
        if positions:
            gap_lines.append(dict(_gap_row(line), positions=positions))
            all_positions.update(positions)
        else:
            cause = unplaced_causes.get(key)
            if cause is None and key != (item_id, color_id):
                cause = unplaced_causes.get((item_id, color_id))
            unplaced.append(dict(_gap_row(line), cause=_UNPLACED_WORDS.get(cause)))

    return gap_lines, unplaced, json.dumps(sorted(all_positions))


def _format_credit(author, licence, converted_date):
    parts = [f"Model: {author or 'Unknown'}"]
    if licence:
        parts.append(licence)
    parts.append('LDraw Official Model Repository')
    if converted_date:
        parts.append(f'converted {converted_date}')
    parts.append('parts: LDraw.org')
    return ' · '.join(parts)


def _shown_copy(detail):
    selected = _detail_attr(detail, 'selected')
    shown = None
    completeness = None
    if selected is not None and _detail_attr(selected, 'entity') == 'copy':
        if _detail_attr(selected, 'id') is not None:
            shown = str(_detail_attr(selected, 'id'))
        completeness = _detail_attr(selected, 'completeness')
    return shown, completeness


def _credit_fields(chosen):
    author = chosen.get('author')
    licence = chosen.get('licence')
    licence_url = _LICENCE_URLS.get(licence)
    if licence and 'CC0' in licence:                # omr.read_header keeps a CC0 header line as written
        licence, licence_url = 'CC0', _CC0_URL
    return {
        'author': author,
        'licence': licence,
        'licence_url': licence_url,
        'omr_url': chosen.get('omr_url'),
        'converted_date': _format_converted_date(chosen.get('converted_at')),
        'flags': _format_flags(chosen.get('flags')),
    }


def _full_view_url(item_id, model_id, copy):
    try:
        return url_for('web.bw_model_full_view', item_id=item_id, model=model_id, **({'copy': copy} if copy else {}))
    except (BuildError, RuntimeError):
        return None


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
    shown, completeness = _shown_copy(detail)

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

    credit = _credit_fields(chosen)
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
        **credit,
        'copy': copy,
        'full_url': _full_view_url(item_id, chosen['id'], copy),
        'card': {
            'name': _detail_attr(detail, 'name') or _detail_attr(detail, 'item_no'),
            'count': endcard.count_text(progress, figure_progress, consists, completeness),
            'credit': _format_credit(credit['author'], credit['licence'], credit['converted_date']),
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


@web_page.get('/collection/item/<int:item_id>/3d')
@login_required
def bw_model_full_view(item_id):
    """The full 3D view of a set's model (#1101 slice 5)."""
    from ..core import collection

    copy = request.args.get('copy') or None
    tab = request.args.get('tab')
    if tab not in ('model', 'missing', 'steps'):
        tab = 'model'

    with open_collection(read_only=True) as db:
        try:
            detail = collection.detail(db, item_id, copy_id=copy)
        except ValueError:
            abort(404)
        if detail.get('item_type') != 'S' or detail.get('wish'):
            abort(404)
        rows = models3d.for_item(db, item_id)
        ready_rows = [r for r in rows if r['state'] == 'ready']
        if not ready_rows:
            redirect_args = {k: request.args[k] for k in ('copy', 'model') if k in request.args}
            return redirect(url_for('web.bw_collection_item', item_id=item_id, **redirect_args))
        chosen = _pick_ready_model(db, item_id, ready_rows, request.args.get('model'))
        sc = models3d.sidecar(db, chosen['id'])
        sc = sc if isinstance(sc, dict) else {}
        # the copy the page shows decides, with or without ?copy= in the address
        missing_tab_offered = _shown_copy(detail)[0] is not None
        if tab == 'missing' and not missing_tab_offered:
            tab = 'model'
        if tab == 'missing':
            gap_lines, unplaced, gap_positions = _missing_parts_data(db, chosen['id'], detail)
        else:
            gap_lines, unplaced, gap_positions = [], [], '[]'

    shown_copy, _ = _shown_copy(detail)
    state_url = url_for('web.bw_model_copy_state', copy_id=shown_copy, model=chosen['id']) if shown_copy else None
    url = _display_url(chosen)
    subs = sc.get('subs') or ['main']
    choice = models3d.parse_sub(request.args.get('sub'), subs) if sc.get('inst') else 'whole'
    shown_positions = models3d.sub_mask(sc, choice)
    shown = json.dumps(shown_positions) if shown_positions is not None else None
    set_no = detail.get('item_no') or ''
    sub_options = models3d.sub_choices(sc, set_no)

    link_args = {'model': chosen['id']}
    if copy:
        link_args['copy'] = copy
    if choice != 'whole':
        link_args['sub'] = str(choice)
    tab_links = [
        {
            'label': label,
            'url': url_for('web.bw_model_full_view', item_id=item_id, tab=value, **link_args),
            'active': value == tab,
        }
        for value, label in _FULL_VIEW_TABS
        if value != 'missing' or missing_tab_offered
    ]

    credit = _credit_fields(chosen)
    credit['triangles'] = chosen.get('triangles')
    form_hidden = []
    if copy:
        form_hidden.append(('copy', copy))
    form_hidden.append(('model', str(chosen['id'])))
    form_hidden.append(('tab', tab))   # choosing a sub-model stays on the tab
    back_args = {k: request.args[k] for k in ('copy', 'model') if k in request.args}
    back_args['model'] = chosen['id']

    return render_no_store(
        'web/toni/web/bw_model_full.html',
        title=detail.get('name') or set_no,
        set_number=set_no,
        tab=tab,
        tab_links=tab_links,
        not_built=(tab == 'steps'),
        model_url=url,
        state_url=state_url,
        shown=shown,
        gap_lines=gap_lines,
        unplaced=unplaced,
        gap_positions=gap_positions,
        sub_options=sub_options,
        sub_choice=str(choice),
        model_id=chosen['id'],
        copy=copy,
        credit=credit,
        flags=credit['flags'],
        form_hidden=form_hidden,
        item_id=item_id,
        back_url=url_for('web.bw_collection_item', item_id=item_id, **back_args),
        form_action=url_for('web.bw_model_full_view', item_id=item_id),
    )


_PLAIN_INT_RE = re.compile(r'^\d+$', re.ASCII)
_HEX_COLOUR_RE = re.compile(r'^#?[0-9a-fA-F]{3,8}$')


def _parse_plain_int(raw):
    if raw is None:
        return None
    stripped = str(raw).strip()
    if not _PLAIN_INT_RE.match(stripped):
        return None
    return int(stripped)


def _find_consists_line(set_detail, part_id, color_id):
    for line in set_detail.get('consists') or ():
        if line.get('spare'):
            continue
        if line.get('item_id') != part_id:
            continue
        if line.get('color_id') == color_id or (color_id is None and line.get('minifig_no')):
            return line
    return None


def _tied_part_data(db, collection, collection_prices, set_detail, part_id, color_id, printed):
    try:
        part_detail = collection.detail(db, part_id, colour=color_id)
    except ValueError:
        abort(404)
    line = _find_consists_line(set_detail, part_id, color_id)
    shown_copy = _shown_copy(set_detail)[0]
    quantity = line.get('quantity') if line else None
    raw_missing = line.get('missing') if (line and shown_copy is not None) else None
    missing_recorded = shown_copy is not None and raw_missing is not None
    have = max(0, quantity - raw_missing) if (missing_recorded and quantity is not None) else None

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

    raw_rgb = part_detail.get('rgb') if part_detail.get('rgb') is not None else (line.get('rgb') if line else None)
    clean_rgb = raw_rgb.strip().lstrip('#') if isinstance(raw_rgb, str) and _HEX_COLOUR_RE.match(raw_rgb.strip()) else None

    return {
        'tied': True,
        'item_id': part_id,
        'color_id': color_id,
        'image': part_detail.get('image') or (line.get('image') if line else None),
        'name': part_detail.get('name') or (line.get('name') if line else None),
        'color_name': part_detail.get('color_name') or (line.get('color_name') if line else None),
        'rgb': clean_rgb,
        'ink': part_detail.get('ink') if part_detail.get('ink') is not None else (line.get('ink') if line else None),
        'number_text': part_detail.get('number_text') or (line.get('number_text') if line else None),
        'quantity': quantity,
        'show_copy': shown_copy is not None,
        'missing_recorded': missing_recorded,
        'missing': raw_missing if missing_recorded else None,
        'have': have,
        'loose_stock': loose_stock,
        'price': price,
        'printed': printed,
        'url': url_for('web.bw_collection_item', item_id=part_id),
    }


def _untied_part_data(db, collection, resolved, ldraw_id, colour_code, cause, printed):
    resolved_name = None
    resolved_item_id = None
    if resolved is not None and resolved.status != 'unmatched' and resolved.item_id is not None:
        resolved_item_id = resolved.item_id
        try:
            resolved_detail = collection.detail(db, resolved_item_id, colour=resolved.color_id)
            resolved_name = resolved_detail.get('name')
        except ValueError:
            resolved_name = None
        if not resolved_name:
            name_row = db.execute('SELECT name FROM item WHERE id = ?', (resolved_item_id,)).fetchone()
            resolved_name = name_row[0] if name_row else None

    return {
        'tied': False,
        'item_id': resolved_item_id,
        'name': resolved_name or ldraw_id,
        'ldraw_id': ldraw_id,
        'colour_code': colour_code,
        'cause': cause,
        'printed': printed,
        'url': None,
    }


@web_page.get('/collection/item/<int:item_id>/3d/part')
@login_required
def bw_model_part(item_id):
    """Return the tapped 3D instance's part detail fragment (#1109 part 1)."""
    from ..core import collection, collection_prices
    from ..store4 import ldraw

    if item_id <= 0 or item_id > 2**63 - 1:
        abort(404)
    model_id = _parse_plain_int(request.args.get('model'))
    pos = _parse_plain_int(request.args.get('inst'))
    if model_id is None or model_id <= 0 or model_id > 2**63 - 1 or pos is None:
        abort(404)
    copy = request.args.get('copy') or None

    with open_collection(read_only=True) as db:
        row = models3d.get(db, model_id)
        if row is None or row['state'] != 'ready' or row['item_id'] != item_id:
            abort(404)
        placed = models3d.placements(db, model_id)
        if not placed or pos >= len(placed):
            abort(404)
        sc = models3d.sidecar(db, model_id)
        sc = sc if isinstance(sc, dict) else {}
        inst_rows = sc.get('inst') or []
        parts = sc.get('parts') or []
        if pos < len(inst_rows):
            inst_row = inst_rows[pos]
            part_index, colour_code = inst_row[0], inst_row[1]
            ldraw_id = parts[part_index] if 0 <= part_index < len(parts) else None
        else:
            colour_code = None
            ldraw_id = None

        try:
            set_detail = collection.detail(db, item_id, copy_id=copy)
        except ValueError:
            abort(404)
        if set_detail.get('item_type') != 'S' or set_detail.get('wish'):
            abort(404)

        inv = models3d.inventory_lines(db, item_id)
        within = {i for i, _ in inv['lines']} | {
            i for fig_lines in inv['figure_parts'].values() for i, _ in fig_lines
        }
        for line in set_detail.get('consists') or ():
            if line.get('item_id') is not None:
                within.add(line['item_id'])
        resolved = ldraw.Resolver(db).resolve(ldraw_id, colour_code, within=within) if ldraw_id is not None else None
        printed = bool(resolved and resolved.printed)

        entry = placed[pos]
        if entry is not None:
            part = _tied_part_data(
                db, collection, collection_prices, set_detail,
                entry[0], entry[1], printed,
            )
            # every piece of this part and colour, for the highlight
            part['instances'] = [i for i, other in enumerate(placed) if other and other[:2] == entry[:2]]
        else:
            cause = (models3d.untied(db, model_id) or {}).get(pos)
            part = _untied_part_data(
                db, collection, resolved, ldraw_id, colour_code, cause, printed,
            )

    return render_no_store('web/toni/web/bw_model_part.html', item_id=item_id, model_id=model_id, pos=pos, part=part)
