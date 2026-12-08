"""What the 3D model setup still needs: catalogue rows and the LDraw parts library (issue #1447).

Reads local state only; it never writes and never goes to the network."""
from contextlib import closing
import sqlite3

from ..api.transport import read_only
from ..core import omr_source
from ..store4 import ldraw, ldraw_library
from ..store4.connect import connect
from ..store4.errors import Store4Error


def missing(paths):
    """Return which of 'catalogue' and 'library' are missing locally, in that order."""
    need = []
    if not paths.catalogue.is_file():
        need.append('catalogue')
    else:
        try:
            with closing(connect(paths.collection, paths.catalogue, read_only=True)) as db:
                if not ldraw.has_rows(db):
                    need.append('catalogue')
        except (sqlite3.Error, OSError, Store4Error):
            need.append('catalogue')
    if ldraw_library.current(paths) is None:
        need.append('library')
    return need


def show(paths):
    """True when setup still needs something, model fetching is on, and the instance is writable."""
    return bool(missing(paths)) and omr_source.adapter() is not None and not read_only()
