"""Brickset's field choices (#690): what the Choose what page stores and what a run may read or write from Brickset's set fields."""
import json

from .. import errors
from ..sources.base import now

KEY = 'brickset_sync_fields'
LABELS_KEY = 'brickset_flag_labels'
FIELDS = (
    ('owned', 'Owned', 'both'),
    ('wanted', 'Wanted', 'both'),
    ('qty_owned', 'Quantity owned', 'both'),
    ('qty_wanted', 'Quantity wanted', 'both'),
    ('notes', 'Notes', '1,000 characters'),
    ('rating', 'Rating', '1 to 5'),
    ('priority', 'Wanted priority', 'both'),
    ('counts', 'New and used counts', ''),
)
DEFAULTS_ON = ('owned', 'wanted', 'qty_owned', 'qty_wanted')      # what a run acts on before the page is first saved
NOT_SYNCED = ()      # counts (new and used) are pulled when ticked; sending waits on adapters.SPLIT_PUSH_VERIFIED (#690, #862)
FLAG_NUMBERS = tuple(range(1, 9))
MINIFIG_SEGMENTS = ('into', 'both', 'to', 'off')
DIFFER = (('ask', 'Ask me each time'),)
FIELD_KEYS = frozenset(key for key, _, _ in FIELDS)


def _setting_row(db, key):
    # The single place sync reads a setting row; use it rather than writing a copy.
    row = db.execute('SELECT value FROM main.setting WHERE key=?', (key,)).fetchone()
    return row[0] if row else None


def _put_setting(db, key, value):
    # The single place sync writes or clears a setting row; use it rather than writing a copy.
    if value is None:
        db.execute('DELETE FROM main.setting WHERE key=?', (key,))
    else:
        db.execute('INSERT OR REPLACE INTO main.setting(key, value) VALUES(?, ?)', (key, value))


def _defaults():
    return dict(fields={key: key in DEFAULTS_ON for key, _, _ in FIELDS}, flags=[], minifigs='off', differ='ask')


def _nothing():
    return dict(fields={key: False for key, _, _ in FIELDS}, flags=[], minifigs='off', differ='ask')


def _listed(form, key):
    if hasattr(form, 'getlist'):
        return form.getlist(key)
    value = form.get(key)
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple, set)) else [value]


def choices(db):
    """The saved choices, field by field: the defaults when never saved, nothing ticked when a saved row cannot be read. Never raises."""
    raw = _setting_row(db, KEY)
    if raw is None:
        return _defaults()
    try:
        data = json.loads(raw)
    except Exception:
        return _nothing()
    if not isinstance(data, dict):
        return _nothing()
    out = _defaults()
    saved = data.get('fields')
    if isinstance(saved, dict):
        for key, _, _ in FIELDS:
            if isinstance(saved.get(key), bool):
                out['fields'][key] = saved[key]
    saved = data.get('flags')
    if isinstance(saved, list):
        out['flags'] = sorted({n for n in saved if type(n) is int and n in FLAG_NUMBERS})
    if data.get('minifigs') in MINIFIG_SEGMENTS:
        out['minifigs'] = data['minifigs']
    if data.get('differ') in dict(DIFFER):
        out['differ'] = data['differ']
    for key in NOT_SYNCED:
        out['fields'][key] = False
    return out


def saved(db):
    """True when the Choose what page has ever saved its row."""
    return _setting_row(db, KEY) is not None


def effective(db):
    """The choices a run follows: what is stored, or before the first save what a run acted on already (owned, wanted and both quantities)."""
    return choices(db)


def presence(ch):
    """The kinds whose quantity is unticked: a run compares presence only, never their counts."""
    return tuple(kind for kind, key in (('owned', 'qty_owned'), ('wanted', 'qty_wanted')) if not ch['fields'][key])


def parse(form):
    """The choices a browser posted, validated: unknown fields and flags are dropped, a bad direction raises."""
    ticked = {key for key in _listed(form, 'fields') if isinstance(key, str) and key in FIELD_KEYS and key not in NOT_SYNCED}
    flags = set()
    for value in _listed(form, 'flags'):
        if type(value) is int and value in FLAG_NUMBERS:
            flags.add(value)
        elif isinstance(value, str) and value.isascii() and value.isdigit() and int(value) in FLAG_NUMBERS:
            flags.add(int(value))
    minifigs = form.get('minifigs')
    if minifigs is None:
        minifigs = 'off'
    elif minifigs not in MINIFIG_SEGMENTS:
        raise errors.ValidationFailed('Choose a direction for minifigures')
    differ = form.get('differ')
    if differ is None:
        differ = 'ask'
    elif differ not in dict(DIFFER):
        raise errors.ValidationFailed('Choose what happens when both sides differ')
    return dict(fields={key: key in ticked for key, _, _ in FIELDS}, flags=sorted(flags), minifigs=minifigs, differ=differ)


def save(db, values):
    _put_setting(db, KEY, json.dumps(values, sort_keys=True))


def labels(db):
    """The cached Brickset flag names (`{number: name}`), `None` when they were never read; `{}` is a real cache."""
    try:
        data = json.loads(_setting_row(db, LABELS_KEY) or 'null')
    except Exception:
        return None
    if not isinstance(data, dict) or not isinstance(data.get('labels'), dict):
        return None
    out = {}
    for key, value in data['labels'].items():
        try:
            number = int(key)
        except (TypeError, ValueError):
            continue
        if isinstance(value, str) and value:
            out[number] = value
    return out


def store_labels(db, labels):
    clean = {}
    for number, value in (labels or {}).items():
        try:
            number = int(number)
        except (TypeError, ValueError):
            continue
        if isinstance(value, str) and value:
            clean[str(number)] = value
    _put_setting(db, LABELS_KEY, json.dumps(dict(labels=clean, at=now().isoformat()), sort_keys=True))


def refresh_labels(db, reader):
    found = reader.flag_labels()
    store_labels(db, found)
    return found


def filtered(fields, ch, wish_in):
    """A copy of the adapter's fields narrowed to the ticks: what the run may read or write."""
    out = {}
    for number, entry in (fields or {}).items():
        row = dict(entry or {})
        if not ch['fields']['notes']:
            row['notes'] = ''
        wanted_flags = set(ch['flags'])
        row['flags'] = [n for n in (row.get('flags') or []) if n in wanted_flags] if wanted_flags else []
        if not ch['fields']['rating']:
            row['rating'] = None
        if not ch['fields']['priority'] or not wish_in:
            row['priority'] = None
        if not ch['fields']['counts']:
            row['counts'] = None
        out[number] = row
    return out


def minifigs_pulled(ch):
    return ch.get('minifigs') in ('into', 'both')


def any_pull(ch):
    return bool(ch['fields']['notes'] or ch['fields']['rating'] or ch['fields']['priority']
                or ch['fields']['counts'] or ch['flags'] or minifigs_pulled(ch))


def flag_label(n, labels):
    label = (labels or {}).get(n)
    return f'Flag {n} · {label}' if label else f'Flag {n}'


def _english(words):
    if len(words) == 1:
        text = words[0]
    elif len(words) == 2:
        text = words[0] + ' and ' + words[1]
    else:
        text = ', '.join(words[:-1]) + ' and ' + words[-1]
    return text[0].upper() + text[1:]


def owned_linked(ch, direction):
    into = direction in ('into', 'both')
    pulled = [word for ticked, word in ((into and ch['fields']['counts'], 'new and used counts'),
                                        (into and ch['fields']['notes'], 'notes'),
                                        (into and ch['fields']['rating'], 'rating'),
                                        (into and bool(ch['flags']), 'flags')) if ticked]      # #895 R3-5: Brickset never takes these back
    pulled_text = ('Pulled only: ' + _english(pulled)[0].lower() + _english(pulled)[1:]) if pulled else ''
    if ch['fields']['qty_owned']:
        return 'Quantities' + ('. ' + pulled_text if pulled_text else '')
    return pulled_text or 'Which sets only'


def wanted_linked(ch, wishlist_name, direction):
    into = direction in ('into', 'both')
    words = [word for ticked, word in ((ch['fields']['qty_wanted'], 'quantity'),
                                       (into and ch['fields']['priority'], 'priority (pulled only)')) if ticked]
    return f'The {wishlist_name} wishlist' + (', with ' + ' and '.join(words) if words else '')


_MINIFIG_LINKED = {
    'into': 'Loose figures and the wanted list, pulled only',
    'both': 'Loose figures and the wanted list, pulled only',
    'to': 'Pulled only',
    'off': '',
}


def minifigs_linked(ch):
    return _MINIFIG_LINKED.get(ch.get('minifigs'), '')
