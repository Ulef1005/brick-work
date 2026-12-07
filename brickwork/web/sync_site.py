"""The Rebrickable, Brickset and Brick Owl sync pages and their six steps (#519, #520, #522): connect, choose what, pick sets, preview, run, result.
Brick Owl signs in with its API key alone and links its wishlists.

The views only read and write through `core.sync` and `core.sync.run`; the plans, the applies and the choices are theirs. The run record is a plan
file (24 hours), so the pick, preview, run and result pages take its id in the path. One view body serves every site: each step is registered
under `/workbench/sync/<site>/...` and the endpoints `web.bw_sync_<prefix>_<step>` (rb, bs, bo), and the site is the view's `source`."""
import json
import sqlite3

from flask import abort, flash, redirect, request, url_for
from flask_login import login_required

from .safe_errors import public
from .sync_common import LOCAL, _day, _guard, _key_checked_day, _run_site, _same_site
from .views import web_page
from .sync_views import PREFIX, _by_id_unreached, _connected, _db, _event_id, _log, _message, _page, _receipt_source, _unavailable, _unreached_words, all_undone, lost_result
from ..core.sync import NO_SET_NUMBER, NO_WISHLIST, OTHER_ITEM_NUMBER, SET_NUMBER_FORM, SEVERAL_NUMBERS

SOURCE = 'rebrickable'
LABEL = {'rebrickable': 'Rebrickable', 'brickset': 'Brickset', 'brickowl': 'Brick Owl'}
TEMPLATE = 'web/toni/web/bw_sync_rb.html'
STEPS = ('Connect', 'Choose what', 'Pick sets', 'Preview', 'Run', 'Result')
KEY_FIELD = 'key:key'
UNSAVED = ('Brick Work could not write down this run: the data folder may be full or read-only. What Rebrickable already took stays there; '
           'check the sync log and Rebrickable before you start a new run.')
REFUSED_TEXTS = {      # #914 slice 1: page text for each Brick Owl refused reason
    NO_WISHLIST: 'Not sent: no Brick Owl wishlist is linked.',
    SEVERAL_NUMBERS: 'Not sent: Brick Owl has several numbers for this item.',
    SET_NUMBER_FORM: 'Not sent: Brick Owl needs a set number like 1234-1.',
    OTHER_ITEM_NUMBER: 'Not sent: another item here has the same Brick Owl number.',
    NO_SET_NUMBER: 'Not sent: the item has no set number yet.',
}
STEPS_LIST = []


def _to(source, step, **values):
    """The URL of one step of a site's page."""
    return url_for(f'web.bw_sync_{PREFIX[source]}_{step}', **values)


def _unsaved(source):
    return UNSAVED.replace('Rebrickable', LABEL[source])


def _route(method, path, unavailable):
    """Register a step for every site: login first, the not-available notice for a page that reads (before setup there is no database)."""
    def register(view):
        STEPS_LIST.append((method, path, unavailable, view))
        return view
    return register


def _render(source, **context):
    from ..core.sync import HELD_BACK
    if source == 'brickowl' and 'steps' in context:
        context['steps'] = tuple('Pick lots' if name == 'Pick sets' else name for name in context['steps'])
    context.setdefault('held_back_reasons', HELD_BACK)      # #883: the pages name the held-back reasons, not their own copy of the texts
    context.setdefault('refused_texts', REFUSED_TEXTS)      # #914 slice 1: the pages name the refused reasons, not their own copy of the texts
    return _page(TEMPLATE, source=source, label=LABEL[source], pre=PREFIX[source], **context)


def _steps(current):
    return dict(steps=STEPS, step=current)


def _runs(db, source):
    """The last runs for the page at rest, newest first, from the sync log; Undo only on the newest pull that was not undone. An interrupted run
    stays listed, with the rows of its pull, while that pull is not undone and is among the site's newest 200 log rows."""
    return _shown_runs(_log(db, limit=200, source=source))      # new branches go into the helpers, not back into this body


def _live_pull(r):
    """A pull that is done (single place, use it rather than writing a copy)."""
    return r['direction'] == 'Pulled' and r['state'] == 'Done'


def _retryable(r):
    """A send that is neither done nor interrupted and not lost (single place, use it rather than writing a copy)."""
    return r['direction'] == 'Sent' and r['state'] not in ('Done', 'Interrupted') and not r.get('lost')


def _run_row(r, undo):
    """One listed run: the log row with its Undo, retry and title marks (single place, use it rather than writing a copy)."""
    return dict(r, undoable=r['id'] == undo, retry=_retryable(r), title=('Undo' if r['direction'] == 'Undone' else 'Run'))


def _shown_runs(found):
    """The rows `_runs` lists, from the log rows `found` (newest first): pure, no read (single place, use it rather than writing a copy)."""
    live = {r['event'] for r in found if _live_pull(r)}
    kept = {e for r in found if r['state'] == 'Interrupted' for e in r.get('pulls', ()) if e in live}
    rows = [r for i, r in enumerate(found) if i < 5 or r.get('event') in kept or (r['state'] == 'Interrupted' and kept.intersection(r.get('pulls', ())))]
    undo = next((r['id'] for r in found if _live_pull(r) and r.get('event') and r.get('source')), None)      # a receipt with no site is listed but never the Undo target
    return [_run_row(r, undo) for r in rows]


def site_page(source):
    """Frames 18 and 25: the account, the last runs and what syncs, from what is stored (no call to the site)."""
    from ..core import sync
    from ..core.sync import run as sync_run
    from .setup_state import key_missing
    with _db() as db:
        status = sync.status(db, source)
        connected = _connected(status)
        key_gap = key_missing(source)
        budget = sync_run.budget(db, source)
        what = sync_run.what_syncs(db, source)
        runs = _runs(db, source)
        pulled = request.args.get('pulled', '')
        if _receipt_source(db, pulled) != source:
            pulled = ''
        result = lost_result(db, pulled)
        from ..core.sync import lost_parts
    last = status.get('last_pull') or status.get('last_send')
    stamps = [t for t in ((status.get('last_pull') or {}).get('at'), (status.get('last_send') or {}).get('at')) if t]
    from .sync_views import _last_sync
    return _render(source, screen='site', title=LABEL[source], subtitle='Last run ' + _last_sync(status) if last else 'Not synced yet' if source == 'brickowl' else 'Not run yet',
                 speed=_speed(source),
                 connected=connected, account=status.get('account'), key_gap=key_gap, key=status['credentials']['key'], budget=budget, what=what, runs=runs,
                 waiting=status.get('waiting') or 0, pulled=pulled, lost_result=result, rule_labels=lost_parts.RULE_LABELS, stamps=stamps,
                 key_day=_key_checked_day(status['credentials']['key'], (budget or {}).get('last_success')))


def _speed(source):
    """For Brick Owl, the most requests a second the client sends, from the spacing it keeps between two calls (None for the other sites)."""
    from ..core.sources.brickowl import BrickOwl
    return round(1 / BrickOwl.minimum_spacing) if source == 'brickowl' else None


@_route('get', '/connect', True)
def step_connect(source):
    from ..core import sync
    from .setup_state import key_missing
    with _db() as db:
        status = sync.status(db, source)
    return _render(source, screen='connect', title=LABEL[source], subtitle='Connect your account, choose what to sync, then run the sync.',
                 connected=_connected(status), account=status.get('account'), key_gap=key_missing(source), key=status['credentials']['key'],
                 **_steps(1))


@_route('post', '/key', False)
def step_key(source):
    """Save, test or remove the site's API key from step 1 (or, with `next=site`, from the page at rest): the same operations as Catalogues & keys,
    which stays their one implementation."""
    from ..core import errors
    from ..core.sources.base import KeyRejected, SourceError, redact
    from . import admin_ops
    _guard()
    action = request.form.get('action')
    try:
        if action == 'save':
            outcome = admin_ops.tools_write('key_test_save', source=source, values={'key': request.form.get(KEY_FIELD, '')})
            flash('Saved · The key works' if outcome['tested'] else 'Saved · Not tested: ' + (_unreached_words(source) if _by_id_unreached(outcome['reason'], source) else outcome['reason']), 'success')
        elif action == 'test':
            admin_ops.tools_write('key_test', source=source)
            flash(LABEL[source] + ' accepted the API key.', 'success')
        elif action == 'remove':
            admin_ops.tools_write('key_remove', source=source)
            flash('Removed the stored API key.', 'success')
        else:
            abort(400)
    except KeyRejected as exc:
        flash(LABEL[source] + ' rejected the key · ' + redact(exc), 'warning')
    except (errors.BrickWorkError, SourceError) as exc:
        flash(redact(_message(exc, source)) if source == 'brickowl' else redact(exc), 'warning')      # Brick Owl's client names itself by its id
    return redirect(url_for('web.bw_sync_site', source=source) if request.form.get('next') == 'site' else _to(source, 'connect'))


def _lists(db):
    """Rebrickable: the set lists and the part lists of the account, each with the reason it could not be read (None when it could): `(sets, sets_error, parts, parts_error)`."""
    from ..core import sync
    from ..core.sync import adapters
    from ..core.sources.base import SourceError
    sets, parts, sets_error, parts_error = [], [], None, None
    try:
        sets = sync.lists(db, SOURCE)
    except (SourceError, ValueError, sqlite3.Error) as exc:
        sets_error = _message(exc, SOURCE)
    try:
        parts = adapters.adapter(db, SOURCE).part_lists()
    except (SourceError, ValueError, sqlite3.Error) as exc:
        parts_error = _message(exc, SOURCE)
    return sets, sets_error, parts, parts_error


def _wishlists(db):
    """Brick Owl: the wishlists of the account (one call), with the reason they could not be read (None when they could): `(wishlists, error)`."""
    from ..core import errors, sync
    from ..core.sources.base import SourceError
    try:
        return sync.lists(db, 'brickowl'), None
    except (SourceError, errors.BrickWorkError, ValueError, sqlite3.Error) as exc:
        return [], _message(exc, 'brickowl')


@_route('get', '/choose', True)
def step_choose(source):
    from ..core import sync, wishlists
    from ..core.sync import lost_parts, lost_parts_send
    from ..core.sync import run as sync_run
    with _db() as db:
        status = sync.status(db, source)
        if not _connected(status):
            flash('Connect your ' + LABEL[source] + ' account first.', 'warning')
            return redirect(_to(source, 'connect'))
        if source != SOURCE:           # owned and wanted sets with counts: two directions and the wishlist here that takes the wanted sets
            there, there_error = _wishlists(db) if source == 'brickowl' else ([], None)      # Brick Owl also links its wishlists
            directions = sync_run.directions(db, source)
            context = dict(link=status['link'], directions=directions, segments=sync_run.segments(), send_locked=sync_run.lost_parts_send.SEND_LOCKED, segment_labels=sync_run.SEGMENT_LABELS_BY[source],
                          wish_lists=wishlists.listing(db), there=there, there_error=there_error, budget=sync_run.budget(db, source))
            if source == 'brickowl':      # the price currency is chosen once here and kept on the link (#522 slice 5)
                from ..core import currency
                from ..core.sync import brickowl_lots as sync_brickowl_lots
                context.update(currencies=sorted({*currency.rates(db), currency.configured_currency(db), sync.link_currency(db, status['link'])}),
                               currency=sync.link_currency(db, status['link']),
                               unmatched=sync.unmatched_choice(db, source), loose=sync_brickowl_lots.switch(db))
            if source == 'brickset':      # frame 26: the field choices, the flags and the minifigure direction
                from ..core.sync import brickset_fields
                fields = brickset_fields.choices(db)
                fields['fields']['owned'] = fields['fields']['owned'] and directions['owned'] != 'off'
                fields['fields']['wanted'] = fields['fields']['wanted'] and directions['wishlist'] != 'off'
                labels = brickset_fields.labels(db)
                shown = {directions['owned'], directions['wishlist']} - {'off'}
                sets_dir = next(iter(shown)) if len(shown) == 1 else '' if shown else 'off'
                sets_mixed = (f"Owned sets are {sync_run.SEGMENT_LABELS_BY['brickset'][directions['owned']]}; "
                              f"wanted sets are {sync_run.SEGMENT_LABELS_BY['brickset'][directions['wishlist']]}.") if len(shown) > 1 else None
                context.update(fields=fields, field_defs=brickset_fields.FIELDS, not_synced=brickset_fields.NOT_SYNCED, flag_numbers=brickset_fields.FLAG_NUMBERS,
                               flag_names={n: brickset_fields.flag_label(n, labels) for n in brickset_fields.FLAG_NUMBERS}, differ_options=brickset_fields.DIFFER,
                               minifig_segments=sync_run.SEGMENTS['owned'], sets_dir=sets_dir, sets_mixed=sets_mixed)
            return _render(source, screen='choose', title=LABEL[source], subtitle='Choose what to sync, and in which direction. You can change it later.', **context, **_steps(2))
        lists, sets_error, part_lists, parts_error = _lists(db)
        return _render(source, screen='choose', title=LABEL[source], subtitle='Choose what to sync, and in which direction. You can change it later.',
                     link=status['link'], directions=sync_run.directions(db), segments=dict(sync_run.segments(), figures=sync_run.FIGURES), send_locked=sync_run.lost_parts_send.SEND_LOCKED, segment_labels=sync_run.SEGMENT_LABELS,
                     lists=lists, part_lists=part_lists, set_error=sets_error, parts_error=parts_error, wish_lists=wishlists.listing(db), keep_names=sync.keep_list_names_on(db, SOURCE),
                     lost_rules=lost_parts.RULES, lost_rule=lost_parts.rule(db), send_rules=lost_parts_send.RULES, send_rule=lost_parts_send.send_rule(db),
                     **_steps(2))


def _ids(values):
    """Ids from form values: ASCII digits only, so '²' or a 30-digit number is left out, never a 500."""
    return [i for i in map(_event_id, values) if i is not None]


@_route('post', '/choose', False)
def step_choose_save(source):
    from ..core import errors
    from ..core.sources.base import audit_origin
    from ..core.sync import run as sync_run
    _guard()
    form = request.form
    values = _site_values(form, source) if source != SOURCE else _rebrickable_values(form)      # new branches go into the helpers, not back into this body
    try:
        with _db() as db, audit_origin('app'):
            sync_run.save_choices(db, values, source)
            if source == 'brickset' and form.get('fields_posted'):
                sync_run.read_labels_once(db)
            if form.get('start') == '0':
                flash('Saved.', 'success')
                return redirect(url_for('web.bw_sync_site', source=source))
            plan = sync_run.start(db, source=source)
    except sync_run.LookupsPaused as paused:      # a notice, not an error: what was looked up is kept
        flash(str(paused), 'info')
        return redirect(url_for('web.bw_sync_site', source=source))
    except (errors.BrickWorkError, ValueError, sqlite3.Error, *sync_run.FAILURES) as exc:
        flash(_message(exc, source), 'warning')
        return redirect(_to(source, 'choose'))
    return redirect(_to(source, 'pick', run_id=plan['id']))


def _colours_note(stop, source):
    """#522 slice 7a: the sets' own words for a budget stop or a refused key at Brick Owl's colour list (None when it was read or failed otherwise)."""
    from ..core.sources.base import KeyRejected, WaitingForBudget
    if not isinstance(stop, dict):
        return None
    exc = WaitingForBudget(retry_at=stop.get('retry_at')) if stop.get('kind') == 'budget' else KeyRejected('rejected')
    return _message(exc, source)


def _site_values(form, source):
    """The checked values of step 2 of the Brickset and Brick Owl pages (single place, use it rather than writing a copy)."""
    values = dict(owned_dir=form.get('owned_dir'), wishlist_dir=form.get('wishlist_dir'), wish_list=form.get('wish_list') or 'default')
    if source == 'brickowl':
        values.update(_brickowl_values(form))
    if source == 'brickset':
        values.update(_brickset_values(form))
    return values


def _brickowl_values(form):
    """The Brick Owl part of `_site_values` (single place, use it rather than writing a copy)."""
    values = {}
    if 'currency' in form:      # chosen on the choose step and kept on the link
        values['currency'] = form['currency']
    if 'unmatched' in form:      # #522 slice 6: kept on the link
        values['unmatched'] = form['unmatched']
    if 'loose_posted' in form:      # #522 slice 7a: an unticked box is absent from a form
        values['loose'] = 'loose' in form
    if 'wishlists_read' in form:      # the wishlists were read: each ticked one with the list here that takes it; no field: the stored link stays
        values['wishlists'] = [dict(wish_list=form.get('wish_list:' + wid) or 'default', wishlist_id=wid) for wid in form.getlist('wishlist_id')]
        values['wishlist_names'] = {k.removeprefix('wishlist_name:'): v for k, v in form.items() if k.startswith('wishlist_name:')}      # kept with the link, in its transaction
    elif 'wishlist_id' in form:       # the older form: one wishlist with the list here
        values['wishlist_id'] = form['wishlist_id']
    return values


def _brickset_values(form):
    """The Brickset part of `_site_values` (single place, use it rather than writing a copy)."""
    values = {}
    if 'sets_dir' in form:
        values['sets_dir'] = form.get('sets_dir')
    if form.get('fields_posted'):
        values.update(fields=form.getlist('field'), flags=_ids(form.getlist('flag')), minifigs=form.get('minifigs'), differ=form.get('differ'), sets_dir_was=form.get('sets_dir_was', ''))
    return values


def _rebrickable_values(form):
    """The checked values of step 2 of the Rebrickable page."""
    one = lambda name: _event_id(form.get(name))   # noqa: E731  (the same ASCII-digit rule)
    names = {k.removeprefix('list_name:'): v[:80] for k, v in form.items() if k.startswith('list_name:')}
    owned = _ids(form.getlist('owned'))
    values = dict(owned_dir=form.get('owned_dir'), wishlist_dir=form.get('wishlist_dir'), parts_dir=form.get('parts_dir'), lost_dir=form.get('lost_dir'), figures_dir=form.get('figures_dir'),
                  owned=owned, wishlist=one('wishlist'), send_to=one('send_to') or (owned[0] if len(owned) == 1 else None),
                  wish_list=form.get('wish_list') or 'default', part_lists=_ids(form.getlist('part_list')), lost_rule=form.get('lost_rule', ''),
                  send_rule=form.get('send_rule', ''), keep_list_names=form.get('keep_list_names') != '0', names=names,
                  keep_set_links=form.get('set_lists_read') == '0', keep_part_links=form.get('part_lists_read') == '0')
    return values


@_route('post', '/start', False)
def step_start(source):
    """Start a sync with the choices already saved (the page at rest): read the site and go to the pick step."""
    from ..core.sources.base import audit_origin
    from ..core.sync import run as sync_run
    _guard()
    try:
        with _db() as db, audit_origin('app'):
            plan = sync_run.start(db, source=source)
    except sync_run.LookupsPaused as paused:
        flash(str(paused), 'info')
        return redirect(url_for('web.bw_sync_site', source=source))
    except sync_run.FAILURES as exc:
        flash(_message(exc, source), 'warning')
        return redirect(url_for('web.bw_sync_site', source=source))
    return redirect(_to(source, 'pick', run_id=plan['id']))


def _load(db, run_id, source):
    """`(run, plans)`; `(None, None)` for a run that is gone, expired or belongs to the other site (a run id of one site opens nothing on the other)."""
    from ..core import errors
    from ..core.sync import run as sync_run
    from ..core import sync
    try:
        run, plans = sync_run.load(db, run_id)
    except errors.BrickWorkError as exc:
        if isinstance(exc, sync.RunApplied):      # #1251: a run whose file is gone still belongs to its site
            _run_site({'source': exc.source}, source)
        flash(str(exc), 'warning')
        return None, None
    _run_site(run, source)
    return run, plans


def _gone(source):
    return redirect(url_for('web.bw_sync_site', source=source))


@_route('get', '/run/<run_id>/pick', True)
def step_pick(source, run_id):
    # new branches go into the helpers, not back into this body
    from ..core.sync import run as sync_run
    mode = request.args.get('by', 'all')
    if mode not in [m for m, _ in sync_run.MODE_LABELS_BY[source]]:
        abort(404)
    with _db() as db:
        run, plans = _load(db, run_id, source)
        if run is None:
            return _gone(source)
    if run.get('applied') or run.get('applying'):
        return redirect(_to(source, 'result', run_id=run_id))
    picked = sync_run.picked_ids(run)
    candidates = run['candidates']
    chips = _chips(candidates, mode, _CHIP_KEYS)
    ticked, pressed = _ticked_and_pressed(candidates, picked, mode, _CHIP_KEYS, chips)
    lists = (plans['pull'] or {}).get('lists') or {}
    keep = lists.get('keep')
    extra = _owl_pick(run, plans) if source == 'brickowl' else {}
    return _render(source, screen='pick', **extra, title=LABEL[source], subtitle=(
        'Pick the sets this run covers. A set you do not pick keeps its copies, counts and fields; only its list names follow their lists.' if mode == 'list' and keep
        else 'Pick the sets this run covers. Sets you do not pick stay as they are on both sides.'), run=run, mode=mode, modes=sync_run.MODE_LABELS_BY[source],
        candidates=candidates, picked=picked, ticked=ticked, pressed=pressed, chips=chips, group=mode, keep_names=bool(keep), list_names=sorted((lists.get('names') or {}).values()),
        loose=_loose_names(run, plans), lost_on=run['directions']['lost'] != 'off', **_steps(3))


_CHIP_KEYS = {'list': lambda c: c['lists'], 'theme': lambda c: [c['theme']] if c['theme'] else [], 'year': lambda c: [str(c['year'])] if c['year'] else []}


def _chips(candidates, mode, keys):
    """The chips of a pick mode as `(name, count)`; none for the modes without chips (single place, use it rather than writing a copy)."""
    chips = {}
    if mode in keys:
        for c in candidates:
            for k in keys[mode](c):
                chips[k] = chips.get(k, 0) + 1
    return list(chips.items()) if mode == 'theme' else sorted(chips.items(), key=lambda kv: (kv[0] if mode != 'year' else -int(kv[0]) if kv[0].isdigit() else 0, kv[0]))      # frame 21: theme chips in the order the rows first name them


def _ticked_and_pressed(candidates, picked, mode, keys, chips):
    """What is ticked, worked out here and not by script: a run not yet picked ticks the sets with a difference (frame 21), and a chip is pressed when every set it names is ticked (single place, use it rather than writing a copy)."""
    ticked = {c['item_id'] for c in candidates if (c['item_id'] in picked if picked is not None else mode != 'one' and c.get('differs', True))}
    pressed = {k for k, _n in chips if all(c['item_id'] in ticked for c in candidates if k in keys[mode](c))} if mode in keys else set()
    return ticked, pressed


def _live_rows(run, plans):
    """The plan rows (pull, then send) whose direction is not off in the run (single place, use it rather than writing a copy)."""
    for plan in (plans['pull'], plans['send']):
        for r in (plan or {}).get('rows', ()):
            if run['directions']['owned' if r['kind'] == 'owned' else 'wishlist'] != 'off':
                yield r


def _count_words(kind, there, here, name, many):
    """One count line of a set on the Brick Owl pick step (single place, use it rather than writing a copy)."""
    return ' · '.join(('Set' if kind == 'owned' else 'Wanted' + (f' ({name})' if name and many else ''),
                       f'{there} at Brick Owl' if there else 'not at Brick Owl', f'{here} here' if here else 'not here yet'))


def _owl_pick(run, plans):
    """What the Brick Owl pick step shows beside the sets (frame 71), from the run and its plans (no call to the site): per set its counts there and
    here, the linked wishlist, and the day's budget."""
    from ..core import wishlists
    from ..core.sync import HELD_BACK, run as sync_run
    from ..core import sync
    link = {}      # new branches go into the helpers, not back into this body
    for plan in (plans['pull'], plans['send']):
        link = (plan or {}).get('link') or link
    pairs = sync.pairs(link)
    found, plain, by_list = {}, set(), {}      # a set only in wishlists counts for a run only while one of them is picked
    for r in _live_rows(run, plans):
        found.setdefault(r['item_id'], {})[(r['kind'], r.get('wishlist_id') or '')] = (r['remote'], r['here'], r.get('list_name'))
        (by_list.setdefault(r['item_id'], set()).add(r['wishlist_id']) if r.get('wishlist_id') else plain.add(r['item_id']))
    counts = {item: [_count_words(kind, there, here, name, len(pairs) > 1) for (kind, _wid), (there, here, name) in sorted(kinds.items())]
              for item, kinds in found.items()}
    unanswered_items = {r['item_id']: r['reason'] for plan in (plans['pull'], plans['send']) for r in (plan or {}).get('rows', ())
                        if r.get('reason') in HELD_BACK}      # #883 item 3: named with its reason on the pick row, not on the generic preview
    with _db() as db:
        names = {w['id']: w['name'] for w in wishlists.listing(db)}
        budget = sync_run.budget(db, 'brickowl')
    item_lists = {item: ' '.join(sorted(wids)) for item, wids in by_list.items() if item not in plain}
    here = [names.get(p['wish_list'], p['wish_list']) for p in pairs]
    remote = (plans['pull'] or plans['send'] or {}).get('remote') or {}
    sets = remote.get('lists') or {}
    lot_counts = remote.get('lot_counts') or {}
    owl_names = link.get('wishlist_names') or {}
    off = set(run.get('unpicked_lists') or ())
    shown = [dict(id=p['wishlist_id'], here=names.get(p['wish_list'], p['wish_list']), sets=len(sets.get(p['wishlist_id'], ())), lots=lot_counts.get(p['wishlist_id']),
                  name=owl_names.get(p['wishlist_id']) or 'Brick Owl wishlist ' + p['wishlist_id'], picked=p['wishlist_id'] not in off) for p in pairs]
    return dict(counts=counts, unanswered_items=unanswered_items, budget=budget, shown=shown, item_lists=item_lists, linked=bool(pairs), linked_here=' and '.join(here) if here else 'Wanted', linked_many=len(pairs) > 1)


def _lots_of(lots):
    """The Brick Owl lots of a run row, for the preview and result: its own wishlist's for a wanted row (`lists`), else its kind's; None without a number."""
    from ..core.sync import brickowl_run

    def of(row):
        if row.get('remote_no') is None or not lots:
            return None
        try:
            return brickowl_run.row_lots(lots, dict(row, remote_no=row['remote_no'])) or None
        except KeyError:
            return None
    return of


class _ExactAmount(str):
    """A send price already rounded by `send_price_text`, so `_money` keeps its decimals."""


def _money(amount, currency, *, exact=False):
    """A price as frames 72 and 73 show it: €40 (the EUR symbol, no decimals when whole), or 'USD 40' (the code before the number).
    With `exact=True` (or an `_ExactAmount`), keep its already-rounded decimals instead of rounding to two places."""
    from decimal import Decimal, InvalidOperation
    exact = exact or isinstance(amount, _ExactAmount)
    try:
        value = Decimal(str(amount))
    except (InvalidOperation, TypeError, ValueError):
        return str(amount)
    if not value.is_finite():
        return str(amount)
    whole = value.to_integral_value()
    exponent = value.as_tuple().exponent
    if value == whole:
        number = str(whole)
    elif exact and isinstance(exponent, int) and exponent < -2:
        number = format(value, 'f')
    else:
        number = format(value.quantize(Decimal('0.01')), 'f')
    code = str(currency or '').upper()
    return ('€' if code == 'EUR' else (code + ' ' if code else '')) + number


def _with_send_price(row, sent, fallback_currency, went_out=True):
    """A copy of a run row with the price its send-plan row `sent` sends, and that price's currency; only when `went_out`, else no price (single place, use it rather than writing a copy)."""
    price = sent.get('send_price') if went_out else None
    row = dict(row, send_price=_ExactAmount(price) if price is not None else None)
    if price is not None:
        row['send_price_currency'] = sent.get('send_price_currency') or sent.get('currency') or fallback_currency
    return row


def _send_lots(send_plan):
    """The Brick Owl lots a send plan read, by kind (single place, use it rather than writing a copy)."""
    return (send_plan.get('state') or {}).get('lots') or {}


def _preview_counts(rows, conflicts, parts, lost_in, lost_send_rows):
    """The numbers on the preview's tabs: all, into here, to there, both, Lost Parts and loose rows (single place, use it rather than writing a copy)."""
    lost_rows = (len((lost_in or {}).get('sets', ())) + len((lost_in or {}).get('unmatched_sets', ()))) if lost_in and lost_in.get('status') == 'read' else 0
    return dict(all=len(rows) + lost_rows + len(lost_send_rows) + len(parts), into=sum(1 for r in rows if r['group'] == 'into') + lost_rows + len(parts),
                to=sum(1 for r in rows if r['group'] == 'to') + len(lost_send_rows), both=len(conflicts), lost=lost_rows + len(lost_send_rows), parts=len(parts))


def _choosable(source, rows, lost_in, lost_send_rows, parts, lines):
    """How many things the preview lets the person tick (single place, use it rather than writing a copy)."""
    return sum(1 for r in rows if r['options']) + sum(1 for e in (lost_in or {}).get('sets', ()) if e['state'] == 'pick' or e['preview']['added'] or e['preview']['replaced'] or e['preview']['cleared']) \
        + sum(1 for r in lost_send_rows if r.get('tickable')) + sum(1 for p in parts if p.get('tickable', True) or source != 'brickowl') + sum(1 for line in lines if set(line['choices']) - {'keep', 'skip'})


def _send_requests(source, rows, lost_send_rows):
    """The calls the preview says the run sends as `(requests, reads, sends)`; reads and sends only for Brick Owl (single place, use it rather than writing a copy)."""
    if source == 'brickowl':      # a row whose default is ticked costs its sends (`calls`) and the lookups it needs first (`lookup`)
        ticked = [r for r in rows if r.get('default')]
        reads, sends = sum(r.get('lookup') or 0 for r in ticked), sum(r.get('calls') or 0 for r in ticked)      # the run sends from the plan's saved lots: only the id lookups of ticked rows are still to be read
        return -(-reads // 50) + sends, reads, sends      # up to 50 lookups per call, but one budget charge per lookup
    sending = [r for r in rows for o in r['options'] if o['id'] in ('send', 'remove') and o['id'] == r['default']]
    sets_sent = len({r.get('send_no') or r['item_id'] for r in sending}) if source == 'brickset' else len(sending)      # Brickset gets one call per set, whatever changes in it
    return sets_sent + sum(1 for r in lost_send_rows if r.get('ticked')), None, None


def _lot_id(entry, fallback):
    """The lot id of an unmatched Brick Owl entry: its first lot id, else its boid, else `fallback` (single place, use it rather than writing a copy)."""
    ids = entry.get('lot_ids') or ([entry['boid']] if entry.get('boid') else [])
    return str(ids[0]) if ids else fallback


def _placed_lots(pull, unmatched):
    """The lots the pull placed, each named by its lot id (not the row key) wherever the plan's unmatched entry has one (single place, use it rather than writing a copy)."""
    return [dict(p, lot_id=_lot_id(unmatched.get(p.get('key'), {}), p['key'])) for p in (pull.get('placed') or [])]


def _loose_skipped(unmatched, chosen, placed_keys):
    """The loose lots in `plans['parts']['unmatched']` left on Skip: no `piece:<key>` placement in `chosen` and not in `placed_keys` (single place, use it rather than writing a copy)."""
    return [
        dict(entry, lot_id=_lot_id(entry, None))
        for entry in (unmatched or ())
        if entry.get('key') and entry['key'] not in placed_keys and chosen.get(f"piece:{entry['key']}") in (None, '', 'skip')
    ]


def _send_outcome(rows, results):
    """The run rows by what the send did with them, as `(failed, sent, unchanged)`, each a copy carrying its `result` (single place, use it rather than writing a copy)."""
    failed = [dict(rows.get(key, {}), result=r) for key, r in results.items() if r['result'] not in ('sent', 'unchanged')]
    sent = [dict(r, result=results[r['key']]) for r in rows.values() if results.get(r['key'], {}).get('result') == 'sent']
    unchanged = [dict(r, result=results[r['key']]) for r in rows.values() if results.get(r['key'], {}).get('result') == 'unchanged']
    return failed, sent, unchanged


def _totals(counts, lost_counts):
    """The sent, waiting and failed totals of the result head from the send's and the Lost Parts send's counts (single place, use it rather than writing a copy)."""
    sent = counts.get('sent', 0) + counts.get('unchanged', 0) + lost_counts.get('sent', 0)
    waiting = counts.get('paused', 0) + lost_counts.get('waiting', 0)      # a budget pause: the rest waits, it did not fail
    failed = sum(v for k, v in counts.items() if k not in ('sent', 'unchanged', 'paused')) + lost_counts.get('failed', 0)
    return sent, waiting, failed


def _changed_here(source, changed, parts_counts, field_counts, list_changes):
    """What the result counts as changed here in Brick Work: the Rebrickable sum (frame 24, #798) or the generic one (single place, use it rather than writing a copy)."""
    minifig_changes = sum(field_counts.get(k, 0) for k in ('minifig_loose', 'minifig_wishes_added', 'minifig_wishes_removed'))      # #690: a minifig-only run still changed things here
    if source == SOURCE:      # the run counts a change as the run's own total does, Lost Parts per set
        return (changed.get('copies', 0) + changed.get('removed', 0) + changed.get('stock', 0) + changed.get('wishes_added', 0) + changed.get('wishes_changed', 0)
                + (changed['lost_sets'] if 'lost_sets' in changed else changed.get('lost_added', 0) + changed.get('lost_replaced', 0) + changed.get('lost_cleared', 0))
                + parts_counts.get('rows', 0) + parts_counts.get('placed', 0) + list_changes + minifig_changes)
    return (changed.get('copies', 0) + changed.get('stock', 0) + changed.get('wishes_added', 0) + changed.get('wishes_changed', 0) + changed.get('lost_added', 0)
            + changed.get('lost_replaced', 0) + changed.get('lost_cleared', 0) + parts_counts.get('rows', 0) + parts_counts.get('placed', 0) + list_changes
            + sum(field_counts.get(k, 0) for k in ('notes', 'flags', 'ratings', 'priorities', 'conditions')) + minifig_changes)


def _loose_names(run, plans):
    return [entry['name'] for entry in (plans['parts'] or {}).get('lists', ())]


@_route('post', '/run/<run_id>/pick', False)
def step_pick_save(source, run_id):
    from ..core import errors
    from ..core.sources.base import audit_origin
    from ..core.sync import run as sync_run
    _guard()
    ids = _ids(request.form.getlist('item'))
    keep = None if 'keep_present' not in request.form else request.form.getlist('keep_list_names')[-1:] == ['1']   # the hidden 0 comes first: the last value wins
    try:
        with _db() as db, audit_origin('app'):
            _same_site(db, run_id, source)
            lists = request.form.getlist('wishlist') if 'wishlists_present' in request.form else None      # Brick Owl: the wishlists this run covers
            sync_run.save_pick(db, run_id, ids, keep, lists=lists)
    except (errors.BrickWorkError, *sync_run.FAILURES) as exc:
        flash(_message(exc, source), 'warning')
        return redirect(_to(source, 'pick', run_id=run_id))
    return redirect(_to(source, 'preview', run_id=run_id))


def _lots(db):
    return [dict(r) for r in db.execute('SELECT id, name FROM main.lot WHERE archived_at IS NULL ORDER BY name, id')]


@_route('get', '/run/<run_id>/preview', True)
def step_preview(source, run_id):
    # new branches go into the helpers above, not back into this body
    from ..core import sync
    from ..core.sync import lost_parts, lost_parts_send
    from ..core.sync import run as sync_run
    from ..core.collection import decorate
    with _db() as db:
        run, plans = _load(db, run_id, source)
        if run is None:
            return _gone(source)
        if run.get('applied'):
            return redirect(_to(source, 'result', run_id=run_id))
        if run.get('job'):
            return redirect(_to(source, 'progress', run_id=run_id))
        if run.get('applying'):
            flash('This run is already running, or was interrupted. Check the sync log, then start a new one.', 'warning')
            return redirect(url_for('web.bw_sync_site', source=source))
        pull_plan, send_plan, parts_plan = plans['pull'] or {}, plans['send'] or {}, plans['parts'] or {}
        send_rows = {r['key']: r for r in (send_plan.get('rows') or ())}
        bo_currency = sync.link_currency(db, send_plan.get('link') or {})
        rows = []
        for r in sync_run.rows(db, run, plans):      # #522 slice 5: what a Brick Owl create could not write, and the price it could write, travel with the row
            sent = send_rows.get(r['key'], {})
            rows.append(_with_send_price(r, sent, bo_currency))
            if sent.get('terms_note'):
                rows[-1]['terms_note'] = sent['terms_note']
        budget = sync_run.budget(db, source)
        lots = _lots(db)
        status = sync.status(db, source)
        always_skip = source == 'brickowl' and sync.unmatched_choice(db, source) != 'ask'
        parts = decorate(db, sync_run.part_rows(plans))      # #471, frame 22: a loose row names its part and colour
        matching = sync_run.marked_rows(db, run, plans)      # #531: Run has something to record even with nothing ticked
        bo_lots = _send_lots(send_plan)
        lots_of = _lots_of(bo_lots)
    lost_in = sync_run.lost_in(run, plans)
    lost_out = sync_run.lost_out(run)
    changed_lines = list((pull_plan.get('lists') or {}).get('preview', ()))
    conflicts = [r for r in rows if r['state'] == 'conflict']
    main = sorted((r for r in rows if r['state'] != 'conflict'), key=lambda r: r['state'] == 'unmatched')
    lost_send_rows = list((lost_out or {}).get('rows', ()))
    send_requests, reads, sends = _send_requests(source, rows, lost_send_rows)
    last = ((status.get('last_pull') or {}).get('at') or (status.get('last_send') or {}).get('at'))
    return _render(source, screen='preview', title=LABEL[source], run=run, rows=main, conflicts=conflicts, counts=_preview_counts(rows, conflicts, parts, lost_in, lost_send_rows),
                 lost_in=lost_in, lost_out=lost_out, parts=parts, parts_unmatched=parts_plan.get('unmatched', ()), wishlist_lots=parts_plan.get('wishlist_lots', 0), lots_stopped=bool(parts_plan.get('stopped')), colours_note=_colours_note(parts_plan.get('colours_stop'), source), parts_lists=parts_plan.get('lists', ()), lots=lots, bo_lots=bo_lots, lots_of=lots_of, lines=changed_lines,
                 list_words=sync_run.LIST_WORDS, budget=budget, reads=reads, sends=sends, choosable=_choosable(source, rows, lost_in, lost_send_rows, parts, changed_lines), requests=send_requests, matching=matching, rule_labels=lost_parts.RULE_LABELS,
                 send_rule_labels={v: l for v, l, _ in lost_parts_send.RULES}, last_run=last, compared=sum(1 for c in run['candidates'] if c.get('differs', True)),
                 checked=(pull_plan or send_plan or parts_plan).get('created_at'), picked_count=len(run['picked'] if run['picked'] is not None else [c for c in run['candidates'] if c.get('differs', True)]),
                 money=_money, always_skip=always_skip, **_steps(4))


@_route('post', '/run/<run_id>/run', False)
def step_apply(source, run_id):
    from werkzeug.datastructures import MultiDict
    from ..core import errors
    from ..core.sources.base import audit_origin
    from ..core.sync import run as sync_run
    from ..core import sync
    from ..core.sync import run_job
    _guard()
    form = MultiDict(request.form)
    if form.get('lot_all'):    # one lot for every loose row ticked, the section's "Put in"
        for key in form.getlist('part'):
            form['lot:' + key] = form['lot_all']
    try:
        with _db() as db, audit_origin('app'):
            _same_site(db, run_id, source)
            _before, plans = sync_run.load(db, run_id)
            refused = []      # #522 slice 6: a placement that cannot be made refuses only its own row, said below
            run_job.queue(db, run_id, form, via='app', refused=refused)
            run, _plans = sync_run.load(db, run_id)
    except LOCAL as exc:   # the database or the run file could not be written, possibly after Rebrickable took changes: say so, never a 500
        flash(public(exc, _unsaved(source)), 'warning')
        return redirect(url_for('web.bw_sync_site', source=source))
    except (errors.BrickWorkError, *sync_run.FAILURES) as exc:
        flash(_message(exc, source), 'warning')
        if isinstance(exc, sync.RunApplied):      # #1251: the run's file is gone; its preview would only say so again
            return _gone(source)
        return redirect(_to(source, 'preview', run_id=run_id))
    unmatched = {u['key']: u for u in ((plans['parts'] or {}).get('unmatched') or ()) if 'key' in u}      # a Brick Owl lot (#522 slice 7a)
    unmatched.update({u['key']: u for u in ((plans['pull'] or {}).get('unmatched') or ())})
    for key, reason in refused:
        entry = unmatched.get(key) or {}
        lot_ids = entry.get('lot_ids') or []
        lot_id = lot_ids[0] if lot_ids else entry.get('remote_no') or key
        flash(f'Lot {lot_id} not placed: {reason}', 'warning')
    if run.get('job'):                 # queued now, or by an earlier post: the page follows the job
        if not run.get('applied'):
            _wake_worker()
        return redirect(_to(source, 'progress', run_id=run_id))
    if not run.get('applied'):         # claimed by another request that has not finished, or one that was interrupted
        flash('This run is already running, or was interrupted. Check the sync log, then start a new one.', 'warning')
        return redirect(url_for('web.bw_sync_site', source=source))
    return redirect(_to(source, 'result', run_id=run_id))


def _wake_worker():
    """A sync run is a job (#685): start the embedded drainer, which sleeps whenever nothing is pending. Starting a running one does nothing. A job
    left queued by a stopped process is picked up when the app starts."""
    from .views import bw_start_worker
    bw_start_worker()


def _interrupted_stage(stages, name):
    from ..core.sync import run as sync_run
    stage = stages.get(name) or {}
    return stage.get('status') == 'failed' and stage.get('message') == sync_run.INTERRUPTED_MESSAGE


def _is_interrupted(stages):
    return _interrupted_stage(stages, 'send') or _interrupted_stage(stages, 'lost_out')


def _failed_not_restarted(stages):
    """Whether the cut came from an unexpected error in the worker, not from a server restart: the card then says so."""
    return any(_interrupted_stage(stages, n) and stages[n].get('cause') == 'error' for n in ('send', 'lost_out'))


def _send_it_when(site, unknown):
    """When to tick Send it too, for the rows in flight as (chosen action, run row): how the person sees on the site that the call did not arrive.
    A removal did not arrive when the row is still there, an add when it is not there, a changed row stays there either way."""
    if len(unknown) != 1:
        return 'where the change did not arrive'
    action, row = unknown[0]
    if action == 'remove':
        return 'if it is still there'
    label = next((o['label'] for o in row.get('options', ()) if o['id'] == 'send'), '')
    if label.startswith('Add '):
        return 'if it is not there'
    if label.startswith('Quantity ') or label.removeprefix('Send ').split(' ', 1)[0].isdigit():
        return f'if {site} does not show the new count'
    return f'if {site} does not show the new value'


def _undo_listed(runs, run_id):
    """Whether Last runs lists this run as Interrupted and offers the Undo of its pull (a newer pull takes the Undo over)."""
    pulls = {e for r in runs if r.get('run') == run_id and r['state'] == 'Interrupted' for e in r.get('pulls', ())}
    return any(r['undoable'] and r.get('event') in pulls for r in runs)


def _unsent_rows(rows, send):
    """The rows an interrupted send left, from the stage's results: `unknown` is the one that was in flight (it may have gone out), `failed` did not
    go. Rows that went out are only counted."""
    items = []
    for r in send.get('results', ()):
        if r['result'] in ('sent', 'unchanged'):
            continue
        row = rows.get(r['key'], {})
        items.append(dict(key=r['key'], number=row.get('number'), name=row.get('name') or 'Name not recorded',
                          what=(row['options'][-1]['label'].lower() if row.get('options') else ''), state='not known' if r['result'] == 'unknown' else 'not sent'))
    return sorted(items, key=lambda i: i['state'] != 'not known')       # the rows that may have gone out come first: the list shows only the first few


@_route('get', '/run/<run_id>/progress', True)
def step_progress(source, run_id):
    """Step 5 while a run is a job (#685): the pull as one step, the sends one call at a time, Stop after this one, and the interrupted view."""
    from ..core.sync import run as sync_run
    from ..core.sync import run_job
    with _db() as db:
        run, plans = _load(db, run_id, source)
        if run is None:
            return _gone(source)
        if not run.get('job'):
            return redirect(_to(source, 'result' if run.get('applied') else 'preview', run_id=run_id))
        info = run_job.progress(db, run_id)
        interrupted = run.get('applied') and _is_interrupted(run['stages'])
        if run.get('applied') and not interrupted:
            return redirect(_to(source, 'result', run_id=run_id))
        rows = {r['key']: r for r in sync_run.rows(db, run, plans)} if interrupted else {}
        undo_listed = bool(interrupted) and _undo_listed(_runs(db, source), run_id)
        events = sync_run.pull_events(run)
        pull_undone = bool(interrupted) and all_undone(db, events)      # one of two undone: not "the pull"
    stages = {s['name']: s for s in info['stages']}
    send = run['stages'].get('send') or {}
    sent_rows = [r for r in send.get('results', ()) if r['result'] in ('sent', 'unchanged')]
    unsent = _unsent_rows(rows, send) if interrupted else []
    chosen = (run.get('job_form') or {}).get('chosen', {})
    send_it_when = _send_it_when(LABEL[source], [(chosen.get(u['key']), rows.get(u['key'], {})) for u in unsent if u['state'] == 'not known'])
    return _render(source, screen='progress', title=LABEL[source], run=run, info=info, unsaved=_unsaved(source), pstages=stages, interrupted=bool(interrupted), unsent=unsent,
                 sent_count=len(sent_rows), send_total=send.get('rows', 0), unknown_count=sum(1 for u in unsent if u['state'] == 'not known'),
                 unsent_count=sum(1 for u in unsent if u['state'] == 'not sent'), lost_interrupted=_interrupted_stage(run['stages'], 'lost_out'),
                 undo_in_last_runs=undo_listed, pull_undone=pull_undone, send_it_when=send_it_when, failed_run=_failed_not_restarted(run['stages']),
 **_steps(5))


@_route('post', '/run/<run_id>/stop', False)
def step_stop(source, run_id):
    from ..core import errors
    from ..core.sync import run_job
    _guard()
    try:
        with _db() as db:
            _same_site(db, run_id, source)
            run_job.request_stop(db, run_id)
    except LOCAL as exc:
        flash(public(exc, _unsaved(source)), 'warning')
    except errors.BrickWorkError as exc:
        flash(_message(exc, source), 'warning')
    return redirect(_to(source, 'progress', run_id=run_id))


@_route('get', '/run/<run_id>/result', True)
def step_result(source, run_id):
    # new branches go into the helpers above, not back into this body
    from ..core import sync
    from ..core.sync import HELD_BACK, REFUSED, lost_parts
    from ..core.sync import run as sync_run
    with _db() as db:
        run, plans = _load(db, run_id, source)
        if run is None:
            return _gone(source)
        if not run.get('applied'):
            if run.get('job'):
                return redirect(_to(source, 'progress', run_id=run_id))
            if run.get('applying'):
                flash('This run is already running, or was interrupted. Check the sync log, then start a new one.', 'warning')
                return redirect(url_for('web.bw_sync_site', source=source))
            return redirect(_to(source, 'preview', run_id=run_id))
        budget = sync_run.budget(db, source)
        rows = {r['key']: r for r in sync_run.rows(db, run, plans)}
        # the replies recorded since the run began (`read_from`, stamped before its reads; a run saved before it had one falls back to `created_at`): a send is a POST endpoint (create, update, delete), everything else the run asked for is a read
        calls_made, sends_made = db.execute("SELECT COUNT(*), COALESCE(SUM(kind IN ('collection/create_lot','collection/update','collection/delete_lot','wishlist/create_lot','wishlist/update','wishlist/delete_lot') AND status='success'), 0) FROM source_record WHERE source=? AND fetched_at>=?", (source, run.get('read_from') or run['created_at'])).fetchone()      # a send counts only when Brick Owl took it; a refused write is still a call made
        skipped = [r for r in rows.values() if r['state'] == 'unmatched' and not r.get('blocked')]
        archived = [r for r in rows.values() if r.get('blocked')]
        send_plan = plans['send'] or {}
        send_state = send_plan.get('state') or {}
        bo_lots = _send_lots(send_plan)
        lots_of = _lots_of(bo_lots)
        bo_currency = sync.link_currency(db, send_plan.get('link') or {})
        undone = all_undone(db, run['applied']['events'])      # a run has up to two pulls; with one still there it is not undone (Undo skips the one that is)
        pull = (run['stages'].get('pull') or {})
        figures = sync_run.figures_check(db, run)
        send_to = send_state.get('send_to')
        send_to_name = (sync_run._saved_names(db).get('set:' + str(send_to)) or f'List {send_to}') if send_to and source == SOURCE else None
        lost_in = lost_result(db, pull['event']) if pull.get('event') else None
        list_changes = pull.get('lists_changed', 0)                   # distinct lists renamed or dropped, as the preview names them
    unmatched = {u['key']: u for u in ((plans['pull'] or {}).get('unmatched') or ())}
    placed = _placed_lots(pull, unmatched)
    placed_keys = {p['key'] for p in placed}
    stages = run['stages']
    chosen = (run.get('job_form') or {}).get('chosen', {})      # what was ticked for the pull, as step_progress reads it; nothing counts as added when the pull failed or did not run
    late_keys = {m['key'] for m in (pull.get('late_refused') or ()) if isinstance(m, dict) and m.get('key')}
    parts_late_keys = {m['key'] for m in (((stages.get('parts') or {}).get('counts') or {}).get('late') or ()) if isinstance(m, dict) and m.get('key')}
    parts = plans['parts'] or {}
    loose = list(parts.get('unmatched') or ()) + list(parts.get('skipped_always') or ())      # asked about and left, or always skipped (#1405)
    loose_skipped = _loose_skipped(loose, chosen, placed_keys | late_keys | parts_late_keys)
    skipped = [r for r in skipped if r['key'] not in placed_keys and r['key'] not in {l['key'] for l in loose_skipped}]      # a placed or loose-skipped lot is not also a skipped set row
    send = stages.get('send') or {}
    results = {r['key']: r for r in send.get('results', ())}
    failed_rows, sent_rows, unchanged_rows = _send_outcome(rows, results)
    pull_stage = stages.get('pull') or {}
    pulled_keys = {key for key, how in chosen.items() if how in ('pull', 'take', 'removehere')} if pull_stage.get('status') == 'done' else set()
    # #883 items 4 and 7, #914 slice 1: a set the id lookup held back or refused goes under Not changed with its reason, unless the run pulled it into Brick Work
    unanswered = [dict(r) for r in rows.values() if (r.get('reason') in HELD_BACK or r.get('reason') in REFUSED) and r['key'] not in results and r['key'] not in pulled_keys]
    send_rows = {r['key']: r for r in (send_plan.get('rows') or ())}
    terms_sent = send_state.get('terms_sent') or {}      # only a price that really went out is claimed on the result card
    sent_rows = [_with_send_price(r, send_rows.get(r['key'], {}), bo_currency, r['key'] in terms_sent) for r in sent_rows]      # #522 slice 5: the price sent with a wish travels with the row to the result card's lede
    pulled_rows = [r for r in rows.values() if r['key'] in pulled_keys]
    sent_total, waiting_total, failed_total = _totals(send.get('counts') or {}, (stages.get('lost_out') or {}).get('counts') or {})
    here = _changed_here(source, pull.get('counts') or {}, (stages.get('parts') or {}).get('counts') or {}, (stages.get('fields') or {}).get('counts') or {}, list_changes)
    return _render(source, screen='result', title=LABEL[source], run=run, stages=stages, undone=undone, failed_rows=failed_rows,
                 here=here, sent_total=sent_total, failed_total=failed_total, waiting_total=waiting_total, list_changes=list_changes, lost_in=lost_in,
                 calls_made=calls_made, skipped=skipped, loose_skipped=loose_skipped, placed=placed, late_refused=pull.get('late_refused') or [], archived=archived, bo_lots=bo_lots, lots_of=lots_of, sent_rows=sent_rows, unchanged_rows=unchanged_rows, unanswered=unanswered, pulled_rows=pulled_rows, read_calls=calls_made - sends_made, sent_calls=sends_made,
                 rule_labels=lost_parts.RULE_LABELS, budget=budget, finished=run['applied']['at'], figures=figures, send_to_name=send_to_name, money=_money, **_steps(6))


@_route('post', '/undo', False)
def step_undo(source):
    """Undo this run: the pull and the part-list pull of one run in one step. Only a pull of this site can be undone here."""
    from ..core import errors
    from ..core.sources.base import audit_origin
    from ..core.sync import run as sync_run
    _guard()
    event = _event_id(request.form.get('event'))
    if event is None:
        abort(400)
    try:
        with _db() as db, audit_origin('app'):
            if _receipt_source(db, event) != source:
                abort(404)
            sync_run.undo_run(db, event)
            done = sync_run.undone_message(db, event)
        flash(done, 'success')
    except (errors.BrickWorkError, ValueError, sqlite3.Error) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else _message(exc, source), 'warning')
    return redirect(url_for('web.bw_sync_site', source=source))


@_route('post', '/run/<run_id>/retry', False)
def step_retry(source, run_id):
    """Retry the sends of a run that did not go through (a failed row, a budget pause); only rows not sent are tried again."""
    from ..core import errors
    from ..core.sources.base import audit_origin
    from ..core.sync import run as sync_run
    _guard()
    try:
        with _db() as db, audit_origin('app'):
            _same_site(db, run_id, source)
            sync_run.retry_send(db, run_id, also=request.form.getlist('also'))
    except LOCAL as exc:
        flash(public(exc, _unsaved(source)), 'warning')
        return redirect(url_for('web.bw_sync_site', source=source))
    except (errors.BrickWorkError, *sync_run.FAILURES) as exc:
        flash(_message(exc, source), 'warning')
    try:
        with _db() as db:
            stages = sync_run.load(db, run_id)[0].get('stages') or {}
    except (errors.BrickWorkError, *LOCAL):
        stages = {}
    return redirect(_to(source, 'progress' if _is_interrupted(stages) else 'result', run_id=run_id))


def _register():
    """Every site gets every step: the same view body under its own URL, endpoint and `source`."""
    for source in PREFIX:
        for method, path, unavailable, view in STEPS_LIST:
            def bound(view=view, source=source, **values):
                return view(source, **values)
            bound.__name__ = f'bw_sync_{PREFIX[source]}_{view.__name__.removeprefix("step_")}'
            if unavailable:
                bound = _unavailable(bound)
            bound = login_required(bound)
            web_page.add_url_rule(f'/workbench/sync/{source}{path}', endpoint=bound.__name__, view_func=bound, methods=[method.upper()])


_register()
