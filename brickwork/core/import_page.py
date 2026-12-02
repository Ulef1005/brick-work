"""Import page core (issue #523, slice 1): one page for every file Brick Work already reads.
The state of the five steps lives on disk under <plans_root>/import-page/<id>/; the importers keep their logic."""
import csv
import io
import json
import logging
import os
import re
import shutil
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from . import add, errors, export_page, orders, own_export, own_import, plans
from .importer import bricktracker
from .sources.base import audit_origin, redact
from .transaction import transaction

logger = logging.getLogger(__name__)

PAGE_TTL = timedelta(hours=24)
DONE_TTL = timedelta(days=30)
RUN_STALE = timedelta(minutes=60)
PAGE_ROOT = 'import-page'
ID = re.compile(r'[0-9a-f]{32}\Z')
LIMIT_MB = 2
TRACKER_LIMIT_MB = 200
MAX_REVIEW = 500
SHOWN = 200

FORMATS = OrderedDict([
    ('bricklink_xml', dict(label='BrickLink XML · wanted list or inventory', accept='.xml', hint='A wanted list or an inventory: a wanted list becomes wishes, an inventory loose stock.', origin='bricklink_xml',
                           unverified='Not yet checked against a real file of this format. Every row an import creates says <b>Added via BrickLink file</b>.')),
    ('bricklink_orders', dict(label='BrickLink order XML', accept='.xml', hint='One order per file, or paste the order e-mail.', origin=None,
                              unverified='Not yet checked against a real file of this format. An order import adds no <b>Added via</b>: it makes orders, not copies or loose stock.')),
    ('rebrickable_csv', dict(label='Rebrickable CSV', accept='.csv', hint='Sets, parts or minifigures, as Rebrickable exports them.', origin='rebrickable_csv',
                             unverified='Not yet checked against a real file of this format. Every row an import creates says <b>Added via Rebrickable file</b>.')),
    ('brickset_csv', dict(label='Brickset My Sets', accept='.csv', hint='My Sets or your minifigures, as Brickset exports them.', origin='brickset_csv',
                          unverified='Not yet checked against a real export. A file has no purchase date or price from Brickset, so those stay as they are here.')),
    ('bricktracker', dict(label='BrickTracker', accept='.db', hint='The app.db file from BrickTracker.', origin=None,
                          unverified='Not yet checked against a real file of this format. Every row an import creates says <b>Added via BrickTracker import</b>.')),
    ('brickwork_zip', dict(label='Brick Work complete export (zip)', accept='.zip', hint='The zip from Export · Complete export.', origin=None)),
    ('brickwork_csv', dict(label='Brick Work CSV', accept='.csv', hint='Not built yet.', origin=None, locked=True)),
])

_RB_READ = {'part_num', 'part', 'set_num', 'set_number', 'minifig_num', 'quantity', 'color_id', 'color'}
_BS_SET_READ = {c.strip().lower().replace(' ', '_') for c in add.BRICKSET_COLUMNS} | {'usernotes'}
_BS_FIG_READ = {c.strip().lower().replace(' ', '_') for c in add.BRICKSET_MINIFIG_COLUMNS} | {'usernotes'}
_NOUNS = {'rating': 'ratings', 'spares': 'spare parts', 'fees': 'shipping or fees', 'notes': 'notes',
          'max_price': 'maximum prices', 'remarks': 'remarks', 'currency': 'currency'}
_NOT_READ = {'fees': 'Shipping and fees are not read by this import.',
             'rating': 'Ratings are not read by this import.'}
_OWN_TABLES = {
    'storage': 'Storage',
    'place': 'Place',
    'flag': 'Flag',
    'lot': 'Lot',
    'wishlist': 'Wishlist',
    'copy': 'Set copy',
    'stock': 'Loose stock',
    'wish': 'Wish',
}
_OWN_STATES = {
    'here': 'same',
    'difference': 'changed',
    'unresolved': 'not matched',
}
_OWN_APPLIED_ROW_KEYS = ('storages', 'places', 'flags', 'lots', 'wishlists', 'copies', 'stock_lines', 'wishes')


def _clock():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def _parse_stamp(value):
    """An ISO clock string as an aware UTC datetime, or None when it cannot be read."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    return when if when.tzinfo is not None else when.replace(tzinfo=timezone.utc)


def _still_running():
    return ValueError('This import is still running · open it again in a moment')


def _ticks_from_stat(stat_text):
    """Field 22 of /proc/<pid>/stat (starttime, clock ticks since boot), or None."""
    try:
        fields = stat_text.rsplit(')', 1)[1].split()   # comm can hold both ')' and spaces
        return int(fields[19])                        # field 22: fields 1 and 2 are pid and comm
    except (ValueError, IndexError):
        return None


def _process_ticks(pid):
    """The raw start ticks of this pid's process (#167's owner identity, `store4.jobs.start_ticks`); None when it cannot be read."""
    from ..store4 import jobs
    try:
        return jobs.start_ticks(pid)
    except (OSError, ValueError):
        return None


def _boot_id():
    """This boot's id (`store4.jobs.boot_id`): start ticks name a process only within one boot. None when it cannot be read: a
    decode error must not turn a GET or a claim into a 500."""
    from ..store4 import jobs
    try:
        return jobs.boot_id()
    except (OSError, ValueError):
        return None


def _started_from_stat(stat_text, boot_text, ticks=None):
    """Turn the text of /proc/<pid>/stat and /proc/stat into an aware UTC process start time."""
    try:
        if ticks is None:
            ticks = os.sysconf('SC_CLK_TCK')
        starttime = _ticks_from_stat(stat_text)
        if starttime is None:
            return None
        btime = int(next(line.split()[1] for line in boot_text.splitlines() if line.startswith('btime ')))
        return datetime.fromtimestamp(btime + starttime / ticks, timezone.utc)
    except (OSError, ValueError, IndexError, StopIteration, ZeroDivisionError):
        return None


def _process_started(pid):
    """The time this pid's process started, in UTC, or None when /proc cannot tell us."""
    try:
        stat_text = Path(f'/proc/{pid}/stat').read_text(encoding='utf-8')
        boot_text = Path('/proc/stat').read_text(encoding='utf-8')
    except (OSError, UnicodeError, ValueError):
        return None
    return _started_from_stat(stat_text, boot_text)


def _lock_live(work, raw=None):
    """Whether work holds a live run lock: a live pid with a young stamp, or a lock still being written."""
    path = work / 'run.lock'
    if raw is None:
        try:
            raw = path.read_text(encoding='utf-8')
        except (OSError, UnicodeError):
            return False
    claim = None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            start, boot = parsed.get('start'), parsed.get('boot')
            claim = (int(parsed['pid']), _parse_stamp(parsed['stamp']),
                     start if isinstance(start, int) and not isinstance(start, bool) else None,
                     boot if isinstance(boot, str) and boot else None)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        claim = None
    if claim is not None:
        pid, when, start, boot = claim
        if boot is not None:
            now_boot = _boot_id()
            if now_boot is not None and now_boot != boot:
                return False                          # written before a reboot: its owner is gone
        if when is None or datetime.now(timezone.utc) - when >= timedelta(hours=6):
            return False
        if pid <= 0:
            return False                              # 0 and negative pids name process groups, not an owner
        try:
            os.kill(pid, 0)
            alive = True
        except ProcessLookupError:
            return False
        except PermissionError:
            alive = True                              # the pid is alive, just not ours
        except (OSError, OverflowError):
            return False                              # an impossible pid cannot own a lock
        if alive and start is not None:
            ticks = _process_ticks(pid)
            if ticks is not None:
                return ticks == start                 # the owner's own start ticks, recorded at claim time
        if alive:
            started = _process_started(pid)           # a lock without them: judge by its stamp
            if started is not None and started - when > timedelta(seconds=5):
                return False                          # the pid was reused by a newer process
        return alive
    plain = _parse_stamp(raw)                           # an older version wrote a plain clock stamp
    if plain is not None:
        return datetime.now(timezone.utc) - plain < RUN_STALE
    try:                                                # an empty or unreadable lock is live only while being written
        written = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    except OSError:
        return False
    return datetime.now(timezone.utc) - written < timedelta(seconds=60)


def _claim_run(work):
    """Claim the one run slot: create run.lock with O_EXCL; a live lock belongs to another run."""
    path = work / 'run.lock'
    stamp = _clock()
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    claim = {'pid': os.getpid(), 'stamp': stamp}
    start = _process_ticks(os.getpid())
    if start is not None:
        claim['start'] = start
        boot = _boot_id()
        if boot is not None:
            claim['boot'] = boot
    payload = json.dumps(claim)
    try:
        fd = os.open(path, flags)
    except FileExistsError:
        try:
            raw = path.read_text(encoding='utf-8')    # read once, before judging, and judge that same text
        except (OSError, UnicodeError):
            raw = ''
        if _lock_live(work, raw):
            raise _still_running() from None          # a live run owns the import: do not touch meta.json
        dead = work / f'run.lock.{uuid.uuid4().hex}.dead'
        try:
            os.rename(path, dead)                     # only one claimer can win this rename
        except FileNotFoundError:
            raise _still_running() from None          # another claimer took over first
        try:
            moved = dead.read_text(encoding='utf-8')
        except (OSError, UnicodeError):
            moved = ''
        if moved != raw:                              # another claimer wrote a live lock just before the rename
            try:
                os.link(dead, path)                   # put that lock back where its owner expects it
            except OSError:
                raise _still_running() from None       # run.lock is taken again or cannot be linked: keep the
                                                       # moved lock under its dead name rather than lose it
            try:
                dead.unlink()
            except OSError:
                pass
            raise _still_running() from None
        try:
            dead.unlink()
            fd = os.open(path, flags)
        except OSError:
            raise _still_running() from None
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        handle.write(payload)
    return stamp


def _release_run(work, stamp):
    """Give up the claim only while run.lock still holds the stamp this run wrote."""
    path = work / 'run.lock'
    released = work / f'run.lock.{uuid.uuid4().hex}.release'
    try:
        os.rename(path, released)                     # take the lock away before checking whose it is
    except OSError:
        return
    try:
        text = released.read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        text = None                                   # cannot be read: putting back what may be our own live-pid
    if text is None:                                  # claim would block the import for hours, so drop it
        ours = True
    else:
        try:
            claim = json.loads(text)
            ours = claim.get('stamp') == stamp        # a fresh claim may have replaced our lock
        except (ValueError, TypeError, AttributeError):
            ours = False                              # our claim is always JSON: this is an older version's plain
                                                      # stamp or a claim still being written, so put it back
    if not ours:
        try:
            os.link(released, path)                   # put the other run's lock back
        except OSError:
            return                                    # the slot is taken again or cannot be linked: keep the
                                                      # other run's lock under its .release name, never unlink it
    try:
        released.unlink()
    except OSError:
        pass


def _work_root(db):
    return bricktracker.plans_root(db) / PAGE_ROOT


def _prune(db, keep=None):
    """Drop abandoned uploads after a day; a finished (or interrupted) import stays for a month so Undo remains.
    `keep` is the folder of the import this request is working on: never prune it mid-step."""
    root = _work_root(db)
    if not root.is_dir():
        return
    now = datetime.now(timezone.utc)
    for work in root.iterdir():
        if not (work.is_dir() and ID.fullmatch(work.name)):
            continue
        if keep is not None and work.name == keep:
            continue
        try:
            when = datetime.fromtimestamp(work.stat().st_mtime, timezone.utc)
        except OSError:
            continue
        ttl = PAGE_TTL
        try:
            if _read_meta(work).get('stage') in ('done', 'running'):
                ttl = DONE_TTL
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        if when < now - ttl:
            shutil.rmtree(work, ignore_errors=True)


def _work(db, ident):
    return _work_root(db) / ident


def _read_meta(work):
    return json.loads((work / 'meta.json').read_text(encoding='utf-8'))


def _write_meta(work, meta):
    """Write beside the target and rename, with a private temp name so two writers never share one."""
    if meta.get('stage') == 'running':
        meta['heartbeat'] = _clock()                  # a live run keeps saying it is alive on every write
    tmp = work / f'meta.json.{uuid.uuid4().hex}.tmp'
    tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, work / 'meta.json')
    try:
        os.utime(work, None)
    except OSError:
        pass


def _remove_raw(work):
    """The upload is spent once the import has a result; meta.json holds everything the result and Undo need."""
    try:
        (work / 'file').unlink()
    except OSError:
        pass


def _public_message(error):
    try:
        return redact(error)
    except Exception:
        return str(error)


def _message(error):
    text = _public_message(error)
    try:
        from ..web.safe_errors import public
        try:
            return public(error)
        except TypeError:
            return public(error, text)
    except Exception:
        return text


def _bad_file(limit):
    return ValueError(f'Choose a file up to {limit // (1024 * 1024)} MB')


def _check_format(fmt):
    if fmt not in FORMATS or FORMATS[fmt].get('locked'):
        raise ValueError('Choose a file format')


def _max_bytes(fmt):
    if fmt == 'bricktracker':
        return TRACKER_LIMIT_MB * 1024 * 1024
    if fmt == 'brickwork_zip':
        return own_import.MAX_ZIP_BYTES
    return LIMIT_MB * 1024 * 1024


def _store_upload(work, data, text, path, limit):
    target = work / 'file'
    if data is not None:                            # an uploaded file wins over a hidden textarea sent with it
        if not isinstance(data, (bytes, bytearray)):
            raise ValueError('Choose a file')
        raw = bytes(data)
        if len(raw) > limit:
            raise _bad_file(limit)
        target.write_bytes(raw)
        return
    if path is not None:
        source = Path(path)
        try:
            size = source.stat().st_size
        except OSError:
            raise ValueError('Choose a file') from None
        if size > limit:
            raise _bad_file(limit)
        shutil.copyfile(source, target)
        return
    if text is not None:
        if not isinstance(text, str):
            raise ValueError('Paste the order e-mail as text')
        raw = text.encode('utf-8')
        if len(raw) > limit:
            raise _bad_file(limit)
        target.write_bytes(raw)
        return
    raise ValueError('Choose a file')


def _head(path):
    try:
        with open(path, 'rb') as handle:
            return handle.read(1024 * 1024)
    except OSError:
        return b''


def _decode(data):
    try:
        return data.decode('utf-8-sig')
    except UnicodeError:
        raise ValueError('Choose a text file (UTF-8)') from None


def _csv_header(text):
    return next(csv.reader(io.StringIO(text)), [])


def _key(column):
    return (column or '').strip().lower().replace(' ', '_')


def _columns_read(header, columns):
    if not header:
        return None
    used = sum(1 for column in header if _key(column) in columns)
    return f'{used} of {len(header)}'


def _origin_guard(fmt, data, name):
    if not data:
        return
    try:
        other = add.file_origin(data, name)
    except Exception:
        return
    if not other:
        return
    if other == FORMATS[fmt].get('origin'):
        return
    if other in FORMATS:
        raise ValueError(f'This file looks like {FORMATS[other]["label"]} · choose that format')


def _xml_root(text):
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('Choose XML without document declarations')
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        raise ValueError('The XML could not be read') from None


def _num(value):
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return 0


def _carry(meta, key):
    return next((row for row in meta.get('carries') or [] if row.get('key') == key), None)


def _ticked(meta, ticks, key):
    carry = _carry(meta, key)
    if carry is None or not carry.get('tickable'):
        return True
    if _num(carry.get('count')) <= 0:
        return False
    if ticks is None:
        return True
    if isinstance(ticks, dict):
        return bool(ticks.get(key))
    return key in ticks


def _strip_notes(meta, ticks, key, rows):
    if _ticked(meta, ticks, key):
        return
    for row in rows:
        row['note'] = None


def _brickset_rows(data, name, kind, where):
    try:
        return add.file_rows(data, name, kind, where)
    except ValueError as error:
        text = str(error)
        if 'no set marked' in text or 'no minifigure' in text:
            return []
        raise


def _lots(db):
    return [dict(row) for row in db.execute('SELECT id, name FROM main.lot WHERE archived_at IS NULL ORDER BY name')]


def _not_imported(meta):
    out = []
    for carry in meta.get('carries') or []:
        key = carry.get('key')
        if key in _NOT_READ:                        # never read, whatever the file holds (Ulf, 30.11.)
            out.append(_NOT_READ[key])
            continue
        noun = _NOUNS.get(key)
        if not noun:
            continue
        count = carry.get('count')                   # a real value like 'EUR' is not an empty count
        if count in (0, '0', 'none in file') or (isinstance(count, str) and not count.strip()):
            out.append(f'This file had no {noun}.')
    return out


def _stored_result(meta):
    if isinstance(meta.get('result'), dict):
        return meta['result']
    keys = ('stage', 'finished', 'counts', 'batches', 'pending', 'event_id', 'order_id', 'document_id', 'plan_id', 'summary',
            'not_imported', 'not_changed', 'unresolved_lines', 'applied', 'undone', 'undone_at', 'duplicate', 'partial')
    return {key: meta[key] for key in keys if key in meta}


def _row_state(row):
    if row.get('unknown') or row.get('unresolved'):
        return 'not matched'
    here = row.get('wished') if row.get('where') == 'wishlist' else row.get('owned')
    if here:
        return 'same'
    return 'new'


def _row_key(row, db=None):
    """JSON-safe identity key matching add.validate_edits, or None for unmatched items."""
    if row.get('unknown') or row.get('unresolved'):
        return None
    item_id = row.get('item_id')
    from_set = row.get('from_set')
    if item_id is None and not from_set:
        return None
    list_key = None
    if row.get('where') == 'wishlist':
        wanted_id = row.get('bricklink_list_id')
        list_id = row.get('list_id') or 'default'
        if wanted_id:
            if db is not None:
                linked = {l['bricklink_id']: l for l in add.wishlists(db) if l['bricklink_id']}
                list_key = linked[wanted_id]['id'] if wanted_id in linked else 'new-bl:' + wanted_id
            elif row.get('list_id'):
                list_key = list_id
            else:
                list_key = 'new-bl:' + wanted_id
        else:
            list_key = list_id
    if item_id is None:
        return ['from_set', from_set, row.get('kind'), list_key]
    color_id = row.get('color_id') if row.get('kind') == 'part' else None
    return ['wishlist' if row.get('where') == 'wishlist' else 'owned', item_id, color_id, list_key]


def _added_by_import(row, seen):
    key = _row_key(row)
    return key is not None and tuple(key) in seen


def _order_item(row):
    number = row.get('item_no') or ''
    name = row.get('name') or row.get('raw_text') or ''
    condition = orders.CONDITIONS.get(row.get('condition'), row.get('condition') or '')
    return dict(label=number or name, number=number, name=name, quantity=row.get('qty') or '', condition=condition,
                where='order', state='new')


def _tracker_state(state):
    return 'same' if state in ('duplicate', 'imported') else state or 'new'


def _tracker_carries(summary):
    sets = sum(_num(value) for value in (summary.get('copy') or {}).values())
    missing = _num(summary.get('marks'))
    places = sum(_num(value) for value in (summary.get('storages') or {}).values())
    return [dict(key='sets', label='Sets and quantity', count=sets, tickable=False),
            dict(key='missing', label='Missing parts per set', count=missing, tickable=False),
            dict(key='places', label='Storage places', count=places, tickable=False)]


def _inspect_bricklink_xml(data, name):
    text = _decode(data)
    root = _xml_root(text)
    if root.tag not in ('INVENTORY', 'WANTEDLIST'):
        raise ValueError('Choose a BrickLink wanted list or inventory')
    where = add.bricklink_where(root)
    rows = add.file_rows(data, name, 'set', where)
    conditions = sorted({(row.get('condition') or '') for row in rows if (row.get('condition') or '') not in ('', 'any')})
    remarks = sum(1 for row in rows if (row.get('note') or '').strip())
    maximum = sum(1 for row in rows if row.get('max_price') not in (None, ''))
    carries = [dict(key='items', label='Items and wanted quantity', count=len(rows), tickable=False),
               dict(key='condition', label='Condition', count=', '.join(conditions) or 'none in file', tickable=False),
               dict(key='max_price', label='Maximum price', count=maximum or 'none in file', tickable=False),
               dict(key='remarks', label='Remarks', count=remarks or 'none in file', tickable=True)]
    return dict(rows_found=len(rows), columns_read=None, kind='wanted list' if where == 'wishlist' else 'inventory', carries=carries)


def _inspect_order(db, data, name, pasted):
    text = _decode(data)
    lower = name.lower()
    source = 'email' if pasted or not (lower.endswith('.xml') or text.lstrip().startswith('<')) else 'xml'
    rows, header = (orders.parse_xml(text) if source == 'xml' else orders.parse_email(db, text))
    seller = ' · '.join(str(x) for x in (header.get('seller') or header.get('store'), header.get('date_ordered'), header.get('status')) if x)
    carries = [dict(key='seller', label='Seller, date and status', count=seller or 'none in file', tickable=False),
               dict(key='lots', label='Lots, quantity and price', count=len(rows), tickable=False),
               dict(key='currency', label='Currency', count=header.get('currency') or 'none in file', tickable=False),
               dict(key='fees', label='Shipping and fees', count=0, tickable=False)]
    return dict(rows_found=len(rows), columns_read=None, kind='order', carries=carries, order_source=source)


def _rebrickable_kind(header, rows):
    kinds = {row.get('kind') for row in rows if row.get('kind')}
    if kinds == {'set'}:
        return 'sets'
    if kinds and kinds <= {'part', 'minifigure'}:
        return 'minifigures' if kinds == {'minifigure'} else 'parts'
    keys = {_key(column) for column in header}
    if 'set_num' in keys or 'set_number' in keys:
        return 'sets'
    if 'minifig_num' in keys:
        return 'minifigures'
    return 'parts'


def _spares(text):
    count = 0
    for entry in csv.DictReader(io.StringIO(text)):
        entry = {_key(key): value for key, value in entry.items() if key}
        if str(entry.get('is_spare') or '').strip().lower() in ('1', 'true', 'yes', 'y', 'x'):
            count += 1
    return count


def _inspect_rebrickable(data, name):
    text = _decode(data)
    header = _csv_header(text)
    rows = add.file_rows(data, name, 'set', 'owned')
    kind = _rebrickable_kind(header, rows)
    if kind == 'sets':
        carries = [dict(key='sets', label='Sets and quantity', count=len(rows), tickable=True)]
    else:
        carries = [dict(key='parts', label='Parts and colours', count=len(rows), tickable=True),
                   dict(key='quantity', label='Quantity', count=len(rows), tickable=False),
                   dict(key='spares', label='Spare parts', count=_spares(text), tickable=False)]
    return dict(rows_found=len(rows), columns_read=_columns_read(header, _RB_READ), kind=kind, carries=carries)


def _inspect_brickset(data, name):
    text = _decode(data)
    header = _csv_header(text)
    if 'MinifigNumber' in header:
        kind, kind_param, columns = 'minifigures', 'minifigure', _BS_FIG_READ
        owned_label, wanted_label = 'Minifigures owned, with quantity', 'Minifigures wanted'
    elif 'SetID' in header and 'Number' in header:
        kind, kind_param, columns = 'sets', 'set', _BS_SET_READ
        owned_label, wanted_label = 'Sets owned, with quantity', 'Sets wanted'
    else:
        raise ValueError('Choose a Brickset My Sets or minifigure CSV')
    owned = _brickset_rows(data, name, kind_param, 'owned')
    wanted = _brickset_rows(data, name, kind_param, 'wishlist')
    if not owned and not wanted:
        raise ValueError('This Brickset file has no set or minifigure to import')
    notes = sum(1 for row in owned + wanted if row.get('note'))
    carries = [dict(key='sets_owned', label=owned_label, count=len(owned), tickable=True),
               dict(key='sets_wanted', label=wanted_label, count=len(wanted), tickable=True),
               dict(key='notes', label='Notes', count=notes, tickable=True),
               dict(key='rating', label='Rating', count=0, tickable=False)]
    return dict(rows_found=len(owned) + len(wanted), columns_read=_columns_read(header, columns), kind=kind, carries=carries)


def _inspect_bricktracker(db, stored, name):
    _origin_guard('bricktracker', _head(stored), name)
    plan = bricktracker.plan(db, str(stored), name=name)
    summary = plan.get('summary') or {}
    rows = plan.get('rows') or []
    unplaced = plan.get('unplaced') or []
    return dict(rows_found=len(rows) + len(unplaced), columns_read=None, kind='bricktracker',
                carries=_tracker_carries(summary), plan_id=plan.get('id'), plan_summary=summary)


def _inspect_brickwork_zip(db, stored, name):
    data = stored.read_bytes()
    try:
        plan = own_import.plan(db, data, store=False)
    except errors.ValidationFailed as error:
        raise ValueError(str(error)) from None
    manifest = plan['manifest']
    tables = plan['tables']
    manifest_counts = manifest.get('counts') or {}
    present = set(manifest.get('sections') or ())
    section_labels = dict(export_page.COMPLETE_SECTIONS)
    carries = []
    for section in own_export.SECTIONS:
        if section not in present:
            continue
        section_tables = [table for table, sec in own_import.TABLE_SECTION.items() if sec == section]
        count = sum(
            _num(manifest_counts[table]) if manifest_counts.get(table) is not None else len(tables.get(table) or ())
            for table in section_tables
        )
        carries.append(dict(key=section, label=section_labels.get(section, section), count=count, tickable=True))
    rows_found = sum(len(rows) for rows in tables.values())
    return dict(rows_found=rows_found, columns_read=None, kind='brickwork_zip', carries=carries)


def _inspect(db, fmt, stored, name, pasted=False):
    if fmt == 'bricktracker':
        return _inspect_bricktracker(db, stored, name)
    if fmt == 'brickwork_zip':
        return _inspect_brickwork_zip(db, stored, name)
    data = stored.read_bytes()
    _origin_guard(fmt, data, name)
    if fmt == 'bricklink_xml':
        return _inspect_bricklink_xml(data, name)
    if fmt == 'bricklink_orders':
        return _inspect_order(db, data, name, pasted)
    if fmt == 'rebrickable_csv':
        return _inspect_rebrickable(data, name)
    if fmt == 'brickset_csv':
        return _inspect_brickset(data, name)
    raise ValueError('Choose a file format')


def create(db, fmt, name, data=None, text=None, path=None, *, actor=None, via=None, **options):
    _prune(db)
    _check_format(fmt)
    pasted = text is not None and data is None and path is None   # an uploaded file wins when both arrive
    display = (name or '').strip()
    if not display:
        display = 'Order e-mail' if pasted else 'Upload'
    limit = _max_bytes(fmt)
    ident = uuid.uuid4().hex
    work = _work(db, ident)
    work.mkdir(parents=True)
    try:
        _store_upload(work, data, text, path, limit)
        try:
            info = _inspect(db, fmt, work / 'file', display, pasted=pasted)
        except ValueError:
            raise
        except Exception as error:
            raise ValueError(_message(error)) from None
        meta = dict(id=ident, format=fmt, name=display, size=(work / 'file').stat().st_size, created=_clock(),
                    rows_found=info.pop('rows_found'), columns_read=info.pop('columns_read'),
                    kind=info.pop('kind'), carries=info.pop('carries'), stage='file')
        meta.update(info)
        _write_meta(work, meta)
        return meta
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise


def _recover_running(db, work, meta):
    """The process died mid-run. What was confirmed stays undoable, so show it as a partial done."""
    batches = list(meta.get('batches') or [])
    pending = meta.get('pending')
    drop_pending = False
    if pending and pending not in batches:
        try:
            has_receipts = bool(add.receipts(db, pending))
        except Exception:
            has_receipts = True                       # an unreadable list is not proof that nothing was saved
        if has_receipts:
            batches.append(pending)                   # a kill inside a chunk left receipts under `pending`
        else:
            drop_pending = True                       # nothing was saved: no Undo for an empty batch
    new = sum(len(add.receipts(db, batch)) for batch in batches)
    counts = dict(meta.get('counts') if isinstance(meta.get('counts'), dict) else {})
    counts.update(read=0, new=new)
    for key in ('changed', 'same', 'not_matched'):
        counts.setdefault(key, 0)
    recovered = dict(meta)
    recovered.update(stage='done', partial=True, finished=meta.get('finished') or _clock(), batches=batches, counts=counts,
                     summary=meta.get('summary') or ('Stopped early · Undo takes them back.' if batches
                                                     else 'Stopped early · nothing was saved.'),
                     not_imported=_not_imported(meta), undone=bool(meta.get('undone')))
    if drop_pending:
        recovered.pop('pending', None)
    recovered['result'] = dict(_stored_result(recovered))
    if drop_pending:
        recovered['result'].pop('pending', None)
    _write_meta(work, recovered)
    _remove_raw(work)
    return recovered


def load(db, ident):
    _prune(db, ident)
    if not isinstance(ident, str) or not ID.fullmatch(ident):
        raise ValueError('This import is no longer here · choose the file again')
    work = _work(db, ident)
    try:
        try:
            meta = _read_meta(work)
        except (OSError, ValueError, KeyError, TypeError):
            raise OSError from None                  # a missing or unreadable meta, and nothing else, is a stale id
        if not isinstance(meta, dict) or meta.get('id') != ident:
            raise OSError
        if meta.get('stage') != 'done' and not (work / 'file').is_file():
            raise OSError
        if meta.get('stage') == 'running':
            if (work / 'run.lock').exists():
                recover = not _lock_live(work)      # the lock says whether that run is still alive
            else:
                when = _parse_stamp(meta.get('heartbeat') or meta.get('created'))
                recover = when is None or datetime.now(timezone.utc) - when > RUN_STALE   # a meta from an older version
            if recover:
                try:
                    current = _read_meta(work)       # the run may have finished while its lock was judged
                except (OSError, ValueError, KeyError, TypeError):
                    current = None
                if isinstance(current, dict) and current.get('stage') == 'running':
                    try:
                        return _recover_running(db, work, current)
                    except ValueError:
                        raise
                    except Exception as error:
                        raise ValueError(_message(error)) from None   # the page gets a message
                if isinstance(current, dict):
                    meta = current                     # a run that finished and released its lock is done
    except OSError:
        raise ValueError('This import is no longer here · choose the file again') from None
    return meta


def _groups(db, meta, ticks):
    work = _work(db, meta['id'])
    fmt = meta['format']
    name = meta['name']
    data = (work / 'file').read_bytes()
    if fmt == 'bricklink_xml':
        text = _decode(data)
        root = _xml_root(text)
        if root.tag not in ('INVENTORY', 'WANTEDLIST'):
            raise ValueError('Choose a BrickLink wanted list or inventory')
        where = add.bricklink_where(root)
        rows = add.file_rows(data, name, 'set', where)
        _strip_notes(meta, ticks, 'remarks', rows)
        return [(where, rows)] if rows else []
    if fmt == 'rebrickable_csv':
        rows = add.file_rows(data, name, 'set', 'owned')
        sets = [row for row in rows if row.get('kind') == 'set']
        loose = [row for row in rows if row.get('kind') != 'set']
        out = []
        if sets and _ticked(meta, ticks, 'sets'):
            out.append(('owned', sets))
        if loose and _ticked(meta, ticks, 'parts'):
            out.append(('loose', loose))
        return out
    if fmt == 'brickset_csv':
        kind = 'minifigure' if meta.get('kind') == 'minifigures' else 'set'
        where = 'loose' if kind == 'minifigure' else 'owned'
        out = []
        if _ticked(meta, ticks, 'sets_owned'):
            owned = _brickset_rows(data, name, kind, 'owned')
            _strip_notes(meta, ticks, 'notes', owned)
            if owned:
                out.append((where, owned))
        if _ticked(meta, ticks, 'sets_wanted'):
            wanted = _brickset_rows(data, name, kind, 'wishlist')
            _strip_notes(meta, ticks, 'notes', wanted)
            if wanted:
                out.append(('wishlist', wanted))
        return out
    return []


def _resolve_all(db, groups):
    items, unresolved, read = [], [], 0
    for where, rows in groups:
        read += len(rows)
        for start in range(0, len(rows), MAX_REVIEW):
            resolution = add.resolve(db, rows[start:start + MAX_REVIEW], where)
            for row in resolution['items']:
                row = dict(row)
                row['where'] = row.get('where') or where
                row['state'] = _row_state(row)
                items.append(row)
            unresolved.extend(resolution['unresolved'])
    return items, unresolved, read


def _preview_add(db, meta, ticks, options):
    items, unresolved, read = _resolve_all(db, _groups(db, meta, ticks))
    counts = dict(read=read, new=sum(1 for row in items if row['state'] == 'new'), changed=0,
                  same=sum(1 for row in items if row['state'] == 'same'),
                  not_matched=sum(1 for row in items if row['state'] == 'not matched') + len(unresolved))
    notes = [f"{row.get('number') or '?'} · {row.get('reason')}" for row in unresolved]
    notes += [f"{row.get('number') or '?'} is not in the catalogue" for row in items if row.get('unknown')]
    if len(items) > SHOWN:
        notes.append(f'and {len(items) - SHOWN} more')
    table = [dict(label=row.get('label') or row.get('number') or '', number=row.get('number') or '',
                  name=row.get('name') or '', quantity=row.get('quantity') or '', condition=row.get('condition') or '',
                  where=row.get('where') or '', state=row.get('state')) for row in items[:SHOWN]]
    lots = _lots(db) if meta['format'] == 'rebrickable_csv' and meta.get('kind') != 'sets' else []
    return dict(items=table, counts=counts, notes=notes, lots=lots)


def _order_source(meta, text):
    source = meta.get('order_source')
    if source:
        return source
    lower = meta.get('name', '').lower()
    return 'xml' if lower.endswith('.xml') or text.lstrip().startswith('<') else 'email'


def _order_parse(db, meta):
    text = _decode((_work(db, meta['id']) / 'file').read_bytes())
    source = _order_source(meta, text)
    return orders.parse_xml(text) if source == 'xml' else orders.parse_email(db, text)


def _preview_order(db, meta):
    rows, _header = _order_parse(db, meta)
    items = [_order_item(row) for row in rows]
    counts = dict(read=len(items), new=len(items), changed=0, same=0, not_matched=0)
    notes = [f'and {len(items) - SHOWN} more'] if len(items) > SHOWN else []
    return dict(items=items[:SHOWN], counts=counts, notes=notes)


def _preview_tracker(db, meta):
    _plan_work, plan = bricktracker.load_plan(db, meta['plan_id'])
    rows = plan.get('rows') or []
    unplaced = plan.get('unplaced') or []
    items = [dict(label=row.get('label') or row.get('number') or '', number=row.get('number') or '',
                  name=row.get('label') or '', quantity=row.get('quantity') or '', condition='',
                  where=row.get('kind') or '', state=_tracker_state(row.get('state'))) for row in rows]
    counts = dict(read=len(rows), new=sum(1 for row in rows if _tracker_state(row.get('state')) == 'new'), changed=0,
                  same=sum(1 for row in rows if _tracker_state(row.get('state')) == 'same'),
                  not_matched=_num((plan.get('summary') or {}).get('unplaced')) or len(unplaced))
    notes = [f"{row.get('number') or '?'} · {row.get('reason') or 'Not matched'}" for row in unplaced]
    if len(items) > SHOWN:
        notes.append(f'and {len(items) - SHOWN} more')
    return dict(items=items[:SHOWN], counts=counts, notes=notes)


def _brickwork_sections(meta, ticks):
    carries = [carry['key'] for carry in (meta.get('carries') or []) if carry.get('key')]
    if ticks is None:
        return carries
    if isinstance(ticks, dict):
        return [key for key in carries if ticks.get(key)]
    tick_set = set(ticks)
    selected = [key for key in carries if key in tick_set]
    extra = [key for key in ticks if key not in carries]
    return selected + extra


def _plan_brickwork_zip(db, meta, ticks):
    sections = _brickwork_sections(meta, ticks)
    if not sections:
        raise ValueError('Tick at least one section')
    work = _work(db, meta['id'])
    data = (work / 'file').read_bytes()
    try:
        plan = own_import.plan(db, data, sections=sections, store=True)
    except errors.ValidationFailed as error:
        raise ValueError(str(error)) from None
    try:
        fresh = _read_meta(work)
    except (OSError, ValueError, KeyError, TypeError):
        fresh = None
    if isinstance(fresh, dict) and fresh.get('stage') in ('running', 'done'):
        return plan
    target = fresh if isinstance(fresh, dict) else dict(meta)
    target['plan_id'] = plan['id']
    target['plan_sections'] = sections
    _write_meta(work, target)
    meta['plan_id'] = plan['id']
    meta['plan_sections'] = sections
    return plan


def _preview_brickwork_zip(db, meta, ticks):
    plan = _plan_brickwork_zip(db, meta, ticks)
    plan_counts = plan['counts']
    read = sum(len(rows) for rows in plan['tables'].values())
    new = sum(c['new'] for c in plan_counts.values())
    changed = sum(c['difference'] for c in plan_counts.values())
    same = sum(c['here'] for c in plan_counts.values())
    not_matched = sum(c['unresolved'] for c in plan_counts.values())
    counts = dict(read=read, new=new, changed=changed, same=same, not_matched=not_matched)
    items = []
    for entry in own_import.new_rows(db, plan['tables'], plan['sections']):
        if len(items) >= SHOWN:
            break
        table = entry['table']
        label = own_import.row_name(entry['row'])
        items.append(dict(
            label=label, number='', quantity='', condition='',
            where=_OWN_TABLES.get(table, table), name=label, state='new',
        ))
    for table, rows in plan['rows'].items():
        if len(items) >= SHOWN:
            break
        where = _OWN_TABLES.get(table, table)
        for row in rows:
            if len(items) >= SHOWN:
                break
            label = own_import.row_name(row)
            items.append(dict(
                label=label, number='', quantity='', condition='', where=where, name=label,
                state=_OWN_STATES.get(row.get('status'), row.get('status') or 'same'),
            ))
    total = new + changed + same + not_matched
    notes = [f'and {total - len(items)} more'] if total > len(items) else []
    return dict(items=items, counts=counts, notes=notes)


def preview(db, ident, ticks=None, options=None):
    _prune(db, ident)
    meta = load(db, ident)
    options = options or {}
    try:
        if meta['format'] == 'bricklink_orders':
            return _preview_order(db, meta)
        if meta['format'] == 'bricktracker':
            return _preview_tracker(db, meta)
        if meta['format'] == 'brickwork_zip':
            return _preview_brickwork_zip(db, meta, ticks)
        return _preview_add(db, meta, ticks, options)
    except ValueError:
        raise
    except Exception as error:
        raise ValueError(_message(error)) from None


def _partial_run(work, meta, batches, read, new, same, not_matched):
    """A chunk failed: save what was confirmed so far as a done import that Undo can take back."""
    partial = dict(meta)
    partial.update(stage='done', partial=True, finished=_clock(), batches=list(batches),
                   counts=dict(read=read, new=new, changed=0, same=same, not_matched=not_matched),
                   summary=f'Stopped after {new} rows were saved · Undo takes them back.',
                   not_imported=_not_imported(meta), undone=False)
    partial['result'] = _stored_result(partial)
    _write_meta(work, partial)
    _remove_raw(work)


def _run_add(db, meta, ticks, options):
    batches, read, new, same, not_matched = [], 0, 0, 0, 0
    work = _work(db, meta['id'])
    groups = _groups(db, meta, ticks)
    origin = FORMATS[meta['format']].get('origin')
    lot_id = None
    if meta['format'] == 'rebrickable_csv' and isinstance(options, dict):
        value = options.get('lot_id')
        if value not in (None, ''):
            lot_id = str(value)
    running = dict(meta)
    running['stage'] = 'running'
    running['batches'] = batches
    running['pending'] = None
    running['added_keys'] = list(meta.get('added_keys') or [])
    running['heartbeat'] = _clock()
    _write_meta(work, running)                        # before the first chunk: a kill now is recoverable
    with audit_origin('app'):
        for where, rows in groups:
            read += len(rows)
            for start in range(0, len(rows), MAX_REVIEW):
                batch = uuid.uuid4().hex
                chunk_new = chunk_same = chunk_not_matched = 0
                try:
                    resolution = add.resolve(db, rows[start:start + MAX_REVIEW], where)
                    proposal = [dict(row) for row in resolution['items']]
                    seen = {tuple(item) for item in running.get('added_keys') or ()}
                    chunk_keys = []
                    for row in proposal:
                        state = _row_state(row)
                        key = _row_key(row)
                        if _added_by_import(row, seen):
                            state = 'new'
                            row['decision'] = 'another'
                        elif state == 'new':
                            row['decision'] = 'another' if (row.get('owned') or row.get('wished')) else ''
                            if key is not None:
                                seen.add(tuple(key))
                                chunk_keys.append(key)
                        else:
                            row['decision'] = 'skip'
                        if state == 'new':
                            chunk_new += 1
                        elif state == 'same':
                            chunk_same += 1
                        else:
                            chunk_not_matched += 1
                        if lot_id is not None and row.get('where') == 'loose':
                            row['lot_id'] = lot_id
                    chunk_not_matched += len(resolution['unresolved'])
                    edits = [dict(row) for row in proposal]
                    running['pending'] = batch
                    running['heartbeat'] = _clock()
                    _write_meta(work, running)        # a kill before or inside confirm finds the batch's receipts
                    checked = add.validate_edits(db, proposal, edits, batch=batch)
                    confirmed = add.confirm(db, checked, batch=batch, origin=origin)
                    if confirmed:
                        if batch not in batches:
                            batches.append(batch)
                        for receipt in confirmed:
                            created_id = receipt.get('created_item')
                            wish_list_id = ((receipt.get('wish') or {}).get('after') or {}).get('wishlist_id')
                            idx = receipt.get('index')
                            if isinstance(idx, int) and 0 <= idx < len(checked) and (
                                created_id is not None or (wish_list_id is not None and wish_list_id != checked[idx].get('list_id'))
                            ):
                                updated = dict(checked[idx])
                                if created_id is not None:
                                    updated['item_id'] = created_id
                                if wish_list_id is not None:
                                    updated['list_id'] = wish_list_id
                                created_key = _row_key(updated, db=db)
                                if created_key is not None and created_key not in chunk_keys:
                                    chunk_keys.append(created_key)
                    new += chunk_new
                    same += chunk_same
                    not_matched += chunk_not_matched
                    if chunk_keys:
                        running['added_keys'] = list(running.get('added_keys') or []) + chunk_keys
                    running['batches'] = batches
                    running['pending'] = None
                    running['heartbeat'] = _clock()
                    _write_meta(work, running)        # inside the try: a failing write still ends as a partial done
                except Exception as error:
                    saved = None
                    receipts_failed = False
                    try:
                        saved = add.receipts(db, batch)
                    except Exception:
                        receipts_failed = True
                    already = batch in batches
                    if saved and not already:         # rows a half-finished chunk wrote stay undoable too
                        batches.append(batch)
                        new += len(saved)
                    if receipts_failed:               # an unreadable receipt list is not proof that nothing was saved
                        partial = dict(meta)
                        partial.update(stage='done', partial=True, finished=_clock(), batches=list(batches), pending=batch,
                                       counts=dict(read=read, new=new, changed=0, same=same, not_matched=not_matched),
                                       summary='Stopped early · some rows may be saved; open the import again to see them.',
                                       not_imported=_not_imported(meta), undone=False)
                        partial['result'] = _stored_result(partial)
                        partial['result']['pending'] = batch   # even with no recorded batch, Undo can find the receipts
                        _write_meta(work, partial)
                        _remove_raw(work)
                    elif not batches:                 # the receipts read was empty and nothing was saved: leave the import as it was
                        back = dict(meta)
                        back['stage'] = 'preview'     # the step this run was launched from
                        _write_meta(work, back)
                    else:
                        _partial_run(work, meta, batches, read, new, same, not_matched)
                    if isinstance(error, ValueError):
                        raise
                    raise ValueError(_message(error)) from None
    if read == 0:
        summary = 'Nothing was imported · there were no rows to import.'
    elif new:
        summary = f'Imported {new} new {"row" if new == 1 else "rows"} · {same} already here and {not_matched} not matched.'
    else:
        summary = f'Nothing new was imported · {same} already here and {not_matched} not matched.'
    return dict(stage='done', finished=_clock(), counts=dict(read=read, new=new, changed=0, same=same, not_matched=not_matched),
                batches=batches, summary=summary, not_imported=_not_imported(meta), undone=False)


def _run_order(db, meta):
    text = _decode((_work(db, meta['id']) / 'file').read_bytes())
    rows, _header = _order_parse(db, meta)
    source = _order_source(meta, text)
    with audit_origin('app'):
        result = orders.import_document(db, source, text, label=meta['name'])
    if result.get('duplicate'):
        counts = dict(read=len(rows), new=0, changed=0, same=len(rows), not_matched=0)
        return dict(stage='done', finished=_clock(), counts=counts, event_id=None, order_id=result.get('order_id'),
                    document_id=result.get('document_id'), duplicate=True,
                    summary='This order was already imported · nothing was written.',
                    not_imported=_not_imported(meta), undone=False)
    counts = dict(read=len(rows), new=result.get('placed', 0), changed=0, same=0, not_matched=result.get('unplaced', 0))
    summary = f"Saved order {result.get('order_id')} as a draft · {result.get('placed', 0)} lines placed and {result.get('unplaced', 0)} to match."
    return dict(stage='done', finished=_clock(), counts=counts, event_id=result.get('event_id'),
                order_id=result.get('order_id'), document_id=result.get('document_id'), duplicate=False,
                summary=summary, not_imported=_not_imported(meta), undone=False)


def _run_tracker(db, meta):
    _plan_work, plan = bricktracker.load_plan(db, meta['plan_id'])
    rows = plan.get('rows') or []
    decisions = {row['key']: ('skip' if row.get('locked') or row.get('action') == 'skip' else 'add') for row in rows}
    with audit_origin('app'):
        result = bricktracker.apply(db, meta['plan_id'], decisions)
    applied = result.get('counts') or {}
    new = sum(_num(applied.get(key)) for key in ('copies', 'stock_lines', 'lots', 'wishes'))
    summary_plan = plan.get('summary') or {}
    same = sum(1 for row in rows if row.get('state') in ('duplicate', 'imported') or row.get('locked'))
    not_matched = _num(summary_plan.get('unplaced')) or len(plan.get('unplaced') or [])
    counts = dict(read=len(rows), new=new, changed=0, same=same, not_matched=not_matched)
    if result.get('already_applied'):
        summary = 'This BrickTracker import was already applied · nothing was written.'
    else:
        summary = f'Imported {new} rows from BrickTracker · {not_matched} not matched.'
    return dict(stage='done', finished=_clock(), counts=counts, event_id=result.get('event_id'), plan_id=meta['plan_id'],
                duplicate=bool(result.get('already_applied')), summary=summary, not_imported=[], undone=False)


def _format_summary_names(names, total):
    shown = [str(name) for name in names[:3] if name]
    if not shown:
        return ''
    rest = max(total - len(shown), 0)
    joined = ', '.join(shown)
    return f'{joined} and {rest} more' if rest else joined


def _brickwork_zip_names(db, plan):
    """Names from the fresh plan, before apply writes the new rows into the target."""
    new_names = [
        own_import.row_name(entry['row'])
        for entry in own_import.new_rows(db, plan['tables'], plan['sections'])
    ]
    diff_names = [
        own_import.row_name(entry)
        for rows in plan['rows'].values()
        for entry in rows
        if entry.get('status') == 'difference'
    ]
    unresolved_entries = [
        entry
        for rows in plan['rows'].values()
        for entry in rows
        if entry.get('status') == 'unresolved'
    ]
    not_matched = sum(_num(c.get('unresolved')) for c in plan['counts'].values())
    unresolved_lines = [
        f"{own_import.row_name(entry)} · {entry.get('reason') or 'Not matched'}"
        for entry in unresolved_entries[:10]
    ]
    if unresolved_lines and not_matched > len(unresolved_lines):
        unresolved_lines.append(f'and {not_matched - len(unresolved_lines)} more')
    return dict(new=new_names, diff=diff_names, unresolved=unresolved_lines)


def _brickwork_zip_summary(plan, applied, names):
    plan_counts = plan['counts']
    read = sum(len(rows) for rows in plan['tables'].values())
    planned_new = sum(_num(c.get('new')) for c in plan_counts.values())
    planned_changed = sum(_num(c.get('difference')) for c in plan_counts.values())
    planned_not_matched = sum(_num(c.get('unresolved')) for c in plan_counts.values())
    new = sum(_num(applied.get(key)) for key in _OWN_APPLIED_ROW_KEYS)
    changed = _num(applied.get('differences'))
    same = _num(applied.get('skipped'))
    not_matched = _num(applied.get('unresolved'))
    lines_unmatched = _num(applied.get('lines_unmatched'))
    prefix = f"{read} {'row' if read == 1 else 'rows'} read"
    clauses = []
    if new:
        names_text = _format_summary_names(names['new'], new) if new == planned_new == len(names['new']) else ''
        clauses.append(f'{new} added ({names_text})' if names_text else f'{new} added')
    if changed:
        names_text = _format_summary_names(names['diff'], changed) if changed == planned_changed else ''   # plan['rows'] is capped at own_import.ROW_CAP, so no length check here
        clause = (
            f'{changed} {"differs" if changed == 1 else "differ"} from Brick Work '
            f'and {"was kept as it is" if changed == 1 else "were kept as they are"}'
        )
        if names_text:
            clause += f' ({names_text})'
        clauses.append(clause)
    if same:
        clauses.append(f'{same} same and skipped')
    if not_matched:
        clauses.append(f'{not_matched} not matched and skipped')
    if lines_unmatched:
        clauses.append(
            f"{lines_unmatched} missing-part {'mark' if lines_unmatched == 1 else 'marks'} not matched"
        )
    summary = f"{prefix}: {'. '.join(clauses)}." if clauses else f'{prefix}: nothing was added.'
    unresolved_lines = names['unresolved'] if not_matched == planned_not_matched else []
    return summary, unresolved_lines


def _brickwork_not_changed(applied):
    not_changed = ['Keys are not included: re-enter your keys on each site page.']
    if _num((applied or {}).get('copies')) > 0:
        not_changed.append('Catalogue data is fetched again for the added sets.')
    return not_changed


def _run_brickwork_zip(db, meta, ticks):
    plan_id = meta.get('plan_id')
    if plan_id:
        record = plans.applied(db, 'import', plan_id)
        if record:
            stored_counts = record['counts']
            return dict(
                stage='done', finished=_clock(), counts=stored_counts, applied=stored_counts,
                event_id=record['event_id'], plan_id=plan_id, duplicate=True,
                summary='This import already ran · nothing more was written. Choose the file again to bring in other sections.',
                not_imported=[], not_changed=_brickwork_not_changed(stored_counts),
                unresolved_lines=[], undone=False,
            )
    plan = _plan_brickwork_zip(db, meta, ticks)            # always a fresh plan: the summary must match what apply writes now
    plan_id = plan['id']
    names = _brickwork_zip_names(db, plan)                 # names only exist on the plan, before apply writes
    with audit_origin('app'):
        result = own_import.apply(db, plan_id, via='app')
    applied = result.get('counts') or {}
    summary, unresolved_lines = _brickwork_zip_summary(plan, applied, names)
    read = sum(len(rows) for rows in plan['tables'].values())
    new = sum(_num(applied.get(key)) for key in _OWN_APPLIED_ROW_KEYS)
    changed = _num(applied.get('differences'))
    same = _num(applied.get('skipped'))
    not_matched = _num(applied.get('unresolved'))
    counts = dict(read=read, new=new, changed=changed, same=same, not_matched=not_matched)
    duplicate = bool(result.get('already_applied'))
    if duplicate:
        summary = 'This export was already imported · nothing was written.'
        unresolved_lines = []
    not_changed = _brickwork_not_changed(applied)
    return dict(
        stage='done', finished=_clock(), counts=counts, applied=applied,
        event_id=result.get('event_id'), plan_id=plan_id, duplicate=duplicate,
        summary=summary, not_imported=[], not_changed=not_changed,
        unresolved_lines=unresolved_lines, undone=False,
    )


def run(db, ident, ticks=None, options=None):
    if not isinstance(ident, str) or not ID.fullmatch(ident):
        raise ValueError('This import is no longer here · choose the file again')
    work = _work(db, ident)
    if not work.is_dir():
        raise ValueError('This import is no longer here · choose the file again')
    stamp = _claim_run(work)                          # claim before any parsing or writing of meta
    try:
        _prune(db, ident)
        try:
            claimed = _read_meta(work)
        except (OSError, ValueError, KeyError, TypeError):
            raise ValueError('This import is no longer here · choose the file again') from None
        if not isinstance(claimed, dict):
            raise ValueError('This import is no longer here · choose the file again')
        if claimed.get('stage') == 'done':
            return _stored_result(claimed)            # a run that already finished is answered from its record
        if claimed.get('stage') == 'running':
            raise _still_running()                    # the stage changed between the web check and the claim
        meta = load(db, ident)                        # our fresh lock stops load from recovering a running meta
        options = options or {}
        try:
            if meta['format'] == 'bricklink_orders':
                result = _run_order(db, meta)
            elif meta['format'] == 'bricktracker':
                result = _run_tracker(db, meta)
            elif meta['format'] == 'brickwork_zip':
                result = _run_brickwork_zip(db, meta, ticks)
            else:
                result = _run_add(db, meta, ticks, options)
        except ValueError:
            raise
        except Exception as error:
            raise ValueError(_message(error)) from None
        result.setdefault('undone', False)
        result['stage'] = 'done'
        meta.update(result)
        meta['result'] = result
        _write_meta(work, meta)
        _remove_raw(work)                             # the upload is spent; meta.json keeps the result and Undo
        return result
    finally:
        try:
            try:
                final = _read_meta(work)
            except (OSError, ValueError, KeyError, TypeError):
                final = None
            if isinstance(final, dict) and final.get('stage') == 'running':
                try:
                    _recover_running(db, work, final)  # an interrupted run must not leave running without a lock
                except Exception:
                    logger.exception('Could not recover interrupted import %s', ident)
        finally:
            _release_run(work, stamp)


def undo(db, ident):
    _prune(db, ident)
    meta = load(db, ident)
    if meta.get('stage') != 'done':
        raise ValueError('There is nothing to undo yet')
    if meta.get('undone'):
        raise ValueError('This import is already undone')
    result = _stored_result(meta)
    try:
        with audit_origin('app'):
            if meta['format'] == 'bricklink_orders':
                event_id = result.get('event_id')
                if not event_id:
                    raise ValueError('This import has nothing to undo')
                orders.undo(db, event_id)
            elif meta['format'] == 'bricktracker':
                event_id = result.get('event_id')
                if not event_id:
                    raise ValueError('This import has nothing to undo')
                bricktracker.undo(db, event_id)
            elif meta['format'] == 'brickwork_zip':
                event_id = result.get('event_id')
                if not event_id:
                    raise ValueError('This import has nothing to undo')
                own_import.undo(db, event_id)
            else:
                batches = list(result.get('batches') or [])
                pending = meta.get('pending') or result.get('pending')
                if pending and pending not in batches:
                    try:
                        has_receipts = bool(add.receipts(db, pending))
                    except Exception:
                        has_receipts = True           # the read may still be broken; add.undo checks the receipts itself
                    if has_receipts:
                        batches.append(pending)       # a failed receipts read left this batch pending on a done meta
                if not batches:
                    raise ValueError('This import has nothing to undo')
                with transaction(db):
                    for batch in reversed(batches):
                        add.undo(db, batch)
    except ValueError:
        raise
    except Exception as error:
        raise ValueError(_message(error)) from None
    stamp = _clock()
    meta['undone'] = True
    meta['undone_at'] = stamp
    if isinstance(meta.get('result'), dict):
        meta['result']['undone'] = True
        meta['result']['undone_at'] = stamp
    _write_meta(_work(db, ident), meta)
    return meta
