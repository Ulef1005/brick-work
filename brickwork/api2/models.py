"""3D set model reads (#1100 slice 4)."""
from flask import jsonify, request

from ..core import errors, models3d
from . import database, items, route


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
        return jsonify(data=_json_safe(report))
