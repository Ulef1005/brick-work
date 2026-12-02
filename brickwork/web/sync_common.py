"""Shared sync-page helpers (LOCAL, _guard, _day, _key_checked_day): a leaf module with no module-level brickwork imports, so sync_bricklink_steps, sync_bricklink and import_page no longer load sync_site half-built (#907)."""
import sqlite3

from flask import abort, request


# A local write failure: the database (sqlite3.Error) or a file (OSError), but never what the source layer reports (SourceError, BrickWorkError).
LOCAL = (sqlite3.Error, OSError)


def _guard():
    """The checks every write of the sync pages makes: same origin, the form's token, and a collection that can change."""
    from .views import bw_add_csrf, bw_collection_editable
    origin = request.headers.get('Origin')
    if origin and origin.rstrip('/') != request.host_url.rstrip('/') or request.headers.get('Sec-Fetch-Site') == 'cross-site':
        abort(403)
    bw_add_csrf(request.form)
    if not bw_collection_editable():
        abort(403, 'Changes are switched off on this instance')


def _day(value):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).strftime('%d %b').lstrip('0')
    except ValueError:
        return None


def _key_checked_day(key, last_success):
    """The day the key last worked (#686): the newest successful call of the source, shown only when it is not older than the key's save time,
    so a replaced key does not inherit the old key's day. None when there is no call yet."""
    from datetime import datetime, timezone

    def moment(value):
        try:
            when = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except ValueError:
            return None
        return when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    seen, saved_at = moment(last_success), (key or {}).get('saved_at')
    saved = moment(saved_at) if saved_at else None
    if seen is None or (saved_at and (saved is None or seen < saved)):        # a save time that cannot be read hides the day, never shows an old key's
        return None
    return _day(last_success)
