"""The Export page (issue #523, slice 2): one stateless GET flow for every file Brick Work writes.

The choices are in the query string, the file is built on each request from `core.export_page`, and no step can
change the collection: opening a step directly works. A download writes its receipt (#518), for the Sync hub's Last
export, after the file is built; the database download also writes `admin_ops.tools_export`'s own export event. A
read-only instance writes neither.
"""
import logging
import sqlite3
from datetime import datetime, timezone

from flask import Response, redirect, request, url_for
from flask_login import login_required

from ..core import export_page as service
from ..core import price_settings
from ..core.errors import UnknownFilter
from .safe_errors import public
from .sync_common import _page, _unavailable
from .views import no_store, text_error, web_page

_log = logging.getLogger(__name__)


def _db(kind=None):
    """A read-only connection: no export step may write to the collection; only the audit events of a
    download are written (see the module docstring), on connections of their own. A missing database raises what
    `_unavailable` turns into the setup notice (#68), as on the other Sync pages. A backup works without the
    catalogue attached (as `admin_ops.tools_export` does); every other kind keeps the usual requirement."""
    from contextlib import closing
    from ..core.connect import connect
    from .admin_ops import brickwork_path
    return closing(connect(brickwork_path(), read_only=True, require_catalogue=(kind != 'database')))


STEPS = ('Choose what', 'Choose format', 'Preview', 'Run', 'Result')
TEMPLATE = 'web/toni/web/bw_sync_export.html'


def _now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def _price():
    """The 'Purchase price where known' tick: on unless `price=0`. A hidden field submits 0 when it is unticked."""
    given = request.args.getlist('price')
    return '1' in given if given else True


def _scope_params():
    """The list query string, ready for the next step's form or URL (#470)."""
    if not request.args.get('from'):
        return {}
    out = {}
    for key in request.args:
        if not (key in ('from', 'q') or key.startswith('f_')):
            continue
        if key == 'f_flag':
            values = list(dict.fromkeys(value for value in request.args.getlist(key) if value))
            if values:
                out[key] = values[0] if len(values) == 1 else values
        else:
            value = request.args.get(key)
            if value:
                out[key] = value
    return out


def _render(screen, step, **context):
    label = 'Export' if screen == 'pick' else 'Export · ' + service.KINDS[context['kind']]['label']
    return _page(TEMPLATE, title=label, label=label,
                 steps=STEPS, step=step, screen=screen, **context)


def _missing_counts(choices):
    return dict(sets=len(choices), parts=sum(entry['parts'] for entry in choices))


def _orders_copies(available, given):
    """The runner's copy ids that are copies with missing parts, in request order (repeats once)."""
    known = {str(entry['id']) for entry in available}
    out = []
    for value in given:
        ident = str(value)                                  # copy ids are text (UUIDs), not numbers
        if ident in known and ident not in out:
            out.append(ident)
    return out


def _loose_stock(db):
    """The Repair setting 'use loose stock': `planning.repair_totals` takes loose stock off only when it is on (#523)."""
    return bool(price_settings.read(db)['repair_use_loose_stock'])


def _complete_sections(offered=None):
    """Selected sections from `sections=...`, defaulting to all offered sections when `sections` is absent."""
    valid = [ident for ident, _label in (offered if offered is not None else service.COMPLETE_SECTIONS)]
    if 'sections' not in request.args:
        return valid
    raw = [value.strip() for value in request.args.getlist('sections')]
    picked = [value for value in raw if value]
    unknown = [value for value in picked if value not in valid]
    if unknown:
        raise ValueError('Choose sections from: ' + ', '.join(valid))
    if not picked:
        raise ValueError('Choose at least one section')
    wanted = set(picked)
    return [ident for ident in valid if ident in wanted]


def _orders_pick(choices):
    """The orders pick ('order' or 'runner', unchecked) and the `order` asked for; the single place, use it rather than writing a copy."""
    given_pick = request.args.get('pick')
    given_order = request.args.get('order')
    pick = 'runner' if 'runner' in (given_pick, given_order) else given_pick or 'order'
    if not choices and given_pick is None and given_order is None:
        pick = 'runner'                                     # with nothing saved there is no order to pick
    return pick, given_order


def _export_name(kind, fmt, named):
    """The (name, auto_name) of the Name field, both empty for a link format; the single place, use it rather than writing a copy."""
    if fmt in service.KINDS[kind]['link_formats']:
        return '', ''
    auto_name = service.default_name(kind, fmt, named, datetime.now(timezone.utc).date())
    posted_name = request.args.get('name') or ''
    posted_auto = request.args.get('auto_name') or ''
    return (posted_name if (posted_name and posted_name != posted_auto) else auto_name), auto_name


def _shown_sections(offered=None):
    """The sections a bad link still shows ticked: all offered when `sections` is absent, else the valid ones asked for."""
    valid = [ident for ident, _label in (offered or service.COMPLETE_SECTIONS)]
    if 'sections' not in request.args:
        return valid
    wanted = {value.strip() for value in request.args.getlist('sections') if value.strip() in valid}
    return [ident for ident in valid if ident in wanted]


def _bad(exc, fallback, kind):
    """A bad choice comes back as the kind's choose screen, with the warning in its banner and status 400."""
    # New branches go into its helpers, not back into the body.
    info = service.KINDS.get(kind)
    if info is None:                                       # an unknown kind: back to the picker, never a silent swap
        return no_store(_render('pick', 1, kinds=service.KINDS, error=public(exc, fallback))), 400
    runner_choices, loose_stock, wish_count = [], False, 0
    try:
        with _db(kind) as db:
            choices = service.choices(db, kind)             # still offer the live lists to choose from
            if kind == 'own_csv':
                wish_count = len(service.choices(db, 'wishlist'))
            if kind == 'missing':
                loose_stock = _loose_stock(db)
            if kind == 'orders':
                runner_choices = service.choices(db, 'missing')
    except ValueError:
        choices = []
    param = info['choice_param']
    formats = info['formats']
    asked = request.args.get(param) if param else None
    matched = next((entry['id'] for entry in choices if asked is not None and str(entry['id']) == str(asked)), None)
    if matched is None and kind in ('own_csv', 'formats'):
        matched = info['default_table']                    # a bad choice still shows a whole table
    scope = request.args.get('scope') if request.args.get('scope') in ('all', 'one') else 'all'
    fmt = request.args.get('format') if request.args.get('format') in formats else next(iter(formats))
    pick, copies = None, []
    offered = [(entry['id'], entry['name']) for entry in choices] if kind == 'complete' else ()
    sections = _shown_sections(offered) if kind == 'complete' else []
    if kind == 'orders':
        pick = _orders_pick(choices)[0]
        copies = _orders_copies(runner_choices, request.args.getlist('copy'))
        named = 'runner' if pick == 'runner' else next((entry['label'] for entry in choices if entry['id'] == matched), '')
    else:
        named = matched
    name, auto_name = _export_name(kind, fmt, named)
    return _render('choose', 1, kind=kind, kinds=service.KINDS, choices=choices,
                   choice=matched if matched is not None else ('' if kind != 'orders' else 'runner' if pick == 'runner' else ''),
                   scope=scope, every_set=_missing_counts(choices) if kind == 'missing' else None, loose_stock=loose_stock,
                   wish_count=wish_count, pick=pick, copies=copies, runner_choices=runner_choices,
                   sections=sections, chosen_labels=[], locked=service.COMPLETE_LOCKED if kind == 'complete' else (),
                   fmt=fmt, name=name, auto_name=auto_name, price=_price(), built=None, finished=None,
                   scope_line=None, scope_params=_scope_params() if isinstance(exc, UnknownFilter) else {},
                   error=public(exc, fallback)), 400


def _choice_orders(db, info, choices, screen):
    """(choice, build_choice, extras) for the orders kind: one saved order, or the Part Runner's copies."""
    pick, given_order = _orders_pick(choices)
    if pick not in ('order', 'runner'):
        raise ValueError('Choose an order')
    runner_choices = service.choices(db, 'missing')  # the copies with gaps the Part Runner lists
    if pick == 'runner':
        copies = _orders_copies(runner_choices, request.args.getlist('copy'))
        if copies:
            build_choice = copies
        elif screen == 'choose':
            build_choice = None                          # an empty build, with no refusal on this screen
        else:
            raise ValueError('Choose at least one set')
        return 'runner', build_choice, dict(pick=pick, copies=copies, runner_choices=runner_choices)
    if given_order in (None, '', 'runner'):
        choice = choices[0]['id'] if choices else None
    else:
        choice = next((entry['id'] for entry in choices if str(entry['id']) == str(given_order)), None)
        if choice is None:
            raise ValueError('Choose an order')
    return choice, choice, dict(pick=pick, runner_choices=runner_choices)


def _choice_missing(db, info, choices, screen):
    """(choice, build_choice, extras) for the missing-parts kind: every set, or the one copy asked for."""
    scope = request.args.get('scope') or 'all'
    if scope not in ('all', 'one'):
        raise ValueError('Choose a set with missing parts')
    asked = request.args.get(info['choice_param'])
    matched = next((entry['id'] for entry in choices if asked is not None and str(entry['id']) == str(asked)), None)
    if scope == 'one':
        if not choices or (asked is not None and asked != '' and matched is None):
            raise ValueError('Choose a set with missing parts')
        choice = matched if matched is not None else choices[0]['id']
        return choice, choice, dict(scope=scope)
    return matched if matched is not None else (choices[0]['id'] if choices else None), 'all', dict(scope=scope)


def _choice_table(db, info, choices, screen):
    """(choice, build_choice, extras) for the whole-collection table kinds (own_csv, formats)."""
    valid = {entry['id'] for entry in choices}
    asked = request.args.get(info['choice_param'])
    if asked is None:
        choice = info['default_table']                  # no table asked for: the frame's default
    elif asked not in valid:
        raise ValueError('Choose what to export')       # a bad table is never silently swapped
    else:
        choice = asked
    return choice, choice, {}


def _choice_sections(db, info, choices, screen):
    """(choice, build_choice, extras) for the complete export: the sections ticked."""
    offered = [(entry['id'], entry['name']) for entry in choices]
    sections = _complete_sections(offered)
    return None, sections, dict(sections=sections)


def _choice_list(db, info, choices, screen):
    """(choice, build_choice, extras) for the kinds with one list to pick from (wishlist) or none (database, insurance)."""
    param = info['choice_param']
    if param is None:
        return None, None, {}                         # a whole-database backup has no list to choose from
    if not choices:
        raise ValueError('Add a wishlist before exporting')
    choice = request.args.get(param) or choices[0]['id']
    return choice, choice, {}


_CHOICES = {'orders': _choice_orders, 'missing': _choice_missing, 'own_csv': _choice_table,
            'formats': _choice_table, 'complete': _choice_sections}


def _state(db, kind, make=None, screen=None):
    """Read the query string, fill in the defaults and prepare the payload once for this request.

    `screen` is the page being rendered: on `choose` an unticked runner is a valid empty selection (its build is
    empty); the later steps still refuse to build it, as the file route has always done.
    """
    # New branches go into its helpers, not back into the body.
    info = service.KINDS.get(kind)
    if info is None:
        raise ValueError('Choose what to export')
    choices = service.choices(db, kind)
    wish_count = len(service.choices(db, 'wishlist')) if kind == 'own_csv' else 0
    extras = dict(scope=None, pick=None, copies=[], runner_choices=[], sections=[])
    choice, build_choice, more = _CHOICES.get(kind, _choice_list)(db, info, choices, screen)
    extras.update(more)
    scope, pick, sections = extras['scope'], extras['pick'], extras['sections']
    current = None if (kind == 'missing' and scope == 'all') else next((entry for entry in choices if entry['id'] == choice), None)
    fmt = request.args.get('format') or next(iter(info['formats']))
    price = _price()
    named = 'runner' if (kind == 'orders' and pick == 'runner') else current['label'] if (kind == 'orders' and current) else choice
    name, auto_name = _export_name(kind, fmt, named)
    safe = '' if fmt in info['link_formats'] else service.safe_name(name, fmt, kind)   # a link format has no file
    scope_params = _scope_params() if kind == 'formats' else {}
    scope_line, options = None, {}
    if scope_params:
        filters = {key[2:]: value for key, value in scope_params.items() if key.startswith('f_')}
        ids, scope_line = service.collection_scope(db, choice, scope_params['from'], scope_params.get('q', ''), filters)
        if ids is None:
            scope_params = {}                              # another table drops the list scope
        else:
            options['ids'] = ids
    built = (make or service.summary)(db, kind, build_choice, fmt, price=price, **options)
    chosen_labels = [entry['name'] for entry in choices if entry['id'] in sections] if kind == 'complete' else []
    return dict(kind=kind, kinds=service.KINDS, choices=choices, choice=choice, scope=scope,
                scope_line=scope_line, scope_params=scope_params,
                every_set=_missing_counts(choices) if kind == 'missing' else None,
                loose_stock=_loose_stock(db) if kind == 'missing' else False,
                wish_count=wish_count, pick=pick, copies=extras['copies'], runner_choices=extras['runner_choices'],
                sections=sections, chosen_labels=chosen_labels,
                locked=service.COMPLETE_LOCKED if kind == 'complete' else (),
                fmt=fmt, name=name, auto_name=auto_name, price=price, safe=safe, built=built, current=current)


@web_page.get('/workbench/sync/export')
@login_required
@_unavailable
def bw_export_page():
    return no_store(_render('pick', 1, kinds=service.KINDS))


@web_page.get('/workbench/sync/export/go')
@login_required
@_unavailable
def bw_export_go():
    """Send a chosen kind on to its first step; an unknown choice returns to the picker with a 400."""
    kind = request.args.get('kind')
    if kind in service.KINDS:
        params = _scope_params() if kind == 'formats' else {}
        choice_param = service.KINDS[kind]['choice_param']
        if params and choice_param in request.args:
            params[choice_param] = request.args[choice_param]
        return no_store(redirect(url_for('web.bw_export_choose', kind=kind, **params)))
    response = _render('pick', 1, kinds=service.KINDS,
                       error=public(ValueError('Choose what to export'), 'Choose what to export'))
    response.status_code = 400
    return no_store(response)


@web_page.get('/workbench/sync/export/<kind>')
@login_required
@_unavailable
def bw_export_choose(kind):
    try:
        with _db(kind) as db:
            state = _state(db, kind, screen='choose')
    except (ValueError, UnknownFilter) as exc:
        return _bad(exc, 'This export could not be prepared', kind)
    return no_store(_render('choose', 1, **state))


@web_page.get('/workbench/sync/export/<kind>/preview')
@login_required
@_unavailable
def bw_export_preview(kind):
    try:
        with _db(kind) as db:
            state = _state(db, kind, screen='preview')
    except (ValueError, UnknownFilter) as exc:
        return _bad(exc, 'The preview could not be read', kind)
    return no_store(_render('preview', 3, **state))


@web_page.get('/workbench/sync/export/<kind>/result')
@login_required
@_unavailable
def bw_export_result(kind):
    try:
        with _db(kind) as db:
            state = _state(db, kind, screen='result')
    except (ValueError, UnknownFilter) as exc:
        return _bad(exc, 'This export is not available', kind)
    return no_store(_render('result', 5, finished=_now(), **state))


def _record_export(kind, fmt):
    """Record one export receipt on a short write connection after the file is built; failures never block the download.
    A read-only instance writes nothing, not even this event (#68), as `admin_ops` does for the database export."""
    from contextlib import closing
    from ..api import read_only
    if read_only() or request.method != 'GET' or request.headers.get('Sec-Fetch-Site') == 'cross-site':
        return   # a HEAD or a cross-site navigation is not the person's own download
    from ..core.admin import audit
    from ..core.connect import connect
    from ..core.transaction import transaction
    from .admin_ops import brickwork_path
    try:
        with closing(connect(brickwork_path(), require_catalogue=(kind != 'database'))) as db:
            with transaction(db):
                audit(db, 'export:' + kind, 'receipt', new={'format': fmt})
    except Exception:
        _log.exception('Failed to record export receipt for %s (%s)', kind, fmt)


@web_page.get('/workbench/sync/export/<kind>/file')
@login_required
@_unavailable
def bw_export_file(kind):
    info = service.KINDS.get(kind)
    if info is not None:
        fmt = request.args.get('format') or next(iter(info['formats']))
        if fmt in info['link_formats']:
            return no_store(redirect(url_for('web.bw_insurance_report', print=1, **({} if _price() else {'price': '0'}))))
    try:
        with _db(kind) as db:
            began = not db.in_transaction                  # one read snapshot, as `summary()` has: the lines and the totals come from one state
            if began:
                db.execute('BEGIN')
            try:
                state = _state(db, kind, make=service.build, screen='file')
            finally:
                if began:
                    db.rollback()
    except UnknownFilter as exc:
        response, status = _bad(exc, 'This export is not available', kind)
        return no_store(response), status
    except (ValueError, sqlite3.Error, OSError) as exc:
        return no_store(text_error(exc, 'This export is not available', 400))
    response = Response(state['built']['content'], mimetype=state['built']['mimetype'])
    response.headers['Content-Disposition'] = 'attachment; filename=' + state['safe']
    _record_export(kind, fmt)
    return no_store(response)
