"""3D set model reads (#1100 slice 4)."""
from flask import jsonify, request

from ..core import collection, errors, model_instance, model_parts, models3d, share_card
from ..core.secrets import secret_values
from . import database, items, route
from .read import bodies, flag, integer_id, text_id
from .serializers import clean


def _model_id(text):
    try:
        return items.item_id(text)
    except errors.NotFound:
        raise errors.NotFound('No such model') from None


def _json_safe(value):
    if isinstance(value, (tuple, list)):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_safe(val) for key, val in value.items()}
    return value


def _display_url(row):
    if row['state'] != 'ready':
        return None
    stamp = '' if row['converted_at'] is None else str(row['converted_at'])
    digits = ''.join(ch for ch in stamp if ch.isdigit())
    return f"/models/{row['id']}.glb?v={digits}"


def _still_url(db, row):
    if models3d.still_path(db, row['id']) is None:
        return None
    return f"/models/{row['id']}/still.png?v={models3d.converted_digits(row)}"


def _model_entry(row, still_url):
    return {
        'id': row['id'],
        'title': row['title'],
        'flags': row['flags'],
        'author': row['author'],
        'licence': row['licence'],
        'omr_url': row['omr_url'],
        'state': row['state'],
        'triangles': row['triangles'],
        'converted_at': row['converted_at'],
        'display_url': _display_url(row),
        'still_url': still_url,
    }


@route('/sets/by-number/<no>/models')
def get_sets_by_number_by_no_models(no):
    provider, kind = items.numbered('set')
    db = database()
    with items.snapshot(db):
        set_item = items.resolve(db, provider, kind, no, request.args.get('color')).get_json()['data']
        rows = models3d.for_item(db, set_item['id'])
        none_row = next((row for row in rows if row['state'] == 'none'), None)
        checked = str(none_row['fetched_at'])[:10] if none_row and none_row['fetched_at'] else None
        models = [_model_entry(row, _still_url(db, row)) for row in rows if row['state'] != 'none']
        return jsonify(data=clean(_json_safe({
            'models': models,
            'checked': checked,
            'no_model': none_row is not None,
        }), secret_values()))


@route('/sets/by-number/<no>/share-card')
def get_sets_by_number_by_no_share_card(no):
    provider, kind = items.numbered('set')
    db = database()
    with items.snapshot(db):
        set_item = items.resolve(db, provider, kind, no, request.args.get('color')).get_json()['data']
        card = share_card.for_buildable(db, set_item['id'])
        if card is None:
            raise errors.NotFound('No such share card')
        return jsonify(data=clean(_json_safe(card), secret_values()))


@route('/sets/by-number/<no>/models/<id>/match')
def get_sets_by_number_by_no_models_by_id_match(no, id):
    # The share fields measure matched parts/lines and are never a quality score of the model.
    provider, kind = items.numbered('set')
    db = database()
    with items.snapshot(db):
        set_item = items.resolve(db, provider, kind, no, request.args.get('color')).get_json()['data']
        model_id = _model_id(id)
        row = models3d.get(db, model_id)
        if row is None or row['item_id'] != set_item['id'] or row['state'] != 'ready':
            raise errors.NotFound('No such model')
        report = models3d.match_report(db, model_id)
        if report is None:
            raise errors.NotFound('No such model')
        return jsonify(data=clean(_json_safe(report), secret_values()))


@route('/sets/by-number/<no>/models/<id>/buildable')
def get_sets_by_number_by_no_models_by_id_buildable(no, id):
    provider, kind = items.numbered('set', 'donors', 'disassembled')
    switches = {name: bool(flag(request.args, name)) for name in ('donors', 'disassembled')}
    db = database()
    with items.snapshot(db):
        set_item = items.resolve(db, provider, kind, no, request.args.get('color')).get_json()['data']
        model_id = _model_id(id)
        row = models3d.get(db, model_id)
        if row is None or row['item_id'] != set_item['id'] or row['state'] != 'ready':
            raise errors.NotFound('No such model')
        state = models3d.buildable(db, model_id, **switches)
        if state is None:
            raise errors.NotFound('No such model')
        return jsonify(data=clean(_json_safe(state), secret_values()))


@route('/sets/by-number/<no>/models/<id>/sections')
def get_sets_by_number_by_no_models_by_id_sections(no, id):
    unknown = set(request.args) - {'provider', 'color', 'copy'}
    if unknown:
        raise errors.UnknownFilter('Unknown filter: ' + ', '.join(sorted(unknown)))
    provider = request.args.get('provider', items.DEFAULT_PROVIDER)
    kind = 'set'
    db = database()
    with items.snapshot(db):
        set_item = items.resolve(db, provider, kind, no, request.args.get('color')).get_json()['data']
        model_id = _model_id(id)
        row = models3d.get(db, model_id)
        if row is None or row['item_id'] != set_item['id'] or row['state'] != 'ready':
            raise errors.NotFound('No such model')
        copy_id = None
        if request.args.get('copy'):
            copy_row = collection.instance(db, 'copy', text_id(request.args['copy'], 'model'))
            if copy_row is None or copy_row['item_id'] != set_item['id'] or copy_row['archived_at']:
                raise errors.NotFound('No such model')
            copy_id = str(copy_row['id'])
        result = models3d.sections(db, model_id, copy_id=copy_id)
        if result is None:
            raise errors.NotFound('No such model')
        return jsonify(data=clean(_json_safe(result), secret_values()))


@route('/sets/by-number/<no>/models/<id>/steps')
def get_sets_by_number_by_no_models_by_id_steps(no, id):
    unknown = set(request.args) - {'provider', 'color', 'copy', 'sub'}
    if unknown:
        raise errors.UnknownFilter('Unknown filter: ' + ', '.join(sorted(unknown)))
    provider = request.args.get('provider', items.DEFAULT_PROVIDER)
    kind = 'set'
    sub = request.args.get('sub')
    if sub not in (None, '', 'whole', 'main'):
        if not (sub.isascii() and sub.isdigit() and len(sub) <= 6 and int(sub) >= 1):
            raise errors.ValidationFailed('sub must be whole, main or a sub-model number')
    db = database()
    with items.snapshot(db):
        set_item = items.resolve(db, provider, kind, no, request.args.get('color')).get_json()['data']
        model_id = _model_id(id)
        row = models3d.get(db, model_id)
        if row is None or row['item_id'] != set_item['id'] or row['state'] != 'ready':
            raise errors.NotFound('No such model')
        copy_id = None
        if request.args.get('copy'):
            copy_row = collection.instance(db, 'copy', text_id(request.args['copy'], 'model'))
            if copy_row is None or copy_row['item_id'] != set_item['id'] or copy_row['archived_at']:
                raise errors.NotFound('No such model')
            copy_id = str(copy_row['id'])
        result = models3d.steps(db, model_id, copy_id=copy_id, sub=sub)
        if result is None:
            raise errors.NotFound('No such model')
        return jsonify(data=clean(_json_safe(result), secret_values()))


@route('/sets/by-number/<no>/models/<id>/places')
def get_sets_by_number_by_no_models_by_id_places(no, id):
    unknown = set(request.args) - {'provider', 'part', 'color'}
    if unknown:
        raise errors.UnknownFilter('Unknown filter: ' + ', '.join(sorted(unknown)))
    provider = request.args.get('provider', items.DEFAULT_PROVIDER)
    part = request.args.get('part')
    color = request.args.get('color')
    if not part:
        raise errors.ValidationFailed('part is required')
    has_color = color not in (None, '')
    db = database()
    with items.snapshot(db):
        set_item = items.resolve(db, provider, 'set', no, None).get_json()['data']
        model_id = _model_id(id)
        row = models3d.get(db, model_id)
        if row is None or row['item_id'] != set_item['id'] or row['state'] != 'ready':
            raise errors.NotFound('No such model')
        if models3d.sidecar(db, model_id) is None:       # a ready row whose file is missing or cut off is not a model that lacks the part
            raise errors.NotFound('No such model')
        if has_color:
            try:
                found = items.resolve(db, provider, 'part', part, color).get_json()['data']
            except errors.NotFound:
                try:
                    items.resolve(db, provider, 'minifigure', part, None)
                except errors.NotFound:
                    raise errors.NotFound(f'No part {part} at {provider}') from None
                raise errors.ValidationFailed('A minifigure has no color') from None
            color_id = found['color']['id']
            color_name = found['color']['name']
        else:
            try:
                items.resolve(db, provider, 'part', part, None)
            except errors.NotFound:
                pass
            except errors.Ambiguous:                 # a number shared by several parts is still a part
                raise errors.ValidationFailed('A part needs a color') from None
            else:
                raise errors.ValidationFailed('A part needs a color')
            try:
                found = items.resolve(db, provider, 'minifigure', part, None).get_json()['data']
            except errors.NotFound:
                raise errors.NotFound(f'No minifigure {part} at {provider}') from None
            color_id = None
            color_name = None
        result = models3d.part_places(db, model_id, found['id'], color_id)
        return jsonify(data=clean(_json_safe({
            'part_number': part,
            'color_name': color_name,
            'positions': result['positions'],
            'first_step': result['first_step'],
            'count': result['count'],
        }), secret_values()))


@route('/sets/by-number/<no>/models/<id>/instances/<n>')
def get_sets_by_number_by_no_models_by_id_instances_by_n(no, id, n):
    unknown = set(request.args) - {'provider', 'color', 'copy'}
    if unknown:
        raise errors.UnknownFilter('Unknown filter: ' + ', '.join(sorted(unknown)))
    provider = request.args.get('provider', items.DEFAULT_PROVIDER)
    kind = 'set'
    db = database()
    with items.snapshot(db):
        set_item = items.resolve(db, provider, kind, no, request.args.get('color')).get_json()['data']
        model_id = _model_id(id)
        row = models3d.get(db, model_id)
        if row is None or row['item_id'] != set_item['id'] or row['state'] != 'ready':
            raise errors.NotFound('No such model')
        pos = integer_id(n, 'model')
        copy_id = None
        if request.args.get('copy'):
            copy_row = collection.instance(db, 'copy', text_id(request.args['copy'], 'model'))
            if copy_row is None or copy_row['item_id'] != set_item['id'] or copy_row['archived_at']:
                raise errors.NotFound('No such model')
            copy_id = str(copy_row['id'])
        info = model_instance.instance(db, collection, set_item['id'], model_id, pos, copy_id=copy_id)
        if info is None:
            raise errors.NotFound('No such model')
        item_id = info['item_id']
        colour_id = info['colour_id'] if info['tied'] else None
        book = bodies(db, items=[item_id], colors=[colour_id])
        body = {
            'tied': bool(info['tied']),
            'item': book.item(item_id) if item_id is not None else None,
            'color': book.color(colour_id),
            'ldraw_id': info['ldraw_id'],
            'colour_code': info['colour_code'],
            'printed': info['printed'],
            'cause': info['cause'],
            'quantity': info['quantity'],
            'instances': info['instances'],
            'missing': info['missing'] if copy_id is not None else None,
            'have': info['have'] if copy_id is not None else None,
        }
        return jsonify(data=clean(_json_safe(body), secret_values()))


@route('/models/parts-list', 'POST')
def post_models_parts_list():
    """Extract and resolve the parts list of an uploaded LDraw model or Studio .io file (#1494, #1496)."""
    name = request.args.get('name', '')
    data = request.get_data()
    if name.lower().endswith('.io'):
        payload = data
    else:
        try:
            payload = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('Model file must be valid UTF-8 text') from None
    db = database()
    with items.snapshot(db):
        return jsonify(data=clean(model_parts.read(db, payload, name), secret_values()))
