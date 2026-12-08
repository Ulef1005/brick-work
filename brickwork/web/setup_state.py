"""UI-12j: which keys and catalogues are missing, for the first-run path and for key-gated actions.

Reads only key status (configured or not), never a key value.
"""
from datetime import date
import sqlite3

from flask import g

from ..core import keys


def _database():
    from .admin_ops import open_collection
    return open_collection(read_only=True, require_catalogue=False)


def key_states():
    """Per keyed source: True when a key is configured. Cached for the request; unreadable store counts as not set."""
    cached = g.get('bw_key_states')
    if cached is None:
        try:
            with _database() as db:
                cached = {source: bool(keys.state(db, source)['configured']) for source in keys.ENV}
        except (sqlite3.Error, OSError, ValueError):
            cached = {source: False for source in keys.ENV}
        g.bw_key_states = cached
    return cached


def key_missing(source):
    """The display name of the key an action needs when it is not configured, else None."""
    if source in keys.ENV and not key_states().get(source):
        return keys.LABELS.get(source, source.capitalize())
    return None


def catalogue_file():
    from ..core.connect import catalogue_path
    from .admin_ops import brickwork_path
    try:
        return catalogue_path(brickwork_path()).is_file()
    except (sqlite3.Error, OSError, ValueError):
        return False


def catalogue_loaded():
    """The catalogue is beside the collection and a build of it is active in the collection (design 6.1 step 3)."""
    from .admin_ops import catalogue_build_rows
    if not catalogue_file():
        return False
    try:
        with _database() as db:
            return bool(catalogue_build_rows(db))
    except (sqlite3.Error, OSError, ValueError):
        return False


def catalogue_summary(paths):
    """#85: the done state of the catalogue step: what the active catalogue holds and which download it came from. None when unreadable."""
    from ..store4 import status
    from .formatting import short_stamp
    try:
        build = status.catalogue_build(paths)
    except (sqlite3.Error, OSError, ValueError):
        return None
    if not build:
        return None
    return dict(items=build['items'], colours=build['colours'], built=short_stamp(build['built_at']),
                download=short_stamp(build['download_date']) if build['download_date'] else None)


def first_run(can_edit):
    """The steps of the first-run flow (#83, on 12j) in order: the catalogue, keys (optional), bring your collection in. Each is done, current
    (where the flow resumes), open, skipped or waiting (see `onboarding.states`). `file` is a catalogue that is there but not active yet; `today`
    offers today's download on disk; `job` is the catalogue job to show (running, failed or interrupted)."""
    from . import admin_ops, catalogue_jobs, onboarding
    from ..store4 import cli
    keyed = any(key_states().values())
    loaded = catalogue_loaded()
    paths = admin_ops.store4_paths()
    found = cli.newest_download(paths)
    job = catalogue_jobs.read(paths)
    states = onboarding.states(dict(catalogue=loaded, keys=keyed, collection=onboarding.collection_started(), guide=onboarding.guide_read()), can_edit, onboarding.skipped())
    return dict(steps=states, done=sum(state == 'done' for state in states.values()), total=len(states), catalogue=catalogue_summary(paths) if loaded else None,
                finished=all(state in ('done', 'skipped') for state in states.values()),
                keyed=keyed, loaded=loaded, file=not loaded and catalogue_file(), can_edit=can_edit,
                today=bool(found and found[0].name == date.today().isoformat()),
                job=job if job and not loaded and (job['state'] == 'running' or job['state'] in ('failed', 'interrupted') and job['kind'] not in ('ldraw', 'setup3d')) else None)
