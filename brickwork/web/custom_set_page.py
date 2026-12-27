"""#1875: what the page of a custom set shows beyond that of any set."""
from urllib.parse import urlsplit

from ..core import custom_items, custom_match, custom_version, errors
from ..store4 import custom_items as store
from . import custom_version_page
from .formatting import short_date


def _web_address(link):
    """The stored link when it is an http or https address with a host, else None."""
    if not isinstance(link, str) or not link.lower().startswith(('http://', 'https://')):
        return None
    try:
        return link if urlsplit(link).hostname else None
    except ValueError:
        return None


def photos(db, detail):
    """The photo of the set itself for its picture row, when a copy is selected; the copy's own photos are in `detail['photos']`, which
    already holds the set's photo when no copy is selected."""
    selected = detail.get('selected')
    if not selected or selected['entity'] != 'copy':
        return []
    return [dict(row) for row in db.execute('SELECT * FROM main.photo WHERE item_id=? AND copy_id IS NULL AND stock_id IS NULL '
                                            'AND archived_at IS NULL ORDER BY created_at,id', (detail['item_id'],))]


def _live(db, item_id):
    """True when the set is a live custom set."""
    try:
        custom_items._require_live(db, item_id)
    except errors.NotFound:
        return False
    return True


def facts(db, item_id):
    """The custom fields of a set's page, or None when the item is no custom set."""
    own = store.details(db, [item_id]).get(item_id)
    if own is None:
        return None
    version = store.latest_version(db, item_id)
    list_from = version and f"From {version['file_name'] or 'a file'}, {short_date(version['created_at'])}."
    return dict(designer=own['designer'], link=_web_address(own['link']), licence=own['licence'],
                open_lines=custom_match.count_open(db, item_id), has_list=version is not None, list_from=list_from,
                live=_live(db, item_id), older=custom_version_page.older_text(custom_version.older_copies(db, item_id)))
