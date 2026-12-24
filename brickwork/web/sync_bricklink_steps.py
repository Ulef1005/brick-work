"""Pick, preview, apply, result and undo steps for the BrickLink sync page, plus URL registration (#521, slice A)."""
from collections import Counter
import re
import sqlite3
import xml.etree.ElementTree as ET

from flask import abort, current_app, flash, redirect, request, url_for
from flask_login import login_required
from markupsafe import Markup

from .formatting import plural
from .safe_errors import public
from .sync_bricklink import (
    LABEL, ROUTES, UNSAVED,
    _error_text, _is_bricklink_event, _load, _order_url, _pick_lede, _render, _route, _run_audit, _steps,
)
from .sync_common import LOCAL, _guard
from .sync_views import _db, _event_id, _unavailable, all_undone
from .views import web_page


def _placed_text(placed_lots):
    """'2', '2 and 1' or '3, 1 and 2', then 'lot' or 'lots' (singular only for a single order of one lot, as the page always said)."""
    if len(placed_lots) == 1:
        lots_text = str(placed_lots[0])
    else:
        lots_text = ', '.join(str(n) for n in placed_lots[:-1]) + f' and {placed_lots[-1]}'
    return f"{lots_text} {'lot' if placed_lots == [1] else 'lots'}"


STOCK_DETAILS = {                                       # what each changed lot of loose stock says in the summary, per action
    'add': lambda r: f"{r['label']}, {r['remote']} pieces",
    'take': lambda r: f"{r['label']}, {r['here']} to {r['remote']} pieces",
    'remove': lambda r: r['label'],
}


def _stock_part(action, verb, rows, details_on):
    """'2 lots of loose stock added', with each lot's detail when the run changed only a few."""
    part = f"{plural(len(rows), 'lot')} of loose stock {verb}"
    if details_on:
        part += ': ' + ' · '.join(STOCK_DETAILS[action](r) for r in rows)
    return part


def _result_summary(placed_lots, failed, lot_results, orders_on=True):
    """One-sentence result summary covering pulled orders, failed imports, changed loose stock and kept lots."""
    # Kept simple on purpose: a new wording goes into _placed_text, STOCK_DETAILS or _stock_part, not back into this body.
    parts = []
    if placed_lots:
        parts.append(f"{plural(len(placed_lots), 'order')} pulled into Orders ({_placed_text(placed_lots)})")
    if failed:
        parts.append(f"{plural(failed, 'order')} could not be imported")
    done = [r for r in lot_results if r['status'] == 'done' and r['action'] in STOCK_DETAILS]
    for action, verb in (('add', 'added'), ('take', 'updated'), ('remove', 'removed')):
        rows = [r for r in done if r['action'] == action]
        if rows:
            parts.append(_stock_part(action, verb, rows, details_on=len(done) <= 3))
    failed_lots = sum(1 for r in lot_results if r['status'] == 'failed')
    if failed_lots:
        parts.append(f"{plural(failed_lots, 'lot')} could not be changed")
    kept = [r for r in lot_results if r['status'] == 'done' and r['action'] == 'keep']
    parts.extend(f"{row['label']} kept here" for row in kept[:3])
    if not parts:
        return 'No orders were pulled in this run.' if orders_on else 'Nothing was changed in this run.'
    return ' · '.join(parts) + '.'


@_route('get', '/run/<run_id>/pick', True)
def step_pick(run_id):
    """Frame 30: list candidate BrickLink orders so the user can tick which ones to pull."""
    from ..core.sync import bricklink_run
    with _db() as db:
        run = _load(db, run_id)
        if run is None:
            return redirect(url_for('web.bw_sync_bl_site'))
        choices = run.get('choices') or {}
        orders_on = choices.get('orders', 'into') != 'off'
        all_rows = bricklink_run.rows(db, dict(run, picked=None)) if orders_on else []
    stock_on = choices.get('stock', 'off') != 'off'
    saved = None if run.get('picked') is None else set(run['picked'])
    items = [
        dict(row, checked=(row['id'] in saved if saved is not None else row['state'] == 'new'))
        for row in all_rows
    ]
    order_picked = sum(1 for item in items if item['checked'])
    saved_lots = run.get('picked_lots')
    saved_lots = None if saved_lots is None else set(saved_lots)
    lots = []
    for lot in run.get('lots') or ():
        tickable = lot.get('state') in ('new', 'differs', 'gone')
        checked = tickable and (lot['id'] in saved_lots if saved_lots is not None else lot.get('state') != 'differs')
        lots.append(dict(lot, checked=checked, tickable=tickable))
    lot_picked = sum(1 for lot in lots if lot['checked'])
    subtitle = (
        'Pick which orders this run pulls into Orders.' if orders_on
        else 'Pick which lots this run pulls into your stock.'
    )
    return _render(
        screen='pick', title=LABEL, subtitle=subtitle,
        run=run, run_id=run['id'], items=items, pick_lede=_pick_lede(choices),
        orders_on=orders_on, stock_on=stock_on, order_picked=order_picked,
        lots=lots, lot_picked=lot_picked, lots_same=run.get('lots_same', 0), **_steps(3),
    )


@_route('post', '/run/<run_id>/pick', False)
def step_pick_save(run_id):
    """Save the ticked order ids on this run and continue to Preview."""
    from ..core import errors
    from ..core.sources.base import audit_origin
    from ..core.sync import bricklink_run
    _guard()
    ids = [value for value in request.form.getlist('item') if re.fullmatch('[0-9]{1,12}', value)]
    lot_ids = [value for value in request.form.getlist('lot') if re.fullmatch('[0-9]{1,12}', value)]
    try:
        with _db() as db, audit_origin('app'):
            run = bricklink_run.load(db, run_id)
            bricklink_run.save_pick(db, run_id, ids, lot_ids if run and run.get('lots') else None)
    except bricklink_run.FAILURES as exc:
        if isinstance(exc, errors.ValidationFailed) and 'not a BrickLink run' in str(exc):
            abort(404)
        flash(_error_text(exc), 'warning')
        return redirect(url_for('web.bw_sync_bl_pick', run_id=run_id))
    return redirect(url_for('web.bw_sync_bl_preview', run_id=run_id))


def _preview_summary(new_orders, lot_rows):
    """'2 come in, 1 differs and 1 is gone at BrickLink. A lot gone there is never removed here unless you tick it.'"""
    comes = new_orders + sum(1 for r in lot_rows if r['state'] == 'new')
    differs = sum(1 for r in lot_rows if r['state'] == 'differs')
    gone = sum(1 for r in lot_rows if r['state'] == 'gone')
    parts = []
    if comes:
        parts.append(f'{comes} come in' if comes != 1 else '1 comes in')
    if differs:
        parts.append(f'{differs} differs' if differs == 1 else f'{differs} differ')
    if gone:
        parts.append(f'{gone} is gone at BrickLink' if gone == 1 else f'{gone} are gone at BrickLink')
    if not parts:
        return ''
    text = parts[0] if len(parts) == 1 else ', '.join(parts[:-1]) + ' and ' + parts[-1]
    text += '.'
    if gone:
        text += ' A lot gone there is never removed here unless you tick it.'
    return text


@_route('get', '/run/<run_id>/preview', True)
def step_preview(run_id):
    """Frame 31: show which picked orders will be pulled into Orders before anything changes."""
    from ..core.sync import bricklink_run
    with _db() as db:
        run = _load(db, run_id)
        if run is None:
            return redirect(url_for('web.bw_sync_bl_site'))
        if run.get('applied'):
            return redirect(url_for('web.bw_sync_bl_result', run_id=run['id']))
        rows = bricklink_run.rows(db, run)
    choices = run.get('choices') or {}
    orders_on = choices.get('orders', 'into') != 'off'
    lot_rows = bricklink_run.lot_rows(run)
    new_count = sum(1 for row in rows if row['state'] == 'new')
    diff_count = new_count + sum(1 for r in lot_rows if r['state'] in ('new', 'differs', 'gone'))
    subtitle = (
        'Review what this run will pull into Orders. Nothing has changed yet.' if orders_on
        else 'Review what this run will change in your stock. Nothing has changed yet.'
    )
    return _render(
        screen='preview', title=LABEL, subtitle=subtitle,
        preview_summary=_preview_summary(new_count, lot_rows),
        run=run, rows=rows, new_count=new_count, lot_rows=lot_rows, diff_count=diff_count,
        orders_on=orders_on, **_steps(4),
    )


@_route('post', '/run/<run_id>/run', False)
def step_apply(run_id):
    """Pull the ticked new orders into Orders under audit and open the Result screen."""
    from ..core import errors
    from ..core.sources.base import audit_origin
    from ..core import sync
    from ..core.sync import bricklink_run
    _guard()
    try:
        with _db() as db, audit_origin('app'):
            bricklink_run.apply(db, run_id, request.form)
    except LOCAL as exc:
        flash(public(exc, UNSAVED), 'warning')
        return redirect(url_for('web.bw_sync_bl_site'))
    except bricklink_run.FAILURES as exc:
        if isinstance(exc, errors.ValidationFailed) and 'not a BrickLink run' in str(exc):
            abort(404)
        flash(_error_text(exc), 'warning')
        if isinstance(exc, sync.RunApplied):      # #1251: the run's file is gone; its preview would only say so again
            return redirect(url_for('web.bw_sync_bl_site'))
        return redirect(url_for('web.bw_sync_bl_preview', run_id=run_id))
    return redirect(url_for('web.bw_sync_bl_result', run_id=run_id))


def _order_results(run):
    """One row per order the run attempted: its label, status, placed and unplaced lots, message and the link to the pulled order."""
    stages = run.get('stages') or {}
    results = []
    for candidate in run.get('candidates') or ():
        stage = stages.get(candidate['id'])
        if not stage:
            continue
        order_id = stage.get('order_id') if stage.get('status') == 'done' else None
        results.append(dict(
            label=candidate['label'],
            status=stage.get('status') or 'failed',
            placed=stage.get('placed') or 0,
            unplaced=stage.get('unplaced') or 0,
            message=stage.get('message'),
            order_url=_order_url(order_id) if order_id is not None else None,
        ))
    return results


DONE_TEXTS = {'add': 'Added as loose stock', 'keep': 'Kept here', 'skip': 'Skipped'}   # 'take' names the new count; any other action removed the lot


def _lot_results(run):
    """One row per loose-stock lot the run attempted, with the line the result page shows for it."""
    lot_stages = run.get('lot_stages') or {}
    lot_results = []
    for lot in run.get('lots') or ():
        stage = lot_stages.get(lot['id'])
        if not stage:
            continue
        done = stage.get('status') == 'done'
        action = stage.get('action')
        if not done:
            text = stage.get('message') or 'This lot could not be changed.'
        elif action == 'take':
            text = f"Updated to {lot['remote']} pieces"
        else:
            text = DONE_TEXTS.get(action, 'Removed here')
        lot_results.append(dict(
            label=lot.get('label'),
            status='done' if done else 'failed',
            action=action,
            here=lot.get('here'),
            remote=lot.get('remote'),
            message=stage.get('message'),
            text=text,
        ))
    return lot_results


def _calls_text(orders_on, stock_on, order_calls):
    """'4: 1 orders list, 2 orders, 1 inventory': the BrickLink calls the run made."""
    parts = (['1 orders list'] if orders_on else []) + ([plural(order_calls, 'order')] if order_calls else []) + (['1 inventory'] if stock_on else [])
    return f"{(1 if orders_on else 0) + order_calls + (1 if stock_on else 0)}: {', '.join(parts)}"


@_route('get', '/run/<run_id>/result', True)
def step_result(run_id):
    """Frame 33: report each attempted order and loose-stock lot from the run and offer one Undo when still undoable."""
    # Kept simple on purpose: a new row or count goes into _order_results, _lot_results or _calls_text, not back into this view.
    from ..core.sync import bricklink_run
    with _db() as db:
        run = _load(db, run_id)
        if run is None:
            return redirect(url_for('web.bw_sync_bl_site'))
        if not run.get('applied'):
            return redirect(url_for('web.bw_sync_bl_preview', run_id=run['id']))
        _, events, finished_at = _run_audit(db, run['id'])
        undone = all_undone(db, events)
        budget = bricklink_run.budget(db)
    results = _order_results(run)
    pulled_count = sum(1 for row in results if row['status'] == 'done')
    failed_count = len(results) - pulled_count
    lot_results = _lot_results(run)
    changed = Counter(row['action'] for row in lot_results if row['status'] == 'done')
    lots_added, lots_updated, lots_removed = changed['add'], changed['take'], changed['remove']
    lot_done = lots_added + lots_updated + lots_removed
    changed_count = pulled_count + lot_done
    choices = run.get('choices') or {}
    orders_on = choices.get('orders', 'into') != 'off'
    stock_on = choices.get('stock', 'off') != 'off'
    calls_text = _calls_text(orders_on, stock_on, sum(1 for s in (run.get('stages') or {}).values() if s.get('called', True)))
    undo_event = events[0] if (changed_count and events and not undone) else None
    attempted = pulled_count + failed_count + sum(1 for r in lot_results if r['action'] in ('add', 'take', 'remove'))
    return _render(
        screen='result', title=LABEL, subtitle=_finished_subtitle(finished_at, changed_count, attempted),
        run=run, results=results, pulled_count=pulled_count, failed_count=failed_count,
        lot_results=lot_results, lots_added=lots_added, lots_updated=lots_updated, lots_removed=lots_removed,
        lot_done=lot_done, changed_count=changed_count,
        summary=_result_summary([row['placed'] + row['unplaced'] for row in results if row['status'] == 'done'], failed_count, lot_results, orders_on=orders_on and not stock_on),
        undo_event=undo_event, undone=undone, orders_on=orders_on, stock_on=stock_on,
        calls_text=calls_text, budget=budget, **_steps(6),
    )


def _finished_subtitle(finished_at, done, attempted):
    """'Finished 24 Nov, 18:20 · 3 of 3 done' for the result page."""
    from .sync_views import stamp
    when = stamp(finished_at, 'comma') if finished_at else 'just now'
    return Markup('Finished {} · {} of {} done').format(when, done, attempted)


@_route('post', '/undo', False)
def step_undo():
    """Undo a BrickLink run through `core.sync.run.undo_run`."""
    from ..core import errors
    from ..core.sources.base import audit_origin
    from ..core.sync import run as sync_run
    _guard()
    event = _event_id(request.form.get('event'))
    if event is None:
        abort(400)
    try:
        with _db() as db, audit_origin('app'):
            if not _is_bricklink_event(db, event):
                abort(404)
            sync_run.undo_run(db, event)
            done = sync_run.undone_message(db, event)
        flash(done, 'success')
    except sqlite3.Error as exc:
        flash(public(exc, UNSAVED), 'warning')
    except (errors.BrickWorkError, ValueError) as exc:
        flash(str(exc), 'warning')
    return redirect(url_for('web.bw_sync_bl_site'))


def _wanted_args(db):
    """Parse the wanted-list query args and choose the active list they name, if any."""
    from ..core import wishlists
    lists = wishlists.listing(db)
    include = request.args.get('include', 'all')
    if include not in ('all', 'sets', 'parts'):
        include = 'all'
    condition = request.args.get('condition', 'new')
    if condition not in ('', 'new', 'used'):
        condition = ''
    wanted = request.args.get('list')
    chosen = next((row for row in lists if str(row['id']) == wanted), None)
    if chosen is None and lists:
        chosen = lists[0]
    return lists, chosen, include, condition


@_route('get', '/wanted', True)
def step_wanted():
    """Build the BrickLink wanted-list file for one of the wishlists, read only."""
    from ..core import wishlists
    with _db() as db:
        lists, chosen, include, condition = _wanted_args(db)
        counts = wishlists.counts(db)
        result = None
        if chosen is not None:
            result = wishlists.export(db, chosen['id'], format='bricklink', include=include, condition=condition or None)
    wl_rows = [
        dict(
            id=row['id'], name=row['name'],
            sets=counts.get(row['id'], {}).get('sets', 0),
            parts=counts.get(row['id'], {}).get('parts', 0),
            checked=bool(chosen and row['id'] == chosen['id']),
        )
        for row in lists
    ]
    xml = result['content'] if result else ''
    xml_shown = xml
    try:
        root = ET.fromstring(xml)
        ET.indent(root, space='  ')
        lines = ET.tostring(root, encoding='unicode').splitlines()
        start = lines.index('  <ITEM>')
        end = lines.index('  </ITEM>', start)
        preview = ['<INVENTORY>', *lines[start:end + 1]]
        if lines.count('  <ITEM>') > 1:
            preview.append('  …')
        preview.append('</INVENTORY>')
        xml_shown = '\n'.join(preview)
    except (ET.ParseError, ValueError):
        pass
    return _render(
        screen='wanted', title='Wanted lists by file',
        subtitle='Build the wanted-list file for one of your wishlists.',
        wl_rows=wl_rows, include=include, condition=condition,
        xml=xml, xml_shown=xml_shown,
        exported=result['summary']['exported'] if result else 0,
        omitted=result['summary']['omitted'] if result else [],
        file_url=(url_for('web.bw_sync_bl_wanted_file', list=chosen['id'], include=include, condition=condition)
                  if chosen else None),
        upload_url='https://www.bricklink.com/v2/wanted/upload.page',
        **_steps(1),
    )


@_route('get', '/wanted/file', True)
def step_wanted_file():
    """Return the chosen wishlist as a BrickLink wanted-list XML attachment, read only."""
    from ..core import wishlists
    with _db() as db:
        _, chosen, include, condition = _wanted_args(db)
        if chosen is None:
            abort(404)
        try:
            wishlists.require(db, chosen['id'])
        except ValueError:
            abort(404)
        result = wishlists.export(db, chosen['id'], format='bricklink', include=include, condition=condition or None)
    response = current_app.response_class(result['content'], mimetype='application/xml')
    response.headers['Content-Disposition'] = 'attachment; filename=wanted-list.xml'
    return response


def _register():
    """Register every BrickLink route on `web_page` with login outermost and the unavailable guard inside."""
    for method, path, unavailable, view in ROUTES:
        name = 'bw_sync_bl_' + view.__name__.removeprefix('step_')
        bound = _unavailable(view) if unavailable else view
        bound.__name__ = name
        bound = login_required(bound)
        bound.__name__ = name
        web_page.add_url_rule(
            '/workbench/sync/bricklink' + path,
            endpoint=name,
            view_func=bound,
            methods=[method.upper()],
        )


_register()
