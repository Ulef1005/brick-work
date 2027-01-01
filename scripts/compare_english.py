"""Proves that the English pages of this checkout are the ones of a commit (ADR 0069).

    python3 scripts/compare_english.py BASE [--extras-only]

Commit BASE is unpacked with `git archive` into a temporary folder; the checkout is rendered as it stands on disk, uncommitted changes included.
Each side renders in its own process, with its own code: the whole demo (the real-sets world) and a few pages the demo does not have (login,
error pages, first start, print pages, a refused form, API refusals). Every .html and .json file is compared, after the parts that differ in
every run are evened out.

It cannot prove text that scripts build in the browser: nothing runs a script here, and script files are not compared.
"""
import argparse
import datetime as dt
import difflib
import io
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parent.parent
PASSWORD = 'synthetic-password'
API_TOKEN = 'synthetic-api-token-of-compare-english'
MAX_FILES = 20
MAX_LINES = 30
# Each extra page with its status and a text it must hold (or None), so a page that broke on both sides is not called the same.
EXTRAS = {
    'login.html': (200, None),
    'login-refused.html': (200, 'Wrong password'),
    'not-found.html': (404, None),
    'server-error.html': (500, None),
    'insurance-print.html': (200, None),
    'missing-print.html': (200, None),
    'form-refused.html': (200, 'Nothing was saved. Check the values and try again.'),
    'page-json-refused.json': (400, 'Choose an item'),
    'page-json-unknown.json': (404, 'No such item'),
    'page-json-known-refused.json': (400, 'Choose a part and a colour'),
    'first-start.html': (200, 'Your shelves are empty'),
    'get-started.html': (200, 'Get started'),
    'get-started-guide.html': (200, 'How the inventory works'),
    'api-no-token.json': (401, 'Unauthorized'),
    'api-wrong-token.json': (401, 'Unauthorized'),
    'api-unknown-address.json': (404, 'Not found'),
    'api-unknown-record.json': (404, 'No such item'),
    'api-bad-body.json': (400, 'Expected a JSON object'),
    'api-unknown-field.json': (422, 'unknown field no_such_field'),
}


class CompareError(Exception):
    """The comparison could not be made."""


# ---------- the worker: one side, in its own process ----------

def _isolate(tree):
    """`brickwork` and `scripts` must come from the tree that is rendered, never from this checkout."""
    own = Path(__file__).resolve().parent
    kept = [entry for entry in sys.path if entry and Path(entry).resolve() not in (own, own.parent, tree)]
    sys.path[:] = [str(tree), *kept]


def _same_ids():
    """Random ids and form tokens are drawn the same way on both sides."""
    import secrets
    import uuid
    source = random.Random(0)
    uuid.uuid4 = lambda: uuid.UUID(bytes=source.randbytes(16), version=4)
    secrets.token_hex = lambda nbytes=None: source.randbytes(nbytes or 32).hex()


def _no_network():
    import socket

    def refuse(*args, **kwargs):
        raise OSError('compare_english renders without a network')
    socket.socket.connect = refuse


def _logged_in(app):
    from brickwork.web.auth import SESSION_PASSWORD, password_mark
    client = app.test_client()
    with app.app_context():
        mark = password_mark(app.config['AUTHENTICATION_PASSWORD'])
    with client.session_transaction() as session:
        session['_user_id'] = 'admin'
        session['_fresh'] = True
        session[SESSION_PASSWORD] = mark
    return client


def _make_app(tree, store):
    os.environ['BW_DB_PATH'] = str(store)
    from flask import Flask
    from brickwork.app import setup_app
    app = Flask('compare-english', template_folder=str(tree / 'templates'), static_folder=str(tree / 'static'))
    setup_app(app)
    app.config.update(SECRET_KEY='compare-english', TESTING=False, PROPAGATE_EXCEPTIONS=False, SYSTEM_VARIANT_FROM_QUERY=True)

    def boom():
        raise RuntimeError('compare_english probe')
    app.add_url_rule('/compare-english-boom', 'compare_english_boom', boom)
    return app


def _write(out, name, response):
    """Keep an extra page only if it is the answer that was meant."""
    status, needle = EXTRAS[name]
    text = response.get_data(as_text=True)
    if response.status_code != status:
        raise CompareError(f'extra page {name} answered {response.status_code}, not {status}: {text[:600]}')
    if name.endswith('.json') and not response.is_json:
        raise CompareError(f'extra page {name} answered no JSON: {text[:600]}')
    if needle and needle not in text:
        raise CompareError(f'extra page {name} does not say {needle!r}: {text[:600]}')
    (out / name).write_text(f'{status}\n{text}', encoding='utf-8')


def _filled_pages(app, out):
    _write(out, 'login.html', app.test_client().get('/login'))
    wrong = app.test_client().post('/login', data={'password': 'not-the-password'}, follow_redirects=True)
    _write(out, 'login-refused.html', wrong)
    client = _logged_in(app)
    _write(out, 'not-found.html', client.get('/compare-english-no-such-page?variant=A'))
    _write(out, 'server-error.html', client.get('/compare-english-boom'))
    _write(out, 'insurance-print.html', client.get('/manage/insurance-report?print=1'))
    _write(out, 'missing-print.html', client.get('/lists/missing/print'))
    client.get('/manage/values?group=owners')    # the page sets the form token
    with client.session_transaction() as session:
        token = session['bw_add_csrf']
    form = {'csrf_token': token, 'group': 'owners', 'action': 'rename', 'id': 'owner-alex', 'name': ''}
    _write(out, 'form-refused.html', client.post('/manage/values', data=form, follow_redirects=True))
    _write(out, 'page-json-refused.json', client.post('/manage/add/picture', json={'csrf_token': token}))
    _write(out, 'page-json-unknown.json', client.post('/manage/add/picture', json={'csrf_token': token, 'item_id': 999999999}))
    _write(out, 'page-json-known-refused.json', client.get('/manage/add/picture-known'))


def _api_pages(app, out):
    """The API's own refusals: an anonymous client, so only the bearer token counts."""
    client = app.test_client()
    auth = {'Authorization': 'Bearer ' + API_TOKEN}
    _write(out, 'api-no-token.json', client.get('/api/v2/items'))
    _write(out, 'api-wrong-token.json', client.get('/api/v2/items', headers={'Authorization': 'Bearer not-a-token'}))
    _write(out, 'api-unknown-address.json', client.get('/api/v2/no-such-resource', headers=auth))
    _write(out, 'api-unknown-record.json', client.get('/api/v2/items/999999999', headers=auth))
    _write(out, 'api-bad-body.json', client.post('/api/v2/copies', data=b'{', content_type='application/json', headers=auth))
    _write(out, 'api-unknown-field.json', client.post('/api/v2/copies', json={'no_such_field': 1}, headers=auth))


def _extras(tree, out):
    from contextlib import closing
    import shutil
    _no_network()
    os.environ.update(BW_EMBEDDED_WORKER='0', BW_AUTHENTICATION_PASSWORD=PASSWORD)
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix='bw-compare-') as scratch:
        filled, empty = Path(scratch) / 'filled' / 'brickwork.db', Path(scratch) / 'empty' / 'brickwork.db'
        filled.parent.mkdir()
        empty.parent.mkdir()
        from scripts.screen_gate import build_store
        from brickwork.demo.clock import freeze_clock, thaw_clock
        build_store('demo', filled)
        # The first start: an activated collection without anything in it, beside the same catalogue.
        shutil.copy(filled.parent / 'catalogue.db', empty.parent / 'catalogue.db')
        from brickwork.core.connect import connect
        from brickwork.store4.activate import activate
        with closing(connect(empty)) as db:
            activate(db)
        patched = []
        try:
            # Each app is used with BW_DB_PATH on its own store: the app reads it at every request.
            app = _make_app(tree, filled)
            app.test_client().get('/login')
            warm = _logged_in(app)
            for path in ('/collection/sets', '/compare-english-no-such-page?variant=A', '/manage/insurance-report?print=1',
                         '/lists/missing/print', '/manage/values?group=owners'):
                warm.get(path)
            patched += freeze_clock()
            _filled_pages(app, out)
            os.environ['BW_API_TOKEN'] = API_TOKEN    # without it every API answer is "api_disabled"
            app = _make_app(tree, filled)
            app.test_client().get('/api/v2/items', headers={'Authorization': 'Bearer ' + API_TOKEN})
            patched += freeze_clock()
            _api_pages(app, out)
            del os.environ['BW_API_TOKEN']
            app = _make_app(tree, empty)
            warm = _logged_in(app)
            pages = {'first-start.html': '/collection/sets', 'get-started.html': '/manage/get-started',
                     'get-started-guide.html': '/manage/get-started/guide'}
            for path in pages.values():
                warm.get(path)
            patched += freeze_clock()
            client = _logged_in(app)
            for name, path in pages.items():
                _write(out, name, client.get(path))
        finally:
            thaw_clock(patched)


def render(tree, out, extras_only):
    """The worker: render the pages of `tree` into `out`."""
    tree, out = Path(tree).resolve(), Path(out).resolve()
    _isolate(tree)
    _same_ids()
    import brickwork
    assert Path(brickwork.__file__).resolve().is_relative_to(tree), f'brickwork was imported from {brickwork.__file__}, not from {tree}'
    if not extras_only:
        from brickwork.demo.export import export
        export(out / 'demo', world='real')
    _extras(tree, out / 'extras')


def run_worker(tree, out, extras_only=False):
    env = {key: value for key, value in os.environ.items() if not key.startswith('BW_') and key != 'PYTHONPATH'}
    env.update(PYTHONHASHSEED='0', PYTHONDONTWRITEBYTECODE='1', BW_NO_CHROME='1')
    command = [sys.executable, str(Path(__file__).resolve()), '--render', str(tree), str(out)]
    if extras_only:
        command.append('--extras-only')
    done = subprocess.run(command, cwd=tree, env=env, capture_output=True, text=True, timeout=1800)
    if done.returncode:
        raise CompareError(f'rendering {tree} failed:\n{done.stdout[-3000:]}{done.stderr[-6000:]}')


# ---------- comparing ----------

# The version of one of the app's own assets: a path with /static/ in it. `?v=` elsewhere is data and is compared.
_ASSET_VERSION = re.compile(r'(/static/[^"\'\s<>\\)?#]*\?v=)[0-9A-Za-z]+')
# A time with its zone; one without a zone cannot be placed in the run.
_STAMP = re.compile(r'\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)')


def _clock(match, run):
    """'<now>' for a stamp taken during the run, else the stamp as it stands.

    A fixed stamp could only be hidden when it lay inside the minutes of the run, which the demo's fixed past dates do not.
    """
    try:
        stamp = dt.datetime.fromisoformat(match[0])
    except ValueError:
        return match[0]
    start, end = run
    # The stamp may be cut to whole milliseconds or seconds, so the start is cut the same way.
    cut = start.microsecond // 1000 * 1000 if stamp.microsecond else 0
    return '<now>' if start.replace(microsecond=cut) <= stamp <= end else match[0]


def _even(name, text, run):
    """Each rule hides one kind of change, and nothing else is hidden."""
    text = re.sub(r'· \d+ms</span>', '· 0ms</span>', text)    # the render time in the footer
    text = _ASSET_VERSION.sub(r'\g<1>0', text)                # content hashes in the demo, file times in the app
    text = _STAMP.sub(lambda match: _clock(match, run), text)  # the real clock
    if name.startswith('extras/'):                            # the temporary folder of the stores
        text = re.sub(r'(?:/[\w.+-]+)*/bw-compare-[a-z0-9_]+', '<tmp>', text)
    return text


def _files(folder):
    found = {}
    for top in ('demo', 'extras'):
        for path in (folder / top).rglob('*'):
            name = path.relative_to(folder).as_posix()
            if path.is_file() and path.suffix in ('.html', '.json') and 'static' not in name.split('/'):
                found[name] = path
    return found


def _difference(one, two):
    """A unified diff without context lines, each line cut around the first difference."""
    lines = list(difflib.unified_diff(one.splitlines(), two.splitlines(), lineterm='', n=0))[2:]
    removed = next((line[1:] for line in lines if line.startswith('-')), '')
    added = next((line[1:] for line in lines if line.startswith('+')), '')
    at = 0
    while at < min(len(removed), len(added)) and removed[at] == added[at]:
        at += 1
    start = max(0, at - 60)
    shown = [line if line.startswith('@@') else line[:1] + line[1:][start:start + 150] for line in lines[:MAX_LINES]]
    if len(lines) > MAX_LINES:
        shown.append(f'... and {len(lines) - MAX_LINES} more lines')
    return shown


def report(base, head, run, required=tuple(f'extras/{name}' for name in EXTRAS), pages=True):
    """Compare two rendered sides, print what differs and return the exit code. `run` is (start, end) of the rendering, aware UTC times."""
    sides = {'base': _files(Path(base)), 'checkout': _files(Path(head))}
    broken = False
    for side, files in sides.items():
        if pages and not any(name.startswith('demo/') and name.endswith('.html') for name in files):
            print(f'Error: the {side} side rendered no pages')
            broken = True
        missing = [name for name in required if name not in files]
        if missing:
            print(f'Error: the {side} side lacks the extra pages {", ".join(missing)}')
            broken = True
    if broken:
        return 1
    one, two = sides['base'], sides['checkout']
    differing = []
    for name in sorted(set(one) | set(two)):
        if name not in one or name not in two:
            differing.append((name, [f'only in the {"base" if name in one else "checkout"}']))
            continue
        before, after = (_even(name, side[name].read_text(encoding='utf-8'), run) for side in (one, two))
        if before != after:
            differing.append((name, _difference(before, after) or ['the line ends differ']))
    for name, lines in differing[:MAX_FILES]:
        print(name)
        print('\n'.join(lines))
    if len(differing) > MAX_FILES:
        print(f'and {len(differing) - MAX_FILES} more files')
    if differing:
        print(f'{len(differing)} files differ')
        return 1
    extras = sum(name.startswith('extras/') for name in one)
    html = sum(name.startswith('demo/') and name.endswith('.html') for name in one)
    reads = sum(name.startswith('demo/data/') for name in one)
    print(f'{html} pages, {reads} saved reads and {extras} extra pages are the same')
    return 0


def _unpack(commit, target):
    """The files of a commit, without a worktree: nothing is written to .git."""
    if commit.startswith('-'):
        raise CompareError(f'{commit!r} is not a commit')
    done = subprocess.run(['git', '-C', str(ROOT), 'archive', '--format=tar', commit], capture_output=True)
    if done.returncode:
        raise CompareError(f'git archive {commit} failed: {done.stderr.decode("utf-8", "replace").strip()}')
    target.mkdir()
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
        archive.extractall(target, filter='data')


def main(argv):
    if argv[:1] == ['--render']:
        render(argv[1], argv[2], '--extras-only' in argv[3:])
        return 0
    parser = argparse.ArgumentParser(description='Prove that the English pages of this checkout are the ones of a commit.')
    parser.add_argument('base')
    parser.add_argument('--extras-only', action='store_true', help='leave the demo out; only the extra pages')
    args = parser.parse_args(argv)
    try:
        with tempfile.TemporaryDirectory(prefix='bw-english-') as scratch:
            scratch = Path(scratch)
            _unpack(args.base, scratch / 'tree')
            start = dt.datetime.now(dt.timezone.utc)
            run_worker(scratch / 'tree', scratch / 'base', args.extras_only)
            run_worker(ROOT, scratch / 'checkout', args.extras_only)
            run = (start, dt.datetime.now(dt.timezone.utc))
            return report(scratch / 'base', scratch / 'checkout', run, pages=not args.extras_only)
    except CompareError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    if sys.argv[1:2] != ['--render']:    # the worker already runs on the interpreter that was chosen
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import venv_python
        venv_python.ensure()
    sys.exit(main(sys.argv[1:]))
