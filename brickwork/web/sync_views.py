"""12n Collection sync pages (#10): sources, link, pull preview, send review. Services live in core.sync."""
from contextlib import closing
import json
import sqlite3

from flask import abort, flash, get_flashed_messages, redirect, request, url_for
from flask_login import login_required

from ..core import undo as undoing
from . import token_rows
from .formatting import parse_stamp, plural
from .sync_common import _guard
from .views import web_page, bw_add_token, bw_collection_editable, render_no_store

SOURCES = ('rebrickable', 'brickset', 'brickowl')
# The short name of each site in its step endpoints (`web.bw_sync_<prefix>_<step>`, web/sync_site.py).
PREFIX = {'rebrickable': 'rb', 'brickset': 'bs', 'brickowl': 'bo'}


def _connected(status):
    """Whether a site can be synced: its user credential is stored, or, for a site that signs in with its API key alone (Brick Owl), the key is."""
    credentials = status['credentials']
    return bool((credentials['user'] if credentials['user'] is not None else credentials['key'])['configured'])


def _step_url(source, step):
    return url_for(f'web.bw_sync_{PREFIX[source]}_{step}')


def _db():
    from ..core.connect import connect
    from .admin_ops import brickwork_path
    return closing(connect(brickwork_path()))


def _unavailable(view):
    """Before setup there is no database: the usual notice, not a 500 (#68)."""
    from functools import wraps
    from flask import render_template

    @wraps(view)
    def wrapped(*args, **kwargs):
        import sqlite3
        from ..core.connect import NoCatalogue
        try:
            return view(*args, **kwargs)
        except (sqlite3.OperationalError, NoCatalogue):
            return render_template('web/toni/error.html', error='Brick Work database is not available. Check BW_DB_PATH and try again.', status=503), 503
    return wrapped


def _source(source):
    if source not in SOURCES:
        abort(404)
    return source


def _budget(db, source):
    from ..core.sync import adapters
    try:
        status = adapters.ADAPTERS[source](db).status()
        return dict(used=status['used_today'], budget=status['budget'])
    except Exception:
        return None


def _list_changes(lists):
    """#531: the lists a receipt renamed or dropped, counted as the result page counts them (one per list, not per set)."""
    if not isinstance(lists, dict):
        return 0
    renamed = {(tuple(e.get('b') or ())[:1], tuple(e['a'])[:1]) for e in lists.get('renamed') or () if isinstance(e, dict) and e.get('a')}
    dropped = {r.get('list_key') for r in lists.get('dropped') or () if isinstance(r, dict)}
    return len(renamed) + len(dropped)


def _counts(value):
    """The `counts` of a decoded receipt, `{}` when it is missing or not a dict. The single place: use it rather than writing a copy."""
    counts = value.get('counts') if isinstance(value, dict) else None
    return counts if isinstance(counts, dict) else {}


def _pulled(r, site, what):
    """A log row for a pull receipt: Done, or Undone once its undo is recorded."""
    return dict(id=r['id'], at=r['at'], source=site, direction='Pulled', what=what, state='Undone' if r['undone'] else 'Done', event=r['id'])


def _parts_row(db, r, value, site):
    c = _counts(value)
    return _pulled(r, site, f"{plural(c.get('pieces', 0), 'loose piece')} added from {plural(c.get('rows', 0), 'part list row')}")


def _owl_lots_row(db, r, value, site):
    c = _counts(value)
    return _pulled(r, site, f"{plural(c.get('pieces', 0), 'loose piece')} added from {plural(c.get('lots', 0), 'Brick Owl lot')}")


def _receipt_row(db, r, value, site):
    c = _counts(value)
    names = _list_changes(value.get('lists'))
    removed = c.get('removed')
    what = ' · '.join(p for p in (
        f"{plural(c.get('copies', 0), 'copy', 'copies')} added" if c.get('copies') else '',
        f"{plural(removed, 'copy', 'copies')} removed" if removed else '',
        f"{c.get('stock', 0)} loose added" if c.get('stock') else '',
        f"{plural(c.get('wishes_added', 0), 'wish', 'wishes')} added" if c.get('wishes_added') else '',
        f"{c.get('wishes_changed', 0)} wish quantities raised" if c.get('wishes_changed') else '',
        _lost_words(c),
        f"{plural(names, 'list name')} changed" if names else '') if p) or (f"Last synced from recorded on {value['marked']:,} {'row' if value['marked'] == 1 else 'rows'}" if isinstance(value.get('marked'), int) and value['marked'] else 'Nothing new')
    return _pulled(r, site, what)


def _fields_row(db, r, value, site):
    c = _counts(value)
    read_parts = [p for p in (
        plural(c['notes'], 'note') if c.get('notes') else '',
        plural(c['ratings'], 'rating') if c.get('ratings') else '',
        plural(c['priorities'], 'priority', 'priorities') if c.get('priorities') else '',
        plural(c['flags'], 'flag tag') if c.get('flags') else '',
    ) if p]
    minifig_loose = sum(c.get(k, 0) for k in ('stock_added', 'stock_merged', 'stock_restored'))
    minifig_added = c.get('wishes_added', 0)
    minifig_removed = c.get('wishes_archived', 0)
    other_parts = [p for p in (
        f"{plural(c['conditions'], 'condition')} changed" if c.get('conditions') else '',
        f"{plural(minifig_loose, 'loose minifigure')} added" if minifig_loose else '',
        f"{plural(minifig_added, 'minifigure wish', 'minifigure wishes')} added" if minifig_added else '',
        f"{plural(minifig_removed, 'minifigure wish', 'minifigure wishes')} removed" if minifig_removed else '',
    ) if p]
    read = ' · '.join(read_parts) + ' read from Brickset' if read_parts else ''
    return _pulled(r, site, ' · '.join(p for p in (read, ' · '.join(other_parts)) if p) or 'Nothing new')


def _bl_run_row(db, r, value, site):
    from .sync_bricklink import _run_changed, _run_events, _run_result, _run_what      # one wording for a run, shared with its own page (#890)
    events = _run_events(value)
    undone = all_undone(db, events)
    result = _run_result(db, events)
    state = 'Undone' if undone else 'Done' if _run_changed(result) else 'Nothing changed'
    return dict(id=r['id'], at=r['at'], source=site, direction='Pulled', what=_run_what(result), state=state, event=r['id'])


def _undo_row(db, r, value, site):
    if _event_id(value.get('undoes')) is None:
        return None
    what = 'BrickLink run undone' if site == 'bricklink' else 'Pull ' + str(value.get('undoes')) + ' undone'
    return dict(id=r['id'], at=r['at'], source=site, direction='Undone', what=what, state='Done', event=None)


def _send_row(db, r, value, site):
    from .sync_bricklink import _run_events          # the one rule for a list of event ids
    counts = value['counts']
    sent = counts.get('sent', 0) + counts.get('unchanged', 0)
    problems = {k: v for k, v in counts.items() if k not in ('sent', 'unchanged')}
    lost = value.get('kind') == 'lost_parts'
    what = ('Lost Parts: ' if lost else '') + f"{plural(sent, 'change')} sent" + ''.join(f" · {v} {k.replace('_', ' ')}" for k, v in problems.items())
    state = 'Interrupted' if value.get('interrupted') else 'Done' if not problems else 'Waiting for you'
    return dict(id=r['id'], at=r['at'], source=site, direction='Sent', what=what, state=state, event=None, lost=lost,
                run=value.get('run'), pulls=_run_events({'events': value.get('pulls')}))


LOG_ROWS = {'parts_receipt': _parts_row, 'brickowl_lots_receipt': _owl_lots_row, 'receipt': _receipt_row, 'fields_receipt': _fields_row,
            'run': _bl_run_row, 'undo': _undo_row, 'send': _send_row}    # one row builder per kind of stored record: (db, r, value, site) -> row or None


def _log(db, limit=20, source=None):
    """Sync log rows from the receipts, their undos and the send records, newest first.
    With a source, only that site's rows (an undo counts for the site of the pull it undid), read until `limit` of them are found."""
    # Kept simple on purpose: a new kind of record gets its own builder in LOG_ROWS, not a branch in this loop.
    rows = []
    seen_sends = set()
    for r in db.execute(f"""SELECT e.id, e.entity_id, e.field, e.new_value, e.at, {undoing.undone_sql('e')} AS undone
            FROM event e WHERE e.entity_kind='sync' AND (e.field IN ('receipt', 'undo', 'send', 'parts_receipt', 'fields_receipt', 'brickowl_lots_receipt')
            OR (e.field='run' AND e.entity_id='bricklink')) ORDER BY e.id DESC"""):
        if len(rows) >= limit:              # read until `limit` rows are found: a long run records every call, and those collapse into one row
            break
        try:
            value = json.loads(r['new_value']) if r['new_value'] else None
        except ValueError:
            value = None
        if not isinstance(value, dict):
            value = None                    # a corrupt or empty row never fails the hub: a receipt without a readable body is skipped below
        if value is None and r['field'] != 'run':      # a run row with bad JSON stays: it reads as 'Nothing changed' (#890)
            continue
        try:
            site = _row_source(db, r, value)
            if source is not None and site != source:
                continue
            if r['field'] == 'send' and (not isinstance(value.get('counts'), dict) or (value.get('plan') is not None and value['plan'] in seen_sends)):
                continue                    # a long run sends one call at a time and records each: the newest record of a send plan stands for it
            row = LOG_ROWS[r['field']](db, r, value, site)
            if row is None:
                continue
            rows.append(row)
            if r['field'] == 'send':
                seen_sends.add(value.get('plan'))          # only once the row is built: a malformed newest record leaves an older valid one showing
        except (TypeError, ValueError, KeyError, AttributeError):
            continue                        # a row with a wrongly typed value is skipped, never a failed hub
    return rows[:limit]


def _event_id(value):
    """An event id from a query or form value: ASCII digits that fit SQLite's integer, else None (never a 500 on '²' or a 30-digit id)."""
    return token_rows.event_id(str(value or ''))


def all_undone(db, events):
    # single place for "every event of this run is undone" (no events: not undone), use it rather than writing a copy
    return bool(events) and all(undoing.is_undone(db, e) for e in events)


# The single place for the site a receipt field belongs to (fixed lookups only): use it rather than writing a copy.
_FIELD_SITE = {'parts_receipt': 'rebrickable', 'fields_receipt': 'brickset', 'brickowl_lots_receipt': 'brickowl', 'bricklink_stock_receipt': 'bricklink'}


def _receipt_source(db, event_id):
    """The site of one pull receipt ('' when the id names no receipt)."""
    event_id = _event_id(event_id)
    if event_id is None:
        return ''
    row = db.execute("SELECT new_value, field FROM event WHERE id=? AND entity_kind='sync' AND field IN ('receipt', 'parts_receipt', 'fields_receipt', 'brickowl_lots_receipt', 'bricklink_stock_receipt')", (event_id,)).fetchone()
    if row and row['field'] in _FIELD_SITE:
        return _FIELD_SITE[row['field']]
    if not row:
        return ''
    try:
        value = json.loads(row['new_value']) if row['new_value'] else {}
    except ValueError:
        return ''                           # a corrupt receipt names no site
    return (value.get('source') if isinstance(value, dict) else None) or ''


def _row_source(db, r, value):
    """The site a log event belongs to: a receipt names it, a send keeps it as its entity id, an undo takes it from the pull it undid."""
    if r['field'] == 'receipt':
        return (value or {}).get('source') or ''        # a receipt with no site names none, as `_receipt_source` reads it
    if r['field'] == 'parts_receipt':
        return 'rebrickable'
    if r['field'] == 'undo':
        return _receipt_source(db, (value or {}).get('undoes'))
    return _FIELD_SITE.get(r['field'], r['entity_id'])


def _lost_words(c):
    """The Lost Parts part of a log line: parts marked on how many sets."""
    marked = c.get('lost_added', 0) + c.get('lost_replaced', 0)
    if not c.get('lost_sets'):
        return ''
    words = f"Lost Parts: {plural(marked, 'part')} marked on {plural(c['lost_sets'], 'set')}"
    return words + (f", {c['lost_cleared']} cleared" if c.get('lost_cleared') else '')


def _decoded(text):
    """A stored event value as a dict, None when it is empty, bad JSON or not an object. The single place: use it rather than writing a copy."""
    try:
        value = json.loads(text) if text else None
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def lost_result(db, event_id):
    """The Lost Parts step of one pull as its receipt kept it (None: that pull had none), for the result card."""
    event_id = _event_id(event_id)
    if event_id is None:
        return None
    row = db.execute("SELECT new_value FROM event WHERE id=? AND entity_kind='sync' AND field='receipt'", (event_id,)).fetchone()
    value = _decoded(row['new_value']) if row else None
    return value.get('lost') if value else None


def stamp(value):
    """'2026-10-14T21:10:…' -> '14 Oct · 21:10' (UTC as stored)."""
    moment = parse_stamp(value)
    if moment is None:
        return 'Not recorded'
    return moment.strftime('%d %b · %H:%M')


def _page(template, **context):
    context.setdefault('stamp', stamp)
    return render_no_store(template, csrf_token=bw_add_token(), can_edit=bw_collection_editable(),
                           messages=get_flashed_messages(with_categories=True), **context)


_SITE_DESCRIPTIONS = {
    'rebrickable': 'Set lists, wishlist, part lists and Lost Parts; minifigures as a check',
    'brickset': 'Owned and wanted sets with their counts; notes, flags, rating and priority when chosen; minifigures read only',
    'bricklink': 'Orders into Orders, the price guide and wanted lists by file; store lots are read, not sent yet',
    'brickowl': 'Owned and wanted sets with their counts and several wishlists; part, minifigure and minibuild lots from your collection, pulled only',
}


def _last_sync(status):
    """Newest pull or send time formatted with stamp, or 'Never'. Compared as instants: a pull is stamped '…Z', a send '…+00:00'."""
    from datetime import datetime, timezone

    def instant(value):   # as a UTC instant (a stamp without an offset counts as UTC, as stored)
        moment = parse_stamp(value)
        if moment is None:
            return datetime.min
        return moment.astimezone(timezone.utc).replace(tzinfo=None) if moment.tzinfo else moment
    times = [t for t in ((status.get('last_pull') or {}).get('at'), (status.get('last_send') or {}).get('at')) if t]
    return stamp(max(times, key=instant)) if times else 'Never'


def _state_tag(status, connected):
    """Second tag for a connected site when status carries a waiting count."""
    if not connected or 'waiting' not in status or status['waiting'] is None:
        return None
    waiting = status['waiting']
    if waiting:
        return dict(text=f"{plural(waiting, 'change')} waiting", dashed=True)
    if status.get('last_pull') or status.get('last_send'):
        return dict(text='In sync', dashed=False)
    return None


def _last_import(db):
    """Newest file-import receipt or finished Import page event that has not been undone, formatted with stamp, or 'Never'."""
    from ..core import import_page

    candidates = {
        r['id']
        for r in db.execute(
            f"""SELECT e.id FROM main.event e WHERE e.entity_kind='import' AND e.field='receipt'
               AND NOT {undoing.undone_sql('e')}
               ORDER BY e.id DESC LIMIT 1"""
        )
    }
    root = import_page._work_root(db)
    if root.is_dir():
        try:
            entries = list(root.iterdir())
        except OSError:
            entries = []
        works = []
        for work in entries:
            if not (work.is_dir() and import_page.ID.fullmatch(work.name)):
                continue
            try:
                mtime = work.stat().st_mtime
            except OSError:
                continue
            works.append((mtime, work))
        works.sort(key=lambda item: item[0], reverse=True)
        for _mtime, work in works:
            try:
                meta = import_page._read_meta(work)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if not isinstance(meta, dict) or meta.get('stage') != 'done' or meta.get('undone'):
                continue
            live_ids = []
            event_id = _event_id(meta.get('event_id'))
            if event_id is not None:
                row = db.execute(
                    f"""SELECT e.id FROM main.event e WHERE e.id=?
                       AND NOT {undoing.undone_sql('e')}""",
                    (event_id,),
                ).fetchone()
                if row:
                    live_ids.append(row['id'])
            meta_batches = meta.get('batches')
            batches = sorted({b for b in meta_batches if isinstance(b, str) and b}) if isinstance(meta_batches, list) else []
            if batches:
                row = db.execute(
                    f"""SELECT e.id FROM main.event e WHERE e.entity_kind='add' AND e.field='receipt'
                       AND e.entity_id IN (SELECT value FROM json_each(?))
                       AND NOT {undoing.undone_sql('e')}
                       ORDER BY e.id DESC LIMIT 1""",
                    (json.dumps(batches),),
                ).fetchone()
                if row:
                    live_ids.append(row['id'])
            if live_ids:
                candidates.add(max(live_ids))
                break
    if not candidates:
        return 'Never'
    row = db.execute(
        f"""SELECT e.at FROM main.event e WHERE e.id IN (SELECT value FROM json_each(?))
           AND NOT {undoing.undone_sql('e')}
           ORDER BY e.id DESC LIMIT 1""",
        (json.dumps(sorted(candidates)),),
    ).fetchone()
    return stamp(row['at']) if row and row['at'] else 'Never'


def _last_export(db):
    """Newest file-export receipt time formatted with stamp, or 'Never'."""
    row = db.execute("SELECT at FROM event WHERE entity_kind='export' AND field='receipt' ORDER BY id DESC LIMIT 1").fetchone()
    return stamp(row['at']) if row and row['at'] else 'Never'


def _last_bricklink_sync(db):
    """Newest BrickLink run that changed something, formatted with stamp, or 'Never' (#890)."""
    from .sync_bricklink import _run_changed, _run_result, _run_rows
    for row, _, events in _run_rows(db):
        undone = all_undone(db, events)
        if row['at'] and not undone and _run_changed(_run_result(db, events)):
            return stamp(row['at'])
    return 'Never'


@web_page.get('/workbench/sync')
@login_required
@_unavailable
def bw_sync_hub():
    from ..core import sync
    with _db() as db:
        sites = []
        def card(source):
            from .setup_state import key_missing
            status = sync.status(db, source)
            connected = _connected(status)
            key_gap = key_missing(source)
            return dict(
                key=source, label=sync.LABELS[source], description=_SITE_DESCRIPTIONS[source],
                connected=connected, key_gap=key_gap, state_tag=None if key_gap else _state_tag(status, connected),
                account=(status.get('account') or 'Linked') if connected else 'none', last_sync=_last_sync(status),      # #686: the account name when it is known
                action_label='Open' if connected else 'Connect',
                url=url_for('web.bw_sync_site', source=source) if connected else _step_url(source, 'connect'),
            )
        sites += [card('rebrickable'), card('brickset')]
        from ..core import keys
        bl_connected = bool(keys.state(db, 'bricklink')['configured'])
        sites.append(dict(
            key='bricklink', label='BrickLink', description=_SITE_DESCRIPTIONS['bricklink'],
            connected=bl_connected, state_tag=None,
            account='Linked' if bl_connected else 'none', last_sync=_last_bricklink_sync(db),
            action_label='Open' if bl_connected else 'Connect',
            url=url_for('web.bw_sync_bl_site') if bl_connected else url_for('web.bw_sync_bl_connect'),
        ))
        sites.append(card('brickowl'))
        import_url = url_for('web.bw_import_page')
        import_export = dict(last_import=_last_import(db), last_export=_last_export(db), url=import_url)
        log = _log(db)
    return _page('web/toni/web/bw_sync_hub.html', title='Sync', sites=sites, import_export=import_export, log=log, labels=dict(sync.LABELS, bricklink='BrickLink'))


@web_page.get('/workbench/sync/<source>')
@login_required
@_unavailable
def bw_sync_site(source):
    from .sync_site import site_page
    _source(source)
    return site_page(source)   # these sites have the step pages of web/sync_site.py (#519, #520, #522)


@web_page.get('/manage/sync')
@login_required
@_unavailable
def bw_sync():
    pulled = request.args.get('pulled')
    if pulled:
        source = 'rebrickable'
        with _db() as db:
            row = db.execute("SELECT new_value FROM event WHERE id=? AND entity_kind='sync' AND field='receipt'", (_event_id(pulled) or 0,)).fetchone()
        value = _decoded(row['new_value']) if row else None
        if value:
            found = value.get('source')
            source = found if found in SOURCES else source
        return redirect(url_for('web.bw_sync_site', source=source, pulled=pulled))
    return redirect(url_for('web.bw_sync_hub'))


@web_page.get('/manage/sync/<source>/link')
@login_required
@_unavailable
def bw_sync_link(source):
    _source(source)
    return redirect(_step_url(source, 'connect'))   # the account and the choices are steps 1 and 2 of the site's page (#519, #520, #522)


@web_page.get('/manage/sync/<source>/plan/<plan_id>')
@login_required
def bw_sync_plan(source, plan_id):
    from ..core import sync
    from ..core.sync import lost_parts
    _source(source)
    with _db() as db:
        try:
            plan = sync.load_plan(db, plan_id)
        except Exception as exc:
            flash(_message(exc, source), 'warning')
            return redirect(url_for('web.bw_sync_site', source=source))
        if plan['source'] != source:
            abort(404)
        budget = _budget(db, source)
        status = sync.status(db, source)
    return _page('web/toni/web/bw_sync.html', screen=plan['direction'], title=('Pull from ' if plan['direction'] == 'pull' else 'Send to ') + sync.LABELS[source],
                 source=source, label=sync.LABELS[source], plan=plan, budget=budget, status=status,
                 results=plan.get('results', {}), receipt=request.args.get('event'), rule_labels=lost_parts.RULE_LABELS)


def _by_id_unreached(text, source):
    """Whether a text is Brick Owl's client saying it could not be reached under its id ('brickowl could not be reached', perhaps with more
    after it); the pages say it with the site's label (#522)."""
    return source == 'brickowl' and str(text or '').startswith(source + ' could not be reached')


def _unreached_words(source):
    from ..core.sync import LABELS
    return LABELS[source] + ' could not be reached · nothing was changed. Try again.'


def _message(exc, source):
    from ..core.sources.base import KeyRejected, SourceNotConfigured, WaitingForBudget
    from ..core.sync import LABELS, credential_words
    if isinstance(exc, KeyRejected):
        return LABELS[source] + ' rejected the ' + credential_words(source) + '. Nothing was changed there.'
    if isinstance(exc, WaitingForBudget):
        return LABELS[source] + ' is paused: the daily budget is used up. Try again after ' + (exc.retry_at or 'midnight UTC')[:16].replace('T', ' ') + '.'
    if isinstance(exc, SourceNotConfigured):
        return str(exc) + '.'
    from .safe_errors import public
    unreached = _unreached_words(source)
    if _by_id_unreached(exc, source):      # the client names itself by its id
        return unreached
    return public(exc, unreached)


def _pulled_words(c):
    """The note after a pull: what came in, and the Lost Parts it marked."""
    # A count the result lacks reads as 0: the pull is committed by now, and its note never fails it (#1286).
    return (f"Pulled · {plural(c.get('copies', 0), 'copy', 'copies')}"
            + (f", {c['stock']} loose" if c.get('stock') else '') + f" and {plural(c.get('wishes_added', 0) + c.get('wishes_changed', 0), 'wish', 'wishes')} added here." + (' ' + _lost_words(c) + '.' if c.get('lost_sets') else ''))


def _own_plan(db, source, plan_id):
    """A plan id from the form, refused (404) when the plan is another site's, as its page refuses it (#1286). A plan past its time or
    without its file is judged by the receipt it was applied with, so a second submit of an applied pull still answers 'already pulled'
    (#1205); one never applied stays expired."""
    from ..core import plans, sync
    try:
        site = sync.load_plan(db, plan_id)['source']
    except sync.PlanExpired:
        done = plans.applied(db, 'sync', plan_id)
        site = _receipt_source(db, done['event_id']) if done else ''
        if not site:                        # never applied, or applied with no pull receipt to name its site (a send): expired as before
            raise
    if site != source:
        abort(404)
    return plan_id


def _account_write(db, source, action, form):
    """connect, paste, remove and test: change the stored credential and say so; the view then goes back."""
    from ..core import sync
    if action == 'connect':
        sync.connect(db, source, form.get('username', ''), form.get('password', ''))
        flash('Connected to ' + sync.LABELS[source] + ' · only the token and your username are kept.', 'success')
    elif action == 'paste':
        sync.paste(db, source, form.get('value', '').strip())
        flash('Saved · the value is not shown again.', 'success')
    elif action == 'remove':
        sync.remove(db, source)
        flash('Removed the stored user token.', 'success')
    elif action == 'test':
        sync.test(db, source)
        flash(sync.LABELS[source] + ' accepted the user token.', 'success')


def _plan_write(db, source, action, form):
    """link, pull, send, apply, send_apply and undo: each answers with the redirect to the page that follows."""
    from ..core import sync
    if action in ('link', 'pull'):
        if action == 'link':
            options = {'wish_list': form.get('wish_list') or 'default'}
            if source == 'rebrickable':
                options['owned'] = [int(v) for v in form.getlist('owned') if v.isdigit()]
                options['wishlist'] = int(form['wishlist']) if form.get('wishlist', '').isdigit() else None
                send_to = form.get('send_to', '')
                options['send_to'] = int(send_to) if send_to.isdigit() else (options['owned'][0] if len(options['owned']) == 1 else None)
            sync.link(db, source, options)
        # The switch posts a hidden 0 before its checkbox's 1: the last value wins, and a form without the field keeps the remembered one.
        switch = form.getlist('lost_parts')[-1:] if action == 'pull' else []
        plan = sync.plan_pull(db, source, lost_parts_switch=(switch[0] == '1') if switch else None)
        return redirect(url_for('web.bw_sync_plan', source=source, plan_id=plan['id']))
    elif action == 'send':
        plan = sync.plan_send(db, source)
        return redirect(url_for('web.bw_sync_plan', source=source, plan_id=plan['id']))
    elif action == 'apply':
        plan_id = _own_plan(db, source, form.get('plan_id', ''))
        picks = {k.removeprefix('copy:'): v for k, v in form.items() if k.startswith('copy:') and v}
        result = sync.apply_pull(db, plan_id, form.getlist('tick'), lost=form.getlist('lost') if form.get('lost_listed') else None,
                                 picks=picks or None)
        c = result.get('counts') if isinstance(result.get('counts'), dict) else {}
        if result.get('already_applied'):
            flash('This plan was already pulled; nothing was added again.', 'info')
            return redirect(url_for('web.bw_sync_site', source=source, pulled=result.get('event_id')))
        flash(_pulled_words(c), 'success')
        return redirect(url_for('web.bw_sync_site', source=source, pulled=result.get('event_id')))
    elif action == 'send_apply':
        plan_id = _own_plan(db, source, form.get('plan_id', ''))
        sync.apply_send(db, plan_id, form.getlist('tick'))
        return redirect(url_for('web.bw_sync_plan', source=source, plan_id=plan_id))
    elif action == 'undo':
        event = _event_id(form.get('event', ''))
        if event is None:
            abort(400)
        if _receipt_source(db, event) != source:   # a pull of another site is undone from its own page
            abort(404)
        sync.undo(db, event)
        flash('Pull undone.', 'success')
        return redirect(url_for('web.bw_sync_site', source=source))
    abort(404)


ACCOUNT_ACTIONS = ('connect', 'paste', 'remove', 'test')
PLAN_ACTIONS = ('link', 'pull', 'send', 'apply', 'send_apply', 'undo')


@web_page.post('/manage/sync/<source>/<action>')
@login_required
def bw_sync_write(source, action):
    # Kept simple on purpose: a new account action goes into _account_write, a new plan action into _plan_write, not back into this view.
    from ..core import sync
    from ..core.sources.base import audit_origin
    _source(source)
    if action in ACCOUNT_ACTIONS and source not in sync.USER:
        abort(404)   # a site that signs in with its API key alone has no user credential, as in the API (#522)
    _guard()
    form = request.form
    back = url_for('web.bw_sync_link', source=source)
    if form.get('next') in ('site', 'connect'):   # a site's page and its connect step keep their own account buttons (#519, #520)
        back = url_for('web.bw_sync_site', source=source) if form['next'] == 'site' else _step_url(source, 'connect')
    try:
        with _db() as db, audit_origin('app'):
            if action in ACCOUNT_ACTIONS:
                _account_write(db, source, action, form)
            elif action in PLAN_ACTIONS:
                return _plan_write(db, source, action, form)
            else:
                abort(404)
    except (ValueError, sqlite3.Error) as exc:
        flash(_message(exc, source), 'warning')
        if action in ('apply', 'send_apply') and form.get('plan_id'):
            return redirect(url_for('web.bw_sync_plan', source=source, plan_id=form['plan_id']))
        if action == 'undo':
            return redirect(url_for('web.bw_sync_site', source=source))
    return redirect(back)
