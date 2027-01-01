"""One heavy step of a catalogue job (build, BrickLink lists, reconcile) in its own process (issue #2042).

The web app is one gevent worker: a long build in it holds every request, and a build that runs out of memory takes the app down.
`run` is the parent side: it starts this module as a child, one per step, hands the request over stdin and reads one JSON object from
stdout. `main` is the child side. The app stays the only writer of the job's state. The child uses no gevent."""
from contextlib import contextmanager
import ctypes
import json
import logging
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import threading

from . import cli, errors, swap, use_lock
from . import reconciling as reconcile_state

LIMITS = dict(build=6 * 3600, lists=2 * 3600, reconcile=2 * 3600)    # seconds per step, read at call time; they only stop a hang
ROOT = str(Path(__file__).resolve().parents[2])
# request keys that are paths
PATHS = ('data', 'collection', 'catalogue', 'source', 'target', 'mappings_dir', 'local_dir', 'directory', 'keep_from')
WHAT = dict(build='catalogue build', lists='import of the BrickLink item lists', reconcile='reconcile')
KEPT = 'The catalogue that was in place before is kept.'
IN_PLACE = 'The new catalogue is in place, but the job did not finish. Run Reconcile now.'
NONE_BUILT = 'No catalogue was built.'
UNCHECKED = ('Whether the new catalogue is in place could not be checked. '
             'See when it was built under Current build on the Catalogue page.')
# The activation and the reconcile are one transaction each, either may be committed when the child ends; a second run changes nothing.
MAY_HAVE_FINISHED = 'It may have finished all the same. Run Reconcile now again: it is safe to repeat.'
PR_SET_PDEATHSIG = 1
OOM_SCORE = '/proc/self/oom_score_adj'
logger = logging.getLogger(__name__)


def reconciling():
    """True while a reconcile child of this process runs (`store4.reconciling`, looked up at call time)."""
    return reconcile_state.reconciling()


# ---------- parent ----------

def _command():
    """The child's command. Nothing about a request is on it."""
    return [sys.executable, '-m', 'brickwork.store4.build_child']


def run(step, request, *, lock=None, limit=None):
    """Run `step` in a child and return its result. `lock` is the open build lock file, which the child keeps open, so the lock is held
    until the child is gone too. Raises the child's `Store4Error`, `RuntimeError` for any other failure in it, `BuildKilled`,
    `BuildNoResult` or `BuildOverLimit`. The child is gone when this returns or raises."""
    limit = LIMITS[step] if limit is None else limit
    request = {k: str(Path(v).absolute()) if k in PATHS and v is not None else v for k, v in request.items()}   # the child's cwd differs
    with _counted(step):
        # The lifeline: only this process holds the write end and nothing is ever written, so the child reads end-of-file when we end.
        reading, writing = os.pipe()
        try:
            payload = json.dumps(dict(step=step, request=request, parent=os.getpid(), lifeline=reading)).encode()
            fds = (reading,) if lock is None else (reading, lock.fileno())
            if request.get('collection'):
                fds += use_lock.descriptors(request['collection'])     # no move file is taken in while the child still lives (#2044)
            before = _identity(request.get('target'))
            try:
                code, out = _talk(payload, fds, limit)
            except subprocess.TimeoutExpired:
                facts = _facts(step, request, before)
                raise errors.BuildOverLimit(f'The {WHAT[step]} took longer than {_span(limit)} and was stopped. {_after(facts)}') from None
        finally:
            os.close(reading)
            os.close(writing)
    return _result(step, code, out, lambda: _facts(step, request, before))


@contextmanager
def _counted(step):
    if step != 'reconcile':
        yield
        return
    reconcile_state.running += 1
    try:
        yield
    finally:
        reconcile_state.running -= 1


def _talk(payload, fds, limit):
    """(return code, stdout) of one child; it is killed and reaped before any way out."""
    proc = subprocess.Popen(_command(), cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, pass_fds=fds)
    try:
        out, _ = proc.communicate(payload, timeout=limit)      # cooperative under gevent
    except BaseException:                                     # GreenletExit included: the caller cleans up only when the child is gone
        _end(proc)
        raise
    return proc.returncode, out


def _end(proc):
    proc.kill()
    proc.wait()
    for stream in (proc.stdin, proc.stdout):
        try:
            stream.close()
        except OSError:
            pass                                              # a broken pipe on the way out changes nothing


def _span(seconds):
    if seconds < 60:
        value, unit = seconds, 'second'
    elif seconds < 3600:
        value, unit = seconds / 60, 'minute'
    else:
        value, unit = seconds / 3600, 'hour'
    return f'{value:g} {unit}' + ('' if value == 1 else 's')


class _Unreadable:
    """The state of a file that could not be looked at: not "no file", and equal to nothing, itself included."""
    def __eq__(self, other):
        return False


UNREADABLE = _Unreadable()


def _identity(path):
    """What tells one file at `path` from another that replaced it; None when there is none, `UNREADABLE` when that cannot be told."""
    if path is None:
        return None
    try:
        found = os.stat(path)
    except FileNotFoundError:
        return None
    except OSError:
        logger.warning('The catalogue file could not be looked at', exc_info=True)
        return UNREADABLE
    return found.st_dev, found.st_ino, found.st_mtime_ns, found.st_size


def _facts(step, request, before):
    """What is known after a child that did not answer, looked at once it is gone: it may have published or committed before it ended."""
    if step == 'reconcile':
        return MAY_HAVE_FINISHED
    target = request.get('target')
    after = _identity(target)
    if before is UNREADABLE or after is UNREADABLE:
        return UNCHECKED
    if before is None and after is None:
        # A rebuild has moved the old file aside, which its marker says; the caller puts it back. Without one there never was a catalogue.
        try:
            return KEPT if target is not None and swap.marker_path(target).exists() else NONE_BUILT
        except OSError:
            logger.warning('The rebuild marker could not be looked at', exc_info=True)
            return UNCHECKED
    return KEPT if after == before else IN_PLACE


def _after(facts):
    return facts if facts in (IN_PLACE, UNCHECKED) else f'{facts} Try again when less is running.'


def _result(step, code, out, facts):
    """The result in the child's reply, or its error raised. `facts` is called only when there is no usable reply."""
    reply = None
    if code >= 0:
        try:
            reply = json.loads(out)
        except ValueError:
            pass
    if not isinstance(reply, dict) or not ('result' in reply or 'error' in reply):
        logger.warning('The child of the %s ended with return code %s and no result', WHAT[step], code)
        if code < 0:                                          # a signal; anything else is the child's own end
            raise errors.BuildKilled(f'The {WHAT[step]} was stopped by the system, perhaps because memory ran out. {_after(facts())}')
        raise errors.BuildNoResult(f'The {WHAT[step]} ended without a result. The details are in the server log. {facts()}')
    if 'error' in reply:
        _raise(reply['error'])
    return reply['result']


def _raise(error):
    """The child's exception again: a store4 refusal as its own class and words; anything else by its class name only."""
    if not error['store4']:
        raise RuntimeError(f"the child process of the catalogue job failed with {error['class']}")
    found = getattr(errors, error['class'], None)
    if not (isinstance(found, type) and issubclass(found, errors.Store4Error)):
        found = errors.Store4Error
    exc = found.__new__(found)                                # some classes take more than a message
    Exception.__init__(exc, error['message'])
    if isinstance(exc, errors.AmbiguousIdentity):
        exc.items = ()
    if error['sqlite']:                                       # it carried a database error there: `public_text` must see that here
        raise exc from sqlite3.DatabaseError('the database error is in the server log')
    raise exc


# ---------- child ----------

def perform(step, request):
    """One step through the same calls as the command line, looked up on `cli` at call time. Returns JSON data."""
    def at(key):
        value = request.get(key)
        return None if value is None else Path(value)

    if step == 'build':
        return cli.build(at('source'), at('target'), collection=at('collection'), app_version=request['app_version'], now=request.get('now'),
                         mappings_dir=at('mappings_dir'), local_dir=at('local_dir'), locked=request.get('locked', False),
                         keep_from=at('keep_from'))
    if step == 'lists':
        return cli.import_bricklink(at('target'), at('directory'), collection=at('collection'), app_version=request['app_version'],
                                    now=request.get('now'), locked=request.get('locked', False))
    if step == 'reconcile':
        paths = cli.Paths(request['data'])
        paths.collection, paths.catalogue = at('collection'), at('catalogue')
        origin = dict(via=request['via']) if 'via' in request else {}
        activated, reconciled = cli.activate_and_reconcile(paths, request.get('operation_key'), **origin)
        return dict(activation=activated, reconcile=reconciled, summary=cli.summary(reconciled))
    raise ValueError(f'unknown step {step!r}')


def die_with_parent(parent, lifeline):
    """End this process when the parent ends in any way: nobody would read the result, and the build lock must come free."""
    if sys.platform.startswith('linux'):
        try:
            ctypes.CDLL(None).prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
        except (OSError, AttributeError):
            pass                                              # the lifeline below still works
        if os.getppid() != parent:                            # it ended before the call above
            os._exit(1)
    threading.Thread(target=_watch, args=(lifeline,), daemon=True).start()


def _watch(lifeline):
    try:
        while os.read(lifeline, 1):
            pass
    finally:
        os._exit(1)


def prefer_for_oom():
    """Out of memory, Linux shall end this child and not the app. Elsewhere, or when refused, nothing happens."""
    if not sys.platform.startswith('linux'):
        return
    try:
        with open(OOM_SCORE, 'w') as f:
            f.write('1000')
    except OSError:
        pass


def main():
    message = json.loads(sys.stdin.buffer.read())
    die_with_parent(message['parent'], message['lifeline'])
    prefer_for_oom()
    answer = os.dup(1)                                        # the real stdout carries the result only
    os.dup2(2, 1)                                             # a stray print goes to the log
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    try:
        text = json.dumps(dict(result=perform(message['step'], message['request'])), default=str)
    except Exception as exc:
        store4 = isinstance(exc, errors.Store4Error)
        wraps = errors._wraps_sqlite(exc)
        busy = any(errors.is_busy(item) for item in errors.chain(exc))
        if busy or wraps or not store4:                       # the parent gets no traceback: it is logged here
            logger.exception('The %s failed in its child process', WHAT.get(message['step'], 'catalogue step'))
        if busy:                                              # the page says to try again, not the generic words
            exc, store4, wraps = errors.DatabaseBusy(errors.BUSY), True, False
        text = json.dumps(dict(error={'class': type(exc).__name__, 'message': str(exc) if store4 else '', 'store4': store4, 'sqlite': wraps}))
    with os.fdopen(answer, 'w') as out:
        out.write(text)


if __name__ == '__main__':
    main()
