"""Moved to `brickwork.store4.csv_safe` (M.8a: store4 may not import `core`); this keeps the core callers working."""
from ..store4.csv_safe import TRIGGERS, NUMBER, Writer, cell, writer  # noqa: F401

from . import errors
from .sources.base import redact


def checked(cells, columns, secrets, *, mask=(), refuse=()):
    """Check one CSV row before writing: mask the given cells, refuse the row for a secret in a refused cell.

    `mask` and `refuse` are column indexes into `cells` (and their names in `columns`). Only a
    refused cell can fail the export, and its message names the column, never the value."""
    for i, value in enumerate(cells):
        if i in mask:
            cells[i] = str(value) if value is None or value == '' else redact(str(value), secrets)
        elif i in refuse and any(s and s in str(value) for s in secrets):
            raise errors.Conflict(f'Export contains credential material in {columns[i]}')
    return cells
