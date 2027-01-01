"""Own 3D models (#1554): the writer of the `set_model` rows with origin 'own', made from the user's own files.

The files live under `<media root>/data/models/own/`, named by the sha256 of the upload. Nothing here ever deletes a file or a row:
a removed model keeps both and has `removed_at` set. A model whose link is on Back of the Box Builds keeps its builder and link (#1974)."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import unicodedata
import urllib.parse
import uuid

from ..store4 import custom_items
from . import errors, io_file, items, model_parts, models3d
from .omr_source import SITE_HOST
from .sources.base import AUDIT_ACTOR, AUDIT_EXPLICIT, AUDIT_ORIGIN
from .transaction import transaction

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_TEXT = 120
MAX_FILE_NAME = 255
MAX_LINK = 2000
ENDINGS = ('.ldr', '.mpd', '.io')
FOLDER = 'data/models/own'
# The columns this module changes. Undo compares and puts back these, so a conversion of the file in between does not block it.
_EDITABLE = ('title', 'author', 'licence', 'link', 'file_name', 'removed_at')
_STEPS = ('add', 'change', 'remove', 'restore')      # the events of a model, all with an Undo
_KEPT = ('item_id', 'origin', 'omr_file') + _EDITABLE

NOT_A_MODEL = 'This is not a model file. Choose an .ldr, .mpd or .io file.'
TOO_LARGE = 'This file is larger than 5 MB. Choose a smaller one.'
NO_PARTS = 'No parts were found in this file. Nothing was added.'
BAD_LINK = 'The link must be a web address (http or https) of up to 2000 characters.'
CHANGED = 'This model has changed since. Undo the later change first.'
GONE = 'This model is no longer on this set, so this cannot be undone.'
FIXED_CREDIT = 'The builder and the link of this model stay: it comes from Back of the Box Builds.'


class SameFile(ValueError):
    """The file is a live model of the set already; `title` is that model's name."""

    def __init__(self, title):
        super().__init__(f'This file is already on this set as "{title}". Nothing was added.')
        self.title = title


def _has_fixed_credit(row):
    """Gives True when the stored row's link is on Back of the Box Builds: its builder and link stay."""
    try:
        return urllib.parse.urlsplit(row['link'] or '').hostname == SITE_HOST
    except ValueError:
        return False


def _file_name(value):
    """Gives `(file name, ending)`: the last part of the given name without control characters, at most 255 characters. A name
    that is not a model file's is a ValueError."""
    last = str(value or '').replace('\\', '/').rsplit('/', 1)[-1]
    last = ''.join(ch for ch in last if unicodedata.category(ch) not in ('Cc', 'Cs'))
    ending = next((e for e in ENDINGS if last.lower().endswith(e)), None)
    if ending is None:
        raise ValueError(NOT_A_MODEL)
    if len(last) > MAX_FILE_NAME:
        last = last[:MAX_FILE_NAME - len(ending)] + last[-len(ending):]
    return last, ending


def _stem(file_name):
    """Gives the title made from a file name: the name without its ending, at most 120 characters, 'model' when nothing is left."""
    stem = file_name[:file_name.rfind('.')].strip()[:MAX_TEXT].strip()
    return stem if stem.strip('.') else 'model'


def _limited(value, what):
    """Gives the typed `value` without outer blanks, or None when it is empty. More than 120 characters is a ValueError, never cut."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f'The {what} must be text.')
    value = value.strip()
    if len(value) > MAX_TEXT:
        raise ValueError('Enter a name of up to 120 characters.' if what == 'name' else 'Enter up to 120 characters.')
    return value or None


def _from_file(value):
    """Gives a text the model file says of itself, cut to 120 characters, or None when it says nothing."""
    return (value or '').strip()[:MAX_TEXT].strip() or None


def _link(value):
    """Gives the link to store, or None when it is empty. Anything but a plain http or https address is a ValueError. It is never fetched."""
    if value is None or value == '':
        return None
    if (not isinstance(value, str) or len(value) > MAX_LINK
            or any(ch.isspace() or unicodedata.category(ch) in ('Cc', 'Cs') for ch in value)):
        raise ValueError(BAD_LINK)
    try:
        parts = urllib.parse.urlsplit(value)
        host = parts.hostname
        parts.port      # a port that is no number raises here
    except ValueError:
        raise ValueError(BAD_LINK) from None
    if parts.scheme not in ('http', 'https') or not host or '@' in parts.netloc:
        raise ValueError(BAD_LINK)
    return value


def _require_set(db, item_id):
    """Gives nothing for a live set, of the collection or only of the catalogue; a removed custom set is a Conflict, any other item NotFound."""
    row = db.execute('SELECT kind, merged_into FROM main.item WHERE id=?', (item_id,)).fetchone()
    if row is None and items.has_catalogue(db):
        row = db.execute('SELECT kind, NULL AS merged_into FROM catalogue.item WHERE id=? AND retired_at IS NULL', (item_id,)).fetchone()
    if row is None or row['kind'] != 'set' or row['merged_into'] is not None:
        raise errors.NotFound()
    if custom_items.taken_back(db, item_id):
        raise errors.Conflict(custom_items.REFUSED['removed'])


def _same_file(db, item_id, key):
    """Gives the set's row for this file (live or removed) or None. A live one is a refusal, `SameFile`."""
    row = db.execute('SELECT id, title, removed_at FROM main.set_model WHERE item_id=? AND omr_file=?', (item_id, key)).fetchone()
    if row is not None and row['removed_at'] is None:
        raise SameFile(row['title'])
    return row


def _own_row(db, item_id, model_id):
    """Gives the row's `removed_at` (the value, read as `['removed_at']`) for an own model of this set. Any other id is NotFound."""
    row = db.execute("SELECT removed_at FROM main.set_model WHERE id=? AND item_id=? AND origin='own'", (model_id, item_id)).fetchone()
    if row is None:
        raise errors.NotFound()
    return row


def _store(folder, name, data):
    """Gives nothing; writes `data` as `folder/name` through a temporary file unless that file is there already. One whose content
    differs is damaged, because the name is a checksum: it is written again."""
    target = folder / name
    if target.is_file() and target.read_bytes() == data:
        return
    partial = folder / f'{name}.{uuid.uuid4().hex}.part'
    with partial.open('wb') as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())      # on the disk before the row says it is there
    os.replace(partial, target)


@contextmanager
def _audit_as(via, actor):
    """Gives a block in which events are written with this `via` and `actor`."""
    tokens = [(var, var.set(value)) for var, value in ((AUDIT_ORIGIN, via), (AUDIT_ACTOR, actor), (AUDIT_EXPLICIT, True))]
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def _write_receipt(db, model_id, before, field, via, actor):
    """Gives the id of the event whose receipt holds the model's row `before` and as it is now."""
    from .collection import receipt, snapshot
    with _audit_as(via, actor):
        return receipt(db, [('set_model', before, snapshot(db, 'set_model', [model_id]))], field, entity=f'set_model:{model_id}')


def _update(db, model_id, values):
    """Gives nothing; sets the given columns (names from this module only) of one row."""
    columns = ', '.join(f'{name}=?' for name in values)
    db.execute(f'UPDATE main.set_model SET {columns} WHERE id=?', (*values.values(), model_id))


def _queue_conversion(db, model_id, via, actor, states=('pending',)):
    """Gives nothing; queues the conversion of a row in one of `states` in the caller's transaction, unless a job for it is live already."""
    from . import model_convert
    if models3d.stored_row(db, model_id)['state'] in states:
        model_convert.queue(db, model_id, via=via, actor=actor)


def add(db, root, item_id, content, file_name, *, name=None, builder=None, licence=None, link=None, via, actor):
    """Gives `(model_id, event_id)` after putting the uploaded model file `content` on the set `item_id`.

    A field left None is taken from the file, a field given as '' means none (the title then comes from the file name). A file
    that was removed from this set comes back in its old row with the details given now. A set that is not live is NotFound; a
    refused file or field is a ValueError, and then nothing is written. A missing parts library is `errors.PartsLibraryMissing`."""
    prepared = prepare(db, root, item_id, content, file_name, name=name, builder=builder, licence=licence, link=link)
    return record(db, prepared, via=via, actor=actor)


def _read(db, item_id, content, file_name):
    """Gives `(file name, ending, stored ending, model text, parsed)` after the checks of the set and the file and after reading it."""
    _require_set(db, item_id)
    file_name, ending = _file_name(file_name)
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError(TOO_LARGE)
    if ending == '.io':
        text = io_file.model_text(content)
        stored_ending = '.ldr'
    else:
        try:
            text = content.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise ValueError('Model file must be valid UTF-8 text') from None
        stored_ending = ending
    parsed = model_parts.read(db, text, 'model' + stored_ending)
    if not parsed['lines']:
        raise ValueError(NO_PARTS)
    return file_name, ending, stored_ending, text, parsed


def inspect(db, item_id, content, file_name):
    """Gives what the file holds and the name it would be saved under, after the same checks as `add`. It stores and writes nothing."""
    file_name, _ending, _stored_ending, _text, parsed = _read(db, item_id, content, file_name)
    _same_file(db, item_id, 'own/' + hashlib.sha256(content).hexdigest())
    return dict(
        name=_from_file(parsed['name']) or _stem(file_name),
        builder=_from_file(parsed['builder']),
        licence=_from_file(parsed['licence']),
        pieces=parsed['pieces']['total'],
        matched=parsed['pieces']['matched'],
        steps=parsed['steps'],
    )


def prepare(db, root, item_id, content, file_name, *, name=None, builder=None, licence=None, link=None):
    """Gives what `record` needs, after every check of `add` and after the file is stored. It writes nothing to the database.

    Reading a model can take many seconds, so call this outside a transaction: inside one, every other write waits for it."""
    file_name, ending, stored_ending, text, parsed = _read(db, item_id, content, file_name)
    link = _link(link)
    typed_name = _limited(name, 'name')
    typed_builder = _limited(builder, 'builder')
    typed_licence = _limited(licence, 'licence')
    digest = hashlib.sha256(content).hexdigest()
    key = 'own/' + digest
    _same_file(db, item_id, key)

    values = dict(
        title=typed_name or (_from_file(parsed['name']) if name is None else None) or _stem(file_name),
        author=_from_file(parsed['builder']) if builder is None else typed_builder,
        licence=_from_file(parsed['licence']) if licence is None else typed_licence,
        link=link,
        file_name=file_name,
    )
    source_path = f'{FOLDER}/{digest}{stored_ending}'
    folder = Path(root) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    if ending == '.io':
        _store(folder, digest + '.io', content)
        _store(folder, digest + stored_ending, text.encode('utf-8'))
    else:
        _store(folder, digest + stored_ending, content)
    return dict(item_id=item_id, key=key, source_path=source_path, values=values)


def record(db, prepared, *, via, actor):
    """Gives `(model_id, event_id)` after writing the row of a `prepare`d file, its receipt and the job that converts it in one transaction.

    A removed row with the fixed credit keeps its builder and link, unless `site_builds` prepared the file (`site_build`):
    then it takes the list's credit of the page that is loaded."""
    from .collection import snapshot

    item_id, key, values = prepared['item_id'], prepared['key'], prepared['values']
    with transaction(db):
        _require_set(db, item_id)                  # both checks again: another write may have come in between
        items.ensure(db, item_id)                  # a set known only to the catalogue gets its row in the collection
        existing = _same_file(db, item_id, key)
        if existing is not None:
            model_id = existing['id']
            before = snapshot(db, 'set_model', [model_id])
            if _has_fixed_credit(before[0]) and not prepared.get('site_build'):
                values = {column: value for column, value in values.items() if column not in ('author', 'link')}
            _update(db, model_id, dict(values, removed_at=None))
            if before[0]['state'] == 'failed':
                _update(db, model_id, {'state': 'pending'})
        else:
            before = []
            position = db.execute('SELECT coalesce(max(position)+1, 0) FROM main.set_model WHERE item_id=?', (item_id,)).fetchone()[0]
            row = dict(values, item_id=item_id, position=position, omr_file=key, origin='own', flags=json.dumps(['alternate']),
                       state='pending', source_path=prepared['source_path'], fetched_at=models3d._now_iso())
            marks = ', '.join('?' for _ in row)
            model_id = db.execute(f'INSERT INTO main.set_model({", ".join(row)}) VALUES({marks})', tuple(row.values())).lastrowid
        event_id = _write_receipt(db, model_id, before, 'add', via, actor)
        # Adding a removed model's file again converts it again, also a ready one: its 3D files may be missing or damaged.
        # Until then a ready one shows the files it has, and keeps them when the conversion fails.
        _queue_conversion(db, model_id, via, actor, states=('pending', 'ready'))
    return model_id, event_id


def change(db, item_id, model_id, *, name=None, builder=None, licence=None, link=None, via, actor):
    """Gives the event id of a change to a live own model's name, builder, licence or link, or None when nothing differs.

    Only the fields given (not None) change; '' clears builder, licence or link, and '' as the name takes the file name again.
    A model that is not a live own one of this set is NotFound. Another builder or link on a model with the fixed credit is a
    ValueError, and then nothing is written."""
    from .collection import snapshot

    given = {}
    if name is not None:
        given['title'] = _limited(name, 'name')
    if builder is not None:
        given['author'] = _limited(builder, 'builder')
    if licence is not None:
        given['licence'] = _limited(licence, 'licence')
    if link is not None:
        given['link'] = _link(link)
    with transaction(db):
        if _own_row(db, item_id, model_id)['removed_at'] is not None:
            raise errors.NotFound()
        before = snapshot(db, 'set_model', [model_id])
        if _has_fixed_credit(before[0]) and any(column in given and given[column] != before[0][column] for column in ('author', 'link')):
            raise ValueError(FIXED_CREDIT)
        if 'title' in given and given['title'] is None:
            given['title'] = _stem(before[0]['file_name'])
        changed = {column: value for column, value in given.items() if before[0][column] != value}
        if not changed:
            return None
        _update(db, model_id, changed)
        return _write_receipt(db, model_id, before, 'change', via, actor)


def remove(db, item_id, model_id, *, via, actor):
    """Gives the event id of taking a live own model off its set. The row and the files stay. Any other id is NotFound."""
    from .collection import snapshot

    with transaction(db):
        if _own_row(db, item_id, model_id)['removed_at'] is not None:
            raise errors.NotFound()
        before = snapshot(db, 'set_model', [model_id])
        _update(db, model_id, {'removed_at': models3d._now_iso()})
        return _write_receipt(db, model_id, before, 'remove', via, actor)


def restore(db, item_id, model_id, *, via, actor):
    """Gives the event id of putting a removed own model back on its set. A live one is a Conflict, any other id NotFound."""
    from .collection import snapshot

    with transaction(db):
        if _own_row(db, item_id, model_id)['removed_at'] is None:
            raise errors.Conflict('This model is not removed.')
        if custom_items.taken_back(db, item_id):
            raise errors.Conflict(custom_items.REFUSED['removed'])
        before = snapshot(db, 'set_model', [model_id])
        _update(db, model_id, {'removed_at': None})
        event_id = _write_receipt(db, model_id, before, 'restore', via, actor)
        _queue_conversion(db, model_id, via, actor)
        return event_id


def _receipt_row(value):
    """Gives the one row a receipt holds on one side (the event's `old_value` or `new_value`), or None when it holds none."""
    entries = json.loads(value) if value else []
    rows = entries[0]['rows'] if entries else []
    return rows[0] if rows else None


def _changed_later(db, event):
    """Gives True when a later step on the same model still stands. The row alone does not show it: remove and restore give the same row again."""
    marks = ','.join('?' for _ in _STEPS)
    return db.execute(f'''SELECT 1 FROM main.event e WHERE e.entity_kind='set_model' AND e.entity_id=? AND e.id>? AND e.field IN ({marks})
                          AND NOT {undoing.undone_sql('e')} LIMIT 1''', (event['entity_id'], event['id'], *_STEPS)).fetchone() is not None


def _undo(db, event, via, actor):
    """Gives the undo event of an add, change, remove or restore. An add of a new row is undone by removing the model; all else
    by putting the earlier values back. A row that changed since, or that a merge dropped or moved, is UndoBlocked."""
    from .collection import snapshot

    before, after = _receipt_row(event['old_value']), _receipt_row(event['new_value'])
    if after is None or (before is None and event['field'] != 'add'):
        raise errors.UndoBlocked('This change cannot be undone.')
    model_id = after['id']
    current = snapshot(db, 'set_model', [model_id])
    if not current or current[0]['item_id'] != after['item_id']:
        raise errors.UndoBlocked(GONE)
    if any(current[0][column] != after[column] for column in _KEPT) or _changed_later(db, event):
        raise errors.UndoBlocked(CHANGED)
    returns = before is not None and before['removed_at'] is None and current[0]['removed_at'] is not None
    if returns and custom_items.taken_back(db, after['item_id']):
        raise errors.UndoBlocked(custom_items.REFUSED['removed'])
    if before is None:
        _update(db, model_id, {'removed_at': models3d._now_iso()})
    else:
        _update(db, model_id, {column: before[column] for column in _EDITABLE})
        if returns:
            _queue_conversion(db, model_id, via, actor)
    return undoing.mark_undone(db, event, f'set_model:{model_id}', via=via, actor=actor)


from . import undo as undoing  # noqa: E402  (at the end, as in admin: undo imports the modules that register)

for _field in _STEPS:
    undoing.register('set_model', _field, _undo)
del _field
