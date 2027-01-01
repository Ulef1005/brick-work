"""Whether a reconcile child of this process runs, and how long a write waits meanwhile (issue #2042).

No imports: `audit` needs it, and `build_child`, which counts the children, imports `cli` and through it `audit`.
Read `reconciling` on this module at call time, so one replacement of it reaches every reader.
A write outside the two transaction entries (`core.transaction`, `store4.audit`), on a connection opened before the reconcile, still
waits that connection's own time, up to 5 s."""

BUSY_MS = 500                   # a wait inside SQLite's C code stops the whole gevent worker, so it must be short
running = 0                     # reconcile children of this process; `build_child` counts them


def reconciling():
    """True while a reconcile child of this process runs: it holds the collection's write lock."""
    return running > 0


def begin_immediate(db):
    """BEGIN IMMEDIATE, waiting at most `BUSY_MS` while reconciling, also on a connection opened before. The former wait is set again,
    and a shorter one stays. Outside a reconcile no other statement runs."""
    was = db.execute('PRAGMA busy_timeout').fetchone()[0] if reconciling() else 0
    if was <= BUSY_MS:
        db.execute('BEGIN IMMEDIATE')
        return
    db.execute(f'PRAGMA busy_timeout={BUSY_MS}')
    try:
        db.execute('BEGIN IMMEDIATE')
    finally:
        db.execute(f'PRAGMA busy_timeout={int(was)}')
