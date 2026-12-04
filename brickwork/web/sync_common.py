"""Shared sync-page helpers (LOCAL, _same_origin, _guard, _day, _key_checked_day): a leaf module with no module-level brickwork imports, so sync_bricklink_steps, sync_bricklink and import_page no longer load sync_site half-built (#907)."""
import sqlite3

from flask import abort, request


# A local write failure: the database (sqlite3.Error) or a file (OSError), but never what the source layer reports (SourceError, BrickWorkError).
LOCAL = (sqlite3.Error, OSError)


def _same_origin():
    # The single place for the browser same-origin check of a write: use it rather than writing a copy.
    origin = request.headers.get('Origin')
    if origin and origin.rstrip('/') != request.host_url.rstrip('/') or request.headers.get('Sec-Fetch-Site') == 'cross-site':
        abort(403)


def _guard():
    # The single place for the browser write guard (same origin, the form's token, an editable collection): use it rather than writing a copy.
    from .views import bw_add_csrf, bw_collection_editable
    _same_origin()
    bw_add_csrf(request.form)
    if not bw_collection_editable():
        abort(403, 'Changes are switched off on this instance')


def _same_site(db, run_id, source):
    """A run id of the other site opens nothing here (404). An id that is not a run, or has expired, is left to the write that follows, which says so."""
    # The single place for the same-site check of a run id: use it rather than writing a copy.
    from ..core import errors, sync
    try:
        run = sync.load_plan(db, run_id, 'run')
    except sync.RunApplied as exc:      # #1251: a run whose file is gone still belongs to its site
        _run_site({'source': exc.source}, source)
        return
    except errors.BrickWorkError:
        return
    _run_site(run, source)


def _run_site(run, source):
    """404 when a loaded run belongs to another site (a run without a site is Rebrickable's). The single place: use it rather than writing a copy."""
    if run.get('source', 'rebrickable') != source:
        abort(404)


def _day(value):
    from .formatting import parse_stamp
    moment = parse_stamp(value)
    return None if moment is None else moment.strftime('%d %b').lstrip('0')


def _key_checked_day(key, last_success):
    """The day the key last worked (#686): the newest successful call of the source, shown only when it is not older than the key's save time,
    so a replaced key does not inherit the old key's day. None when there is no call yet."""
    from datetime import timezone

    from .formatting import parse_stamp

    def moment(value):
        when = parse_stamp(value)
        return when if when is None or when.tzinfo else when.replace(tzinfo=timezone.utc)
    seen, saved_at = moment(last_success), (key or {}).get('saved_at')
    saved = moment(saved_at) if saved_at else None
    if seen is None or (saved_at and (saved is None or seen < saved)):        # a save time that cannot be read hides the day, never shows an old key's
        return None
    return _day(last_success)
