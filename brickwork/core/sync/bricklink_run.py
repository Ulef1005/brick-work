"""One BrickLink orders run (#521): choices, candidate orders, preview rows and pulling chosen orders into Orders.

A BrickLink run keeps the same run-record shape as `core.sync.run` so the sync pages and `run.undo_run` handle it, without adding
`'bricklink'` to the set-sync `SOURCES` or `ADAPTERS`. Orders come in through `orders.api_data` and `orders.import_document`; the price
guide region stays in `price_settings`.
"""
from datetime import date
import json
import sqlite3
from uuid import uuid4

from .. import errors, orders, price_settings
from .. import sync
from ..admin import audit
from ..sources.base import KeyRejected, SourceDisabled, SourceError, SourceNotConfigured, WaitingForBudget, now
from ..sources.bricklink import BrickLink
from ..transaction import transaction
from . import run as sync_run
from .brickset_fields import _put_setting, _setting_row

SOURCE = 'bricklink'
CHOICES_KEY = 'bricklink_sync_choices'
STATUSES = (('received_paid', 'Received and paid', {'RECEIVED', 'PAID'}), ('all', 'All orders', None))
ORDERS_DIRS = ('into', 'off')
STOCK_DIRS = ('into', 'off')
REMOTE_FAILURES = (errors.BrickWorkError, ValueError, SourceError, KeyRejected, WaitingForBudget)
FAILURES = REMOTE_FAILURES + (sqlite3.Error, OSError)
_MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
_STATUS_SETS = {key: allowed for key, _, allowed in STATUSES}


def _valid_date(value):
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed.isoformat() if parsed.isoformat() == value else None


def choices(db):
    """The saved step-2 choices for BrickLink orders; any stored value that does not fit falls back to its default."""
    try:
        saved = json.loads(_setting_row(db, CHOICES_KEY) or '{}')
    except (ValueError, TypeError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    orders_dir = saved.get('orders') if saved.get('orders') in ORDERS_DIRS else 'into'
    status = saved.get('status') if saved.get('status') in _STATUS_SETS else 'received_paid'
    since = _valid_date(saved.get('since'))
    since_on = saved.get('since_on') is True and since is not None
    stock = saved.get('stock') if saved.get('stock') in STOCK_DIRS else 'off'
    return dict(orders=orders_dir, since_on=since_on, since=since, status=status, stock=stock)


def save_choices(db, form):
    """Validate and save the BrickLink step-2 choices and price region in one audited transaction."""
    orders_dir = form.get('orders_dir')
    if orders_dir not in ORDERS_DIRS:
        raise errors.ValidationFailed('Choose a direction for orders')
    saved_before = choices(db)
    stock_dir = form.get('stock_dir') if 'stock_dir' in form else saved_before['stock']
    if stock_dir not in STOCK_DIRS:
        raise errors.ValidationFailed('Choose a direction for loose stock')
    status = form.get('status')
    if status not in _STATUS_SETS:
        raise errors.ValidationFailed('Choose which orders to include')
    raw_since_on = form.get('since_on')
    if raw_since_on not in (None, '', '0', '1', False, True):
        raise errors.ValidationFailed('Choose whether to filter by date')
    since_on = raw_since_on in ('1', True)
    raw_since = form.get('since')
    if raw_since is not None and not isinstance(raw_since, str):
        raise errors.ValidationFailed('Choose a valid start date')
    raw_since = (raw_since or '').strip()
    if since_on or raw_since:
        since = _valid_date(raw_since)
        if since is None:
            raise errors.ValidationFailed('Choose a valid start date')
    else:
        since = None
    region = None
    if 'region' in form:
        region = form.get('region')
        if region not in price_settings.REGIONS:
            raise errors.ValidationFailed('Choose a BrickLink region')
        if price_settings.region_locked():
            if region != price_settings.read(db)['bricklink_region']:
                raise errors.ValidationFailed('The price region is locked on this install')
            region = None
    with transaction(db):
        before = dict(choices=_setting_row(db, CHOICES_KEY), region=price_settings.read(db)['bricklink_region'])
        if region is not None:
            price_settings.save(db, {'bricklink_region': region})
        saved = json.dumps(dict(orders=orders_dir, since_on=since_on, since=since, status=status, stock=stock_dir), sort_keys=True)
        _put_setting(db, CHOICES_KEY, saved)
        audit(db, 'sync:' + SOURCE, 'choices', before, dict(choices=saved, region=region or before['region']))
    return choices(db)


def what_syncs(db):
    """The rows of the What syncs table of the BrickLink page at rest: no call to BrickLink."""
    saved = choices(db)
    rows_out = []
    if saved['orders'] != 'off':
        rows_out.append(dict(what='Orders', direction='Into Brick Work', linked='Pulled into Orders'))
    if saved['stock'] == 'into':
        rows_out.append(dict(what='Loose stock on BrickLink', direction='Into Brick Work', linked='Loose stock, one lot per store lot'))
    rows_out.append(dict(what='Price guide', direction='Into Brick Work', linked='Used for prices and Complete sets'))
    rows_out.append(dict(what='Wanted lists', direction='By file', linked='The page builds the XML; BrickLink has no wanted-list API'))
    return rows_out


def budget(db, client=None):
    try:
        status = (BrickLink(db) if client is None else client).status()
        return dict(used=status['used_today'], budget=status['budget'], last_success=status['last_success'], key=status['key_state'])
    except Exception:
        return None


def _imported_ids(db):
    return {
        str(r[0]) for r in db.execute(
            "SELECT po.bricklink_order_id FROM main.purchase_order po "
            "WHERE po.bricklink_order_id IS NOT NULL "
            "AND NOT (EXISTS (SELECT 1 FROM main.order_document d WHERE d.order_id=po.id) "
            "AND NOT EXISTS (SELECT 1 FROM main.order_document d WHERE d.order_id=po.id AND d.phase!='undone'))"
        )
    }


def _kept_headers(client, saved):
    """The order headers a run keeps, newest first: an order id, the chosen status set, the since cut-off; single place, use it rather than writing a copy."""
    allowed = _STATUS_SETS[saved['status']]
    kept = []
    for header in client.list_orders() or ():
        order_id = header.get('order_id')
        if order_id is None or str(order_id) == '':
            continue
        status = str(header.get('status') or '')
        if allowed is not None and status.upper() not in allowed:
            continue
        day = str(header.get('date_ordered') or '')[:10]
        if saved['since_on'] and saved['since'] and day < saved['since']:
            continue
        kept.append(header)
    kept.sort(key=lambda h: (str(h.get('date_ordered') or ''), str(h['order_id'])), reverse=True)
    return kept


def _candidate(header, imported):
    """The candidate row of one kept order header; single place, use it rather than writing a copy."""
    oid = str(header['order_id'])
    cost = header.get('cost') if isinstance(header.get('cost'), dict) else {}
    return dict(id=oid, label='Order ' + oid, date=str(header.get('date_ordered') or '')[:10],
                status=header.get('status') or '', lots=header.get('unique_count') or 0,
                total=cost.get('grand_total'), currency=cost.get('currency_code') or None,
                imported=oid in imported)


def start(db, *, client=None):
    """Fetch matching BrickLink order headers and stock lots and store the run. Writes nothing to BrickLink. New branches go into its helpers, not back into this body."""
    saved = choices(db)
    if saved['orders'] == 'off' and saved['stock'] == 'off':
        raise errors.ValidationFailed('Orders are switched off')
    if client is None:
        client = BrickLink(db)
    kept, candidates = [], []
    if saved['orders'] != 'off':
        kept = _kept_headers(client, saved)
        imported = _imported_ids(db)
        candidates = [_candidate(header, imported) for header in kept]
    lots, lots_same = [], 0
    if saved['stock'] == 'into':
        from . import bricklink_stock
        found = bricklink_stock.plan(db, client)
        lots, lots_same = found['lots'], found['same']
    run = dict(id=uuid4().hex, created_at=now().isoformat(), direction='run', source=SOURCE,
               choices=saved, candidates=candidates, headers=kept, picked=None, stages={},
               lots=lots, lots_same=lots_same, picked_lots=None, lot_stages={})
    return sync._save_plan(db, run)


def load(db, run_id):
    try:
        run = sync.load_plan(db, run_id, 'run')
    except sync.RunApplied as exc:      # #1251: a run whose file is gone still belongs to its site
        if exc.source != SOURCE:
            raise errors.ValidationFailed('This run is not a BrickLink run') from None
        raise
    if run.get('source') != SOURCE:
        raise errors.ValidationFailed('This run is not a BrickLink run')
    return run


def save_pick(db, run_id, ids, lot_ids=None):
    with sync_run._Claim(db, run_id):
        run = load(db, run_id)
        if run.get('applied'):
            raise errors.ValidationFailed('This run has already run')
        ids = set(ids)
        if ids - {c['id'] for c in run['candidates']}:
            raise errors.ValidationFailed('Pick orders from the list')
        if lot_ids is not None:
            if not isinstance(lot_ids, (list, tuple)) or any(not isinstance(i, str) for i in lot_ids):
                raise errors.ValidationFailed('Pick lots from the list')
            tickable = {lot['id'] for lot in run.get('lots') or () if lot.get('state') in ('new', 'differs', 'gone')}
            if set(lot_ids) - tickable:
                raise errors.ValidationFailed('Pick lots from the list')
            run['picked_lots'] = sorted(set(lot_ids))
        run['picked'] = sorted(ids)
        sync._store_plan(db, run)
        return run


def _short_date(day):
    valid = _valid_date(day)
    if valid is None:
        return day or ''
    parsed = date.fromisoformat(valid)
    return f'{parsed.day} {_MONTHS[parsed.month - 1]}'


def _detail(candidate):
    status = candidate.get('status') or ''
    status_text = status.replace('_', ' ').capitalize() if status else ''
    date_text = _short_date(candidate.get('date') or '')
    head = ' '.join(part for part in (status_text, date_text) if part)
    parts = [head] if head else []
    lots = candidate.get('lots') or 0
    if lots:
        parts.append(f"{lots} {'lot' if lots == 1 else 'lots'}")
    total = candidate.get('total')
    if total not in (None, ''):
        currency = candidate.get('currency')
        parts.append(f'{total} {currency}' if currency else str(total))
    return ' · '.join(parts)


def rows(db, run):
    """Preview rows for the picked candidates (or all candidates before a pick): `new` orders offer Pull in, imported ones are `same`."""
    picked = None if run.get('picked') is None else set(run['picked'])
    imported = _imported_ids(db)
    out = []
    for c in run['candidates']:
        if picked is not None and c['id'] not in picked:
            continue
        state = 'same' if (c.get('imported') or c['id'] in imported) else 'new'
        out.append(dict(key='order:' + c['id'], id=c['id'], label=c['label'], detail=_detail(c), state=state,
                        options=[dict(id='pull', label='Pull in', note=None)] if state == 'new' else [],
                        default='pull' if state == 'new' else None))
    return out


def lot_rows(run):
    """Preview rows for the picked BrickLink store lots (or all when none was picked), for the web."""
    from . import bricklink_stock
    return bricklink_stock.rows(run)


def _message(exc):
    if isinstance(exc, KeyRejected):
        return 'BrickLink rejected the key or token.'
    if isinstance(exc, WaitingForBudget):
        return 'BrickLink is paused: the daily budget is used up. Try again after ' + (exc.retry_at[:16].replace('T', ' ') if exc.retry_at else 'midnight') + ' UTC.'
    if isinstance(exc, SourceError):
        return str(exc) or 'BrickLink could not be reached.'
    return str(exc) or 'This order could not be imported.'


def apply(db, run_id, form, *, client=None, via=None, actor=None):
    """Pull each ticked new order into Orders using the headers cached at `start`, recording one stage per order and one run audit row."""
    with sync_run._Claim(db, run_id):
        run = load(db, run_id)
        if run.get('applied'):
            return run
        wanted = [r['id'] for r in rows(db, run) if r['state'] == 'new' and form.get(r['key']) == 'pull']
        if wanted and client is None:
            client = BrickLink(db)
        headers = run.get('headers')
        by_id = {str(h['order_id']): h for h in (headers or ()) if isinstance(h, dict) and h.get('order_id') is not None}
        for order_no in wanted:
            header = by_id.get(order_no)
            try:
                prepared = orders.api_data(db, order_no, client=client, headers=headers)
                row = db.execute('SELECT id FROM main.purchase_order WHERE bricklink_order_id=?', (order_no,)).fetchone()
                result = orders.import_document(db, 'api', number=order_no, prepared=prepared, choice=str(row[0]) if row else 'new')
            except REMOTE_FAILURES as exc:
                pre_call = (
                    isinstance(exc, (SourceDisabled, SourceNotConfigured))
                    or (isinstance(exc, WaitingForBudget) and exc.code != 'source_throttled')      # throttled: BrickLink answered, so a call went out
                    or (headers is not None and header is None)      # without stored headers api_data reads the list first: a call
                    or str((header or {}).get('status') or '').upper() == 'PURGED'
                )
                earlier = run['stages'].get(order_no)      # an attempt before this one; a stage without the flag counts, as on the result page
                called = not pre_call or bool(earlier and earlier.get('called', True))
                run['stages'][order_no] = dict(status='failed', message=_message(exc), called=called)
            else:
                run['stages'][order_no] = dict(status='done', order_id=result['order_id'], placed=result['placed'],
                                               unplaced=result['unplaced'], event=None if result['duplicate'] else result['event_id'],
                                               called=True)
            sync._store_plan(db, run)
        events = list(dict.fromkeys(
            s['event'] for s in run['stages'].values() if s.get('status') == 'done' and s.get('event')
        ))
        from . import bricklink_stock
        stock_result = bricklink_stock.apply(db, run, form, via=via, actor=actor)
        run.setdefault('lot_stages', {}).update(stock_result['stages'])
        if stock_result['event'] is not None:
            events.append(stock_result['event'])
        sync._store_plan(db, run)
        with transaction(db):
            audit(db, 'sync:' + SOURCE, 'run', None, dict(run=run['id'], events=events), via=via, actor=actor)
        run['applied'] = True
        sync._store_plan(db, run)
        return run
