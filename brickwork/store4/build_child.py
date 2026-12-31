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

from . import cli, errors

LIMITS = dict(build=3600, lists=1800, reconcile=1800)         # seconds per step, read at call time
ROOT = str(Path(__file__).resolve().parents[2])
PATHS = ('data', 'collection', 'catalogue', 'source', 'target', 'mappings_dir', 'local_dir', 'directory')     # request keys that are paths
WHAT = dict(build='catalogue build', lists='import of the BrickLink item lists', reconcile='reconcile')
KEPT = 'The catalogue that was in place before is kept.'
# The step is two transactions, the activation and then the reconcile: the first may be committed when the second is stopped.
RECONCILE_KEPT = 'The reconcile changed nothing; at most the new catalogue and its colours were recorded before it.'
PR_SET_PDEATHSIG = 1
OOM_SCORE = '/proc/self/oom_score_adj'
logger = logging.getLogger(__name__)
_reconciles = 0


def reconciling():
    """True while a reconcile child of this process runs: it holds the collection's write lock."""
    return _reconciles > 0


# ---------- parent ----------

def _command():
    """The child's command. Nothing about a request is on it."""
    return [sys.executable, '-m', 'brickwork.store4.build_child']


def run(step, request, *, lock=None, limit=None):
    """Run `step` in a child and return its result. `lock` is the open build lock file, which the child keeps open, so the lock is held
    until the child is gone too. Raises the child's `Store4Error`, `RuntimeError` for any other failure in it, `BuildKilled` or
    `BuildOverLimit`. The child is gone when this returns or raises."""
    limit = LIMITS[step] if limit is None else limit
    request = {k: str(Path(v).absolute()) if k in PATHS and v is not None else v for k, v in request.items()}   # the child's cwd differs
    with _counted(step):
        # The lifeline: only this process holds the write end and nothing is ever written, so the child reads end-of-file when we end.
        reading, writing = os.pipe()
        try:
            payload = json.dumps(dict(step=step, request=request, parent=os.getpid(), lifeline=reading)).encode()
            fds = (reading,) if lock is None else (reading, lock.fileno())
            code, out = _talk(payload, fds, step, limit)
        finally:
            os.close(reading)
            os.close(writing)
    return _result(step, code, out)


@contextmanager
def _counted(step):
    global _reconciles
    if step != 'reconcile':
        yield
        return
    _reconciles += 1
    try:
        yield
    finally:
        _reconciles -= 1


def _talk(payload, fds, step, limit):
    """(return code, stdout) of one child; it is killed and reaped before any way out."""
    proc = subprocess.Popen(_command(), cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, pass_fds=fds)
    try:
        out, _ = proc.communicate(payload, timeout=limit)      # cooperative under gevent
    except subprocess.TimeoutExpired:
        _end(proc)
        raise errors.BuildOverLimit(f'The {WHAT[step]} took longer than {_span(limit)} and was stopped. {_after(step)}') from None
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
    value, unit = (seconds, 'second') if seconds < 60 else (seconds / 60, 'minute')
    return f'{value:g} {unit}' + ('' if value == 1 else 's')


def _after(step):
    return f'{RECONCILE_KEPT if step == "reconcile" else KEPT} Try again when less is running.'


def _result(step, code, out):
    reply = None
    if code >= 0:
        try:
            reply = json.loads(out)
        except ValueError:
            pass
    if not isinstance(reply, dict) or not ('result' in reply or 'error' in reply):
        logger.warning('The child of the %s ended with return code %s and no result', WHAT[step], code)
        raise errors.BuildKilled(f'The {WHAT[step]} was stopped by the system, perhaps because memory ran out. {_after(step)}')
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
                         mappings_dir=at('mappings_dir'), local_dir=at('local_dir'), locked=request.get('locked', False))
    if step == 'lists':
        return cli.import_bricklink(at('target'), at('directory'), collection=at('collection'), app_version=request['app_version'],
                                    now=request.get('now'), locked=request.get('locked', False))
    if step == 'reconcile':
        paths = cli.Paths(request['data'])
        paths.collection, paths.catalogue = at('collection'), at('catalogue')
        activated, reconciled = cli.activate_and_reconcile(paths, request.get('operation_key'))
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
        if not store4 or wraps:                               # the parent gets no traceback: it is logged here
            logger.exception('The %s failed in its child process', WHAT.get(message['step'], 'catalogue step'))
        text = json.dumps(dict(error={'class': type(exc).__name__, 'message': str(exc) if store4 else '', 'store4': store4, 'sqlite': wraps}))
    with os.fdopen(answer, 'w') as out:
        out.write(text)


if __name__ == '__main__':
    main()
