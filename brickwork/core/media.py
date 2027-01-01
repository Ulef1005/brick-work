"""Where pictures and PDFs live (#27): BW_MEDIA_PATH, or by default the folder that holds the database.

Stored paths stay relative ("data/images/...", "data/instructions/...", "data/thumbs/...",
"data/identifications/..."), so moving the media means moving that data/ tree to the media folder;
nothing in the database changes. The database, the BrickLink catalogue and import or sync plans stay
beside the database. Every writer and every serving route resolves files through media_root() and
keeps its is_relative_to check against it.
"""
import os
from pathlib import Path


def root_for(database_path):
    """The media root for a database file path."""
    configured = os.environ.get('BW_MEDIA_PATH', '').strip()
    return Path(configured).expanduser().resolve() if configured else Path(database_path).resolve().parent


def media_root(db):
    return root_for(db.execute('PRAGMA database_list').fetchone()[2])


def is_missing(path):
    """The file is not there. Only FileNotFoundError says so: any other OSError is raised, for a file that cannot be read may well exist."""
    try:
        os.stat(path)
    except FileNotFoundError:
        return True
    return False


def images_identity(root):
    """`[st_dev, st_ino]` of the picture folder, or None: tells whether it was taken away or replaced (#2045). A list, as it is
    compared with a value from JSON."""
    try:
        found = os.stat(Path(root) / 'data' / 'images')
    except OSError:
        return None
    return [found.st_dev, found.st_ino]


def stored_path(root, relative, folder='data/'):
    """The path of a stored value below the media root, or None: the database may come from a foreign file, which must not name a file
    elsewhere. Links are not resolved, as a data folder that is a link is allowed."""
    if (not isinstance(relative, str) or not relative.startswith(folder) or '\0' in relative or '..' in relative.split('/')
            or not relative.rsplit('/', 1)[-1].strip()):
        return None
    return Path(root) / relative


def can_stat(path):
    """For work that only reads the file: with any OSError (not there, a disk that went away) its job would fail and mark the row."""
    try:
        os.stat(path)
    except (OSError, ValueError):                       # ValueError: a NUL byte in a stored path
        return False
    return True
