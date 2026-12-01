"""#43 Printable lists and CSV: missing parts, Part Runner results and the wishlist."""
from datetime import date
import sqlite3

from flask import abort, current_app, render_template, request, url_for
from .safe_errors import public
from flask_login import login_required

from .views import web_page

KINDS = {'missing': 'Missing parts', 'picker': 'Part Runner', 'wishlist': 'Wishlist'}


def _rows(kind, grouped=False):
    """`(rows, copies, grouping)`. With `grouped` (the print page) every part row carries its `group` and `grouping` is the saved mode; the CSV does not group."""
    from ..core import list_exports, part_groups
    from ..core.admin import database
    from .admin_ops import brickwork_path
    with database(brickwork_path(), read_only=True) as db:
        if kind == 'missing':
            copies = request.args.getlist('copy')
            if not copies:
                raise ValueError('Choose the sets whose missing parts to list')
            rows = list_exports.missing(db, copies)
        elif kind == 'picker':
            copies = request.args.getlist('copy')
            if not copies:
                raise ValueError('Choose the sets to pick parts for')
            rows = list_exports.picker(db, copies, request.args.getlist('rank') or None)
        else:
            copies, rows = [], list_exports.wishlist(db, request.args.get('list', 'all'))
        grouping = part_groups.mode(db) if grouped else 'none'
        part_groups.annotate(db, rows, grouping, is_part=lambda row: row.get('item_type') == 'P')       # #315: a figure or a set stays outside the sections
        return rows, copies, grouping


@web_page.get('/lists/<kind>/print')
@login_required
def bw_list_print(kind):
    if kind not in KINDS:
        abort(404)
    error, rows, copies, grouping = None, [], [], 'none'
    try:
        rows, copies, grouping = _rows(kind, grouped=True)
        from ..core import part_groups
        outside, found = part_groups.sections(rows, grouping)
    except (ValueError, sqlite3.Error) as exc:
        error = public(exc, 'Brick Work database is not available · try again')
        outside, found = [], []
    pictures = request.args.get('pictures', '1') != '0'
    from .ui import passthrough_args
    args = passthrough_args('kind')
    args['pictures'] = ['0' if pictures else '1']
    toggle_url = url_for('web.bw_list_print', kind=kind, **args)
    back_url = (url_for('web.bw_planning', screen='complete-sets') if kind == 'missing'
                else url_for('web.bw_picker', copy=copies, pick='1') if kind == 'picker'
                else url_for('web.bw_planning', screen='wishlist', list=request.args.get('list', 'all')))
    response = current_app.make_response(render_template('web/toni/web/bw_print_list.html', kind=kind, title=KINDS[kind],
        rows=rows, outside=outside, sections=found, copies=copies, error=error, pictures=pictures, today=date.today().isoformat(),
        total=sum(r['quantity'] or 0 for r in rows), toggle_url=toggle_url, back_url=back_url, csv_url=url_for('web.bw_list_csv', kind=kind, **passthrough_args('kind'))))
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.get('/lists/<kind>.csv')
@login_required
def bw_list_csv(kind):
    from ..core import errors, list_exports
    from ..core.admin import database
    from ..core.known_secrets import known_secrets
    from .admin_ops import brickwork_path
    if kind not in KINDS:
        abort(404)
    try:
        rows, _, _ = _rows(kind)
        with database(brickwork_path(), read_only=True) as db:
            secrets = known_secrets(db)
        content = list_exports.to_csv(kind, rows, secrets=secrets)
    except errors.Conflict as exc:
        return current_app.response_class(public(exc, 'Could not build this list · try again'), status=409, mimetype='text/plain')
    except (ValueError, sqlite3.Error) as exc:
        return current_app.response_class(public(exc, 'Could not build this list · try again'), status=400, mimetype='text/plain')
    response = current_app.response_class(content, mimetype='text/csv')
    response.headers['Content-Disposition'] = f'attachment; filename=brickwork-{kind}-{date.today().isoformat()}.csv'
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.get('/workbench/orders/export.csv')
@login_required
def bw_orders_export():
    """#44: order lines or a per-order summary as CSV, for a date range and a store."""
    from ..core import errors, order_exports
    from ..core.admin import database
    from ..core.known_secrets import known_secrets
    from .admin_ops import brickwork_path
    kind = request.args.get('kind', 'lines')
    try:
        with database(brickwork_path(), read_only=True) as db:
            data = order_exports.rows(db, kind, request.args.get('from') or None, request.args.get('to') or None,
                                      request.args.get('store') or None)
            secrets = known_secrets(db)
    except (ValueError, sqlite3.Error) as exc:
        return current_app.response_class(public(exc, 'Could not build this list · try again'), status=400, mimetype='text/plain')
    try:
        content = order_exports.to_csv(kind, data, secrets=secrets)
    except errors.Conflict as exc:
        return current_app.response_class(public(exc, 'Could not build this list · try again'), status=409, mimetype='text/plain')
    response = current_app.response_class(content, mimetype='text/csv')
    response.headers['Content-Disposition'] = f'attachment; filename=brickwork-orders-{kind}-{date.today().isoformat()}.csv'
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.get('/workbench/what-is-this')
@login_required
def bw_what_is_this():
    """#45: identify a part or minifigure by photo and see what you already have of it."""
    from .views import bw_add_token, bw_collection_editable
    from .setup_state import key_missing
    response = current_app.make_response(render_template('web/toni/web/bw_what_is_this.html', csrf_token=bw_add_token(),
        can_edit=bw_collection_editable(), detect_url=url_for('web.bw_inventory_detect')))
    response.headers['Cache-Control'] = 'no-store'
    return response
