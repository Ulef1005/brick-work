"""Brick Work v3 browser routes, backed solely by the core store."""
import json
import re
import sqlite3
import time
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
from werkzeug.exceptions import HTTPException

from .admin_ops import open_collection as _database
from .formatting import plural
from .safe_errors import public
from .sync_common import _guard, _same_origin
from ..store4.errors import Store4Error
from flask import Blueprint, abort, current_app, g, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import login_required

web_page = Blueprint('web', __name__)


def no_store(response):
    """The single place that marks a response not to be stored; use it rather than writing the header again."""
    response.headers['Cache-Control'] = 'no-store'
    return response


def render_no_store(template, **context):
    """The single place that renders a template as a no-store page; use it rather than writing a copy."""
    return no_store(current_app.make_response(render_template(template, **context)))


def csv_download(content, filename):
    """The single place that answers a CSV file download (disposition, mimetype, no-store); use it rather than writing a copy."""
    response = current_app.response_class(content, mimetype='text/csv')
    response.headers['Content-Disposition'] = f'attachment; filename={filename}'
    return no_store(response)


def text_error(exc, fallback, status):
    """The single place that answers a failed download with a plain-text error; use it rather than writing a copy."""
    return current_app.response_class(public(exc, fallback), status=status, mimetype='text/plain')


@web_page.before_request
def bw_read_only_guard():
    """A read-only instance refuses every browser write, as the API does (one rule for all routes)."""
    from ..api import read_only
    # Reads that use POST stay available: a BrickLink XML export of selected copies, and a database
    # check (on a read-only instance it runs read-only and stores nothing).
    if request.endpoint == 'web.bw_planning_write' and (request.view_args or {}).get('action') == 'export':
        return
    if request.endpoint == 'web.bw_admin_write' and (request.view_args or {}).get('page') == 'database':
        return
    # Signing out everywhere and confirming who you are (#2039) change no data of the collection, and a
    # stolen sign-in must be endable on a read-only instance too.
    if request.endpoint in ('web.bw_sign_out_everywhere', 'web.bw_confirm_check'):
        return
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and read_only():
        abort(403, 'Changes are switched off on this instance')


@web_page.record_once
def install_ui(state):
    from .ui import install
    install(state.app)


def web_manifest():
    """Root-scoped install metadata; explicit theme follows the persisted picker."""
    import json
    from .ui import ROOT
    data = json.loads((ROOT / 'static/brickwork/manifest.webmanifest').read_text())
    if request.args.get('theme') == 'dark':
        data.update(theme_color='#1F2322', background_color='#1F2322')
    response = jsonify(data)
    response.mimetype = 'application/manifest+json'
    response.headers['Cache-Control'] = 'no-cache'
    return response


def shell_worker():
    """Version the precache by its contents, once per application start."""
    import hashlib
    import json
    import re
    from flask import Response
    from .ui import ROOT
    source = current_app.extensions.get('web_shell_worker')
    if source is None:
        source = (ROOT / 'static/web/toni/sw.js').read_text()
        assets = json.loads(re.search(r'const ASSETS = (\[.*?\]);', source, re.S)[1])
        digest = hashlib.sha256()
        for path in sorted(assets):
            data = (ROOT / path.lstrip('/')).read_bytes()
            digest.update(path.encode('utf-8') + b'\0')
            digest.update(len(data).to_bytes(8, 'big'))
            digest.update(data)
        source = source.replace('__ASSET_VERSION__', digest.hexdigest()[:16])
        current_app.extensions['web_shell_worker'] = source
    response = Response(source, mimetype='text/javascript')
    response.headers['Service-Worker-Allowed'] = '/'
    response.headers['Cache-Control'] = 'no-cache'
    return response


@web_page.get('/manage/tools')
def bw_tools():
    return bw_admin('hub')


@web_page.get('/manage/<page>')
@login_required
def bw_admin(page):
    from . import admin_ops
    titles = {'hub': 'Tools & Admin', 'catalogues': 'Catalogues & keys', 'jobs': 'Jobs',
              'refresh': 'Bulk refresh prices', 'unresolved': 'Unresolved items',
              'statistics': 'Statistics', 'values': 'Values', 'database': 'Database',
              'settings': 'Settings', 'appearance': 'Appearance', 'about': 'About', 'history': 'Identify history',
              'instructions': 'Instruction files', **admin_ops.CATALOGUE_PAGES}
    if page not in titles:
        abort(404)
    group = request.args.get('group', 'owners')
    error, data, folder = None, None, None
    try:
        if page in admin_ops.CATALOGUE_PAGES:
            data = admin_ops.catalogue_pages(page)
        elif page not in ('appearance', 'about'):
            data = admin_ops.tools_read(page, group)
            from ..core.admin import display
            data = display(data)
            if page == 'hub':
                from . import setup_state
                flow = setup_state.first_run(bw_collection_editable())
                data['get_started'] = 'done' if flow['finished'] else f"{flow['done']} of {flow['total']} done"
                # #460: the intro card shows only while set-up is open and the install can be edited; Refresh waits for a collection.
                from . import onboarding
                data['show_intro'] = bw_collection_editable() and not flow['finished']
                data['collection_started'] = onboarding.collection_started()
            if page == 'statistics':
                from . import stats_charts
                data['headline'] = stats_charts.headline(data['completeness'])
                data['charts'] = stats_charts.charts(data)
                from . import valuation_views
                try:
                    with _database(read_only=True, require_catalogue=False) as vdb:
                        data['paid_vs_value'] = valuation_views.paid_vs_value(vdb)
                except (sqlite3.Error, OSError, ValueError):
                    data['paid_vs_value'] = dict(state='error')
            if page == 'unresolved':
                data['done'] = identity_undo_offer(request.args.get('done', ''))
                from . import custom_lines
                data['done_line'] = custom_lines.undo_offer(request.args.get('done', ''))
            if page == 'settings':
                from ..core import currency
                with _database(read_only=True, require_catalogue=False) as rdb:
                    data['currency'] = dict(display=currency.display_currency(rdb), rates=currency.listing(rdb))
                    data['labels_address'] = rdb.execute("SELECT value FROM main.setting WHERE key='labels_address'").fetchone()
                    data['labels_address'] = data['labels_address'][0] if data['labels_address'] else ''
                    data['saved'] = settings_undo_offer(rdb, request.args.get('saved', ''))
                data['summary'] = admin_ops.settings_summaries(data)
            if page == 'instructions':
                from ..core import instruction_folder_page
                with _database(read_only=True, require_catalogue=False) as idb:
                    folder = instruction_folder_page.state(idb)
                    instruction_folder_page.mark_booklets(idb, data)
            if page == 'catalogues':
                from ..core import keys as key_store, secrets as key_secrets
                data['view'] = admin_ops.catalogues_view(data, key_store.field_map(), key_secrets.entry_available(),
                                                         session.pop('bw_key_result', None), request.args.get('replace'))
                # #27: where the database and the media (pictures, PDFs) live, read-only.
                import os
                from ..core.media import root_for
                db_file = admin_ops.brickwork_path().resolve()
                data['view']['paths'] = dict(database=str(db_file), media=str(root_for(db_file) / 'data'),
                                             media_custom=bool(os.environ.get('BW_MEDIA_PATH', '').strip()))
    except (ValueError, sqlite3.Error, OSError):
        error = 'Brick Work database is not available. Check BW_DB_PATH and try again.'
    from ..core.pipeline import STEPS, TYPES
    from ..core.items import KIND_TYPE
    from ..core.admin import SOURCE_STEPS
    from ..core import keys, secrets
    return render_no_store('web/toni/web/bw_admin.html',
        page=page, title=titles[page], data=data, error=error, group=group, folder=folder,
        steps=SOURCE_STEPS, item_types=sorted(TYPES), type_letters=sorted(KIND_TYPE.values()), csrf_token=bw_add_token(), can_edit=bw_collection_editable(),
        key_fields=keys.field_map(), key_entry=secrets.entry_available())


def identity_undo_offer(text):
    """`?done=<event id>` on the Unresolved screen: the id when that event is an identity decision that can still be undone, else None."""
    from . import token_rows
    from ..core import undo as undoing
    identifier = token_rows.event_id(text)
    if identifier is None:
        return None
    with _database(read_only=True, require_catalogue=False) as db:
        found = db.execute(f"SELECT 1 FROM main.event e WHERE e.id=? AND {undoing.undoable_sql('e')} AND NOT {undoing.undone_sql('e')} "
                           "AND e.entity_kind IN ('item','item_link','item_provider_status')", (identifier,)).fetchone()
    return identifier if found else None


SETTINGS_ROWS = ('retail-country', 'part-list-grouping', 'part-lists', 'pictures', 'picture-priority', 'source-priority', 'freshness')


def settings_undo_offer(db, text):
    """`?saved=<event id>` on the Settings page: the id when that event is a settings save that can still be undone, else None."""
    from . import token_rows
    from ..core import undo as undoing
    identifier = token_rows.event_id(text)
    if identifier is None:
        return None
    found = db.execute(f"SELECT 1 FROM main.event e WHERE e.id=? AND e.entity_kind='settings' AND e.field='save' AND NOT {undoing.undone_sql('e')}",
                       (identifier,)).fetchone()
    return identifier if found else None


def key_return(source):
    """Where a key action goes back to: the Get started flow's keys step when it came from there (#84), else Catalogues & keys."""
    if request.form.get('back') == 'flow':
        return url_for('web.bw_get_started') + ('#key-' + source if re.fullmatch(r'[a-z_]+', source or '') else '')
    return url_for('web.bw_admin', page='catalogues')


@web_page.post('/manage/<page>')
@login_required
def bw_admin_write(page):
    from ..core import errors
    from ..core.sources.base import SourceError
    from flask import flash
    from . import admin_ops
    from ..core.admin import SOURCE_STEPS
    from ..core.pipeline import STEPS, TYPES
    action = request.form.get('action', '')
    failure_label = {
        'catalogues': {'source': 'Source toggle', 'key_save': 'Source key', 'key_test_save': 'Source key', 'key_remove': 'Source key',
                       'key_undo': 'Source key', 'key_test': 'Source key test'}.get(action, 'Catalogues & keys'),
        'settings': 'Picture refresh' if action == 'pictures' else 'Settings',
        'hub': 'Fan builds' if action == 'fetch_site_builds' else 'Picture refresh',
        'unresolved': 'Identity decision',
        'refresh': 'Price refresh',
        'jobs': 'Job resume' if action == 'resume' else 'Job retry',
        'values': 'Value ' + {'add': 'add', 'rename': 'rename', 'delete': 'delete'}.get(action, 'save'),
        'instructions': 'Instruction rename' if action == 'rename' else 'Instruction fetch' if action == 'fetch_missing' else 'Instruction upload',
    }.get(page, 'Admin action')
    _same_origin()
    bw_add_csrf(request.form)
    saved = None
    if page in admin_ops.CATALOGUE_PAGES:
        return catalogue_write(page, action)
    try:
        if page == 'unresolved':
            if not bw_collection_editable():
                abort(403, 'Changes are switched off on this instance')
            if request.form.get('action') == 'save_batch':      # #1660: the pending choices of the page, saved in one request; JSON answer
                try:
                    from json import loads as load_json      # not `json`: a later import in this function makes that name local
                    changes = load_json(request.form.get('changes') or '[]')
                    return jsonify(admin_ops.tools_write('identity_batch', changes=changes))
                except (errors.BrickWorkError, ValueError, TypeError) as exc:
                    message = str(exc) if isinstance(exc, errors.BrickWorkError) else 'Nothing was saved. Check the values and try again.'
                    return jsonify(error=message, saved=[], refused=[]), 400
            fields = ('item', 'target', 'number', 'link', 'kind', 'provider', 'reason', 'event', 'colour', 'merge', 'stock', 'line', 'by_hand')
            of_line = request.form.get('action') in ('match_line', 'refuse_line') or request.form.get('line_undo') == '1'
            anchor = '#custom-lines' if of_line else ''
            try:
                result = admin_ops.tools_write('identity', action=request.form.get('action', ''),
                                               **{k: request.form.get(k) or None for k in fields})
            except (errors.BrickWorkError, ValueError, TypeError) as exc:
                flash(failure_label + ' · ' + (str(exc) if isinstance(exc, errors.BrickWorkError) else 'Nothing was saved. Check the values and try again.'), 'error')
                return redirect(url_for('web.bw_admin', page='unresolved') + anchor)
            if request.form.get('action') == 'undo':
                flash('Undone', 'success')
                return redirect(url_for('web.bw_admin', page='unresolved') + anchor)
            flash('Saved', 'success')
            for warning in (result.get('warnings') or ()) if isinstance(result, dict) else ():      # #1248: what the kind move did not keep
                flash(warning, 'warning')
            return redirect(url_for('web.bw_admin', page='unresolved', done=result.get('event_id') if isinstance(result, dict) else None) + anchor)
        if page == 'instructions':
            if request.form['action'] == 'fetch_missing':
                if not bw_collection_editable():
                    abort(403, 'Changes are switched off on this instance')
                queued, skipped = admin_ops.tools_write('instruction_fetch')
                bw_start_worker()
                note = f'Queued {len(queued)} identity refreshes'
                if skipped:
                    note += f', {len(skipped)} skipped (no number: {", ".join(skipped[:5])}{" ..." if len(skipped) > 5 else ""})'
                flash(note + ' · This refreshes identities only; no PDFs are downloaded. Upload a PDF to attach one', 'info')
                return redirect(url_for('web.bw_admin', page='instructions'))
            if request.form['action'] == 'rename':
                admin_ops.tools_write('instruction_rename', identifier=int(request.form['id']), label=request.form['label'])
            else:
                upload = request.files['file']
                admin_ops.tools_write('instruction_upload', kind=request.form['item_type'], number=request.form['item_no'],
                    label=request.form['label'], content=upload.stream.read(20 * 1024 * 1024 + 1))
                bw_start_worker()
        elif page == 'values':
            admin_ops.tools_write('value', group=request.form['group'], action=request.form['action'],
                identifier=request.form.get('id'), name=request.form.get('name'), confirmed=request.form.get('confirm') == 'yes')
        elif page == 'database':
            if not bw_collection_editable():
                # Read-only instance: check on a read-only connection and report; nothing is stored or audited.
                from ..core import admin as core_admin
                with _database(read_only=True, require_catalogue=False) as db:
                    result = core_admin.check_all(db)
                findings = len(result['foreign_key_check'])
                ok = core_admin.check_ok(result)
                failed = [c['title'] for c in result['cross_checks'] if not c['ok']]
                flash(('Database check: no problems found' if ok else
                       f"Database check: integrity {', '.join(result['integrity_check'][:3])} · {findings} foreign-key findings"
                       + (f" · {', '.join(failed)} failed" if failed else ''))
                      + ' · not stored, this instance is read-only', 'success' if ok else 'error')
                return redirect(url_for('web.bw_admin', page='database'))
            admin_ops.tools_write('database_check')
            flash('Database check finished', 'success')
            return redirect(url_for('web.bw_admin', page='database'))
        elif page == 'settings' and request.form.get('action') == 'labels_address':
            if not bw_collection_editable():
                abort(403, 'Changes are switched off on this instance')
            from ..core import labels
            with _database(require_catalogue=False) as db:
                saved = labels.save_address(db, request.form.get('labels_address', ''))
            if saved is None:
                flash('Nothing changed', 'success')
            return redirect(url_for('web.bw_admin', page='settings', saved=saved) + '#labels-address')
        elif page in ('hub', 'settings') and request.form.get('action') == 'pictures':
            # #460: the picture dialog lives on Tools & Admin and posts to /manage/hub; /manage/settings still takes the same post.
            if not bw_collection_editable():
                abort(403, 'Changes are switched off on this instance')
            try:
                jobs, count = admin_ops.tools_write('pictures', scope=request.form['scope'], kinds=request.form.getlist('types'),
                    expected_count=request.form.get('expected_count') or None)
            except ValueError as exc:                   # written for people: "N items now match, not M"
                flash('Picture refresh · ' + str(exc), 'error')
                return redirect(url_for('web.bw_tools') + '#refresh')
            bw_start_worker()
            flash(f'{len(jobs)} picture jobs queued for {count} items · No Undo for picture refresh; existing files are kept', 'success')
            return redirect(url_for('web.bw_admin', page='jobs'))
        elif page in ('hub', 'settings') and request.form.get('action') == 'check_models':
            if not bw_collection_editable():
                abort(403, 'Changes are switched off on this instance')
            from ..core import omr_source
            batch, jobs, reason = admin_ops.tools_write('models_check')
            if not jobs and omr_source.adapter() is None:
                flash('No 3D model source is set up, so nothing was queued', 'warning')
            elif not jobs:
                flash({'no_sets': 'There are no sets to look for 3D models.', 'live': '3D models are still being looked up.',
                       'checked': 'All sets are checked. No new 3D models to download.'}[reason], 'info')
            else:
                flash(f'Checking 3D models for {len(jobs)} sets', 'info')
                bw_start_worker()
            return redirect(url_for('web.bw_admin', page=page))
        elif page == 'hub' and request.form.get('action') == 'fetch_site_builds':
            if not bw_collection_editable():
                abort(403, 'Changes are switched off on this instance')
            from ..core import site_builds
            try:
                with _database(require_catalogue=False) as db:
                    result = site_builds.fetch_list(db)
            except (errors.SourceError, errors.SourceDisabled, errors.ReadOnlyInstance) as exc:
                flash(str(exc), 'warning')
            else:
                flash(result['message'], 'success' if result['result'] == 'fetched' else 'info')
            return redirect(url_for('web.bw_tools') + '#refresh')
        elif page == 'settings' and request.form.get('action') in ('display_currency', 'rate', 'ecb'):
            # #39: display currency and exchange rates; stored amounts never change.
            if not bw_collection_editable():
                abort(403, 'Changes are switched off on this instance')
            from ..core import currency
            with _database(require_catalogue=False) as db:
                if request.form['action'] == 'display_currency':
                    flash('Display currency ' + currency.set_display(db, request.form.get('display_currency')), 'success')
                elif request.form['action'] == 'rate':
                    currency.set_rate(db, request.form.get('currency'), request.form.get('per_eur') or None)
                    flash('Rate saved' if request.form.get('per_eur') else 'Rate removed', 'success')
                else:
                    result = currency.fetch_ecb(db)
                    flash(f"ECB rates of {result['as_of']} · {result['updated']} currencies"
                          + (f" · {result['kept_manual']} entered by hand kept" if result['kept_manual'] else ''), 'success')
            return redirect(url_for('web.bw_admin', page='settings') + '#currencies')
        elif page == 'settings' and request.form.get('action') == 'prefer_bricklink':
            if not bw_collection_editable():
                abort(403, 'Changes are switched off on this instance')
            if request.form.get('value') == 'on' and not admin_ops.tools_read('settings')['bricklink_list']['key']:
                raise ValueError('No BrickLink key')
            admin_ops.set_prefer_bricklink(request.form.get('value') == 'on')
            return redirect(url_for('web.bw_admin', page='settings') + '#part-lists')
        elif page == 'settings' and request.form.get('action') == 'undo':
            if not bw_collection_editable():
                abort(403, 'Changes are switched off on this instance')
            try:
                admin_ops.tools_write('settings_undo', event=int(request.form['event']))
            except errors.BrickWorkError as exc:
                flash('Settings · ' + str(exc), 'error')
            else:
                flash('Settings restored', 'success')
            return redirect(url_for('web.bw_admin', page='settings'))
        elif page == 'settings':
            priority = {}
            for step in SOURCE_STEPS:
                priority[step] = {}
                for kind in ['*', *sorted(TYPES)]:
                    value = request.form.get('priority:' + step + ':' + kind, '').strip()
                    if value:
                        priority[step][kind] = [s.strip() for s in value.split(',')]
            freshness = [(request.form['source:' + n], request.form['kind:' + n], request.form['days:' + n])
                         for n in request.form.getlist('freshness')]
            # The category editor (#315) posts one `group_of:<category>` select per category it lists; Reset to default clears the moves.
            moves = None
            if request.form.get('reset_grouping'):
                moves = {}
            elif request.form.get('edit_grouping'):
                moves = {k.removeprefix('group_of:'): v for k, v in request.form.items() if k.startswith('group_of:')}
            saved = admin_ops.tools_write('settings', country=request.form['retail_country'], priority=priority, freshness=freshness,
                                          part_list_grouping=request.form.get('part_list_grouping'), part_group_overrides=moves,
                                          official_download_limit_mb=request.form.get('official_download_limit_mb'))
        elif page == 'refresh':
            admin_ops.tools_write('refresh')
            bw_start_worker()
        elif page == 'jobs' and request.form.get('action') == 'cancel_batch':
            if not bw_collection_editable():
                abort(403, 'Changes are switched off on this instance')
            from ..core import pipeline as bulk_jobs
            batch = request.form.get('batch', '')
            if not re.fullmatch(r'[a-z-]+-[0-9a-f]{8}', batch):
                raise ValueError('Unknown batch')
            with _database() as wdb:
                stopped = bulk_jobs.cancel_batch(wdb, batch)
            flash(f'Cancelled · {stopped} not started' if stopped else 'Nothing left to cancel', 'success')
            return redirect(url_for('web.bw_admin', page='jobs'))
        elif page == 'jobs' and request.form.get('action') == 'download_models':
            if not bw_collection_editable():
                abort(403, 'Changes are switched off on this instance')
            batch, jobs = admin_ops.tools_write('models_download', batch=request.form['batch'])
            from ..core import omr_source
            if not jobs and omr_source.adapter() is None:
                flash('No 3D model source is set up, so nothing was queued', 'warning')
            elif not jobs:
                flash('No models to download', 'info')
            else:
                flash(f"Downloading the models of {len(jobs)} {'set' if len(jobs) == 1 else 'sets'}", 'info')
                bw_start_worker()
            return redirect(url_for('web.bw_admin', page='jobs'))
        elif page == 'jobs':
            if not bw_collection_editable():
                abort(403, 'Changes are switched off on this instance')
            job = int(request.form['job'])
            step = request.form.get('step') or None
            if step is not None and step not in STEPS + ('instructions',) and step != 'fetch' and not step.isdecimal():
                raise ValueError('Unknown step')
            # Queue Retry for the same worker used by refresh, without blocking the request.
            if request.form.get('action') == 'resume':
                import json
                from ..store4 import jobs as fetch_jobs
                with _database(read_only=True, require_catalogue=False) as db:
                    saved_job = db.execute("SELECT state FROM job WHERE id=? AND (source='import' OR kind IN (SELECT value FROM json_each(?)))",
                                           (job, json.dumps(sorted(fetch_jobs.KINDS)))).fetchone()
                    if saved_job is None or saved_job['state'] not in ('running', 'waiting_for_budget'):
                        raise ValueError('Job is not interrupted')
            else:
                admin_ops.tools_write('retry_queue', job=job, step=step)
            bw_start_worker()
        elif page == 'catalogues' and request.form['action'] in ('key_save', 'key_test_save', 'key_remove', 'key_test', 'key_undo'):
            if not bw_collection_editable():
                abort(403, 'Changes are switched off on this instance')
            from ..core import keys
            from ..core.sources.base import redact, KeyRejected
            source = request.form.get('source', '')
            try:
                if request.form['action'] == 'key_test_save':
                    # Write-only values, never echoed back: saved, tested once, and restored only if the source refuses the key.
                    values = {f: request.form.get('key:' + f, '') for f in keys.fields(keys.known(source))}
                    outcome = admin_ops.tools_write('key_test_save', source=source, values=values)
                    flash('Saved · The key works' if outcome['tested'] else 'Saved · Not tested: ' + outcome['reason'], 'success')
                    return redirect(key_return(source))
                if request.form['action'] == 'key_undo':
                    admin_ops.tools_write('key_undo', source=source, event=int(request.form['event']))
                elif request.form['action'] == 'key_save':
                    # The submitted values are write-only: they are never echoed, flashed or logged.
                    values = {f: request.form.get('key:' + f, '') for f in keys.fields(keys.known(source))}
                    admin_ops.tools_write('key_save', source=source, values=values)
                elif request.form['action'] == 'key_remove':
                    removed = admin_ops.tools_write('key_remove', source=source)
                    session['bw_key_result'] = dict(source=source, state='removed', event=removed.get('event'))
                else:
                    admin_ops.tools_write('key_test', source=source)
                    flash('Source key test · The key works', 'success')
                    return redirect(key_return(source))
            except KeyRejected as exc:
                session['bw_key_result'] = dict(source=source, state='rejected', message=redact(exc),
                                                replacement=bool(getattr(exc, 'replacement', False)) and not getattr(exc, 'restore_failed', False),
                                                restore_failed=bool(getattr(exc, 'restore_failed', False)))
                return redirect(key_return(source))
            except errors.BrickWorkError as exc:
                flash(failure_label + ' · ' + redact(exc), 'error')
                return redirect(key_return(source))
        elif page == 'catalogues':
            if request.form['action'] == 'source' and request.form.get('reply') == 'json':
                return _source_switch_reply()
            if request.form['action'] == 'source':
                admin_ops.tools_write('source', source=request.form['source'], enabled=request.form.get('enabled') == 'yes')
            else:
                abort(400)
        else:
            abort(404)
    except SourceError as exc:
        flash(failure_label + ' · ' + str(exc), 'error')
    except (ValueError, KeyError, TypeError, sqlite3.Error, OSError):
        flash('Nothing was saved. Check the values and try again.', 'error')
    else:
        flash('Saved', 'success')
    if page == 'catalogues' and request.form.get('back') == 'flow':
        return redirect(key_return(request.form.get('source', '')))
    target = 'jobs' if page in ('refresh', 'jobs') else page
    extra = {'group': request.form.get('group', 'owners')} if page == 'values' else {'saved': saved} if page == 'settings' and saved else {}
    # #460: the row that was saved opens again (the id comes from the row's Save button; anything else is dropped).
    row = request.form.get('row', '') if page == 'settings' else ''
    return redirect(url_for('web.bw_admin', page=target, **extra) + ('#' + row if row in SETTINGS_ROWS else ''))


def _source_switch_reply():
    """The JSON answer to a source switch saved by the page's script (#1788): the position sent is set, never toggled. A refusal is a 400 with
    its message, a fault of the database or the disk a 500; the plain form post keeps its redirect."""
    from . import admin_ops
    from ..core import errors
    from ..core.sources.base import SourceError
    source, position = request.form.get('source', ''), request.form.get('enabled')
    if not source or position not in ('yes', 'no'):
        return jsonify(error='Nothing was saved. Check the values and try again.'), 400
    try:
        admin_ops.tools_write('source', source=source, enabled=position == 'yes')
    except (SourceError, errors.BrickWorkError) as exc:
        return jsonify(error=str(exc)), 400
    except (ValueError, KeyError, TypeError):
        return jsonify(error='Nothing was saved. Check the values and try again.'), 400
    except (sqlite3.Error, OSError):
        current_app.logger.exception('source switch not saved')
        return jsonify(error='Nothing was saved. Try again.'), 500
    return jsonify(source=source, enabled=position == 'yes')


def catalogue_write(page, action):
    """POST of the catalogue lifecycle pages: start a job (Re-download, Rebuild, Reconcile, load the BrickLink lists)."""
    from . import admin_ops, catalogue_jobs, models_setup
    from ..store4.errors import Store4Error
    if not bw_collection_editable():
        abort(403, 'Changes are switched off on this instance')
    kind = {'redownload': 'redownload', 'rebuild': 'rebuild', 'reconcile': 'reconcile', 'load_lists': 'lists', 'ldraw': 'ldraw', 'setup3d': 'setup3d'}.get(action)
    if kind is None or (kind == 'lists') != (page == 'catalogue-lists') or page in ('catalogue-mappings', 'migration'):
        abort(400)
    if kind == 'setup3d':
        paths = admin_ops.store4_paths()
        last = catalogue_jobs.read(paths)
        retry = bool(last and last.get('kind') == 'setup3d' and last.get('state') in ('failed', 'interrupted'))   # a stopped setup can be run again
        if not (models_setup.show(paths) or (retry and models_setup.can_fetch())):
            abort(409, 'Nothing to set up, or model fetching is switched off')
    try:
        catalogue_jobs.start(admin_ops.store4_paths(), kind, folder=request.form.get('folder') or None)
    except Store4Error as exc:
        flash(catalogue_jobs.KINDS[kind] + ' · ' + str(exc), 'error')
    return redirect(url_for('web.bw_admin', page=page))


@web_page.post('/manage/first-run/catalogue')
@login_required
def bw_first_run_catalogue():
    """Onboarding step 1 (design 6.1): the first-run page's button starts the first import, or activates a catalogue file that is there already.
    Both are catalogue jobs; the page shows their progress."""
    from . import admin_ops, catalogue_jobs
    from ..store4.errors import Store4Error
    bw_add_csrf(request.form)
    if not bw_collection_editable():
        abort(403, 'Changes are switched off on this instance')
    kind = {'first': 'first', 'activate': 'reconcile'}.get(request.form.get('action'))
    if kind is None:
        abort(400)
    try:
        catalogue_jobs.start(admin_ops.store4_paths(), kind)
    except Store4Error as exc:
        flash(catalogue_jobs.KINDS[kind] + ' · ' + str(exc), 'error')
    return redirect(url_for('web.bw_get_started'))      # the job's progress and failure show on the flow page (the empty Sets page only links to it, #497)


@web_page.get('/manage/get-started')
@login_required
def bw_get_started():
    """#83: the first-run flow on its own page, reachable from Tools & Admin after the first run. It resumes at the first open step."""
    from . import admin_ops, onboarding, setup_state
    from ..core import keys as key_store, secrets as key_secrets
    from ..core.admin import display
    flow = setup_state.first_run(bw_collection_editable())
    try:                                                                # #84: the keys step carries the key cards of Catalogues & keys
        data = display(admin_ops.tools_read('catalogues'))
        key_view = admin_ops.catalogues_view(data, key_store.field_map(), key_secrets.entry_available(), session.pop('bw_key_result', None),
                                             request.args.get('replace'))
    except (ValueError, sqlite3.Error, OSError):
        key_view = None
    return render_no_store('web/toni/web/bw_get_started.html', title='Get started', first_run=flow,
                           keys=key_view, key_help=onboarding.KEY_HELP,
                           csrf_token=bw_add_token(), can_edit=bw_collection_editable())


@web_page.get('/manage/get-started/collection')
@login_required
def bw_get_started_collection():
    """#86: step 3's choice screen (on 12b's import hub): where the collection lives today, each choice opening its existing path. While the
    user follows one, those pages offer the way back here, where the summary says what came in and what is left to finish."""
    from . import onboarding, setup_state
    session['bw_flow_return'] = True
    return render_no_store('web/toni/web/bw_get_started_collection.html', title='Bring your collection in',
        first_run=setup_state.first_run(bw_collection_editable()), summary=onboarding.collection_summary(), can_edit=bw_collection_editable(),
        key_gaps={source: setup_state.key_missing(source) for source in ('rebrickable', 'brickset')})


@web_page.get('/manage/get-started/guide')
@login_required
def bw_get_started_guide():
    """#87: step 4, how Brick Work thinks about a collection: five short cards, each linking to the screen it explains. "Got it" marks the
    step done; the guide stays here for later."""
    from . import setup_state
    return render_no_store('web/toni/web/bw_get_started_guide.html', title='How the inventory works',
        first_run=setup_state.first_run(bw_collection_editable()), csrf_token=bw_add_token(), can_edit=bw_collection_editable())


@web_page.app_context_processor
def bw_flow_return():
    """The way back to step 3 on the pages its choices open, while the flow sent the user there (#86)."""
    from . import onboarding
    return dict(flow_return=bool(session.get('bw_flow_return')) and request.endpoint in onboarding.RETURN_ENDPOINTS)


@web_page.post('/manage/get-started')
@login_required
def bw_get_started_write():
    """Skip a step for now, or take it back into the flow; back to the page the form was on."""
    from . import onboarding
    bw_add_csrf(request.form)
    if not bw_collection_editable():
        abort(403, 'Changes are switched off on this instance')
    action, step = request.form.get('action'), request.form.get('step')
    if action not in ('skip', 'unskip', 'read') or step not in onboarding.STEPS or action == 'read' and step != 'guide':
        abort(400)
    try:
        onboarding.mark_read() if action == 'read' else onboarding.mark(step, action == 'skip')
    except OSError as exc:
        flash(public(exc, 'Nothing was saved · the data folder is not writable'), 'error')
    return redirect(url_for('web.bw_sets') if request.form.get('back') == 'sets' else url_for('web.bw_get_started'))


@web_page.get('/manage/catalogue/job')
@login_required
def bw_catalogue_job():
    """The running catalogue job as JSON for the progress bar on the page."""
    from . import admin_ops, catalogue_jobs
    state = catalogue_jobs.read(admin_ops.store4_paths())
    response = jsonify(state or dict(state='none'))
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.get('/manage/migration/file/<name>')
@login_required
def bw_migration_file(name):
    """One file of the migration report as a download: only a plain file name that is in the report folder."""
    from pathlib import Path
    from flask import send_from_directory
    from . import admin_ops
    folder = admin_ops.migration_report_dir()
    if name != Path(name).name or name.startswith('.') or not (folder / name).is_file():
        abort(404)
    response = send_from_directory(folder, name, as_attachment=True)
    response.headers['Cache-Control'] = 'no-store'
    return response


def bw_tokens_render(*, created=None, revoked_event=None, form_error=None, form_name='', form_scopes=('read', 'write'),
                     show_create=False, confirm=None, status=200):
    """The API tokens page. The one-time secret exists only in this response, never in a redirect, flash or log."""
    import uuid
    from . import token_rows
    from ..core import tokens
    from ..core.sources.base import now
    error, stored, environment, revoked_name, revoked_undo = None, [], [], None, False
    try:
        with _database(read_only=True, require_catalogue=False) as db:
            stored, environment = token_rows.rows(tokens.listing(db), now())
            if revoked_event is not None:
                revoked_name, revoked_undo = token_rows.revoked_event(db, revoked_event) or (None, False)
    except (ValueError, sqlite3.Error, OSError):
        error = 'Brick Work database is not available. Check BW_DB_PATH and try again.'
    editable = bw_collection_editable()
    confirm_row = next((r for r in stored if r['id'] == confirm), None) if editable else None
    response = render_no_store('web/toni/web/bw_tokens.html',
        error=error, stored=stored, environment=environment, can_edit=editable, csrf_token=bw_add_token(), created=created,
        revoked_name=revoked_name, revoked_undo=revoked_undo, revoked_event=revoked_event, form_error=form_error, form_name=form_name,
        form_scopes=form_scopes, scope_help=token_rows.SCOPE_HELP, show_create=show_create and editable, confirm_row=confirm_row,
        form_id=uuid.uuid4().hex)
    response.status_code = status
    return response


@web_page.get('/manage/tokens')
@login_required
def bw_tokens():
    from . import token_rows
    from .auth import kept_token_form
    create = request.args.get('create') == '1'
    kept = kept_token_form(use=create)      # the page that shows the form uses it up; any other look keeps one that still counts
    return bw_tokens_render(revoked_event=token_rows.event_id(request.args.get('revoked', '')),
                            show_create=create, confirm=request.args.get('revoke'), **(kept if create else {}))


def _token_refused(exc, form, scopes):
    """The token page for a refused Create, the form open and filled in as typed; single place, use it rather than writing a copy."""
    return bw_tokens_render(form_error=str(exc), form_name=form.get('name', ''), form_scopes=scopes, show_create=True,
                            status=getattr(exc, 'status', 400))


def _token_create(db, form):
    """The create arm of the token page: replay check, create, the three render outcomes; single place, use it rather than writing a copy."""
    from ..core import errors, tokens
    from ..core.admin import operation
    scopes = form.getlist('scopes')
    # Reloading the page that showed a secret resends this form: answer, do not create again (#68). The form id is the
    # operation key of the request that created the token, so "already sent" is read from that token's event.
    form_id = form.get('form_id', '')
    if not re.fullmatch(r'[0-9a-f]{32}', form_id or ''):
        form_id = ''
    if form_id:
        if db.execute("SELECT 1 FROM main.event WHERE entity_kind='bw_token' AND field='create' AND operation_key=?", (form_id,)).fetchone():
            return bw_tokens_render(form_error='This form was already sent: the token exists, and its secret is shown only once.',
                                    status=409)
    from .auth import ask_to_confirm, confirmation_missing, keep_token_form
    try:
        tokens.check_new(form.get('name', ''), scopes)      # refuse before asking for the confirmation
    except errors.BrickWorkError as exc:
        return _token_refused(exc, form, scopes)
    if confirmation_missing():                  # #2040: after confirming, the person presses Create token again
        keep_token_form(form.get('name', ''), scopes)
        return ask_to_confirm('token', url_for('web.bw_tokens', create=1))
    try:
        with operation(form_id or None):
            created, _ = tokens.create(db, form.get('name', ''), scopes)
    except errors.BrickWorkError as exc:
        return _token_refused(exc, form, scopes)
    return bw_tokens_render(created=created)


def _token_undo(db, form):
    """The undo arm of the token page: event lookup, the two 400s, the flash; single place, use it rather than writing a copy."""
    from . import token_rows
    from ..core import tokens
    from flask import flash
    identifier = token_rows.event_id(form.get('event', ''))
    if identifier is None:
        abort(400, 'Invalid event')
    found = db.execute("SELECT field,old_value,new_value,at FROM main.event WHERE id=? AND entity_kind='bw_token' AND field IN ('create','revoke')", (identifier,)).fetchone()
    if found and not token_rows.undoable(found):
        abort(400, 'This token change cannot be undone')
    if found and not token_rows.recent(found):
        abort(400, 'Undo is no longer available for this token change')
    response, _, _ = tokens.undo(db, identifier)
    flash('Token restored' if found and found['field'] == 'revoke' and not response.get('already_undone') else response.get('message', 'Done'), 'success')
    return redirect(url_for('web.bw_tokens'))


@web_page.post('/manage/tokens')
@login_required
def bw_tokens_write():
    """The token page's writes. New branches go into the helpers, not back into this body."""
    from ..core import errors, tokens
    from ..core.sources.base import audit_origin
    from flask import flash
    _guard()
    action = request.form.get('action', '')
    if action not in ('create', 'revoke', 'undo'):
        abort(400)
    try:
        with _database(require_catalogue=False) as db, audit_origin('app'):
            if action == 'create':
                return _token_create(db, request.form)
            if action == 'revoke':
                _, event = tokens.revoke(db, request.form.get('id', ''))
                return redirect(url_for('web.bw_tokens', revoked=event))
            return _token_undo(db, request.form)
    except (errors.BrickWorkError, ValueError) as exc:
        flash(str(exc) or 'Nothing was saved. Try again.', 'error')
    except sqlite3.Error:
        flash('Nothing was saved. Try again.', 'error')
    return redirect(url_for('web.bw_tokens'))


def bw_start_worker():
    """One background drainer per app; database claims exclude other processes."""
    from . import admin_ops
    from ..core import drainer
    app = current_app._get_current_object()
    if not drainer.enabled():
        from flask import flash, has_request_context
        if has_request_context():
            flash('Queued. Run the import worker to continue.', 'info')
        return False
    return drainer.start(app, admin_ops.brickwork_path())


def bw_resume_imports(app):
    """Resume durable fetch jobs when the standalone app starts (a refused file, such as a 3.3 one, stops the start with its message)."""
    from .admin_ops import brickwork_path
    with app.app_context():
        path = brickwork_path()
        if not path.is_file():
            return
        from ..core import drainer, orders, part_prepare, part_search
        from ..api import read_only
        if not read_only():
            try:
                with _database(require_catalogue=False) as db:
                    orders.fill_currencies(db)                             # orders stored before a currency could stand without a total (#114)
            except sqlite3.IntegrityError as exc:                          # a 4.0 file made with the old CHECK: the app still starts
                current_app.logger.warning('order currency backfill skipped: purchase_order still has the old currency CHECK (%s)', exc)
        queued = drainer.queue_startup_work(path) is not None            # a catalogue not reconciled yet: one job for the drainer (design 6.2)
        with _database(read_only=True, require_catalogue=False) as db:
            pending = drainer.pending(db)                                  # after the start-up work, which queues jobs of its own
        if pending or queued or part_search.due(path) or part_prepare.due(path):
            bw_start_worker()


@web_page.get('/manage/database/export')
@login_required
def bw_export():
    from .admin_ops import tools_export
    from flask import Response
    try:
        content = tools_export()
    except (ValueError, sqlite3.Error, OSError):
        from flask import flash
        flash('Export could not be completed. Check the database and try again.', 'error')
        return redirect(url_for('web.bw_admin', page='database'))
    return Response(content, mimetype='application/vnd.sqlite3',
                    headers={'Content-Disposition': 'attachment; filename=brickwork.db', 'Cache-Control': 'no-store'})


@web_page.get('/manage/images/<int:image_id>')
@web_page.get('/manage/images/<image_id>')
@login_required
def bw_image(image_id):
    """A picture of an item (`picture`, a cache: a number) or an own photo (`photo`: a hex text that is never all digits), by file.

    Pictures are fetched by the pipeline's `pictures` step (`core.pictures`): a number with no row answers 404, like a row whose file is gone."""
    from .admin_ops import brickwork_path
    from ..core.media import root_for
    from flask import send_file
    path = brickwork_path()
    image_id = str(image_id)
    own = not image_id.isdigit()
    if own and not re.fullmatch(r'[0-9a-f]{32}', image_id):
        abort(404)
    with _database(read_only=True) as db:
        row = (db.execute('SELECT local_path FROM photo WHERE id=? AND archived_at IS NULL', (image_id,)) if own
               else db.execute('SELECT local_path FROM picture WHERE id=?', (int(image_id),))).fetchone()
    if not row:
        abort(404)
    root = root_for(path)
    target = (root / row[0]).resolve()
    if not target.is_relative_to(root / 'data/images') or not target.is_file():
        abort(404)
    width = request.args.get('w')
    mimetype = None
    if width is not None:
        from ..core import thumbnails
        if width not in {str(w) for w in thumbnails.WIDTHS}:
            abort(400)
        target, mimetype = thumbnails.lookup(root, image_id if own else int(image_id), int(width), target)
    waiting = own and width is not None and mimetype is None            # no preview yet: the browser must ask again, not keep the full photo
    response = send_file(target, mimetype=mimetype, max_age=0 if waiting else 86400)
    response.cache_control.public = None
    response.cache_control.private = True
    return response


@web_page.get('/manage/guess-pictures/<letter>/<number>/<int:colour>')
@login_required
def bw_guess_picture(letter, number, colour):
    """The cached picture of a guessed BrickLink number (Unresolved items). Serves a file the cache holds and nothing else: no fetch, no 200 without a file."""
    from .admin_ops import brickwork_path
    from ..core import guess_pictures
    from ..core.media import root_for
    from flask import send_file
    if not guess_pictures.valid(letter, number, colour):
        abort(404)
    state, path = guess_pictures.lookup(root_for(brickwork_path()), letter, number, colour)
    if state != 'ready':
        abort(404)
    response = send_file(path, mimetype=guess_pictures.MIMETYPES[path.suffix[1:]], max_age=86400)
    response.cache_control.public = None
    response.cache_control.private = True
    return response


@web_page.post('/manage/guess-pictures')
@login_required
def bw_guess_picture_fetch():
    """Fetch the picture of one guessed BrickLink number into the cache (the Unresolved page asks once per card that has none cached). JSON in and out;
    `img.bricklink.com` only, no key, one call at a time. A failure is cached as "no picture" for a day."""
    from .admin_ops import brickwork_path
    from ..core import guess_pictures
    from ..core.media import root_for
    data = request.get_json(silent=True)
    bw_add_csrf(data)
    letter, number, colour = data.get('letter'), data.get('number'), data.get('colour')
    if not isinstance(letter, str) or not isinstance(number, str) or not isinstance(colour, int) or isinstance(colour, bool) or not guess_pictures.valid(letter, number, colour):
        return jsonify(error='Not a picture to fetch'), 400
    # Only a number that is an open guess is fetched, so the endpoint cannot be used to fill the media folder with other pictures.
    from ..core import identity_admin
    with _database(read_only=True, require_catalogue=False) as rdb:
        if not identity_admin.is_guess(rdb, letter, number):
            return jsonify(error='Not a picture to fetch'), 400
    state, _ = guess_pictures.fetch(root_for(brickwork_path()), letter, number, colour)
    return jsonify(state=state, url=url_for('web.bw_guess_picture', letter=letter, number=number, colour=colour) if state == 'ready' else None)


@web_page.get('/manage/instructions/<int:identifier>/download')
@login_required
def bw_instruction_download(identifier):
    from .admin_ops import brickwork_path
    from ..core.instruction_folder import FolderError, linked_path
    from ..core.media import root_for
    from .instruction_serve import send_linked
    from flask import send_file
    path = brickwork_path()
    with _database(read_only=True) as db:
        row = db.execute('SELECT path,thumbnail_path FROM instruction_file WHERE id=? AND archived_at IS NULL', (identifier,)).fetchone()
        linked = linked_path(db, identifier) if row else None
    if not row:
        abort(404)
    root = root_for(path)
    thumbnail = request.args.get('thumbnail') == '1'
    if linked is not None and not thumbnail:
        try:
            return send_linked(linked)
        except FolderError:
            abort(404)
    if thumbnail and not row['thumbnail_path']:
        abort(404)
    target = (root / (row['thumbnail_path'] if thumbnail else row['path'])).resolve()
    if not target.is_relative_to(root / 'data/instructions') or not target.is_file():
        abort(404)
    if thumbnail:
        return send_file(target, mimetype='image/png')
    return send_file(target, as_attachment=True, download_name='instructions.pdf')


# Brick Work Add: browser writes use the shared core.
def bw_add_signer():
    from itsdangerous import URLSafeTimedSerializer
    return URLSafeTimedSerializer(current_app.secret_key, salt='brickwork-add-review')


def _media(path):
    from ..core.media import root_for
    return root_for(path)


def _ledger():
    from ..core import ledger
    return ledger


def bw_add_token():
    from flask import session
    import secrets
    session.setdefault('bw_add_csrf', secrets.token_hex(32))
    return session['bw_add_csrf']


def bw_add_csrf(data):
    import hmac
    if not hasattr(data, 'get'):
        abort(400, 'Send a JSON object')
    token = data.get('csrf_token', '')
    if not isinstance(token, str) or not hmac.compare_digest(token, bw_add_token()):
        abort(400, 'Invalid CSRF token')


def _add_database(read_only=False):
    """The collection for the Add screens. Opened without insisting on a catalogue, so a missing or inactive one is answered with the fix
    (`add.require_catalogue`) instead of a failed request."""
    return _database(read_only=read_only, require_catalogue=False)


def _open_item(db, args):
    """The set named by `?item=<id>&where=wishlist|owned`, as `{'item_id': <live id>, 'where': ...}` or None (#1586, #1981)."""
    from ..core import add
    where = args.get('where')
    item = args.get('item', '')
    if where not in ('wishlist', 'owned') or not (isinstance(item, str) and item.isascii() and item.isdigit() and 1 <= len(item) <= 18):
        return None
    item_id = int(item)
    if item_id <= 0:
        return None
    try:
        found = add.lookup(db, item_id)
    except (ValueError, LookupError, TypeError, sqlite3.Error, OSError):
        return None
    if not found or found.get('kind') != 'set' or not found.get('item_id'):
        return None
    return {'item_id': found['item_id'], 'where': where}


@web_page.get('/manage/add')
@login_required
def bw_add():
    from ..core import add, collection
    from ..core.currency import display_currency
    from ..core.errors import CatalogueNotLoaded
    error, colours, lists, lots = None, [], [], []
    places, storages, currency = [], [], ''
    open_item = None
    try:
        with _add_database(read_only=True) as db:
            colours, lists, lots = add.colors(db), add.wishlists(db), add.lots(db)
            currency = display_currency(db)
            try:
                add.require_catalogue(db)
            except CatalogueNotLoaded as exc:
                error = str(exc)
            else:
                choices = collection.options(db)
                places = [dict(id=r['id'], name=r['name']) for r in choices['places']]
                storages = [dict(id=r['id'], name=r['name']) for r in choices['storages']]
                open_item = _open_item(db, request.args)
    except (ValueError, sqlite3.Error, OSError):
        error = 'Brick Work database is not available. Check BW_DB_PATH and try again.'
    from ..api import read_only
    from ..core import items, instruction_sources
    asked = request.args.get('type', '')
    asked = items.TYPE_KIND.get(asked, asked) if len(asked) == 1 else asked          # old links carry the BrickLink letter
    mode, where = request.args.get('mode'), request.args.get('where')
    return render_no_store('web/toni/web/bw_add.html',
        initial_kind='set' if open_item else asked if asked in add.KIND_NAMES else 'set',
        initial_mode='search' if open_item else mode if mode in ('search', 'paste', 'file', 'photo', 'scan') else 'paste' if request.args.get('number') else 'search',
        initial_where=open_item['where'] if open_item else where if where in add.WHERE else 'owned',
        open_item=open_item,
        read_only=read_only(),
        kinds=add.KIND_NAMES, colours=colours, wishlists=lists, lots=lots, places=places, storages=storages, currency=currency,
        error=error, csrf_token=bw_add_token(),
        instruction_sources_ready=any(getattr(a, 'unavailable', None) is None for a in instruction_sources.registry.adapters.values()),
        instruction_source_reason=' · '.join(a.unavailable for a in instruction_sources.registry.adapters.values() if getattr(a, 'unavailable', None)) or 'No instruction source is set up yet')


def from_add(args):
    """True only for the exact query value `from=add`; anything else is ignored (#1586, #1981)."""
    return bool(args) and args.get('from') == 'add'


def _add_search_urls(db, result):
    """Give each set row of an Add search its page address, with `from=add` (#1586, #1981)."""
    from ..core import wishlists
    rows = [row for row in result['items'] if row.get('kind') == 'set' and row.get('item_id')]
    if not rows:
        return result
    wished = wishlists.first_wishes(db, [row['item_id'] for row in rows if not row.get('owned')])
    for row in rows:
        wish_id = wished.get(row['item_id']) if not row.get('owned') else None
        if wish_id:
            row['url'] = url_for('web.bw_collection_wish', identifier=wish_id, **{'from': 'add'})
        else:
            row['url'] = url_for('web.bw_collection_item', item_id=row['item_id'], **{'from': 'add'})
    return result


@web_page.get('/manage/add/search')
@login_required
def bw_add_search():
    from ..core import add
    kind, query = request.args.get('type', 'set'), request.args.get('q', '')[:100]
    try:
        with _add_database(read_only=True) as db:
            result = add.search(db, kind, query, request.args.get('sort', 'number'))
            _add_search_urls(db, result)
            if query.strip() and not result['count']:                      # #1794: the same answer says which other kinds have results
                result = dict(result, others=add.other_kinds(db, kind, query))
    except (ValueError, sqlite3.Error, OSError) as error:
        return jsonify(error=public(error, 'Catalogue is not available')), 400
    response = jsonify(result)
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.post('/manage/add/picture')
@login_required
def bw_add_picture():
    """#217: the Add review asks for the picture of an item it shows without one; fetched and stored now (a picture cache)."""
    from ..core import errors, pictures
    from ..core.sources.base import audit_origin
    data = request.get_json(silent=True) or {}
    bw_add_csrf(data)
    try:
        item_id = int(data['item_id'])
    except (KeyError, TypeError, ValueError):
        return jsonify(error='Choose an item'), 400
    try:
        with _add_database() as db, audit_origin('app'):
            return jsonify(image=pictures.preview(db, item_id))
    except (errors.NotFound, LookupError):
        return jsonify(error='No such item'), 404
    except (sqlite3.Error, OSError):
        return jsonify(image=None)


@web_page.get('/manage/add/picture-known')
@login_required
def bw_add_picture_known():
    """The review's picture warning for a part in a colour the person just chose (design 6.8), and what is owned and wished of it."""
    from ..core.add import decorate, picture_warning
    try:
        row = dict(kind='part', item_id=int(request.args['item_id']), color_id=int(request.args['color_id']),
                   list_id=request.args.get('list_id') or None)                     # None: a wish on any list counts
        with _add_database(read_only=True) as db:
            known = decorate(db, row)
            return jsonify(no_picture=picture_warning(db, row), owned=known['owned'], wished=known['wished'])
    except (KeyError, ValueError, sqlite3.Error, OSError):
        return jsonify(error='Choose a part and a colour'), 400


def _review_file_upload():
    """The uploaded list file, up to 2 MB, as (bytes, name); single place, use it rather than writing a copy."""
    upload = request.files.get('file')
    if not upload:
        raise ValueError('Choose a file')
    raw = upload.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError('Choose a file smaller than 2 MB')
    return raw, upload.filename or ''


def _review_photo_upload():
    """The uploaded photo, up to 8 MB, as image bytes; single place, use it rather than writing a copy."""
    from ..core.sources.brickognize import photo_bytes
    upload = request.files.get('file')
    if not upload:
        raise ValueError('Choose a photo')
    return photo_bytes(upload.read(8 * 1024 * 1024 + 1))


NO_FILE_LINES = 'No lines could be read in this file. Choose a BrickLink XML, Brick Owl XML, Rebrickable CSV or Brickset CSV file.'


def _review_file_rows(kind, where):
    """The rows and the origin of the uploaded list file; a file without one readable line is refused with `NO_FILE_LINES` (#1793)."""
    import csv

    from ..core import add
    raw, name = _review_file_upload()
    if not raw.removeprefix(b'\xef\xbb\xbf').strip() or b'\0' in raw:          # empty, or no text at all
        raise ValueError(NO_FILE_LINES)
    try:
        rows = add.file_rows(raw, name, kind, where)
        origin = add.file_origin(raw, name)
    except (UnicodeError, ET.ParseError, csv.Error):
        raise ValueError(NO_FILE_LINES) from None
    if not rows:
        raise ValueError(NO_FILE_LINES)
    return rows, origin


def _review_rows(db, mode, kind, where, data):
    """The rows of one Add input by its mode, as (rows, photo, file_origin, missed); single place, use it rather than writing a copy."""
    from ..core import add, identify
    photo, file_origin, missed = None, None, []
    if mode == 'paste':
        rows = add.paste(data.get('text', '')[:100000], kind)
    elif mode == 'file':
        rows, file_origin = _review_file_rows(kind, where)
    elif mode == 'search':
        rows = data.get('items', [])
        if not isinstance(rows, list):
            raise ValueError('Choose items from the search')
    elif mode == 'photo':
        photo = _review_photo_upload()
        choices, missed = identify.recognise(db, photo, kind if kind in ('part', 'minifigure') else None, kinds=('part', 'minifigure', 'set'))
        if not choices:
            raise ValueError('Nothing identified · try another photo')
        rows = [dict(item_id=c['item_id'], quantity=1, score=c['score']) for c in choices]
    else:
        raise ValueError('Choose how to add')
    return rows, photo, file_origin, missed


def _review_tokens(proposal, mode, photo, file_origin):
    """The signed review and its request key (`batch`); single place, use it rather than writing a copy. The token of a photo review holds the
    photo, so such a review also gets `kept_token`: the same batch without the photo, for the page to keep over a reload (#1794)."""
    import base64
    import uuid
    body = dict(**proposal, batch=uuid.uuid4().hex, owner=bw_add_token(), mode=mode, photo=None, **({'origin': file_origin} if mode == 'file' else {}))
    sign = bw_add_signer().dumps
    if not photo:
        return dict(batch=body['batch'], token=sign(body))
    return dict(batch=body['batch'], token=sign(dict(body, photo=base64.b64encode(photo).decode())), kept_token=sign(body))


def _review_answer(db, data, kind, where, mode):
    """Build the JSON reply for one Add review; a request carrying `kept` checks it first and appends to it (#1586, #1981)."""
    from ..core import add

    def resolve():
        rows, photo, file_origin, missed = _review_rows(db, mode, kind, where, data)
        proposal = add.resolve(db, rows, where, list_id=data.get('list_id') or 'default',
                               map_wanted_ids=data.get('map_wanted_ids', 'true') not in (False, 'false'),
                               barcode_states=data.get('scan') is True)
        if mode == 'file' and not proposal['items'] and not proposal['unresolved']:
            raise ValueError(NO_FILE_LINES)
        if photo:
            scores = {r['item_id']: r['score'] for r in rows}
            for row in proposal['items']:
                row['score'] = scores.get(row['item_id'])
            proposal['unresolved'] += [dict(number=m['item_no'], reason=m['reason']) for m in missed]
        return proposal, photo, file_origin

    kept = data.get('kept')
    if kept is not None and kept != '':
        from . import add_kept
        return add_kept.append_review(kept, mode, lambda: resolve()[0], signer=bw_add_signer(), owner=bw_add_token())
    proposal, photo, file_origin = resolve()
    tokens = _review_tokens(proposal, mode, photo, file_origin)
    return dict(**proposal, **tokens, candidates=mode == 'photo')


@web_page.post('/manage/add/review')
@login_required
def bw_add_review():
    """The Add review of one input. New branches go into the helpers, not back into this body."""
    import json
    from ..core import add
    from ..core.sources.base import audit_origin, SourceError
    data = request.get_json(silent=True) if request.is_json else request.form
    data = data or {}
    bw_add_csrf(data)
    kind, where, mode = data.get('type', 'set'), data.get('where', 'owned'), data.get('mode', 'paste')
    if kind not in add.KIND_NAMES:
        abort(400, 'Choose an item type')
    try:
        with _add_database() as db, audit_origin('app'):
            answer = _review_answer(db, data, kind, where, mode)
        return jsonify(**answer)
    except (ValueError, SourceError, sqlite3.Error, OSError, UnicodeError, json.JSONDecodeError, ET.ParseError) as error:
        return jsonify(error=public(error, 'Could not read this input')), 400


def _add_receipt_url(receipt):
    """The link to what an Add saved (#380): the wish on its own page, the first new copy or the loose row on the item's page, else the item.
    A set still being fetched has no item yet, so no link. (A part held in several colours opens on the colour chooser.)"""
    if (receipt.get('wish') or {}).get('id'):
        return url_for('web.bw_collection_wish', identifier=receipt['wish']['id'])
    if not receipt.get('item_id'):
        return None
    if receipt.get('copies'):
        return url_for('web.bw_collection_item', item_id=receipt['item_id'], copy=receipt['copies'][0])
    if (receipt.get('stock') or {}).get('id'):
        return url_for('web.bw_collection_item', item_id=receipt['item_id'], stock=receipt['stock']['id'])
    return url_for('web.bw_collection_item', item_id=receipt['item_id'])


def _add_next_urls(item_id, copy_ids):
    """The Check parts and Put in storage links of the first new set copy; both None without a copy or on a read-only instance.
    Single place, use it rather than writing a copy."""
    if not (item_id and copy_ids and bw_collection_editable()):
        return dict(check_url=None, storage_url=None)
    return dict(check_url=url_for('web.bw_check_copy', copy_id=copy_ids[0]),
                storage_url=url_for('web.bw_collection_item', item_id=item_id, copy=copy_ids[0], edit='storage'))


def _add_fetch_view(fetch):
    """A fetch outcome with the links to what it made: Open for the copy or the wish, Check parts and Put in storage for a copy one can edit."""
    if not fetch:
        return fetch
    url = _add_receipt_url(dict(item_id=fetch['item_id'], copies=fetch['copy_ids'], wish=dict(id=fetch['wish_id'])))
    return dict(fetch, url=url, **_add_next_urls(fetch['item_id'], fetch['copy_ids']))


def _add_receipt_view(receipt):
    """What the page needs of a receipt: no row snapshots."""
    keys = ('batch', 'index', 'item_id', 'kind', 'where', 'quantity', 'name', 'label', 'copies', 'job_id', 'fetch_job', 'pending', 'event_id', 'instruction_jobs', 'find_instructions')
    view = {k: receipt.get(k) for k in keys}
    view['url'] = _add_receipt_url(receipt)
    view['stock'] = (receipt.get('stock') or {}).get('id')
    view['wish'] = (receipt.get('wish') or {}).get('id')
    view.update(_add_next_urls(receipt.get('item_id'), receipt.get('copies') if receipt.get('kind') == 'set' else None))
    return view


def _bought(db, data):
    """The `bought` of a confirm request for `add.confirm`: of an object only the known keys, with the display currency for a price (never
    a currency of the request); anything else as sent, for the core to refuse."""
    from ..core.currency import display_currency
    sent = data.get('bought')
    if not isinstance(sent, dict):
        return sent
    bought = {k: sent[k] for k in ('lot', 'name', 'price', 'date', 'place_id', 'storage_id') if k in sent}
    if str(bought.get('price') if bought.get('price') is not None else '').strip():
        bought['currency'] = display_currency(db)
    return bought


@web_page.post('/manage/add/confirm')
@login_required
def bw_add_confirm():
    import base64
    from itsdangerous import BadSignature
    from ..core import add
    from ..core.sources.base import audit_origin
    data = request.get_json(silent=True) or {}
    bw_add_csrf(data)
    proposal = None
    try:
        proposal = bw_add_signer().loads(data.get('token', ''), max_age=3600)
        if proposal['owner'] != bw_add_token():
            raise ValueError('Review this input again')
        original = proposal['items']
        if proposal.get('mode') == 'photo':                # a photo offers candidates; the person chooses one first
            selected = data.get('candidate')
            if type(selected) is not int or not 0 <= selected < len(original):
                raise ValueError('Choose a photo candidate first')
            original = [original[selected]]
        with _add_database() as db, audit_origin('app'):
            rows = add.validate_edits(db, original, data.get('items'), batch=proposal['batch'])
            receipts = add.confirm(db, rows, batch=proposal['batch'], photo=base64.b64decode(proposal['photo']) if proposal.get('photo') else None,
                                   keep_photo=data.get('keep_photo') is True, find_instructions=data.get('find_instructions') is True,
                                   origin=proposal.get('origin'), bought=_bought(db, data))
        if receipts:
            bw_start_worker()
        return jsonify(receipts=[_add_receipt_view(r) for r in receipts], batch=proposal['batch'])
    except (BadSignature, ValueError, sqlite3.Error, OSError, TypeError, KeyError) as error:
        saved = []
        if proposal and proposal.get('owner') == bw_add_token():
            try:
                with _add_database(read_only=True) as db:
                    saved = add.receipts(db, proposal['batch'])
            except (ValueError, sqlite3.Error, OSError):
                pass
        if saved:
            bw_start_worker()
        message = (f'{len(saved)} items added · try again to finish this review' if saved else
                   public(error, 'Could not add · check the review and try again'))
        return jsonify(error=message, receipts=[_add_receipt_view(r) for r in saved]), 400


@web_page.post('/manage/add/undo')
@login_required
def bw_add_undo():
    from ..core.add import undo
    data = request.get_json(silent=True) or {}
    bw_add_csrf(data)
    if not isinstance(data.get('batch'), str):
        abort(400)
    try:
        with _add_database() as db:
            undo(db, data['batch'])
    except ValueError as exc:
        return jsonify(error=public(exc, 'Could not undo · try again')), 400
    return jsonify(message='Undone')


def _step_event(job, s, done, total, job_state):
    """One step row as a progress event; single place, use it rather than writing a copy."""
    # The progress widget speaks started/progress/waiting/failed/done.
    shown = {'waiting_for_budget': 'waiting', 'running': 'progress', 'queued': 'started'}
    if s['state'] == 'failed' or (s['state'] == 'done' and s['error']):
        message = s['error']
    elif s['state'] == 'waiting_for_budget':
        message = 'Waiting for budget'
    else:
        message = 'Importing · ' + s['name']
    return dict(job_id=job, step=s['name'], state=shown.get(s['state'], s['state']),
        completed_steps=done, total_steps=total, count=s['count'], total=s['total'],
        job_state=job_state, retry=s['state'] == 'failed', message=message)


def _job_message(job_state, fetch, active):
    """The message of the job's last event; single place, use it rather than writing a copy."""
    running = job_state == 'running'
    if fetch and fetch['state'] != 'waiting':
        return fetch['message']
    if job_state == 'done':
        return 'Import complete'
    if job_state == 'failed':
        return 'Import needs attention'
    if job_state == 'waiting_for_budget':
        return 'Waiting for budget'
    if running and active:
        return 'Importing · ' + active['name'].replace('_', ' ') + (f" · {active['count']} of {active['total']}" if active['total'] else '')
    return 'Importing' if running else 'Import queued'


@web_page.get('/manage/add/jobs/<int:job>')
@login_required
def bw_add_job(job):
    """The job's progress events; `receipt` names the Add row that asks. New branches go into the helpers, not back into this body."""
    receipt = request.args.get('receipt')
    if receipt is not None and not re.fullmatch('[0-9]{1,18}', receipt):
        abort(404)
    with _add_database(read_only=True) as db:
        snapshot = db.execute('SELECT state FROM job WHERE id=?', (job,)).fetchone()
        if snapshot is None:
            abort(404)
        steps = db.execute('SELECT * FROM job_step WHERE job_id=? ORDER BY position', (job,)).fetchall()
        from ..core import add
        fetch = add.fetch_outcome(db, job, receipt and int(receipt))   # a Fetch from Rebrickable job says what became of the Add row that asked for it
    # Only the safe step contract is returned; raw payloads and source keys stay server-side.
    done = sum(s['state'] == 'done' for s in steps)
    events = [_step_event(job, s, done, len(steps), snapshot['state']) for s in steps]
    # The job's own event comes last and sets the bar: while it runs it carries the active step's count, so the bar does not drop back
    # to the finished steps and a running job does not read "Import queued" (#218).
    active = next((s for s in steps if s['state'] != 'done'), None)
    running = snapshot['state'] == 'running'
    events.append(dict(job_id=job, step=None, state='progress' if running else snapshot['state'], completed_steps=done,
        total_steps=len(steps), job_state=snapshot['state'], **(dict(count=active['count'], total=active['total']) if running and active else {}),
        message=_job_message(snapshot['state'], fetch, active)))
    response = jsonify(events=events, fetch=_add_fetch_view(fetch))
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.post('/manage/add/jobs/<int:job>/retry')
@login_required
def bw_add_retry(job):
    from ..core.pipeline import Pipeline
    from ..core.sources.base import audit_origin
    data = request.get_json(silent=True) or {}
    bw_add_csrf(data)
    try:
        from ..store4 import jobs as fetch_jobs
        with _add_database() as db, audit_origin('app'):
            row = db.execute('SELECT kind FROM main.job WHERE id=?', (job,)).fetchone()
            if row is not None and row['kind'] in fetch_jobs.KINDS:      # a fetch job of store4's runner (Fetch from Rebrickable)
                fetch_jobs.requeue(db, job)
            else:
                from ..core.instruction_thumbnails import runner_for
                runner = runner_for(db, row['kind'] if row else None)
                runner.queue_retry(job, data.get('step'))
        bw_start_worker()
        return jsonify(message='Queued')
    except ValueError:
        return jsonify(error='Could not retry this import'), 400


@web_page.get('/workbench/check-parts')
@login_required
def bw_check_parts():
    from ..core import checker
    error, copies = None, []
    try:
        with _database(read_only=True) as db:
            copies = checker.choices(db)
    except (ValueError, sqlite3.Error, OSError):
        error = 'Brick Work database is not available. Check BW_DB_PATH and try again.'
    return render_no_store('web/toni/web/bw_checker.html', copies=copies, state=None, error=error, csrf_token=bw_add_token())


@web_page.get('/workbench/check-parts/<copy_id>')
@login_required
def bw_check_copy(copy_id):
    from ..core import checker
    try:
        with _database(read_only=True) as db:
            state = checker.view(db, copy_id)
    except ValueError as error:
        abort(404, str(error))
    return render_no_store('web/toni/web/bw_checker.html', state=state, error=None, csrf_token=bw_add_token())


@web_page.get('/workbench/check-parts/<copy_id>/figure/<int:copy_figure_id>')
@login_required
def bw_check_figure(copy_id, copy_figure_id):
    """Check figure parts: one whole figure line's own parts inside a copy (4.8a)."""
    from ..core import checker
    try:
        with _database(read_only=True) as db:
            state = checker.figure_view(db, copy_id, copy_figure_id)
    except ValueError as error:
        abort(404, str(error))
    return render_no_store('web/toni/web/bw_checker.html', state=state, error=None, csrf_token=bw_add_token())


@web_page.get('/workbench/part-picker')
@login_required
def bw_picker():
    return bw_workbench_page('picker')


@web_page.get('/workbench/matcher')
@web_page.get('/workbench/match')
@login_required
def bw_matcher():
    return bw_workbench_page('matcher')


def bw_workbench_page(mode):
    from ..core import models3d, workbench
    rows, copies, history, selected, error = [], [], [], request.args.getlist('copy'), None
    match_groups, ready_sets = [], set()
    ranking = request.args.getlist('rank') if request.args.get('ranked') else list(workbench.PICKER_DEFAULT)
    rank_keys = []
    try:
        with _database(read_only=True) as db:
            all_gaps = workbench.gaps(db)
            by_copy = {}
            for row in (r for r in all_gaps if r['target'] == 'part'):
                copy = by_copy.setdefault(row['copy_id'], dict(row['copy'], missing=0))
                copy['missing'] += row['need']
            copies = list(by_copy.values())
            rows = workbench.picker(db, selected, ranking, all_gaps=all_gaps, donors=True) if mode == 'picker' else workbench.matches(db, all_gaps=all_gaps, donors=True)
            if mode == 'picker':
                rank_keys = workbench.picker_keys(rows)
                workbench.place_picker_rows(db, rows)   # where to take each part; additive, the rows the print list reads are unchanged
            if mode == 'matcher':
                match_groups = workbench.group_matches(db, rows, all_gaps)
                workbench.split_match_lines(db, match_groups)
                rows = [r for r in rows if r['source_kind'] == 'stock']
                set_ids = sorted({g['copy']['item_id'] for g in match_groups if g['copy'].get('item_type') == 'S'})
                ready_sets = set(models3d.ready_items(db, set_ids)) if set_ids else set()      # one call for the page: the sets that have a ready model
            history = workbench.history(db)
    except (ValueError, sqlite3.Error, OSError):
        error = 'Brick Work database is not available. Check BW_DB_PATH and try again.'
    start = min(max(request.args.get('part', 1, type=int) - 1, 0), max(len(rows) - 1, 0)) if mode == 'picker' else 0   # ?part=7 puts the run on its 7th part (a reload, a link)
    return render_no_store('web/toni/web/bw_workbench.html', mode=mode, start=start,
        rows=rows, ranking=ranking, rank_keys=rank_keys, picking=request.args.get('pick') == '1', match_groups=match_groups, ready_sets=ready_sets, copies=copies,
        selected=selected, history=history, error=error, csrf_token=bw_add_token(), can_edit=bw_collection_editable(),
        q=request.args.get('q', '') if mode == 'matcher' else '')


@web_page.get('/workbench/build-scout')
@login_required
def bw_build_scout():
    """Build Scout (#9): the sets the loose stock makes, best first, with the selected set's panel beside the list."""
    return bw_build_scout_page(None)


@web_page.get('/workbench/build-scout/<int:item_id>')
@login_required
def bw_build_scout_set(item_id):
    """One Build Scout set on its own page (the phone's second screen)."""
    return bw_build_scout_page(item_id)


def bw_build_scout_page(item_id):
    from ..api import read_only
    from . import build_scout_page as scout_page
    params = scout_page.parse(request.args)
    shown, error = None, params['problem']
    try:
        with _database(read_only=True) as db:
            if item_id is None:
                if params['scan']:
                    shown = scout_page.context(db, params, int(request.args['set']) if request.args.get('set', '').isdigit() else None)
                else:
                    shown = scout_page.idle(db, params)      # opening Build Scout starts nothing; the Scan button does (#668)
            else:
                panel = scout_page.detail(db, params, item_id)
                if panel is None:
                    abort(404, 'This set has no part list to compare')
                shown = dict(panel=panel, options=scout_page.options(db), rows=[], answer=None)
    except (ValueError, sqlite3.Error, OSError) as exc:
        error = public(exc, 'Brick Work database is not available. Check BW_DB_PATH and try again.')
    return render_no_store('web/toni/web/bw_build_scout.html', shown=shown, params=params, query=scout_page.query, error=error,
                           single=item_id is not None, read_only=read_only(), csrf_token=bw_add_token())


def _scout_sources(data):
    """The chosen lots and storages of a Build it request; single place, use it rather than writing a copy."""
    lots, storages = data.get('lots') or [], data.get('storages') or []
    if not isinstance(lots, list) or not isinstance(storages, list) or not all(isinstance(v, str) for v in lots + storages):
        raise ValueError('Choose lots and storages by id')
    return lots, storages


def _made_copy_message(made):
    """The sentence after Build it; single place, use it rather than writing a copy."""
    pieces = plural(made['pieces'], 'piece')
    figures = f' and {plural(made["figures"], "figure")}' if made['figures'] else ''
    missing = f' · {made["missing_parts"]} still missing' if made['missing_parts'] else ''
    gaps = [f'{plural(n, noun)} {what}' for n, noun, what in ((made.get('missing_figures', 0), 'figure', 'missing'), (made.get('damaged_parts', 0), 'piece', 'damaged')) if n]
    incomplete = f' · incomplete: {", ".join(gaps)}' if gaps else ''
    return f'Made a copy · {pieces}{figures} moved out of loose stock{missing}{incomplete}'


def _after_saving(words, plain):
    """What `words()` reads for the message of a change that is saved; `plain` when that read fails, so a saved change is never told as not saved."""
    try:
        return words()
    except (LookupError, sqlite3.Error):
        return plain


def _lent_answer(db, made):
    """`dict(made, message)` after a Build it that was lent parts: the new copy by name, then what came from where."""
    from ..core import build_scout, workbench
    title = workbench.copy_title(db, made['copy_id'])
    name = ', '.join(title.rsplit(' · ', 1)) if title else 'The copy'
    moved = ' and '.join(plural(n, noun) for n, noun in ((made['pieces'], 'part'), (made['figures'], 'figure')) if n)
    sources = [f'{moved} from loose stock'] if moved else []
    sources += [f'{pieces} lent by {donor}' for donor, pieces in build_scout.lent_to(db, made['copy_id'])]
    return dict(made=f'{name} is made.', message=f'{", ".join(sources)}.')


def _build_it(db, item_id, data):
    """The answer to Build it: `message`, `event_id` and `url`; with lent parts also `made` (see `_lent_answer`)."""
    from ..core import build_scout
    lots, storages = _scout_sources(data)
    made = build_scout.build_set(db, item_id, lots=lots, storages=storages, loose=data.get('loose') is True, damaged=data.get('damaged') is True,
                                 donors=data.get('donors') is True)
    words = dict(message=_made_copy_message(made))
    if made.get('lent'):
        words = _after_saving(lambda: _lent_answer(db, made), words)
    return dict(words, event_id=made['event_id'], url=url_for('web.bw_collection_item', item_id=item_id, copy=made['copy_id']))


@web_page.post('/workbench/build-scout/<int:item_id>/<action>')
@login_required
def bw_build_scout_write(item_id, action):
    """Build it and Add to wishlist, as the screen's buttons send them (JSON with the CSRF token and the chosen stock). New branches go into the helpers, not back into this body."""
    from ..core import build_scout
    from ..core.errors import StaleMatch
    data = request.get_json(silent=True) or {}
    bw_add_csrf(data)
    if action not in ('build', 'wishlist'):
        abort(404)
    fallback = 'Nothing was saved · the stock may have changed. Review and try again.'
    try:
        with _database() as db:
            if action == 'wishlist':
                done = build_scout.wish_set(db, item_id)
                return jsonify(message='Already on the wishlist' if done['already'] else 'Added to the wishlist', event_id=done['event_id'], already=done['already'])
            answer = _build_it(db, item_id, data)
        return jsonify(answer)
    except (StaleMatch, sqlite3.Error):                     # a donor has fewer parts by now, or the write failed
        return jsonify(message=fallback), 400
    except (ValueError, Store4Error) as error:
        return jsonify(message=public(error, fallback)), 400


@web_page.post('/workbench/build-scout/undo')
@login_required
def bw_build_scout_undo():
    from ..core import collection
    from ..core.errors import BrickWorkError
    data = request.get_json(silent=True) or {}
    bw_add_csrf(data)
    try:
        with _database() as db:
            collection.undo(db, int(data['event_id']))
        return jsonify(message='Undone')
    except (BrickWorkError, KeyError, TypeError, ValueError, sqlite3.Error) as error:
        return jsonify(message=public(error, 'Nothing was undone · something changed since. Undo the later change first.')), 400


def _scout_model(db, item_id, args):
    """The ready model of this set that `model` in the address names, else `ValueError`. A `copy` in the address must be a live copy of the set."""
    from ..core import models3d
    text = args.get('model', '')
    row = models3d.get(db, int(text), include_own=True) if re.fullmatch('[0-9]{1,18}', text) else None
    if row is None or row['item_id'] != item_id or row['state'] != 'ready':
        raise ValueError('No such model of this set')
    if 'copy' in args and models3d.live_copy_set(db, args['copy']) != item_id:
        raise ValueError('No such copy of this set')
    return row


def _scout_export(db, item_id, args, sources):
    """The missing.xml export the address asks for (`build_scout.gaps_export`): the set's, also for the set's own model, or an alternate
    model's against loose stock (with the `donors` and `disassembled` of `sources`) or for the `copy`. `ValueError` for a refusal."""
    from ..core import build_scout, models3d
    model = _scout_model(db, item_id, args) if 'model' in args or 'copy' in args else None
    if model is None or 'alternate' not in model['flags']:
        return build_scout.missing_export(db, item_id, **sources)
    if 'copy' in args:
        found = models3d.alternate_copy_gaps(db, model['id'], args['copy'])
    else:
        found = models3d.stock_gaps(db, model['id'], donors=sources.get('donors', False), disassembled=sources.get('disassembled', False))
    if found is None:
        raise ValueError('This model cannot be compared')
    return build_scout.gaps_export(db, *found, of='model')


@web_page.get('/workbench/build-scout/<int:item_id>/missing.xml')
@login_required
def bw_build_scout_xml(item_id):
    """The BrickLink wanted list of the set's missing parts and figures for the chosen stock, by the exporter the copies use. With `model`
    (and `copy`) in the address it is that model's list, see `_scout_export`; a refusal is a 404."""
    from . import build_scout_page as scout_page
    params = scout_page.parse(request.args)
    try:
        with _database(read_only=True) as db:
            export = _scout_export(db, item_id, request.args, scout_page.sources(params))
    except ValueError as error:
        abort(404, public(error, 'Nothing is missing of this set'))
    return current_app.response_class(export['xml'], mimetype='application/xml', headers={
        'Content-Disposition': 'attachment; filename="brickwork-build-scout-missing.xml"', 'Cache-Control': 'no-store'})


@web_page.post('/workbench/check-parts/<copy_id>')
@login_required
def bw_check_write(copy_id):
    return bw_check_save(copy_id)


@web_page.post('/workbench/check-parts/<copy_id>/figure/<int:copy_figure_id>')
@login_required
def bw_check_figure_write(copy_id, copy_figure_id):
    return bw_check_save(copy_id, copy_figure_id)


def bw_check_save(copy_id, figure=None):
    import uuid
    from ..core import checker
    _same_origin()
    payload = request.get_json(silent=True) if request.is_json else dict(request.form)
    if not isinstance(payload, dict):
        return jsonify(error='Choose a checker action'), 400
    bw_add_csrf(payload)
    payload.pop('csrf_token', None)
    if not request.is_json:
        payload['operation'] = uuid.uuid4().hex
        if payload.get('action') not in ('start', 'restart'):
            abort(400)
    back = url_for('web.bw_check_figure', copy_id=copy_id, copy_figure_id=figure) if figure else url_for('web.bw_check_copy', copy_id=copy_id)
    try:
        with _database() as db:
            state = checker.write(db, copy_id, payload, figure)
    except (ValueError, sqlite3.Error, OSError) as error:
        message = public(error, 'The answer could not be saved. Retry.')
        if not request.is_json:
            flash(message, 'bw-checker')
            return redirect(back)
        return jsonify(error=message), 409
    if not request.is_json:
        return redirect(back if figure else url_for('web.bw_check_copy', copy_id=copy_id, run=1))
    response = jsonify(state=state)
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.post('/workbench/save/<action>')
@login_required
def bw_workbench_save(action):
    from ..core import workbench
    data = request.get_json(silent=True) or {}
    bw_add_csrf(data)
    if action == 'lend':
        return bw_workbench_lend(data)
    try:
        with _database() as db:
            if action == 'transfer':
                event = workbench.transfer(db,data['source_id'],data['copy_id'],data['target'],data['target_id'],data['quantity'])
            elif action == 'found':
                return bw_workbench_found(db, data)
            elif action == 'undo':
                workbench.undo(db,int(data['event_id']))
                return jsonify(message='Undone')
            else:
                abort(404)
        return jsonify(message='Saved',event_id=event)
    except (ValueError,KeyError,TypeError,sqlite3.Error):
        return jsonify(message='Nothing was saved · stock or missing count may have changed. Review and try again.'),400


def _donor_left(db, copy_id, match):
    """The pieces the donor copy still has in its first line that `match` accepts, 0 without one."""
    from ..core import lending
    return next((r['have'] for r in lending.donor_lines(db, copy_ids=[copy_id]) if match(r)), 0)


def _left_answer(message, left):
    """The 409 of a donor that has fewer pieces than asked: `message` and `left`, the pieces it still has."""
    return jsonify(message=message, left=left), 409


def bw_workbench_found(db, data):
    """The answer to the Part Runner's Found: `message` and `event_id` (what Undo takes); with `donor_copy_id` see `_found_short` for a donor
    that has too few. Other refusals are raised for the caller."""
    from ..core import add, lending, workbench
    from ..core.errors import StaleMatch
    donor = data.get('donor_copy_id') or None
    item_id, colour = int(data['item_id']), data['color_id']
    destination, assignments = data['destination'], data.get('assignments', {})
    try:
        event = workbench.found(db, item_id, colour, destination, assignments, data['quantity'], donor_copy_id=donor)
    except StaleMatch as exc:
        if donor is None or str(exc) != lending.DONOR_SHORT:
            raise
        return _found_short(db, data, donor, lambda r: (r['item_id'], r['color_id']) == (item_id, colour))
    message = 'Saved'
    if donor is not None and destination != 'list':
        quantity = add.quantity(data['quantity'])
        message = _after_saving(lambda: workbench.found_sentence(db, item_id, colour, destination, assignments, quantity, donor), message)
    return jsonify(message=message, event_id=event)


def _found_short(db, data, donor, match):
    """The refusal of a Found that asks more than the donor has. `donor_have` is the count the page showed: 409 with `left` when the request
    was within it (the donor has fewer by now) or the donor has none left, else 400."""
    from ..core import add, lending, workbench
    title = workbench.copy_title(db, donor)
    if title is None:
        return _left_answer(lending.DONOR_SHORT, 0)
    left = _donor_left(db, donor, match)
    if not left:
        return _left_answer(f'Not lent: these parts are no longer in {title}.', 0)
    shown = data.get('donor_have')
    if type(shown) is not int or add.quantity(data['quantity']) > shown:
        return jsonify(message=f'{title} has only {left} of these parts.'), 400
    return _left_answer(f'Not lent: only {left} of these parts are left in {title}.', left)


def bw_workbench_lend(data):
    """The answer to a lend from a donor line to a missing line: `message` and `event_id` (what Undo takes); 409 with `left`, the pieces
    the donor still has, when it has fewer than asked; 400 with `message` for any other refusal. The caller has checked the CSRF token."""
    from ..core import lending, workbench
    from ..core.errors import StaleMatch
    fallback = 'Nothing was saved · stock or missing count may have changed. Review and try again.'
    try:
        donor_line, to_line = workbench._line_id(data['copy_part_id']), workbench._line_id(data['to_copy_part_id'])
        if donor_line is None or to_line is None:
            raise ValueError(fallback)
        with _database() as db:
            try:
                done = lending.lend(db, donor_line, data['quantity'], to_copy_part_id=to_line)
            except StaleMatch as exc:
                if str(exc) != lending.DONOR_SHORT:
                    raise
                row = db.execute('SELECT copy_id FROM main.copy_part WHERE id=?', (donor_line,)).fetchone()
                left = _donor_left(db, row['copy_id'], lambda r: r['copy_part_id'] == donor_line) if row else 0
                return _left_answer(lending.DONOR_SHORT, left)
        return jsonify(message='Saved', event_id=done['event_id'])
    except (ValueError, KeyError, TypeError, Store4Error, sqlite3.Error) as exc:
        return jsonify(message=public(exc, fallback)), 400


@web_page.get('/workbench/part-to-inventory')
@login_required
def bw_inventory():
    from ..core.part_inventory import options
    error, data = None, dict(colours=[], lots=[], storages=[], places=[], currency='')
    try:
        with _database(read_only=True) as db:
            data = options(db)
    except (ValueError, sqlite3.Error) as exc:
        error = public(exc, 'Brick Work database is not available. Check BW_DB_PATH and try again.')
    return render_no_store('web/toni/web/bw_inventory.html', **data, error=error, csrf_token=bw_add_token())


def bw_ledger_payload():
    _same_origin()
    data=request.get_json(silent=True) if request.is_json else request.form.to_dict()
    if not isinstance(data,dict):
        abort(400,'Choose valid form values')
    bw_add_csrf(data)
    return data


def _dated(history):
    """The rows of a history with their time in the app's words (`when`), for the shared `history` macro."""
    from .formatting import short_stamp
    return [dict(r, when=short_stamp(r['at'], True)) for r in history]


def _orders_page(screen):
    from ..core import orders
    error = None
    rows = []
    try:
        with _database(read_only=True) as db:
            rows = orders.listing(db)
    except (ValueError, sqlite3.Error) as exc:
        error = public(exc, 'Brick Work database is not available. Check BW_DB_PATH and try again.')
    return render_no_store('web/toni/web/bw_orders.html', rows=rows, detail=None, screen=screen, error=error, csrf_token=bw_add_token())


@web_page.get('/workbench/orders')
@login_required
def bw_orders():
    return _orders_page('list')


@web_page.get('/workbench/orders/import')
@login_required
def bw_orders_import():
    return _orders_page('import')                          # the three ways in have a page of their own (#1784)


@web_page.get('/workbench/orders/<int:order_id>')
@login_required
def bw_order(order_id):
    from ..core import orders, order_words, ledger, add
    try:
        with _database(read_only=True) as db:
            data = orders.detail(db, order_id)
            data['history'] = _dated(order_words.worded(db, data['history']))
            rows = orders.listing(db)
            data['destinations'] = orders.destinations(db, data['saved'])
            data['colours'] = add.colors(db)
            data['storages'] = ledger.storages(db)
            data['lots'] = [dict(r) for r in db.execute('SELECT id,name FROM lot WHERE archived_at IS NULL ORDER BY name')]
    except (ValueError, sqlite3.Error):
        abort(404)
    order_view = request.args.get('view', 'detail')
    if order_view not in ('detail', 'count', 'allocation', 'history'):
        order_view = 'detail'
    return render_no_store(
        'web/toni/web/bw_orders.html', rows=rows, detail=data,
        order_phase=next(r['phase'] for r in rows if r['id'] == order_id),
        order_view=order_view, error=None, csrf_token=bw_add_token())


@web_page.post('/workbench/part-to-inventory/detect')
@login_required
def bw_inventory_detect():
    import base64
    import uuid
    from ..core import identify
    from ..core.sources.brickognize import photo_bytes
    from ..core.sources.base import audit_origin, SourceError
    bw_add_csrf(request.form)
    try:
        upload = request.files.get('file')
        if not upload:
            raise ValueError('Choose a photo')
        photo = photo_bytes(upload.read(8 * 1024 * 1024 + 1))
        endpoint = request.form.get('endpoint', 'parts')
        if endpoint not in ('parts', 'figs'):
            raise ValueError('Choose parts or figures')
        with _database() as db, audit_origin('app'):
            choices, unresolved = identify.recognise(db, photo, {'parts': 'part', 'figs': 'minifigure'}[endpoint])
        if not choices:
            return jsonify(error='Nothing identified · try another photo', unresolved=unresolved), 400
        proposal = dict(id=uuid.uuid4().hex, owner=bw_add_token(), candidates=choices, photo=base64.b64encode(photo).decode())
        return jsonify(candidates=choices, unresolved=unresolved, token=bw_add_signer().dumps(proposal))
    except (ValueError, SourceError, sqlite3.Error, OSError) as exc:
        return jsonify(error=public(exc, 'Could not recognise this photo')), 400


@web_page.get('/workbench/part-to-inventory/lookup')
@login_required
def bw_inventory_lookup():
    """#42: what the review step can infer for one piece: the part's colours and, with a colour, where the same part, colour and condition
    already sits. JSON for the page's script."""
    from ..core import part_inventory
    try:
        item_id = int(request.args.get('item_id', ''))
        colour = request.args.get('colour')
        colour = int(colour) if colour not in (None, '') else None
        with _database(read_only=True) as db:
            body = dict(colours=part_inventory.known_colours(db, item_id))
            if colour is not None:
                body['existing'] = part_inventory.existing_rows(db, item_id, colour, request.args.get('condition', 'U'))
    except (ValueError, OverflowError):
        return jsonify(error='Choose a part, a colour and used or new'), 400
    except sqlite3.Error:
        return jsonify(error='Could not look up your stock · saving still works'), 503
    return no_store(jsonify(body))


@web_page.post('/workbench/part-to-inventory/save')
@login_required
def bw_inventory_save():
    import hashlib
    from itsdangerous import BadSignature, SignatureExpired
    from ..core import part_inventory
    data = request.get_json(silent=True) or {}
    bw_add_csrf(data)
    try:
        if not isinstance(data.get('pieces'), list) or not 1 <= len(data['pieces']) <= 6:
            raise ValueError('Review between 1 and 6 pieces')
        pieces = []
        for piece in data['pieces']:
            proposal = bw_add_signer().loads(piece['token'], max_age=3600)
            if proposal['owner'] != bw_add_token():
                raise ValueError('Review these photos again')
            pieces.append(dict(**proposal, chosen=piece['chosen']))
        if data.get('destination') == 'lot' and not (data.get('lot_id') or data.get('new_lot')):
            raise ValueError('Choose a lot or create one')
        ids = sorted(p['id'] for p in pieces)
        if len(set(ids)) != len(ids):
            raise ValueError('A piece can only be added once')
        batch = hashlib.sha256('|'.join(ids).encode()).hexdigest()
        with _database() as db:
            event = part_inventory.save(db, pieces, batch=batch, condition=data.get('condition', 'U'), lot_id=data.get('lot_id'), storage_id=data.get('storage_id'), new_lot=data.get('new_lot'), keep_photos=data.get('keep_photos', True) is True)
            created = None
            if data.get('new_lot'):
                row = db.execute("SELECT l.id, l.name, substr(l.created_at,1,10) AS created_date FROM main.event e JOIN main.lot l ON l.id = json_extract(e.new_value, '$.lot') WHERE e.id = ?", (event,)).fetchone()
                created = dict(row) if row else None
        return jsonify(event=event, message='Receipts saved. Batch added.', lot=created)
    except SignatureExpired:
        return jsonify(error='This batch expired after an hour · identify the pieces again'), 400
    except part_inventory.StaleTarget as exc:
        return jsonify(error=public(exc), stale=dict(stock_id=exc.stock_id, piece=exc.piece)), 400
    except part_inventory.NewLotError as exc:
        return jsonify(error=public(exc)), 400
    except (BadSignature, ValueError, KeyError, TypeError, sqlite3.Error, OSError):
        return jsonify(error='Could not add this batch · review the pieces and destination'), 400


@web_page.post('/workbench/part-to-inventory/undo')
@login_required
def bw_inventory_undo():
    from ..core.part_inventory import undo
    data = request.get_json(silent=True) or {}
    bw_add_csrf(data)
    try:
        with _database() as db:
            undo(db, int(data.get('event', 0)))
        return jsonify(message='Undone')
    except (ValueError, TypeError, sqlite3.Error) as exc:
        return jsonify(error=public(exc, 'Nothing was saved · review the values and try again')), 400
@web_page.post('/workbench/orders/action/<action>')
@login_required
def bw_orders_action(action):
    from ..core import orders
    from ..core.sources.base import audit_origin, SourceError
    data = bw_ledger_payload()
    try:
        with _database() as db, audit_origin('app'):
            if action == 'placed':
                from ..core.sources.bricklink import BrickLink
                imported = {str(row['bricklink_order_id']) for row in orders.listing(db)}
                placed = BrickLink(db).list_orders()
                return jsonify(orders=[dict(number=str(row['order_id']), store=row.get('store_name') or row.get('seller_name') or 'Store not recorded', date=row.get('date_ordered') or '', imported=str(row['order_id']) in imported) for row in placed])
            elif action == 'import':
                text = data.get('text', '')
                upload = request.files.get('file')
                if upload:
                    text = upload.read(1024 * 1024 + 1).decode('utf-8-sig')
                result = orders.import_document(db, data['source'], text, choice=data.get('choice', 'new'), number=data.get('number'), label=upload.filename if upload else None)
                return jsonify(**result, message='Already imported · open the existing order' if result['duplicate'] else 'Draft saved · review the lines', url=url_for('web.bw_order', order_id=result['order_id']))
            elif action == 'match':
                event = orders.match(db, int(data['order_id']), int(data['line_id']), item_id=int(data['item_id']) if data.get('item_id') not in (None, '') else None,
                                     color_id=data.get('color_id'), item_type=data.get('item_type'), item_no=data.get('item_no'))
            elif action in ('review', 'reopen', 'save'):
                event = orders.phase(db, int(data['order_id']), int(data['document_id']), action, data.get('pairs'))
            elif action == 'received':
                event = orders.received(db, int(data['order_id']), data['counts'])
            elif action == 'allocate':
                event = orders.allocate(db, int(data['order_id']), data['chosen'])
            elif action == 'hold':
                event = orders.hold(db, int(data['order_id']), int(data['line_id']), data['held'])
            elif action == 'reconcile':
                event = orders.reconcile(db, int(data['order_id']))
            elif action == 'undo':
                orders.undo(db, int(data['event_id']))         # pressed again after a lost reply: already undone, so "Undone" too (#1792)
                return jsonify(message='Undone')
            else:
                abort(404)
        return jsonify(message='Saved', event_id=event)
    except (ValueError, KeyError, TypeError, sqlite3.Error, SourceError, UnicodeError) as exc:
        return jsonify(message=public(exc, 'Nothing was saved · review the values and try again')), 400


@web_page.get('/workbench/orders/<int:order_id>/short.xml')
@login_required
def bw_order_short(order_id):
    import json
    from urllib.parse import quote
    from ..core.orders import short_export
    with _database(read_only=True) as db:
        try:
            result = short_export(db, order_id)
        except ValueError:
            abort(404)
    response = current_app.response_class(result['xml'], mimetype='application/xml')
    response.headers['Content-Disposition'] = 'attachment; filename="order-short.xml"'
    response.headers['Cache-Control'] = 'no-store'
    if result['skipped']:                                  # a line BrickLink cannot name is left out and said so (M.8g's header)
        response.headers['X-Bw-Skipped'] = quote(json.dumps(result['skipped'], separators=(',', ':')))
    return response


@web_page.get('/workbench/storage')
@web_page.get('/workbench/storage/<identifier>')
@login_required
def bw_storages(identifier=None):
    from ..core import ledger
    from . import token_rows
    error, rows, detail, history, line = None, [], None, None, None
    done = token_rows.event_id(request.args.get('done', ''))       # the move or archive that opened this page (#1798); only its id travels
    from ..core import labels
    label_address = dict(value=request.host_url.rstrip('/'), warning=False)
    explicit = bool(identifier)
    try:
        with _database(read_only=True) as db:
            rows = ledger.storages(db)
            history = _dated(ledger.storage_history(db))                # before the chosen storage: an archived one is refused, and its History has the Undo
            label_address = labels.address(db, request.host_url)
            places = [r for r in rows if r['id']]
            # 12c: the first storage is selected until another is chosen; with none, the empty state.
            if identifier:
                detail = ledger.storage_view(db, None if identifier == 'unstored' else identifier, rows)
            elif places:
                detail = ledger.storage_view(db, places[0]['id'], rows)
            line = ledger.storage_line(db, done) if done is not None else None
    except (ValueError, sqlite3.Error) as exc:
        error = ('The storage on this label was archived. Undo it in History, or print a new label for where the items are now.' if str(exc) == 'Location is unavailable' else public(exc, 'Brick Work database is not available. Check BW_DB_PATH and try again.'))
    return render_no_store('web/toni/web/bw_storage.html', rows=rows, detail=detail, explicit=explicit, history=history, line=line, error=error, csrf_token=bw_add_token(),
        storage_types=_ledger().STORAGE_TYPES, label_address=label_address, label_layouts=labels.LAYOUTS)


@web_page.get('/workbench/storage/labels/<output>')
@login_required
def bw_storage_labels(output):
    from io import BytesIO
    from flask import send_file
    from ..core import labels, errors
    if output not in ('plan', 'preview.png', 'download'):
        abort(404)
    try:
        with _database(read_only=True) as db:
            found = labels.plan(db, (request.args.get('ids') or '').split(',') if request.args.get('ids') else [], request.args.get('layout', 'a4-21'), request.host_url)
        if output == 'plan':
            response = jsonify(found)
        elif output == 'preview.png':
            try:
                page = int(request.args.get('page', '0'))
            except ValueError:
                raise ValueError('Choose a preview sheet') from None
            image = labels.page_image(found, page, guides=True)
            data = BytesIO()
            image.save(data, 'PNG')
            data.seek(0)
            response = send_file(data, mimetype='image/png')
        else:
            data, mime, name = labels.download(found)
            response = send_file(BytesIO(data), mimetype=mime, download_name=name, as_attachment=True)
    except (ImportError, errors.LabelsUnavailable):
        return jsonify(message=labels.UNAVAILABLE_MESSAGE), 503
    except (ValueError, sqlite3.Error) as exc:
        return jsonify(message=public(exc, 'Labels are unavailable')), 400
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.post('/workbench/storage/action/<action>')
@login_required
def bw_storage_action(action):
    from ..core import ledger
    data = bw_ledger_payload()
    try:
        with _database() as db:
            if action == 'save':
                extra = {k: data[k] for k in ('type', 'parent_id', 'note') if k in data}
                identifier, event = ledger.storage_save(db, data.get('id'), data['name'], **extra)
                return jsonify(message='Saved', event_id=event, url=url_for('web.bw_storages', identifier=identifier))
            elif action == 'place_kind':
                event = ledger.place_kind(db, data['id'], data.get('kind'))
            elif action == 'move':
                event = ledger.move(db, data.get('storage_id') or None, data['selections'])
                page = dict(identifier=str(data['from'])) if data.get('from') else {}       # back to the storage the move was made on
                return jsonify(message='Saved', event_id=event, url=url_for('web.bw_storages', **page, done=event))
            elif action == 'archive':
                event = ledger.storage_archive(db, data['id'], move_to_unstored=data.get('move_to_unstored') in (True, 'yes'))
                return jsonify(message='Archived', event_id=event, url=url_for('web.bw_storages', done=event))
            elif action == 'undo':
                ledger.undo(db, int(data['event_id']))         # pressed again after a lost reply: already undone, so "Undone" too (#1792)
                return jsonify(message='Undone')
            else:
                abort(404)
        return jsonify(message='Saved', event_id=event)
    except (ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        return jsonify(message=public(exc, 'Nothing was saved · review the values and try again')), 400


@web_page.get('/collection/sets')
@login_required
def bw_sets():
    return bw_collection('S')


@web_page.get('/workbench/lot-sorter')
@login_required
def bw_lot_sorter():
    return bw_collection('P')


@web_page.get('/collection/<kind>')
@login_required
def bw_collection(kind):
    from . import ui
    from .admin_ops import brickwork_path
    from ..core import collection
    from ..core.connect import NoCatalogue
    from . import setup_state
    kind = kind.upper()
    if kind not in collection.TYPES:
        abort(404)
    error = None
    rows, choices = [], dict(storages=[], places=[], lots=[], flags=[], colours=[])
    saved_views_list, open_view = [], None
    try:
        if brickwork_path().is_file():                                 # no file yet: the first-run page, as with no catalogue
            with _database(read_only=True) as db:
                rows = collection.listing(db, kind)
                from .model_views import attach_stills
                attach_stills(db, rows)
                choices = collection.options(db)
                saved_views_list, open_view = saved_view_views.page_views(db, rows, request.args.get('view')) if kind == 'S' else ([], None)
    except NoCatalogue:
        pass                                                           # first run: the page says how to get a catalogue
    except (sqlite3.Error, OSError, ValueError) as exc:
        error = public(exc, 'Brick Work database is not available. Check BW_DB_PATH and try again.')
    return render_no_store('web/toni/web/bw_collection.html',
        title='Lot Sorter' if request.endpoint == 'web.bw_lot_sorter' else collection.TYPES[kind], kind=kind, rows=rows, records=ui.bw_collection_records(rows), choices=choices, error=error,
        storage_index=collection.storage_index(rows, choices['storages']) if kind == 'S' else [],
        source_chips=collection.source_chips(rows), source_words=collection.source_words(),
        lot_total=ui.lot_total(rows) if kind == 'P' else 0,
        csrf_token=bw_add_token(), can_edit=bw_collection_editable(), detail=None, saved_views=saved_views_list, open_view=open_view,
        first_run=setup_state.first_run(bw_collection_editable()) if kind == 'S' and not rows and not error else None)


def bw_collection_editable():
    from ..api import read_only
    from .auth import LoginManager
    return not read_only() and LoginManager.is_authenticated()


def _colour_arg(text):
    """`?colour=` of an item page: None when absent, colour 1 for `none` (3.3's "no colour"), else the number; anything else is a 404."""
    from ..core import collection
    try:
        return (collection.NO_COLOUR if text == 'none' else int(text)) if text else None
    except ValueError:
        abort(404, 'Colour is unavailable')


def _figure_pick(comparisons, args):
    """The comparison the figure page opens on: by place (by copy when no place is asked), else by stock, else the first."""
    asked = args.get('place') or ('figure:' + args['figure'] if args.get('figure') else None)
    by_place = next((r for r in comparisons if r['place'] == asked or (not asked and r['copy_id'] == args.get('copy') and r['copy_id'])), None)
    by_stock = next((r for r in comparisons if args.get('stock') and r['stock_id'] == args['stock']), None)
    return by_place or by_stock or next(iter(comparisons), None)


def _figure_module(db, item_id, args):
    """The three detail keys of a figure's page: its comparisons, their refresh state and the one picked."""
    from ..core import figures
    from .figure_views import refresh_state
    comparisons = figures.compare(db, item_id)
    return dict(figure_comparisons=comparisons, figure_refresh=refresh_state(db, comparisons), figure_comparison=_figure_pick(comparisons, args))


@web_page.get('/collection/item/<int:item_id>')
@login_required
def bw_collection_item(item_id):
    # new branches go into the helpers above, not back into this body
    from ..core import collection
    from ..store4.connect import has_catalogue
    try:
        colour_arg = request.args.get('colour')
        with _database(read_only=True) as db:
            moved = db.execute('SELECT new_id FROM item_redirect WHERE old_id=?', (item_id,)).fetchone()
            if moved:                                                      # a merged item answers with the item it was merged into (design 3.6)
                from .ui import passthrough_args
                session['bw_merged_from'] = item_id                        # the survivor's page says where the visitor came from, with Unmerge (M.10 B)
                return redirect(url_for('web.bw_collection_item', item_id=moved[0], **passthrough_args('item_id')), 301)
            colour = _colour_arg(colour_arg)
            row = db.execute('SELECT kind FROM item WHERE id=?', (item_id,)).fetchone() or (
                db.execute('SELECT kind FROM catalogue.item WHERE id=?', (item_id,)).fetchone() if has_catalogue(db) else None)
            if row is None:
                abort(404, 'Item is unavailable')
            letter = collection.type_of(row['kind'])
            g.bw_nav_type = letter
            colour_choices = collection.part_colours(db, item_id) if row['kind'] == 'part' and colour is None else []
            if len(colour_choices) == 1:
                from .ui import passthrough_args
                args = passthrough_args('item_id')
                args['colour'] = colour_choices[0]['color_id']
                return redirect(url_for('web.bw_collection_item', item_id=item_id, **args))
            detail = collection.detail(db, item_id, colour=colour, copy_id=request.args.get('copy') if letter!='M' else None, stock_id=request.args.get('stock'))
            if letter == 'M':
                detail.update(_figure_module(db, item_id, request.args))
            detail['colour_choices'] = colour_choices if len(colour_choices) > 1 else []
            choices = collection.options(db)
            from ..core import identity_admin
            if not detail['colour_choices']:
                detail['links'] = identity_admin.links(db, item_id, colour)
            detail['merged_into'] = identity_admin.merged_into(db, item_id)
            detail['merged_from'] = session.pop('bw_merged_from', None)
            detail['identity_notice'] = identity_notice(db, request.args.get('done', ''))
            from . import set_trivia, valuation_views
            sold_here = letter == 'S' and not detail['colour_choices']
            detail['trivia'] = set_trivia.lines(db, item_id) if letter == 'S' else []
            detail['value'] = valuation_views.detail_module(db, detail.get('selected')) if sold_here else None
            from ..core import selling
            detail['sell'] = selling.module(db, detail.get('selected')) if sold_here else None
            from .model_views import attach_stills
            attach_stills(db, [detail], skip_photographed=False)
    except ValueError as exc:
        abort(404, str(exc))
    return bw_collection_detail_response(detail, choices, collection.TYPES.get(letter, 'Collection'), colour)


def identity_notice(db, text):
    """`?done=<event id>` on an item page: `dict(id, text, undo)` for the identity decision that was just made (`undo` when it can still be
    undone), else None."""
    import json
    from . import token_rows
    from ..core import undo as undoing
    identifier = token_rows.event_id(text)
    if identifier is None:
        return None
    event = db.execute("SELECT e.* FROM main.event e WHERE e.id=? AND e.entity_kind IN ('item','item_link','item_provider_status')", (identifier,)).fetchone()
    if event is None:
        return None
    name = lambda item_id: (db.execute('SELECT name FROM main.item WHERE id=?', (item_id,)).fetchone() or ['that item'])[0] or 'that item'
    if event['field'] == 'merge':
        try:
            moved = sum(sum(c.values()) for t, c in json.loads(event['new_value'])['counts'].items() if t != 'item')
        except (ValueError, KeyError, TypeError):
            moved = 0
        words = f'Merged {name(int(event["old_value"]))} into this item' + (f' · {plural(moved, "row")} moved' if moved else '')
    elif event['field'] == 'unmerge':
        words = f'Unmerged {name(int(event["old_value"]))}'
    elif event['field'] == 'change_variant':
        try:
            moved = sum(sum(c.values()) for t, c in json.loads(event['new_value'])['counts'].items() if t != 'item_link')
        except (ValueError, KeyError, TypeError):
            moved = 0
        words = f'Changed variant from {name(int(event["old_value"]))} to this item' + (f' · {plural(moved, "row")} moved' if moved else '')
    elif event['field'] == 'prefer':
        words = 'Preferred link saved'
    elif event['field'] == 'add':
        words = 'BrickLink number linked'
    else:
        words = 'Saved'
    can = db.execute(f"SELECT 1 FROM main.event e WHERE e.id=? AND {undoing.undoable_sql('e')} AND NOT {undoing.undone_sql('e')}", (identifier,)).fetchone()
    return dict(id=identifier, text=words, undo=bool(can))


def _identity_choice_page(item_id, blocker, search, preview, template, title, name):
    # the single place for the merge and change-variant pages: use it rather than writing a copy
    from ..core import collection
    if not bw_collection_editable():
        abort(403, 'Changes are switched off on this instance')
    query, target = request.args.get('q', '').strip()[:60], request.args.get('target')
    try:
        with _database(require_catalogue=False) as db:
            base = db.execute('SELECT * FROM main.item WHERE id=?', (item_id,)).fetchone()
            if base is None:
                abort(404, 'Item is unavailable')
            if base['merged_into'] is not None:
                return redirect(url_for('web.bw_collection_item', item_id=base['merged_into']))
            this = collection.decorate(db, [dict(item_id=item_id, name=base['name'], year=base['year'])])[0]
            refusal = blocker(db, item_id)
            results = [] if refusal else search(db, item_id, query)
            chosen = shown = None
            if target and not refusal and target.isdigit():
                chosen = collection.decorate(db, [dict(item_id=int(target))])[0]
                shown = preview(db, item_id, int(target))
    except ValueError as exc:
        abort(404, str(exc))
    return render_no_store(template, title=title, **{name: this}, blocker=refusal, query=query,
        results=results, chosen=chosen, preview=shown, csrf_token=bw_add_token(), can_edit=True)


@web_page.get('/collection/item/<int:item_id>/merge')
@login_required
def bw_item_merge(item_id):
    """Merge a local (or catalogue-retired) item into another: search for the survivor, see what moves and what refuses, then confirm."""
    from ..core import identity_admin
    return _identity_choice_page(item_id, identity_admin.merge_blocker, identity_admin.survivors, identity_admin.merge_preview,
                                 'web/toni/web/bw_item_merge.html', 'Merge item', 'loser')


@web_page.get('/collection/item/<int:item_id>/change-variant')
@login_required
def bw_item_change_variant(item_id):
    """Change variant (issue #151): everything owned of a live catalogue figure or part moves to its other variant. Search for the variant, see what
    moves and what refuses, then confirm. The page of the merge, for two items that both stay in the catalogue."""
    from ..core import identity_admin
    return _identity_choice_page(item_id, identity_admin.variant_blocker, identity_admin.variants, identity_admin.variant_preview,
                                 'web/toni/web/bw_item_change_variant.html', 'Change variant', 'old')


def _identity_refusal(exc, action, item_id, target):
    """The refusal text of a decision on an item page: the change of a variant, and Undo (which may undo one), in plain words; any other as it is."""
    from ..core import errors, identity_admin
    text = str(exc)
    if not isinstance(exc, errors.Conflict) or not (action == 'change_variant' or (action == 'undo' and 'since the change of variant' in text)):
        return text
    try:
        with _database(require_catalogue=False) as db:
            return identity_admin.explain_variant_refusal(db, text, item_id, int(target) if target and target.isdigit() else None)
    except Exception:                                                                # the plain words are a courtesy: never lose the refusal itself
        return text


@web_page.post('/collection/item/<int:item_id>/identity')
@login_required
def bw_item_identity(item_id):
    """A decision made on an item page: merge, change variant, unmerge, preferred link, BrickLink number, or Undo of the last one."""
    from flask import flash
    from ..core import errors
    from . import admin_ops
    _guard()
    action = request.form.get('action', '')
    args = {k: request.form[k] for k in ('colour',) if request.form.get(k)}
    fields = ('target', 'number', 'link', 'colour', 'merge', 'event')
    back = url_for('web.bw_collection_item', item_id=item_id, **args)
    try:
        result = admin_ops.tools_write('identity', action=action, item=str(item_id), **{k: request.form.get(k) or None for k in fields})
    except (errors.BrickWorkError, ValueError, TypeError) as exc:
        flash('Not saved · ' + (_identity_refusal(exc, action, item_id, request.form.get('target')) if isinstance(exc, errors.BrickWorkError) else 'Check the values and try again.'), 'error')
        if action in ('merge', 'change_variant'):
            return redirect(url_for('web.bw_item_merge' if action == 'merge' else 'web.bw_item_change_variant', item_id=item_id, target=request.form.get('target')))
        return redirect(back)
    if action == 'undo':
        flash('Undone', 'success')
        return redirect(back)
    if action in ('merge', 'change_variant'):                                      # the rows are on the other item now: its page shows the notice and Undo
        return redirect(url_for('web.bw_collection_item', item_id=int(request.form['target']), done=result['event_id']))
    return redirect(url_for('web.bw_collection_item', item_id=item_id, done=result.get('event_id'), **args))


@web_page.get('/collection/item/<kind>/<path:number>')
@login_required
def bw_collection_item_by_number(kind, number):
    """Number URLs of earlier versions (and a pasted number): the item the number names, through `core.items.find`. The colour of
    a part is a BrickLink colour number there, and means the colour that number stands for."""
    from .ui import passthrough_args
    from ..core import items
    from ..store4 import identity
    kind_word = items.kind_of_type(kind.upper()) if len(kind) == 1 and kind.upper() in items.KIND_TYPE.values() else kind if kind in items.KINDS else None
    if kind_word is None:
        abort(404, 'Item is unavailable')
    args = passthrough_args('kind', 'number', 'item_id')            # item_id is the destination's own parameter
    with _database(read_only=True) as db:
        found = items.find(db, kind_word, number, limit=1, custom=True)
        if not found:
            abort(404, 'Item is unavailable')
        item_id = found[0]['item_id']
        if kind_word == 'part' and 'colour' in args:
            old = args.pop('colour')[0]
            try:
                resolved = identity.resolve_inverse(db, items.type_of_kind(kind_word), number, None if old == 'none' else str(old))
            except Exception:                                              # an ambiguous or unknown colour: the part, and its colour chooser
                resolved = None
            if resolved:
                item_id, args['colour'] = resolved[0], resolved[1]
    return redirect(url_for('web.bw_collection_item', item_id=item_id, **args), 301)


def _used_set(row):
    """The item id of the set a used-in row belongs to."""
    return row.get('set_id') or row['item_id']


def _show_in_set(detail, colour):
    """`(part string, ready set ids)` for the used-in rows of a part or figure page: one `ready_items` call, only when there are rows."""
    from ..core import models3d
    used = detail.get('used_in') or []
    if detail.get('item_type') == 'M':
        part = str(detail['item_id'])
    elif detail.get('item_type') == 'P' and colour is not None:
        part = f"{detail['item_id']}:{colour}"
    else:
        return None, set()
    if not used:
        return part, set()
    set_ids = sorted({_used_set(r) for r in used})
    with _database(read_only=True) as db:
        return part, set(models3d.ready_items(db, set_ids))


def _part_3d(detail, colour):
    """The address of a part's 3D view when a shape can be shown (`ready` or `not_made`), else None."""
    if detail.get('item_type') != 'P':
        return None
    from ..core import part_shape
    try:
        with _database(read_only=True) as db:
            found = part_shape.state(db, detail['item_id'])
    except (sqlite3.Error, OSError):
        current_app.logger.warning('Could not check the 3D shape of part %s', detail['item_id'], exc_info=True)
        return None
    if found['state'] not in ('ready', 'not_made'):
        return None
    return url_for('web.bw_parts3d_one', item_id=detail['item_id'], **({'colour': colour} if colour is not None else {}))


def _set_stand_in_counts(detail):
    """Each part line of the shown copy with missing > 0 gets `stand_in_count`, its covered stand-ins: one query for the page."""
    from ..core import stand_ins
    from ..core.model_instance import _shown_copy
    lines = [l for l in detail.get('consists') or () if l.get('missing') and not l.get('spare') and not l.get('minifig_no') and l.get('id') is not None]
    if not lines:
        return
    copy_id = _shown_copy(detail)[0]
    if copy_id is None:
        return
    with _database(read_only=True) as db:
        by_line = stand_ins.for_copy(db, copy_id)
    for line in lines:
        line['stand_in_count'] = stand_ins.covered(line['missing'], by_line.get(line['id'], []))


def _set_custom_facts(detail):
    """`detail['custom']`: the fields of a custom set's page, else None; `detail['set_photos']`: the set's own photo beside a copy's."""
    from ..core import items
    from . import custom_set_page
    detail['custom'], detail['set_photos'] = None, []
    if detail.get('number_source') == items.CUSTOM:
        with _database(read_only=True) as db:
            detail['custom'] = custom_set_page.facts(db, detail['item_id'])
            detail['set_photos'] = custom_set_page.photos(db, detail)


def bw_collection_detail_response(detail, choices, title, colour=None, back_list=None):
    from .model_views import set_page_model                                # lazy: model_views imports this module
    _set_stand_in_counts(detail)
    _set_custom_facts(detail)
    for photo in (*detail['set_photos'], *detail.get('photos', ())):                                 # an own photo is served by the image route, by its text id
        photo['url'] = url_for('web.bw_image', image_id=photo['id'])
    part_string, ready_sets = _show_in_set(detail, colour)
    back_add = url_for('web.bw_add', back='search') if detail.get('item_type') == 'S' and from_add(request.args) else None
    return render_no_store('web/toni/web/bw_collection_detail.html',
        title=title, detail=detail, choices=choices, csrf_token=bw_add_token(), can_edit=bw_collection_editable(),
        model3d=set_page_model(detail, request.args), part_string=part_string, ready_sets=ready_sets, part_3d=_part_3d(detail, colour),
        back_list=back_list, back_add=back_add)


@web_page.get('/collection/wishes')
@login_required
def bw_collection_wishes():
    """The address of the former second wishlist page (#1785): there is one Wishlist, under Planning."""
    return redirect(url_for('web.bw_planning', screen='wishlist'), 301)


def _back_list(db):
    """The wishlist the reader opened a wish from (`list`), or None for all lists; one that is gone or archived reads as all."""
    asked = request.args.get('list')
    return asked if asked and db.execute('SELECT 1 FROM wishlist WHERE id=? AND archived_at IS NULL', (asked,)).fetchone() else None


@web_page.get('/collection/wishes/<identifier>')
@login_required
def bw_collection_wish(identifier):
    from ..core import collection
    with _database(read_only=True) as db:
        wish = db.execute('SELECT * FROM wish WHERE id=? AND archived_at IS NULL', (identifier,)).fetchone()
        if not wish: abort(404)
        try:
            detail = collection.detail(db, wish['item_id'], colour=wish['color_id'], wish_id=identifier)
        except ValueError as exc: abort(404, str(exc))
        choices = collection.options(db, include_wishlists=True)
        back_list = _back_list(db)
    return bw_collection_detail_response(detail, choices, 'Wishlist', wish['color_id'], back_list=back_list)


def bw_lot_page(identifier, stock_id=None):
    """The lot page: its parts with their Sticker tags, the Set detection section (#200) and, for a part line, the chooser panel (#201)."""
    from ..core import collection, errors, stickers
    from . import lot_detect
    chooser = None
    try:
        with _database(read_only=True) as db:
            detail,choices=collection.lot_detail(db,identifier),collection.options(db)
            sticker_lines=lot_detect.lot_stickers(db,detail['rows'])
            detect=lot_detect.section(db,identifier,request.args)
            if stock_id is not None:
                try:
                    chooser=lot_detect.chooser(db,identifier,stock_id,request.args)
                except errors.NotFound: abort(404,'No such part in this lot')
                if not chooser['state']['flagged']: abort(404,'This part is not marked as having a sticker')
    except ValueError as exc: abort(404,str(exc))
    return render_no_store('web/toni/web/bw_collection_extra.html',
        title='Part lot',detail=detail,rows=detail['rows'],choices=choices,can_edit=bw_collection_editable(),csrf_token=bw_add_token(),
        detect=detect,detect_query=lot_detect.query_of,chooser=chooser,sticker_lines=sticker_lines,done=request.args.get('done'),lot_url=url_for('web.bw_collection_lot',identifier=identifier))


@web_page.get('/collection/lots/<identifier>')
@login_required
def bw_collection_lot(identifier):
    return bw_lot_page(identifier)


@web_page.get('/collection/lots/<identifier>/sticker/<stock_id>')
@login_required
def bw_lot_sticker(identifier,stock_id):
    return bw_lot_page(identifier,stock_id)


@web_page.post('/collection/lots/<identifier>/sticker/<stock_id>/<action>')
@login_required
def bw_lot_sticker_write(identifier,stock_id,action):
    """"This one" (`confirm`) and "Not a sticker" (`clear`) from the chooser, as plain form posts; the page it returns to offers Undo."""
    from ..core import errors, stickers
    if not bw_collection_editable(): abort(403,'Changes are switched off on this instance')
    if action not in ('confirm','clear'): abort(404)
    data=request.form.to_dict()
    bw_add_csrf(data)
    try:
        with _database() as db:
            if action=='confirm':
                done=stickers.confirm(db,identifier,stock_id,int(data.get('set_item_id','')),int(data.get('sheet_item_id','')))
            else:
                done=stickers.clear(db,identifier,stock_id)
    except errors.NotFound: abort(404,'No such part in this lot')
    except (ValueError,errors.Conflict) as exc: abort(400,str(exc))
    return redirect(url_for('web.bw_collection_lot',identifier=identifier,**({'done':done['event_id'],'was':action} if done['changed'] else {}))+'#set-detection')


@web_page.post('/collection/lots/<identifier>/sticker-undo')
@login_required
def bw_lot_sticker_undo(identifier):
    from ..core import errors, undo as undoing
    if not bw_collection_editable(): abort(403,'Changes are switched off on this instance')
    data=request.form.to_dict()
    bw_add_csrf(data)
    try:
        with _database() as db:
            event=db.execute("SELECT entity_kind,json_extract(new_value,'$.lot_id') AS lot FROM event WHERE id=?",(int(data.get('event_id','')),)).fetchone()
            if event is None or event['entity_kind']!='stock_sticker' or event['lot']!=identifier: abort(404)
            undoing.undo_event(db,int(data['event_id']))
    except ValueError: abort(400,'Choose a change to undo')
    except errors.BrickWorkError as exc: abort(400,str(exc))
    return redirect(url_for('web.bw_collection_lot',identifier=identifier,undone=1)+'#set-detection')


def bw_pull_page(identifier,set_id,*,confirm=False,error=None,status=200):
    """The pull list of a set for a lot (#202): the lines with their counters, the Make it a copy card and, for the confirm, the dialog."""
    from ..core import collection, errors
    from . import pull_page
    try:
        with _database(read_only=True) as db:
            shown=pull_page.page(db,identifier,set_id,request.args)
            detail=collection.lot_detail(db,identifier)
            copy=None
            if request.args.get('copy'):
                copy=db.execute('SELECT id,item_id FROM copy WHERE id=? AND item_id=?',(request.args['copy'],set_id)).fetchone()
    except errors.NotFound as exc: abort(404,str(exc))
    except ValueError as exc: abort(404,public(exc,'No pull list for this set'))
    view=shown['view']
    response=render_no_store('web/toni/web/bw_pull_list.html',title='Pull list',detail=detail,csrf_token=bw_add_token(),can_edit=bw_collection_editable(),
        lot_url=url_for('web.bw_collection_lot',identifier=identifier),pull_url=url_for('web.bw_pull_list',identifier=identifier,set_id=set_id),pull_query=pull_page.query_of,
        confirm=confirm,error=error,done=request.args.get('done'),copy=copy,undone=request.args.get('undone'),show_label=pull_page.SHOW_LABEL,sort_label=pull_page.SORT_LABEL,**shown)
    response.status_code=status
    return response


@web_page.get('/collection/lots/<identifier>/pull/<int:set_id>')
@login_required
def bw_pull_list(identifier,set_id):
    return bw_pull_page(identifier,set_id)


@web_page.get('/collection/lots/<identifier>/pull/<int:set_id>/make-copy')
@login_required
def bw_pull_confirm(identifier,set_id):
    return bw_pull_page(identifier,set_id,confirm=True)


def _pull_back(identifier,set_id,form,**more):
    """Where a pull list form returns to: the same page with the search, Show and Sort it was sent from."""
    from . import pull_page
    view=pull_page.read_args({k:form.get(k) for k in ('q','show','sort','all')})
    query=pull_page.query_of(view)
    extra=urlencode(more)
    base=url_for('web.bw_pull_list',identifier=identifier,set_id=set_id)
    return base+('?'+'&'.join(x for x in (query,extra) if x) if query or extra else '')


@web_page.post('/collection/lots/<identifier>/pull/<int:set_id>/found')
@login_required
def bw_pull_found(identifier,set_id):
    """One counter of the pull list (the buttons − and +, the tick), as a plain form post; it returns to the line it came from."""
    from ..core import errors, pull_list
    if not bw_collection_editable(): abort(403,'Changes are switched off on this instance')
    data=request.form.to_dict()
    bw_add_csrf(data)
    try:
        item=int(data.get('item_id',''))
        colour=int(data['color_id']) if data.get('color_id') else None
        found=int(data.get('found',''))
        with _database() as db:
            pull_list.set_found(db,identifier,set_id,item,colour,found)
    except errors.NotFound as exc: abort(404,str(exc))
    except ValueError as exc: abort(400,public(exc,'Choose a whole number of pieces'))
    return redirect(_pull_back(identifier,set_id,data)+'#l-'+f'{item}-{colour or 0}')


@web_page.post('/collection/lots/<identifier>/pull/<int:set_id>/make-copy')
@login_required
def bw_pull_make_copy(identifier,set_id):
    """Make it a copy: the found pieces move out of the lot into a new copy, one undoable event. A refusal shows on the pull list."""
    from ..core import errors, pull_list
    if not bw_collection_editable(): abort(403,'Changes are switched off on this instance')
    data=request.form.to_dict()
    bw_add_csrf(data)
    try:
        with _database() as db:
            made=pull_list.make_copy(db,identifier,set_id)
    except errors.NotFound as exc: abort(404,str(exc))
    except (ValueError,Store4Error) as exc:
        return bw_pull_page(identifier,set_id,error=public(exc,'Nothing was saved · the stock may have changed. Review and try again.'),status=422)
    except sqlite3.Error:
        return bw_pull_page(identifier,set_id,error='Nothing was saved · the stock may have changed. Review and try again.',status=422)
    return redirect(url_for('web.bw_pull_list',identifier=identifier,set_id=set_id,done=made['event_id'],copy=made['copy_id'],pieces=made['pieces']+made['figures'],missing=made['missing_parts']+made['missing_figures']))


@web_page.post('/collection/lots/<identifier>/pull/<int:set_id>/undo')
@login_required
def bw_pull_undo(identifier,set_id):
    from ..core import collection
    from ..core.errors import BrickWorkError
    if not bw_collection_editable(): abort(403,'Changes are switched off on this instance')
    data=request.form.to_dict()
    bw_add_csrf(data)
    try:
        event_id=int(data.get('event_id',''))
        with _database() as db:
            event=db.execute("SELECT entity_kind,field,new_value FROM event WHERE id=?",(event_id,)).fetchone()
            receipt=json.loads(event['new_value']) if event and event['field']=='make_from_stock' else None
            held=receipt and db.execute('SELECT count(*) FROM stock WHERE lot_id=? AND id IN (SELECT value FROM json_each(?))',(identifier,json.dumps([t[0] for t in receipt['taken']]))).fetchone()[0]
            if not receipt or receipt['item']!=set_id or not held: abort(404)
            collection.undo(db,event_id)
    except (BrickWorkError,KeyError,TypeError,ValueError,sqlite3.Error) as exc:
        abort(400,public(exc,'Nothing was undone · something changed since. Undo the later change first.'))
    return redirect(url_for('web.bw_pull_list',identifier=identifier,set_id=set_id,undone=1))


@web_page.get('/collection/purchase-places')
@login_required
def bw_collection_places():
    from ..core import collection
    try:
        with _database(read_only=True) as db:
            rows=collection.purchase_places(db)
    except (ValueError, sqlite3.Error, OSError):
        return render_template('web/toni/error.html', error='Brick Work database is not available. Check BW_DB_PATH and try again.', status=503), 503
    return render_no_store('web/toni/web/bw_purchase_locations.html',
        rows=rows,csrf_token=bw_add_token(),can_edit=bw_collection_editable(),
        place_kinds=_ledger().PLACE_KINDS)


def bw_number_values(values):
    """The sheet posts every value as text: a rating or priority of ASCII digits becomes an int ('' still clears in core)."""
    if not isinstance(values, dict):
        return values
    values = dict(values)
    for key in ('rating', 'priority'):
        text = values.get(key)
        if isinstance(text, str) and text.strip().isascii() and text.strip().isdigit():
            values[key] = int(text.strip())
    return values


@web_page.post('/collection/save/<action>')
@login_required
def bw_collection_write(action):
    from .admin_ops import brickwork_path
    from ..core import collection, workbench
    if not bw_collection_editable(): abort(403,'Changes are switched off on this instance')
    data = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    if not isinstance(data,dict): abort(400,'Choose a change')
    bw_add_csrf(data)
    result = {}
    try:
        with _database() as db:
            if action in ('save','archive'):
                if action=='save':
                    event,also=collection.save_with_photos(db,data.get('entity'),data.get('ids'),bw_number_values(data.get('values',{})),data.get('photo_captions'),data.get('remove_photos'),create_system_flags=True)       # one transaction: the details and the photo edits, or nothing
                    if also: result['also']=also                       # Undo takes them back too, last first
                else:
                    event=collection.save(db,data.get('entity'),data.get('ids'),data.get('values',{}),archive=True)
                message='Set deleted' if action=='archive' and data.get('entity')=='copy' else ('Archived' if action=='archive' else 'Saved')
                if action=='save' and data.get('entity')=='stock':
                    merged = collection.merge_result(db,event)
                    if merged:
                        message='Merged into existing stock'
                        result['merged_ids'] = [r['id'] for r in merged]
                        if len(merged)==1:
                            r=merged[0]
                            result['url'] = url_for('web.bw_collection_item',item_id=r['item_id'],stock=r['id'],**({'colour':r['color_id']} if r['color_id'] is not None else {}))
            elif action in ('instruction-rename','instruction-archive'):
                from ..core import admin
                identifier = int(data['identifier'])
                event = (admin.instruction_rename(db, identifier, data['label'], undoable=True)
                         if action=='instruction-rename' else admin.instruction_archive(db, identifier))
                message = 'Saved' if action=='instruction-rename' else 'Archived'
            elif action=='instruction-restore':
                event = collection.restore(db, 'instruction_file', int(data['identifier']))
                message = 'Restored'
            elif action=='wish':
                from ..core import items
                from ..core.transaction import transaction
                with transaction(db):
                    items.ensure(db, int(data['item_id']))
                    event=collection.want(db,int(data['item_id']),data.get('color_id'))
                message='Added to wishlist'
            elif action=='transfer':
                event=workbench.transfer(db,data['source_id'],data['copy_id'],data['target'],data['target_id'],data['quantity'])
                message='Saved'
            elif action=='take':
                event=workbench.take_for_gap(db,data['copy_id'],int(data['item_id']),data.get('color_id'),data['quantity'])
                message='Took '+str(int(data['quantity']))
            elif action=='found-one':
                from ..core import checker
                event=checker.found_one(db,data['copy_id'],data['token'],data.get('missing'))
                message='Found 1'
            elif action=='found-all':
                from ..core import checker
                event=checker.found_all(db,data['copy_id'],data['token'])
                message='Found all'
            elif action=='mark-missing':                                       # #401: the part list's edit mode, every tick in one receipt
                from ..core import checker
                event=checker.save_missing(db,data['copy_id'],data.get('rows'))
                ticked=sum(1 for r in data['rows'] if r['missing']>0);cleared=len(data['rows'])-ticked
                message=' · '.join(['Saved']+([f"{ticked} {'part' if ticked==1 else 'parts'} marked missing"] if ticked else [])+([f"{cleared} marked found"] if cleared else []))
            elif action=='set-checked':                                        # #401: the person's own switch, saved at once
                from ..core import checker
                wanted=data.get('wanted')
                if type(wanted) is not bool: raise ValueError('Choose on or off')
                event=checker.set_checked(db,data['copy_id'],wanted)
                message='Set is checked · '+('on' if wanted else 'off')
            elif action=='set-switch':                                         # #1607: Box present and Instructions present, the same one-tap switch
                from ..core import checker
                wanted=data.get('wanted');name=data.get('flag')
                if type(wanted) is not bool: raise ValueError('Choose on or off')
                if name not in checker.SWITCH_FLAGS: raise ValueError('Not a switch of the copy page')
                event=checker.set_switch(db,data['copy_id'],name,wanted)
                message=name+' · '+('on' if wanted else 'off')
            elif action=='undo':
                event=int(data['event_id'])
                collection.undo(db,event)
                message='Undone'
            elif action=='photo':
                upload=request.files.get('photo')
                event=collection.photo(db,_media(brickwork_path()),data['entity'],data['identifier'],upload.read(15*1024*1024+1) if upload else b'',data.get('caption',''))
                message='Photo added'
            elif action=='lot':
                event=collection.new_lot(db,data['ids'],data)
                message='Lot created'
            elif action=='caption':
                event=collection.caption(db,str(data['identifier']),data.get('caption',''))
                message='Caption saved'
            elif action=='build-state':                                        # #1820: the bulk Change entry, every ticked copy in one receipt
                event,message=_build_state_write(db,data)
            elif action=='bulk-edit':                                          # #1957: the list's Edit sheet and Archive; `preview` is the same call rolled back
                from . import bulk_edit
                result.update(bulk_edit.write(db,data));event,message=result.pop('event_id'),result.pop('message')
            elif action in ('part-out','lending-return','lending-not-back','return-all'):      # #1824: the part-out question and the donor box
                event,message,extra=_lending_write(db,action,data)
                result.update(extra)
            elif action in ('part-list','part-list-cancel','part-list-accept'):
                event,message=_part_list_write(db,action,data)
            else: abort(404)
    except Store4Error as exc:
        return jsonify(message=str(exc)),400
    except (ValueError,KeyError,TypeError,sqlite3.Error,OSError) as exc:
        return jsonify(message=public(exc, 'Nothing was saved · review the values and try again')),400
    return jsonify(event_id=event,message=message,**result)


def _build_state_write(db,data):
    """The bulk Build state of ticked copies (#1820): `(event id or None, message)`, the message one line per fact. '' or null clears."""
    from ..core import build_state
    value=None if data['value']=='' else data['value']
    ids=data['ids']
    done=build_state.set_many(db,ids,value)                                    # refuses a value or a copy it does not know
    changed,skipped=len(done['changed']),done['skipped']
    open_box='Open the box first: change completeness.'
    if not changed:
        lines=['Nothing was changed.']
        if len(skipped)==len(ids) and all(r['reason']==build_state.SEALED for r in skipped):
            return None,'\n'.join(lines+[('1 copy is sealed. ' if len(ids)==1 else f'All {len(ids)} copies are sealed. ')+open_box])
    else:
        copies='1 copy' if changed==1 else f'{changed} copies'
        words={'built':'Built','in_progress':'In progress','disassembled':'Disassembled'}
        lines=[f'{copies} set to {words[value]}.' if value else f"{copies} {'has' if changed==1 else 'have'} no build state."]
        if skipped: lines.append(f'{len(skipped)} skipped.')
    names={r['id']:r['name'] for r in db.execute('''SELECT c.id,i.name FROM main.copy c JOIN main.item i ON i.id=c.item_id
        WHERE c.id IN (SELECT value FROM json_each(?))''',(json.dumps([r['copy_id'] for r in skipped]),))}
    for r in skipped:
        lines.append(f"{names.get(r['copy_id']) or 'Set'}: "+('sealed. '+open_box if r['reason']==build_state.SEALED else r['reason']))
    return done['event_id'],'\n'.join(lines)


def _live_copy_id(db,data):
    """The `copy_id` of a save, when it names a copy that is not archived; else `NotFound` or `Archived`."""
    from ..core import errors
    copy_id=data.get('copy_id')
    row=db.execute('SELECT archived_at FROM main.copy WHERE id=?',(copy_id,)).fetchone() if isinstance(copy_id,str) else None
    if row is None: raise errors.NotFound('No such copy')
    if row['archived_at']: raise errors.Archived('This copy is archived')
    return copy_id


def _lending_id(db,data):
    """The `lending_id` of a save as an int, when there is such a lending; else `NotFound`. A form sends it as text."""
    from ..core import errors
    value=data.get('lending_id')
    if isinstance(value,str) and re.fullmatch('[0-9]{1,18}',value): value=int(value)
    if type(value) is not int or not 0<value<2**63 or db.execute('SELECT 1 FROM main.copy_lending WHERE id=?',(value,)).fetchone() is None:
        raise errors.NotFound('No such lending')
    return value


def _lending_of_copy(db,data):
    """The `lending_id` of a save, when that lending is of the copy the save names in `copy_id`; else `NotFound`."""
    from ..core import errors
    lending_id=_lending_id(db,data)
    row=db.execute('SELECT p.copy_id FROM main.copy_lending l JOIN main.copy_part p ON p.id=l.copy_part_id WHERE l.id=?',(lending_id,)).fetchone()
    if row is None or row['copy_id']!=data.get('copy_id'): raise errors.NotFound('This lending is not part of this copy.')
    return lending_id


def _returned(db,ids):
    """What came back with these lendings: `quantity` and `to`, the set the parts are missing in again, named as the donor box names it.
    `to` is None for loose stock and for a deleted copy."""
    from ..core import collection
    rows=db.execute('''SELECT l.quantity,c.id AS to_copy_id,c.item_id,c.archived_at FROM main.copy_lending l
        LEFT JOIN main.copy_part p ON p.id=l.to_copy_part_id LEFT JOIN main.copy c ON c.id=p.copy_id
        WHERE l.id IN (SELECT value FROM json_each(?)) ORDER BY l.id''',(json.dumps(ids),)).fetchall()
    live=[r['to_copy_id'] is not None and not r['archived_at'] for r in rows]
    copies=[dict(id=r['to_copy_id'],item_id=r['item_id']) for r,is_live in zip(rows,live) if is_live]
    sets={r['item_id']:r for r in collection.decorate(db,copies)}
    return [dict(quantity=r['quantity'],to=collection._donor_name(sets.get(r['item_id']))[0] if is_live else None) for r,is_live in zip(rows,live)]


def _lending_write(db,action,data):
    """The part-out question and the donor box (#1824): `(event id or None, message, extra dict)`. Parting out adds its four counts
    (`moved`, `damaged`, `never_checked`, `lendings_moved`), a dissolve also `figures` and a keep also `available`; the others add `ended`
    and `refused`, and Return all also `returned`. A lending that cannot be ended is an answer with its reason in `refused`, not an error."""
    from ..core import lending
    if action=='part-out':
        done=lending.part_out(db,_live_copy_id(db,data),data.get('mode'))
        keys=('moved','damaged','never_checked','lendings_moved','figures','available')
        return done['event_id'],'Parted out',{k:done[k] for k in keys if k in done}
    if action=='return-all':
        done,message=lending.return_all(db,_live_copy_id(db,data)),'Returned all'
    elif action=='lending-return':
        done,message=lending.end(db,[_lending_of_copy(db,data)],'returned'),'Returned'
    else:
        done,message=lending.end(db,[_lending_of_copy(db,data)],'not_coming_back'),'Not coming back'
    if not done['ended']: message=done['refused'][0]['reason'] if done['refused'] else 'Nothing is lent'
    extra=dict(ended=done['ended'],refused=done['refused'])
    if action=='return-all': extra['returned']=_returned(db,done['ended'])
    return done['event_id'],message,extra


def _part_list_write(db,action,data):
    """The copy page's Part list writes (design 4.4, decision F): switch a copy in place (with "use this for new copies of this set" when
    asked), cancel a pending BrickLink switch, accept a ready one. Returns `(event id or None, message)`; only a switch can be undone."""
    from ..core.admin import origin
    from ..store4 import copies, pending, part_list_read
    via,actor=origin()
    copy_id=str(data['copy_id'])
    if action=='part-list-cancel':
        pending.cancel_pending(db,copy_id,via=via,actor=actor)
        return None,"Cancelled · the copy keeps Rebrickable's list"
    if action=='part-list-accept':
        receipt=pending.accept_pending(db,copy_id,via=via,actor=actor)
        return receipt['event_id'],"Switched to BrickLink's list"
    choice=part_list_read.parse_choice(data.get('choice',''))
    remember=data.get('preference') in (True,'true','on')
    if choice['source']=='bricklink':                                       # at once with a fetched list, else the copy waits on a queued job
        done=pending.request_bricklink(db,copy_id,via=via,actor=actor,remember=remember)
        receipt=done.get('receipt')
    else:
        receipt=copies.switch_part_list(db,copy_id,choice,via=via,actor=actor,remember=remember)
    if receipt is None:
        message="Fetching BrickLink's list · the copy switches when it arrives"
    else:
        counts=receipt.get('counts') or {}
        message='Part list switched · %d added, %d retired'%(counts.get('lines_insert',0),counts.get('lines_retire',0))
    if remember:
        message+=' · used for new copies of this set'
    return (receipt['event_id'] if receipt else None),message


@web_page.get('/collection/copy/<copy_id>/part-list')
@login_required
def bw_copy_part_list(copy_id):
    """The Switch sheet's body for one copy (design 4.4), loaded when the sheet opens: the choices and, for each, what it would change."""
    from ..core import collection
    if not bw_collection_editable(): abort(403,'Changes are switched off on this instance')
    try:
        with _database(read_only=True) as db:
            sheet=collection.part_list_sheet(db,copy_id,choose=request.args.get('choose'))
    except (Store4Error,ValueError) as exc:
        abort(404,str(exc))
    return render_no_store('web/toni/brickwork/part_list_sheet.html',sheet=sheet,copy_id=copy_id,csrf_token=bw_add_token())


@web_page.get('/collection/jump')
@login_required
def bw_collection_jump():
    from . import ui
    from ..core import collection
    try:
        with _database(read_only=True) as db:
            result=collection.search(db,request.args.get('q',''))
            from ..core import ledger
            storage_hits = ledger.storage_search(db, request.args.get('q',''))
        rows=[]
        for r in result['results']:
            kind=r['item_type']
            row=dict(kind='wanted' if r.get('entity')=='wish' else {'S':'set','M':'minifigure','P':'part'}.get(kind,'item'),
                item_type=kind,type_label=collection.TYPES[kind],number=r['number_text'] or r['name'],name=r['name'],
                quantity=r.get('quantity'),color=r.get('color_id'),color_name=r['color_name'],
                image=url_for('web.bw_image',image_id=r['image'],w=320) if r['image'] else None)
            if r.get('element'): row.update(type_label=f"Part · element {r['element']}",in_collection=r['entity']!='catalogue')   # #546
            params=dict(item_id=r['item_id'])
            if r.get('color_id') is not None and kind=='P': params['colour']=r['color_id']
            if row['kind']=='wanted': row['url']=url_for('web.bw_collection_wish',identifier=r['id'])
            elif row['kind']=='set':
                # the shown completeness (the rule of core.completeness.shown), read from the `lent` the copy row already carries
                row['copies']=[dict(id=c['id'],condition=c['condition'],completeness='incomplete' if c.get('lent') else c['completeness'],
                    missing_label=f"{c['missing']} missing · {c['damaged']} damaged",url=url_for('web.bw_collection_item',**params,copy=c['id']),
                    check_url=url_for('web.bw_check_copy',copy_id=c['id'])) for c in r['instances'] if c['entity']=='copy']
                if not row['copies']: continue
                row['url']=row['copies'][0]['url'] if len(row['copies'])==1 else None
            else: row['url']=url_for('web.bw_collection_item',**params)
            rows.append(row)
        result['results']=rows+[dict(kind='storage', type_label='Storage', number=r['short_id'], name=r['name'], image=None, url=url_for('web.bw_storages', identifier=r['id'])) for r in storage_hits]+ui.workflow_matches(request.args.get('q',''))   # the workflow pages come after the items, which keep their `limit`
    except (sqlite3.Error,OSError,ValueError) as exc:
        return jsonify(message=public(exc, 'Brick Work database is not available · try again')),503
    response=jsonify(result);response.headers['Cache-Control']='no-store';return response


def _planning_wishlist(db,list_id):
    # single place, use it rather than writing a copy: the Wishlist screen's rows, its lists and the list shown (an archived one reads as all)
    from ..core import planning, wishlists
    lists=wishlists.listing(db, archived=True)
    if any(l['id']==list_id and l['archived_at'] for l in lists): list_id='all'
    if list_id != 'all': wishlists.require(db, list_id)
    from .model_views import attach_stills
    rows=attach_stills(db,[r for r in planning.wishes(db) if list_id=='all' or r['list_id']==list_id])
    return rows,lists,list_id


def _planning_price_types(db):
    # single place, use it rather than writing a copy: the types that have a price; rows are not rendered here, the page loads compact records and each row's observations on demand
    from ..core import collection
    return [collection.type_of(r[0]) for r in db.execute('SELECT DISTINCT i.kind FROM price_current p JOIN item i ON i.id=p.item_id')]


def _planning_complete(db,figures_tab,args):
    # single place, use it rather than writing a copy: the Complete sets screen's `(rows, settings, figure_page)`, the figures tab or the ranking
    from ..core import planning
    if not figures_tab:
        data=planning.ranking(db)
        return data['rows'],data['settings'],None
    from ..core import figures
    from .figure_views import listing, refresh_state
    rows=figures.compare(db)
    settings=planning.configuration(db)
    figure_page=listing(rows,args,settings['bricklink_currency'])
    figure_page['refresh']=refresh_state(db,figure_page['rows'])
    return rows,settings,figure_page


@web_page.get('/planning/<screen>')
@login_required
def bw_planning(screen):
    # new branches go into its helpers, not back into the body
    from ..core import collection
    if screen not in ('wishlist','prices','complete-sets'): abort(404)
    error=None;rows=[];settings={};available_types=[];lists=[]
    figures_tab=screen=='complete-sets' and request.args.get('tab')=='figures'
    figure_page=None
    list_id=request.args.get('list','all')
    kind=request.args.get('kind') or None
    if kind and kind not in collection.TYPES: abort(400)
    try:
        with _database(read_only=True) as db:
            if screen=='wishlist': rows,lists,list_id=_planning_wishlist(db,list_id)
            elif screen=='prices': available_types=_planning_price_types(db)
            else: rows,settings,figure_page=_planning_complete(db,figures_tab,request.args)
    except (ValueError,sqlite3.Error,OSError) as exc: error=public(exc, 'Brick Work database is not available. Check BW_DB_PATH and try again.')
    return render_no_store('web/toni/web/bw_figures.html' if figures_tab else 'web/toni/web/bw_prices.html' if screen=='prices' else 'web/toni/web/bw_planning.html',
        figure_page=figure_page,
        screen=screen,title={'wishlist':'Wishlist','prices':'Prices','complete-sets':'Complete sets'}[screen],
        source_chips=collection.source_chips(rows)[0] if screen=='wishlist' else [],
        rows=rows,settings=settings,error=error,kind=kind,types=collection.TYPES,available_types=available_types, wishlists=lists, list_id=list_id,
        can_edit=bw_collection_editable(),csrf_token=bw_add_token())


ORDER_COPIES_LIMIT=2000


def _switch(args,name,default):
    # single place, use it rather than writing a copy: the last value of a repeated query argument, or `default` when it is absent
    return (args.getlist(name) or [default])[-1]


def _asked(rows,shown,out,args,sell,gain):
    # single place, use it rather than writing a copy: the shown copy ids the form asked for (`sel=1` or `sel=except`), moved by a switch that changed since the page was drawn
    from ..core import order_missing
    # What the form sends is the page as it was drawn (`was_sell`, `was_gain`): a switch that changed since then moves the copies it
    # leaves out or lets back in, and every other tick stays as it was (a hand-ticked copy that is left out stays ticked).
    was_sell=(args.get('was_sell',('1' if sell else '0'))!='0');was_gain=(args.get('was_gain',('1' if gain else '0'))=='1')
    asked=set(args.getlist('copy')) if args.get('sel')=='1' else {r['id'] for r in rows}-bw_order_omitted(args)
    for r in shown:
        before=order_missing.left_out(r,sell=was_sell,gain=was_gain)
        if out[r['id']] and not before: asked.discard(r['id'])
        elif before and not out[r['id']]: asked.add(r['id'])
    return [r['id'] for r in shown if r['id'] in asked]


def bw_order_choice(rows,args):
    """What the Order missing parts query asks for, read against `rows`: `dict(q, theme, sort, sell, gain, step, shown, out, chosen)`.

    `sell` (leave out sets to sell or part out) is on unless the query says 0 and `gain` (only sets that gain value) is off unless it says
    1, so a default survives an unticked box (the form sends a 0 before each switch). The choice is the query's `copy` list when `sel=1`
    (or, written compactly for a long list, every copy of `rows` but the comma-separated `omit` when `sel=except`), nothing for `sel=none`, else (`sel=all` or no `sel`) every shown copy that is not left out. Only copies on the screen count."""
    # new branches go into its helpers, not back into the body
    from ..core import order_missing
    q=(args.get('q') or '').strip()[:60];theme=(args.get('theme') or '')[:100]
    sort=args.get('sort') if args.get('sort') in dict(order_missing.SORTS) else 'missing'
    sell=_switch(args,'sell','1')!='0';gain=_switch(args,'gain','0')=='1'
    shown=order_missing.ordered(order_missing.visible(rows,query=q,theme=theme),sort)
    out={r['id']:order_missing.left_out(r,sell=sell,gain=gain) for r in shown}
    if args.get('sel') in ('1','except'): chosen=_asked(rows,shown,out,args,sell,gain)
    elif args.get('sel')=='none': chosen=[]
    else: chosen=[r['id'] for r in shown if not out[r['id']]]
    prefer=_switch(args,'prefer','0')=='1'
    src=order_missing.parse_choices(args.getlist('src'))
    tab=args.get('tab') if args.get('tab') in (order_missing.BL,order_missing.PAB) else ''
    return dict(q=q,theme=theme,sort=sort,sell=sell,gain=gain,prefer=prefer,src=src,src_values=[order_missing.choice_value(k,v) for k,v in src.items()],tab=tab,step='review' if args.get('step')=='review' else 'choose',shown=shown,out=out,chosen=chosen)


def bw_order_omitted(args):
    """The copy ids of a compact selection's `omit` (comma-separated: a link of every copy but a few stays short enough for the server's
    request-line limit)."""
    return {i for i in (args.get('omit') or '').split(',')[:ORDER_COPIES_LIMIT*2] if i}


def bw_order_selection(rows,chosen):
    """The query parameters naming `chosen` among `rows`: the copy list, or, when fewer copies are left out than chosen, `sel=except` with
    the left-out ids in `omit` (the default is every copy with gaps, so a long collection would otherwise overrun the request line)."""
    keep=set(chosen);omitted=[r['id'] for r in rows if r['id'] not in keep]
    if len(omitted)<len(chosen): return dict(sel='except',omit=','.join(omitted))
    return dict(sel='1',copy=chosen)


def bw_order_source_query(choice):
    """The source choices of the page as a query for its two files: the default switch and the lines placed by hand."""
    from ..core import order_missing
    query={}
    if choice['prefer']: query['prefer']='1'
    if choice['src']: query['src']=[order_missing.choice_value(k,v) for k,v in choice['src'].items()]
    return query


def _order_page(rows,choice,grouping):
    # single place, use it rather than writing a copy: the `page` dict of Order missing parts (its links, which carry the choice, and the lists the template reads)
    from ..core import order_missing, part_groups
    base={k:v for k,v in dict(q=choice['q'],theme=choice['theme'],sort=choice['sort'] if choice['sort']!='missing' else '',
          sell='0' if not choice['sell'] else '',gain='1' if choice['gain'] else '',prefer='1' if choice['prefer'] else '',
          tab=choice['tab'],src=[order_missing.choice_value(k,v) for k,v in choice['src'].items()]).items() if v}
    def link(**change):
        merged={**base,**change}
        return url_for('web.bw_planning_order',**{k:v for k,v in merged.items() if v not in ('',None,[])})
    selection=bw_order_selection(rows,choice['chosen'])
    picked=dict(**selection,was_sell='1' if choice['sell'] else '0',was_gain='1' if choice['gain'] else '0')
    file_args={**{k:v for k,v in selection.items() if k!='sel' or v!='1'},**bw_order_source_query(choice)}
    return dict(link=link,base=base,picked=picked,
              all_url=link(sel='all'),clear_url=link(sel='none'),review_url=link(**picked,step='review'),back_url=link(**picked),
              export_url=url_for('web.bw_planning_order_file',**file_args),
              csv_url=url_for('web.bw_planning_order_pab_file',**file_args),
              prefer_url=link(**picked,step='review',prefer='' if choice['prefer'] else '1'),
              tab_url=lambda tab: link(**picked,step='review',tab=tab),
              chip_url=lambda line,source: link(**picked,step='review',src=[order_missing.choice_value(k,v) for k,v in {**choice['src'],line['key']:source}.items()]),
              themes=sorted({r['theme'] for r in rows if r['theme']}),sorts=order_missing.SORTS,
              first=order_missing.FIRST_LINES,grouping=grouping,sections=lambda lines: part_groups.sections(lines,grouping),sold=sum(1 for r in choice['shown'] if choice['sell'] and r['to_sell']),
              sold_flags=sorted({r['to_sell'] for r in choice['shown'] if choice['sell'] and r['to_sell']}),
              ticked=set(choice['chosen']))


@web_page.get('/planning/order-missing-parts')
@login_required
def bw_planning_order():
    """Order missing parts (#225): the copies with gaps, a choice among them (all in the query, so the page is a link), and the combined
    list of what to buy for that choice with the copies each line comes from. A read: it writes nothing and stays on a read-only instance."""
    # new branches go into its helpers, not back into the body
    from ..core import order_missing, planning
    from ..core import part_groups
    error=None;rows=[];order=dict(lines=[],skipped=[],pieces=0);settings={};capped=False;grouping='none'
    try:
        with _database(read_only=True) as db:
            rows=order_missing.candidates(db)
            choice=bw_order_choice(rows,request.args)
            capped=len(choice['chosen'])>ORDER_COPIES_LIMIT                      # the exporter takes at most this many copies
            if capped: choice['chosen']=choice['chosen'][:ORDER_COPIES_LIMIT]
            order=order_missing.order_list(db,rows,set(choice['chosen']))
            settings=planning.configuration(db)
            order_missing.split(db,order,prefer=choice['prefer'],chosen=choice['src'],config=settings)
            grouping=part_groups.mode(db)
            part_groups.annotate(db,order['lines'],grouping,is_part=lambda line: line.get('item_type')=='P')          # #315: a whole figure stays outside the sections
    except (ValueError,sqlite3.Error,OSError) as exc:
        error=public(exc, 'Brick Work database is not available. Check BW_DB_PATH and try again.');choice=bw_order_choice([],request.args)
    page=_order_page(rows,choice,grouping)
    return render_no_store('web/toni/web/bw_planning_order.html',title='Order missing parts',rows=rows,order=order,
        error=error,settings=settings,choice=choice,page=page,capped=capped,copies_limit=ORDER_COPIES_LIMIT,can_edit=bw_collection_editable())


def bw_order_placed(db,args):
    """The order list of the copies in the query's `copy` list, placed by the query's source choices (`prefer`, `src`): what the two
    files hold. Raises ValueError for no copies, too many or a copy that is no longer in the list."""
    from ..core import order_missing, planning
    rows=order_missing.candidates(db)
    if args.get('sel')=='except':
        omitted=bw_order_omitted(args);ids=[r['id'] for r in rows if r['id'] not in omitted]
    else: ids=args.getlist('copy')
    if not ids or len(ids)>ORDER_COPIES_LIMIT or len(set(ids))!=len(ids): raise ValueError('Choose copies to export')
    if not set(ids)<={r['id'] for r in rows}: raise ValueError('Copy is unavailable')
    order=order_missing.order_list(db,rows,set(ids))
    return order_missing.split(db,order,prefer=_switch(args,'prefer','0')=='1',chosen=order_missing.parse_choices(args.getlist('src')),config=planning.configuration(db))


@web_page.get('/planning/order-missing-parts/missing-parts.xml')
@login_required
def bw_planning_order_file():
    """The BrickLink XML of the chosen copies' lines placed on BrickLink (`planning.export`'s file when none is on Pick a Brick), by link
    so the page needs no script. A read, so it stays on a read-only instance."""
    from ..core import gaps, order_missing
    try:
        with _database(read_only=True) as db:
            order=bw_order_placed(db,request.args)
            result=gaps.export_lines(db,None,named=([l for l in order['lines'] if l['source']==order_missing.BL],order['skipped']))
    except (ValueError,sqlite3.Error,OSError) as exc: abort(400,public(exc, 'Brick Work database is not available · try again'))
    return bw_missing_parts_file(result)


@web_page.get('/planning/order-missing-parts/pick-a-brick.csv')
@login_required
def bw_planning_order_pab_file():
    """The Pick a Brick upload file (`elementId,quantity`) of the lines placed on Pick a Brick. A read, from the stored element ids only:
    nothing is asked of LEGO.com."""
    from ..core import order_missing
    try:
        with _database(read_only=True) as db:
            text=order_missing.pick_a_brick_csv(bw_order_placed(db,request.args))
    except (ValueError,sqlite3.Error,OSError) as exc: abort(400,public(exc, 'Brick Work database is not available · try again'))
    response=current_app.response_class(text,mimetype='text/csv')
    response.headers['Content-Disposition']='attachment; filename="pick-a-brick.csv"'
    response.headers['Cache-Control']='no-store'
    return response


@web_page.get('/planning/prices/records')
@login_required
def bw_prices_records():
    """Compact Prices rows for the client list: positional fields, display text only."""
    import json
    from ..core import planning
    try:
        with _database(read_only=True) as db:
            result=planning.price_records(planning.priced_items(db))
    except (ValueError,sqlite3.Error,OSError) as exc: return jsonify(message=public(exc, 'Brick Work database is not available · try again')),503
    response=current_app.response_class(json.dumps(result,separators=(',',':'),ensure_ascii=False),mimetype='application/json')
    response.headers['Cache-Control']='no-store'
    return response


@web_page.get('/planning/prices/details')
@login_required
def bw_prices_details():
    """The observation list of one identity, loaded when its Details disclosure opens."""
    from ..core import planning, collection
    try:
        item_id=int(request.args['item_id'])
        colour=int(request.args['colour']) if request.args.get('colour') not in (None,'') else None
    except (KeyError,ValueError): abort(400)
    if item_id<1 or colour is not None and not 0<colour<2**31: abort(400)
    try:
        with _database(read_only=True) as db:
            result=planning.price_details(db,item_id,colour)
    except (ValueError,sqlite3.Error,OSError) as exc: return jsonify(message=public(exc, 'Brick Work database is not available · try again')),503
    if result is None: abort(404)
    response=jsonify(result);response.headers['Cache-Control']='no-store';return response


def bw_skipped_lines(result):
    # single place, use it rather than writing a copy: the lines of a `planning.export` result that had to be left out
    return [dict(item_no=(r['name'] or ''),color=r['color_name'],quantity=r['quantity'],reason=r['why']) for r in result['skipped']]


def bw_missing_parts_file(result):
    """The download of a `planning.export` result: missing-parts.xml, the lines it had to leave out in `X-Bw-Skipped` (one file, one
    set of headers, for Complete sets' export and for Order missing parts)."""
    import json
    from urllib.parse import quote
    skipped=bw_skipped_lines(result)
    response=current_app.response_class(result['xml'],mimetype='application/xml')
    response.headers['Content-Disposition']='attachment; filename="missing-parts.xml"'
    response.headers['Cache-Control']='no-store'
    response.headers['X-Bw-Skipped']=quote(json.dumps(skipped,separators=(',',':')))
    return response


def _planning_refresh(data):
    # single place, use it rather than writing a copy: the `refresh` action (validate the item ids, queue one market_price job each, answer JSON)
    from ..core import custom_items, items as core_items
    from ..core.admin import live_import_job
    from ..core.pipeline import Pipeline
    from ..core.transaction import transaction
    identities=data.get('items')
    if not isinstance(identities,list) or not identities or len(identities)>2000: raise ValueError('Choose priced items')
    ids=[]
    for identifier in identities:
        if type(identifier) is not int or identifier<1: raise ValueError('Choose item identities')
        if identifier not in ids: ids.append(identifier)
    with _database() as db:
        try:
            for label in [core_items.label(db,i) for i in ids]:
                if label.source == core_items.CUSTOM: raise ValueError(custom_items.REFUSED['refresh'])
                if label.unidentified: raise ValueError('Resolve items before refreshing')
        except core_items.errors.NotFound: raise ValueError('Choose item identities') from None
        pipeline=Pipeline(db)
        jobs=[]
        tracked_jobs=[]
        with transaction(db):
            for i in ids:
                job=live_import_job(db,i)
                if job is None:
                    job=pipeline.queue_steps(i,['market_price'],via='app')
                    jobs.append(job)
                tracked_jobs.append(job)
    bw_start_worker()
    return jsonify(message='Price refresh queued · budgets checked by the worker',jobs=jobs,
                   status_urls=[url_for('web.bw_add_job',job=j) for j in tracked_jobs])


def _planning_export(data):
    # single place, use it rather than writing a copy: the `export` action (the file, or JSON with the skipped lines for `summary: true`)
    from ..core import planning
    with _database(read_only=True) as db:
        result=planning.export(db,data.get('ids'))
    if data.get('summary') is True:
        return jsonify(content=result['xml'].decode('utf-8'),filename='missing-parts.xml',mimetype='application/xml',
                       summary=dict(exported=len(result['lines']),skipped=bw_skipped_lines(result)))
    return bw_missing_parts_file(result)


@web_page.post('/planning/action/<action>')
@login_required
def bw_planning_write(action):
    """The planning writes: `refresh` queues one `market_price` job per item id (unless one is unfinished already), `pin` and `settings`
    save one event each, `undo` reverses any receipt by its event id, `export` is the BrickLink XML of the chosen copies' repair lines (a
    read: it stays available on a read-only instance). Lines with no BrickLink number are skipped and listed (`summary: true` answers
    JSON with the list, else the file)."""
    # new branches go into its helpers, not back into the body
    from ..core import planning
    if action not in ('refresh', 'export', 'pin', 'settings', 'undo'): abort(404)
    if action!='export' and not bw_collection_editable(): abort(403,'Changes are switched off on this instance')
    data=request.get_json(silent=True)
    if not isinstance(data,dict): abort(400)
    bw_add_csrf(data)
    try:
        if action=='refresh': return _planning_refresh(data)
        if action=='export': return _planning_export(data)
        with _database() as db:
            if action=='undo': planning.undo(db,int(data['event_id']));event=None
            else: event=planning.save(db,action,data)
    except (ValueError,KeyError,TypeError,sqlite3.Error,OSError) as exc: return jsonify(message=public(exc, 'Nothing was saved · review the values and try again')),400
    return jsonify(message='Undone' if action=='undo' else 'Saved',event_id=event)


@web_page.post('/planning/wishlists/<action>')
@login_required
def bw_wishlists_write(action):
    from ..core import wishlists, collection
    from ..core.sources.base import audit_origin
    data=request.get_json(silent=True) or {}
    bw_add_csrf(data)
    if not bw_collection_editable(): abort(403, 'Changes are switched off on this instance')
    try:
        with _database() as db, audit_origin('app'):
            if action=='undo':
                collection.undo(db, int(data['event_id'])); event=None
            elif action=='transfer':
                event=wishlists.transfer(db, data.get('ids'), data.get('list_id'), copy=data.get('copy',False))
            elif action in ('save','archive','restore'):
                _,event=wishlists.save(db, data.get('id') or None, data.get('values',{}), action=action)
            else: abort(404)
        return jsonify(message='Copied' if data.get('copy') else 'Saved', event_id=event)
    except (ValueError,KeyError,TypeError,sqlite3.Error) as exc:
        return jsonify(message=public(exc, 'Nothing was saved · review the values and try again')),400


@web_page.get('/planning/wishlists/<identifier>/export.<format>')
@login_required
def bw_wishlists_export(identifier,format):
    from ..core import wishlists
    if format not in ('xml','csv'): abort(404)
    try:
        with _database(read_only=True) as db:
            result=wishlists.export(db,identifier,format='bricklink' if format=='xml' else 'rebrickable',kind=request.args.get('kind','parts'))
        if request.args.get('summary')=='true': return jsonify(result)
        response=current_app.response_class(result['content'],mimetype=result['mimetype'])
        response.headers['Content-Disposition']='attachment; filename='+result['filename']
        return response
    except (ValueError,sqlite3.Error) as exc:
        return jsonify(message=public(exc, 'Nothing was saved · review the values and try again')),400

from . import sync_views  # noqa: E402,F401 — 12n Collection sync pages
from . import sync_site  # noqa: E402,F401 — the Rebrickable, Brickset and Brick Owl sync pages and their steps (#519, #520, #522)
from . import sync_bricklink_steps  # noqa: E402,F401 — the BrickLink sync page and its steps (#521); registers the routes of sync_bricklink too

from . import import_views  # noqa: E402,F401 — Import from BrickTracker (#11)

from . import list_views  # noqa: E402,F401 — printable lists and CSV (#43)
from . import valuation_views  # noqa: E402,F401 — value and gain, Paid vs value, the insurance report (#57)
from . import saved_view_views  # noqa: E402,F401 — the saved views of the Sets list (#2017)


@web_page.get('/collection/item/<int:item_id>/supersets')
@login_required
def bw_item_supersets(item_id):
    from ..core import errors, supersets
    try:
        color = int(request.args['color'])
        with _database(read_only=True, require_catalogue=False) as db:
            found = supersets.found_in(db, item_id, color, type=request.args.get('type', 'all'),
                search=request.args.get('q', ''), sort=request.args.get('sort', 'newest'),
                offset=int(request.args.get('offset', 0)))
        return render_no_store('web/toni/brickwork/found_in_results.html',
            found=found, can_edit=bw_collection_editable())
    except (ValueError, KeyError, errors.BrickWorkError):
        abort(400, 'Choose a valid colour, type, sort and page.')


@web_page.get('/manage/instructions/find')
@login_required
def bw_instruction_find():
    """Find instructions links out (ADR 0035, #484): the sets in the collection that have no PDF, each with its LEGO and Rebrickable pages, and a set
    number lookup. Brick Work fetches nothing here; the PDF is uploaded afterwards (the Instruction files page)."""
    from ..core import instructions
    from ..core.instruction_links import instruction_links
    try:
        _instruction_ids(request.args.get('jobs', ''))   # a link from the old download flow (?jobs=1,2) still has to be a valid list
    except (ValueError, TypeError):
        abort(400, 'Choose a valid instruction job')
    number = request.args.get('set', '').strip()
    with _add_database(read_only=True) as db:
        region = instructions.usable_region(db, request.args.get('region') or None)
        missing = instructions.sets_without_booklet(db, region)
    looked_up, problem = None, None
    item = request.args.get('item', '').strip()
    if item.isdecimal() and not number:   # the Instructions & Box tab of a set or booklet links here with ?item=<id>: look that set up
        try:
            with _add_database(read_only=True) as db:
                number = instructions.links_for(db, int(item), region)['set_no']
        except ValueError as error:
            problem = str(error)
    if number:
        full = number if re.search(r'-[0-9]+$', number) else number + '-1'   # the upload form takes the Rebrickable number, which carries the suffix
        try:
            looked_up = dict(number=full, links=instruction_links(number, region))
        except ValueError as error:
            problem = str(error)
    return render_template('web/toni/web/bw_instruction_find.html', can_edit=bw_collection_editable(), region=region,
                           regions=instructions.REGION_LABELS, missing=missing, number=number, looked_up=looked_up, problem=problem)


def _instruction_ids(value):
    values = value.split(',') if isinstance(value, str) else value
    if not isinstance(values, list) or len(values) > 50:
        raise ValueError('Choose up to 50 files or sets')
    if any(type(v) not in (int, str) or not str(v).isdecimal() or int(v) <= 0 for v in values if v != ''):
        raise ValueError('Choose valid files or sets')
    return [int(v) for v in values if v != '']


@web_page.get('/manage/instructions/find/status')
@login_required
def bw_instruction_status():
    from ..core import instructions
    try:
        with _add_database(read_only=True) as db:
            groups = instructions.candidates(db, _instruction_ids(request.args.get('jobs', '')))
            download = request.args.get('download')
            runner = instructions.Downloads(db)
            status = runner.status(int(download)) if download else None
            if status is not None:
                status['owner_alive'] = runner.owner_alive(int(download))
        return jsonify(groups=groups, download=status)
    except (ValueError, TypeError):
        abort(400, 'Choose a valid instruction job')


@web_page.post('/manage/instructions/find')
@login_required
def bw_instruction_find_write():
    from ..core import instructions, admin
    from ..store4.errors import NotInCatalogue
    from ..core.sources.base import audit_origin
    from ..core.transaction import transaction
    data = request.get_json(silent=True) or {}
    bw_add_csrf(data)
    try:
        with _add_database() as db, audit_origin('app'), transaction(db):
            action = data.get('action', 'find')
            if action == 'cancel':
                ids = _instruction_ids(data.get('job_ids', []))
                if len(ids) != 1:
                    raise ValueError('Choose one job')
                instructions.Downloads(db).cancel(ids[0])
                result = dict(download=ids[0])
            elif action == 'download':
                job = instructions.queue_download(db, _instruction_ids(data.get('candidate_ids', [])))
                result = dict(download=job)
            elif action == 'find':
                if data.get('item_ids'):
                    ids = _instruction_ids(data['item_ids'])
                elif data.get('mode') == 'numbers':
                    numbers = list(dict.fromkeys(re.split(r'[\s,]+', str(data.get('numbers', '')).strip())))
                    ids = [admin.instruction_target(db, 'S', no) for no in numbers if no]
                else:
                    ids = [r[0] for r in db.execute('''SELECT DISTINCT c.item_id FROM main.copy c JOIN main.item i ON i.id=c.item_id
                        WHERE c.archived_at IS NULL AND i.kind='set' AND i.merged_into IS NULL
                        AND c.item_id NOT IN (SELECT item_id FROM main.custom_item) AND NOT EXISTS
                        (SELECT 1 FROM main.instruction_file f WHERE f.item_id=c.item_id AND f.archived_at IS NULL) ORDER BY c.item_id''')]
                if not ids:
                    return jsonify(jobs=[], message='Every set has instructions')
                region = str(data.get('region') or instructions.region_for(db))
                if not 2 <= len(region) <= 32:
                    raise ValueError('Choose a region')
                total = len(ids)
                all_missing = not data.get('item_ids') and data.get('mode') != 'numbers'
                selected = ids[:instructions.CAP] if all_missing else ids
                result = dict(jobs=instructions.queue_find(db, selected, region=region))
                if all_missing and total > len(selected):
                    result['message'] = f'{len(selected)} of {total} sets queued, run it again for the rest ({total - len(selected)} remaining)'
            else:
                raise ValueError('Choose an instruction action')
        bw_start_worker()
        return jsonify(result), 202
    except (ValueError, TypeError, NotInCatalogue):
        return jsonify(error='Could not queue instructions · check your selection and try again'), 400


@web_page.get('/manage/instructions/find/added')
@login_required
def bw_instruction_added():
    from ..core import instructions, add
    batch = request.args.get('batch', '')[:100]
    with _add_database(read_only=True) as db:
        ids, pending = [], False
        for row in db.execute("SELECT id,field,new_value FROM main.event WHERE entity_kind='add' AND entity_id=? AND field IN ('receipt','fetched')", (batch,)):
            value = json.loads(row['new_value'])
            ids.extend(value.get('instruction_jobs', []))
            if value.get('find_instructions') and value.get('fetch_job'):
                outcome = add.fetch_outcome(db, value['fetch_job'], row['id'])
                pending = pending or bool(outcome and outcome['state'] in ('waiting', 'unsettled'))
        ids = list(dict.fromkeys(ids))
        groups = instructions.candidates(db, ids)
        pending = pending or any(g['state'] in ('queued', 'running', 'waiting_for_budget') for g in groups)
        count = sum(len(g['candidates']) for g in groups)
        message = 'Looking for instruction files' if pending else f'{count} instruction files found' if count else 'No instruction files found'
        if not pending and not count:
            errors = list(dict.fromkeys(g['error'] for g in groups if g['error']))
            if errors:
                message = ' · '.join(errors)
    return jsonify(jobs=ids, pending=pending, message=message)
