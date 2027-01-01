"""Tests for the Instruction folder section and routes (#1995)."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess

from flask import Flask
from flask_login import LoginManager
import pytest

from brickwork.core import add, collection, errors, instruction_folder_page as page, instruction_scan, media, models3d
from brickwork.core.instruction_folder import Match
from brickwork.web import instruction_folder_views as folder_views, ported, views

ROOT = Path(__file__).resolve().parents[1]


def _make_db():
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.executescript('''
        CREATE TABLE item (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, merged_into INTEGER);
        CREATE TABLE copy (id TEXT PRIMARY KEY, item_id INTEGER NOT NULL, archived_at TEXT);
        CREATE TABLE wish (id TEXT PRIMARY KEY, item_id INTEGER NOT NULL, archived_at TEXT);
        CREATE TABLE instruction_file (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL,
            path TEXT NOT NULL,
            label TEXT,
            added_at TEXT,
            archived_at TEXT
        );
        CREATE TABLE instruction_folder_file (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL UNIQUE,
            size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            file_id INTEGER,
            ignored_at TEXT,
            missing_at TEXT
        );
        CREATE TABLE job (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            kind TEXT NOT NULL,
            state TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}',
            via TEXT,
            actor TEXT,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE job_step (
            job_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            position INTEGER NOT NULL,
            state TEXT NOT NULL DEFAULT 'queued',
            sources TEXT NOT NULL DEFAULT '[]',
            count INTEGER NOT NULL DEFAULT 0,
            total INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            error_code TEXT,
            updated_at TEXT
        );
        ATTACH ':memory:' AS catalogue;
        CREATE TABLE catalogue.item (
            id INTEGER PRIMARY KEY,
            kind TEXT NOT NULL,
            born_key TEXT,
            retired_at TEXT
        );
    ''')
    return db


def _add_set(db, item_id, born_key, *, owned=False, wished=False):
    db.execute("INSERT INTO catalogue.item(id,kind,born_key) VALUES(?,'set',?)", (item_id, born_key))
    db.execute("INSERT INTO item(id,kind) VALUES(?,'set')", (item_id,))
    if owned:
        db.execute("INSERT INTO copy(id,item_id) VALUES(?,?)", (f'c-{item_id}', item_id))
    if wished:
        db.execute("INSERT INTO wish(id,item_id) VALUES(?,?)", (f'w-{item_id}', item_id))


def _fake_collection_sets(db, *, wished=False):
    ids = {row[0] for row in db.execute('SELECT item_id FROM copy WHERE archived_at IS NULL')}
    if wished:
        ids |= {row[0] for row in db.execute('SELECT item_id FROM wish WHERE archived_at IS NULL')}
    return ids


@pytest.fixture
def world(monkeypatch, tmp_path):
    db = _make_db()
    missing_dir = tmp_path / 'no-such-folder'
    monkeypatch.setenv('BW_INSTRUCTION_FOLDER', str(missing_dir))
    monkeypatch.setattr(add, 'require_catalogue', lambda _db: None)
    monkeypatch.setattr(models3d, 'collection_sets', _fake_collection_sets)
    return db, tmp_path, missing_dir


@pytest.fixture
def client_env(world, monkeypatch):
    db, tmp_path, missing_dir = world
    app = Flask(__name__, template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
    app.secret_key = 'test-secret'
    app.config['LOGIN_DISABLED'] = True
    login = LoginManager()
    login.init_app(app)
    login.user_loader(lambda _uid: None)
    app.register_blueprint(views.web_page)
    ported.install(app)

    @contextmanager
    def open_col(*, read_only=False, require_catalogue=True):
        yield db

    monkeypatch.setattr(folder_views, 'open_collection', open_col)
    monkeypatch.setattr(views, 'bw_collection_editable', lambda: True)
    return app, app.test_client(), db, tmp_path, missing_dir


def _insert_job(db, state, step_state, *, count=0, error=None, updated_at='2026-12-28T18:40:00Z'):
    job_id = db.execute(
        "INSERT INTO job(source,kind,state,payload,created_at,updated_at) VALUES('import',?,?,'{}',?,?)",
        (instruction_scan.KIND, state, updated_at, updated_at),
    ).lastrowid
    db.execute(
        'INSERT INTO job_step(job_id,name,position,state,count,error,updated_at) VALUES(?,?,0,?,?,?,?)',
        (job_id, instruction_scan.STEP, step_state, count, error, updated_at),
    )
    return job_id


def _render_section(app, folder, *, can_edit=True):
    with app.app_context(), app.test_request_context('/manage/instructions'):
        return app.jinja_env.get_template('web/toni/web/instruction_folder_section.html').render(
            folder=folder, can_edit=can_edit, csrf_token='tok', only_rows=False,
        )


def test_new_routes_are_in_ported():
    assert 'web.bw_instruction_folder_state' in ported.PORTED
    assert 'web.bw_instruction_folder_files' in ported.PORTED
    assert 'web.bw_instruction_folder_sets' in ported.PORTED


def test_state_a_no_folder(client_env):
    app, _, db, _, _ = client_env
    st = page.state(db)
    assert st['folder'] is False
    assert st['status'] == 'none'
    html = _render_section(app, st)
    assert 'No instruction folder is connected. Mount a folder with your PDFs into Brick Work, then scan it here.' in html
    assert 'How to connect a folder' in html
    assert 'docs/how-to/add-a-box-or-instructions.md#read-pdfs-from-a-folder' in html
    assert '<button' not in html


def test_state_b_connected_never_scanned(client_env, monkeypatch):
    app, _, db, tmp_path, _ = client_env
    folder = tmp_path / 'instructions'
    folder.mkdir()
    monkeypatch.setenv('BW_INSTRUCTION_FOLDER', str(folder))
    st = page.state(db)
    assert st['folder'] is True
    assert st['status'] == 'never'
    html = _render_section(app, st)
    assert 'Folder connected. Not scanned yet.' in html
    assert 'Scan the folder' in html


def test_state_c_scanning(client_env):
    app, client, db, _, _ = client_env
    _insert_job(db, 'running', 'running', count=0)
    st0 = page.state(db)
    assert st0['status'] == 'scanning'
    assert st0['scanning_count'] == 0
    html0 = _render_section(app, st0)
    assert 'Scanning the instruction folder' in html0
    assert 'so far' not in html0
    assert 'disabled' in html0
    assert 'role="progressbar"' in html0

    db.execute('UPDATE job_step SET count=640')
    resp = client.get('/manage/instructions/folder/state')
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['status'] == 'scanning'
    assert body['found'] == 640
    assert 'Scanning the instruction folder · 640 PDFs so far' in body['html']
    html640 = _render_section(app, page.state(db))
    assert 'Scanning the instruction folder · 640 PDFs so far' in html640


def test_state_d_failed_keeps_lists_visible(client_env):
    app, _, db, _, _ = client_env
    _add_set(db, 1, '6085-1', owned=True)
    _add_set(db, 2, '6085-2')
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns) VALUES('Castle/6085.pdf',10,1)")
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns,ignored_at) VALUES('Old/skip.pdf',10,1,'2026-12-28')")
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns,missing_at) VALUES('Old/gone.pdf',10,1,'2026-12-28')")
    _insert_job(db, 'failed', 'failed', error='The instruction folder cannot be opened. Nothing was changed.')

    st = page.state(db)
    assert st['status'] == 'failed'
    assert st['message'] == 'The instruction folder cannot be opened. Nothing was changed.'
    html = _render_section(app, st)
    assert 'Scan again' in html
    assert 'The instruction folder cannot be opened. Nothing was changed.' in html
    assert '<svg' in html
    assert '6085.pdf' in html
    assert 'Ignored · 1' in html
    assert 'Missing · 1' in html


def test_state_e_all_assigned(client_env):
    app, _, db, _, _ = client_env
    _add_set(db, 1, '6085-1', owned=True)
    fid = db.execute("INSERT INTO instruction_file(item_id,path,label) VALUES(1,'data/instructions/folder/a.pdf','A')").lastrowid
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns,file_id) VALUES('a.pdf',10,1,?)", (fid,))
    _insert_job(db, 'done', 'done', count=1)

    st = page.state(db)
    assert st['status'] == 'done'
    assert st['found'] == 1
    assert st['linked'] == 1
    assert st['to_assign'] == 0
    assert st['suggested'] == 0
    html = _render_section(app, st)
    assert 'Last scan ' in html
    assert '0 to assign' in html
    assert 'Every PDF belongs to a set or is ignored.' in html
    assert 'Assign all suggested' not in html


def test_state_f_and_g_markup_and_read_only(client_env, monkeypatch):
    app, client, db, _, _ = client_env
    _add_set(db, 1, '6085-1', owned=True)
    _add_set(db, 2, '6085-2')
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns) VALUES('Castle/6085.pdf',10,1)")
    _insert_job(db, 'done', 'done', count=1)

    tpl = (ROOT / 'templates/web/toni/web/bw_admin.html').read_text()
    assert 'id="bw-folder-sheet-title">Choose a set</h2>' in tpl
    assert 'data-bw-folder-note' in tpl
    assert 'data-bw-folder-undo' in tpl
    assert 'data-bw-folder-assign disabled' in tpl
    assert 'bw-instructions.css' in tpl
    assert 'bw-instructions.js' in tpl

    monkeypatch.setattr(views, 'bw_collection_editable', lambda: False)
    resp = client.get('/manage/instructions/folder/state')
    assert resp.status_code == 200
    html = resp.get_json()['html']
    assert 'To assign · 1' in html
    assert '6085.pdf' in html
    assert '<button' not in html
    assert '<form' not in html

    files_resp = client.get('/manage/instructions/folder/files?which=open&offset=0&limit=5')
    assert files_resp.status_code == 200
    assert '<button' not in files_resp.get_data(as_text=True)


def test_state_does_not_list_folder_files(world, monkeypatch):
    db, tmp_path, _ = world
    folder = tmp_path / 'folder'
    folder.mkdir()
    (folder / 'secret.pdf').write_bytes(b'%PDF-1.4')
    monkeypatch.setenv('BW_INSTRUCTION_FOLDER', str(folder))

    def fail_scandir(_path):
        raise AssertionError('state() must not list files inside the folder')

    with monkeypatch.context() as patched:                    # undone before pytest clears its folders, which lists them
        patched.setattr(os, 'scandir', fail_scandir)
        assert page.state(db)['folder'] is True


def test_reason_texts_and_actions(world):
    db, _, _ = world
    assert page.reason_text(Match('listed', None, ('6085-1', '6085-2'), 'versions')) == 'Several versions: 6085-1, 6085-2.'
    assert page.reason_text(
        Match('suggested', '6085-1', ('6085-1', '6085-2'), 'versions'),
        owned=frozenset({'6085-1'}),
    ) == 'Several versions: 6085-1, 6085-2. You own 6085-1.'
    assert page.reason_text(
        Match('suggested', '6085-1', ('6085-1', '6085-2'), 'versions'),
        owned=frozenset({'6085-1'}),
        wished_only=frozenset({'6085-1'}),
    ) == 'Several versions: 6085-1, 6085-2. 6085-1 is on your wishlist.'
    assert page.reason_text(
        Match('listed', None, ('6085-1', '6085-2'), 'versions'),
        owned=frozenset({'6085-1', '6085-2'}),
    ) == 'Several versions: 6085-1, 6085-2. You own 6085-1 and 6085-2.'
    assert page.reason_text(
        Match('listed', None, ('6085-1', '6085-2'), 'versions'),
        owned=frozenset({'6085-1', '6085-2'}),
        wished_only=frozenset({'6085-1', '6085-2'}),
    ) == 'Several versions: 6085-1, 6085-2. 6085-1 and 6085-2 are on your wishlist.'
    many = tuple(f'100-{n}' for n in range(1, 9))
    assert page.reason_text(Match('listed', None, many, 'versions')) == (
        'Several versions: 100-1, 100-2, 100-3, 100-4, 100-5, 100-6 and 2 more.'
    )
    assert page.reason_text(Match('listed', None, ('6090-1',), 'unclear_version')) == 'The version is not clear.'
    assert page.reason_text(
        Match('suggested', '6090-1', ('6090-1', '6090-2'), 'unclear_version'),
        owned=frozenset({'6090-1'}),
    ) == 'The version is not clear. You own 6090-1.'
    assert page.reason_text(
        Match('suggested', '6090-1', ('6090-1', '6090-2'), 'unclear_version'),
        owned=frozenset({'6090-1'}),
        wished_only=frozenset({'6090-1'}),
    ) == 'The version is not clear. 6090-1 is on your wishlist.'
    assert page.reason_text(Match('listed', None, ('10305-1',), 'not_owned')) == (
        'You do not own this set and it is not on your wishlist.'
    )
    assert page.reason_text(Match('listed', None, (), 'year')) == 'This may be a year.'
    assert page.reason_text(Match('listed', None, (), 'no_number')) == 'No set number in the name.'
    assert page.reason_text(Match('listed', None, (), 'several')) == 'The name holds more than one set number.'
    assert page.reason_text(Match('listed', None, (), 'disagree')) == 'The file and its folder name different sets.'
    assert page.reason_text(Match('listed', None, (), 'unknown_version')) == 'The catalogue does not know this version.'
    assert page.reason_text(Match('matched', '6085-1', ('6085-1',), 'number')) == 'The name has the set number 6085-1.'

    _add_set(db, 1, '6085-1', owned=True)
    _add_set(db, 2, '6085-2')
    _add_set(db, 3, '10305-1')
    db.executemany(
        'INSERT INTO instruction_folder_file(path,size,mtime_ns) VALUES(?,10,1)',
        [('6085.pdf',), ('10305-1.pdf',), ('misc.pdf',)],
    )
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns,ignored_at) VALUES('ign.pdf',10,1,'2026-12-28')")
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns,missing_at) VALUES('miss.pdf',10,1,'2026-12-28')")

    open_rows = {row['name']: row for row in page.files(db, 'open', 0, 10)['rows']}
    assert open_rows['6085.pdf']['primary']['label'] == 'Assign to 6085-1'
    assert open_rows['6085.pdf']['secondary']['label'] == 'Other set'
    assert open_rows['6085.pdf']['can_ignore'] is True
    assert open_rows['10305-1.pdf']['primary'] == {'kind': 'assign', 'label': 'Assign anyway', 'number': '10305-1'}
    assert open_rows['10305-1.pdf']['secondary'] is None
    assert open_rows['misc.pdf']['primary'] == {'kind': 'choose', 'label': 'Choose a set'}
    assert open_rows['misc.pdf']['folder'] == ''

    ignored_rows = page.files(db, 'ignored', 0, 10)['rows']
    assert ignored_rows[0]['can_stop_ignoring'] is True
    assert ignored_rows[0]['primary'] is None

    missing_rows = page.files(db, 'missing', 0, 10)['rows']
    assert missing_rows[0]['primary'] is None
    assert missing_rows[0]['can_ignore'] is False
    assert missing_rows[0]['can_stop_ignoring'] is False


def test_counts_from_table_and_archived_linked_excluded(world):
    db, _, _ = world
    _add_set(db, 1, '6085-1', owned=True)
    live_fid = db.execute("INSERT INTO instruction_file(item_id,path,label) VALUES(1,'a','A')").lastrowid
    arch_fid = db.execute("INSERT INTO instruction_file(item_id,path,label,archived_at) VALUES(1,'b','B','2026-12-28')").lastrowid
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns,file_id) VALUES('a.pdf',10,1,?)", (live_fid,))
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns,file_id) VALUES('b.pdf',10,1,?)", (arch_fid,))
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns,file_id,missing_at) VALUES('c.pdf',10,1,?,'2026-12-28')", (live_fid,))
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns,ignored_at) VALUES('d.pdf',10,1,'2026-12-28')")
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns,ignored_at,missing_at) VALUES('e.pdf',10,1,'2026-12-28','2026-12-28')")
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns) VALUES('f.pdf',10,1)")

    st = page.state(db)
    assert (st['found'], st['linked'], st['to_assign'], st['ignored'], st['missing']) == (4, 1, 1, 1, 2)


def test_escaping_and_files_route_bounds(client_env):
    _, client, db, _, _ = client_env
    _add_set(db, 1, '6085-1', owned=True)
    db.executemany(
        'INSERT INTO instruction_folder_file(path,size,mtime_ns) VALUES(?,10,1)',
        [(f'dir/{n:02}-misc.pdf',) for n in range(12)] + [('<img src=x onerror=1>.pdf',)],
    )
    resp = client.get('/manage/instructions/folder/files?which=open&offset=0&limit=30')
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert '<img src=x' not in body
    assert '&lt;img src=x onerror=1&gt;.pdf' in body

    assert client.get('/manage/instructions/folder/files?which=bogus').status_code == 400
    assert client.get('/manage/instructions/folder/files?which=open&offset=-1').status_code == 400
    assert client.get('/manage/instructions/folder/files?which=open&offset=abc').status_code == 400
    assert client.get('/manage/instructions/folder/files?which=open&limit=0').status_code == 400
    assert client.get('/manage/instructions/folder/files?which=open&limit=abc').status_code == 400
    assert client.get('/manage/instructions/folder/files?which=open&offset=0&limit=999').status_code == 200


def test_mark_booklets_and_missing_linked_file(client_env):
    _, _, db, _, _ = client_env
    _add_set(db, 1, '6085-1', owned=True)
    f_live = db.execute("INSERT INTO instruction_file(item_id,path,label) VALUES(1,'a','A')").lastrowid
    f_miss = db.execute("INSERT INTO instruction_file(item_id,path,label) VALUES(1,'b','B')").lastrowid
    f_up = db.execute("INSERT INTO instruction_file(item_id,path,label) VALUES(1,'c','C')").lastrowid
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns,file_id) VALUES('a.pdf',10,1,?)", (f_live,))
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns,file_id,missing_at) VALUES('b.pdf',10,1,?,'2026-12-28')", (f_miss,))

    data = {
        'booklets': [{'files': [{'id': f_live, 'label': 'A'}, {'id': f_miss, 'label': 'B'}, {'id': f_up, 'label': 'C'}]}],
        'files': [],
    }
    page.mark_booklets(db, data)
    files = data['booklets'][0]['files']
    assert (files[0]['from_folder'], files[0]['folder_missing']) == (True, False)
    assert (files[1]['from_folder'], files[1]['folder_missing']) == (True, True)
    assert (files[2]['from_folder'], files[2]['folder_missing']) == (False, False)

    tpl_src = (ROOT / 'templates/web/toni/web/bw_admin.html').read_text()
    assert 'From your folder' in tpl_src
    assert 'Not in the folder now · it opens again when the file is back' in tpl_src
    assert '{% if f.from_folder %}' in tpl_src


def test_works_without_catalogue(client_env, monkeypatch):
    _, client, db, _, _ = client_env

    def no_cat(_db):
        raise errors.CatalogueNotLoaded('No catalogue loaded')

    monkeypatch.setattr(add, 'require_catalogue', no_cat)
    db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns) VALUES('Castle/6085.pdf',10,1)")

    st = page.state(db)
    assert st['catalogue_loaded'] is False
    assert st['to_assign'] == 1
    assert st['suggested'] == 0
    assert st['files'][0]['primary']['label'] == 'Choose a set'

    assert client.get('/manage/instructions/folder/state').status_code == 200
    assert client.get('/manage/instructions/folder/files?which=open&offset=0&limit=5').status_code == 200


def test_read_folder_progress_callback(world, tmp_path):
    db, _, _ = world
    folder = tmp_path / 'pdfs'
    folder.mkdir()
    for index in range(1001):
        (folder / f'{index:04d}.pdf').write_bytes(b'')
    seen = []
    found = instruction_scan.read_folder(db, folder, progress=lambda count: seen.append((count, db.in_transaction)))
    assert len(found.files) == 1001
    assert seen == [(500, False), (1000, False)]


def test_scan_supports_two_arg_read_folder_stub(world, monkeypatch):
    db, _, _ = world
    monkeypatch.setattr(
        instruction_scan,
        'read_folder',
        lambda _db, _folder=None: instruction_scan.Found({}, 0, True, False, True),
    )
    result = instruction_scan.scan(db)
    assert result['found'] == 0


def test_the_matcher_runs_once_for_many_rows(world, monkeypatch):
    db, _, _ = world
    _add_set(db, 1, '6085-1', owned=True)
    _add_set(db, 2, '6085-2')
    # Prefix the folder with a letter so no folder name parses as a bare set number.
    db.executemany(
        'INSERT INTO instruction_folder_file(path,size,mtime_ns) VALUES(?,10,1)',
        [(f'f{n:05}/6085.pdf',) for n in range(20_000)],
    )
    counter = {'builds': 0}
    seen_suggested = []
    real_matcher = instruction_scan._matcher
    real_suggested = instruction_scan.suggested

    def counting_matcher(conn):
        counter['builds'] += 1
        return real_matcher(conn)

    def spying_suggested(rows):
        result = real_suggested(rows)
        seen_suggested.append(len(result))
        return result

    monkeypatch.setattr(instruction_scan, '_matcher', counting_matcher)
    monkeypatch.setattr(instruction_scan, 'suggested', spying_suggested)
    state = page.state(db)
    assert counter['builds'] == 1
    assert len(state['files']) == 5
    assert state['to_assign'] == 20_000
    assert seen_suggested == [state['suggested']]
    assert state['suggested'] == 20_000
    assert state['files'][0]['why'] == 'Several versions: 6085-1, 6085-2. You own 6085-1.'


def test_js_syntax_and_minimal_document_if_node_available():
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    js_path = ROOT / 'static/web/toni/bw-instructions.js'
    result = subprocess.run([node, '--check', str(js_path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    smoke = subprocess.run(
        [
            node,
            '-e',
            "const fs=require('fs'),vm=require('vm');"
            "const code=fs.readFileSync(process.argv[1],'utf8');"
            "vm.runInNewContext(code,{window:{},document:{querySelector:()=>null},localStorage:{},location:{href:'http://localhost/'},history:{},URL,URLSearchParams,matchMedia:()=>({matches:false}),setTimeout,clearTimeout});",
            str(js_path),
        ],
        capture_output=True,
        text=True,
    )
    assert smoke.returncode == 0, smoke.stderr


def test_js_folder_interactions_if_node_available():
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    js_path = ROOT / 'static/web/toni/bw-instructions.js'
    harness = r'''
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const code = fs.readFileSync(process.argv[1], 'utf8');

function mkEl(tag, attrs = {}) {
  const listeners = {};
  const el = {
    tagName: tag.toUpperCase(),
    dataset: { ...(attrs.dataset || {}) },
    hidden: !!attrs.hidden,
    disabled: !!attrs.disabled,
    open: !!attrs.open,
    value: attrs.value || '',
    textContent: '',
    innerHTML: '',
    children: [],
    parentElement: null,
    focused: false,
    offsetParent: {},
    addEventListener(type, fn, cap) {
      listeners[type] = listeners[type] || [];
      listeners[type].push(fn);
    },
    emit(type, ev = {}) {
      ev.target = ev.target || el;
      ev.preventDefault = ev.preventDefault || (() => { ev.defaultPrevented = true; });
      for (const fn of (listeners[type] || [])) fn(ev);
    },
    focus() { el.focused = true; doc.activeElement = el; },
    showModal() { el.open = true; },
    close() { el.open = false; },
    removeAttribute(k) { if (k === 'open') el.open = false; },
    setAttribute(k, v) { if (k === 'open') el.open = true; },
    appendChild(child) { child.parentElement = el; el.children.push(child); },
    replaceChildren(...kids) { el.children = kids; },
    after(node) { if (el.parentElement) el.parentElement.afterNode = node; },
    remove() { el.removed = true; },
    matches(sel) { return (attrs.matches || []).includes(sel); },
    closest(sel) { return (attrs.closest && attrs.closest[sel]) || null; },
    querySelector(sel) { return (attrs.qs && attrs.qs[sel]) || null; },
    querySelectorAll(sel) { return (attrs.qsa && attrs.qsa[sel]) || []; },
  };
  return el;
}


const section = mkEl('section', { dataset: { bwFolderStatus: 'scanning' } });
const heading = mkEl('h2'), progText = mkEl('p'), openList = mkEl('div');
openList.parentElement = section;
let slotHtml = '';
const slot = mkEl('div', { qs: { '[data-bw-folder-section]': section, 'h2': heading, '[data-bw-folder-progress-text]': progText, '[data-bw-folder-list="open"]': openList } });
slot.contains = () => false;
// As in a browser, new markup brings its own status.
Object.defineProperty(slot, 'innerHTML', { get: () => slotHtml, set(html) { slotHtml = html; section.dataset.bwFolderStatus = html.startsWith('scanning') ? 'scanning' : 'done'; } });
const names = ['note', 'note-text', 'undo', 'dialog', 'sheet-sub', 'sheet-close', 'search', 'search-msg', 'picks', 'assign'];
const parts = Object.fromEntries(names.map((n) => [n, mkEl('div', { hidden: n === 'undo' || n === 'note' })]));
const root = mkEl('div', {
  dataset: { csrf: 'tok', stateUrl: '/state', filesUrl: '/files', searchUrl: '/sets', undoUrl: '/undo' },
  qs: { '[data-bw-folder-slot]': slot, ...Object.fromEntries(names.map((n) => [`[data-bw-folder-${n}]`, parts[n]])) },
});

const timers = [], docListeners = {}, asked = [], replies = {}, storage = { 'bw-folder-note': '{"message":"Ignored","event":7}' };
let hidden = false, reloads = 0, active = null;
const doc = {
  get activeElement() { return active; }, set activeElement(v) { active = v; },
  get hidden() { return hidden; },
  querySelector(sel) { return sel === '[data-bw-folder-root]' ? root : null; },
  addEventListener(type, fn) { (docListeners[type] = docListeners[type] || []).push(fn); },
  createElement(tag) {
    const made = mkEl(tag);
    if (tag === 'template') made.content = { querySelectorAll: () => [mkEl('div')], querySelector: () => null };
    return made;
  },
};
class Failure extends Error {}
const answer = async (url) => {
  asked.push(url);
  const reply = replies[url.split('?')[0]];
  if (reply instanceof Error) throw reply;
  return typeof reply === 'function' ? reply(url) : reply;
};
const window = { BrickRequest: {
  read: answer, send: answer, say: (error, task) => `${error.message} (${task})`,
  el: (tag, text) => { const made = mkEl(tag); if (text != null) made.textContent = String(text); made.append = (...kids) => made.children.push(...kids); return made; },
} };
vm.runInNewContext(code, {
  window, document: doc, URLSearchParams, URL, history: {}, localStorage: {}, matchMedia: () => ({ matches: false }),
  location: { href: 'http://localhost/', reload() { reloads += 1; } },
  sessionStorage: { getItem: (k) => storage[k] || null, setItem: (k, v) => { storage[k] = v; }, removeItem: (k) => { delete storage[k]; } },
  FormData: function () { this.append = () => {}; },
  setTimeout: (fn, ms) => { timers.push({ fn, ms, cleared: false }); return timers.length; },
  clearTimeout: (id) => { if (timers[id - 1]) timers[id - 1].cleared = true; },
});
const settle = () => new Promise((r) => setImmediate(() => setImmediate(r)));
const live = () => timers.filter((x) => !x.cleared && x.ms === 2000);
const poll = async () => { const next = live().pop(); next.cleared = true; await next.fn(); await settle(); };

(async () => {
  // The note of the change before the reload is shown once, with its Undo.
  assert.strictEqual(parts['note-text'].textContent, 'Ignored');
  assert.strictEqual(parts.undo.hidden, false);
  assert.strictEqual(parts.note.focused, true);
  assert.strictEqual(storage['bw-folder-note'], undefined);

  // Polling runs while the scan runs, and not on a hidden tab.
  assert.strictEqual(live().length, 1);
  hidden = true; docListeners.visibilitychange[0]();
  assert.strictEqual(live().length, 0);
  hidden = false; docListeners.visibilitychange[0]();
  replies['/state'] = { status: 'scanning', found: 1500, html: 'x' };
  await poll();
  assert.strictEqual(progText.textContent, 'Scanning the instruction folder · 1,500 PDFs so far');

  // It gives up after five failures in a row, and at once when signed out.
  replies['/state'] = new Failure('Offline');
  for (let n = 0; n < 5; n += 1) await poll();
  assert.strictEqual(live().length, 0);
  assert.strictEqual(parts['note-text'].textContent, 'Offline (read)');
  assert.strictEqual(parts.undo.hidden, true);
  docListeners.visibilitychange[0]();
  replies['/state'] = Object.assign(new Failure('Signed out'), { login: true });
  await poll();
  assert.strictEqual(live().length, 0);

  // A finished scan reads the page again, but not under a field someone is typing in.
  docListeners.visibilitychange[0]();
  replies['/state'] = { status: 'done', found: 1, html: 'done-html' };
  active = { tagName: 'INPUT' };
  await poll();
  assert.strictEqual(reloads, 0);
  assert.strictEqual(slot.innerHTML, 'done-html');
  assert.strictEqual(section.dataset.bwFolderStatus, 'done');
  const before = asked.length;
  await poll();                                    // still typing: it waits, and asks the server nothing
  assert.strictEqual(reloads, 0);
  active = null;
  await poll();
  assert.strictEqual(reloads, 1);
  assert.strictEqual(asked.length, before);

  // Scan: the section turns to scanning at once and keeps the focus. A lost connection gives the button back.
  section.dataset.bwFolderStatus = 'done';
  const scanBtn = mkEl('button'), scan = mkEl('form', { matches: ['[data-bw-folder-scan-form]'], qs: { 'button[type="submit"]': scanBtn } });
  scan.action = '/scan';
  replies['/scan'] = {};
  replies['/state'] = () => { section.dataset.bwFolderStatus = 'scanning'; return { status: 'scanning', found: 0, html: 'scanning-html' }; };
  section.dataset.bwFolderStatus = 'done';
  root.emit('submit', { target: scan });
  await settle();
  assert.strictEqual(heading.focused, true);
  assert.strictEqual(live().length, 1);
  const looks = asked.length;                      // a reload was still due from the scan before: the new one is followed all the same
  await poll();
  assert.strictEqual(asked.length, looks + 1);
  assert.strictEqual(reloads, 1);
  replies['/scan'] = new Failure('Offline');
  root.emit('submit', { target: scan });
  await settle();
  assert.strictEqual(scanBtn.disabled, false);

  // A scan that is over before the first look reads the page again too.
  section.dataset.bwFolderStatus = 'done';
  replies['/scan'] = {};
  replies['/state'] = { status: 'done', found: 1, html: 'done-html' };
  root.emit('submit', { target: scan });
  await settle();
  assert.strictEqual(reloads, 2);

  // A change reloads the page and leaves its note.
  const formBtn = mkEl('button'), form = mkEl('form', { matches: ['[data-bw-folder-form]'], qs: { 'button[type="submit"]': formBtn } });
  form.action = '/ignore';
  replies['/ignore'] = { message: 'Ignored', event_id: 8 };
  root.emit('submit', { target: form });
  await settle();
  assert.strictEqual(reloads, 3);
  assert.deepStrictEqual(JSON.parse(storage['bw-folder-note']), { message: 'Ignored', event: 8 });

  // Show more moves the focus to the first new row.
  const wrap = mkEl('div', { dataset: { which: 'open', offset: '5' }, qs: { '[data-bw-folder-more-btn]': mkEl('button') } });
  replies['/files'] = '<div></div>';
  root.emit('click', { target: { closest: (sel) => (sel === '[data-bw-folder-more-btn]' ? { closest: () => wrap } : null) } });
  await settle();
  assert.ok(asked.includes('/files?which=open&offset=5&limit=30'));
  assert.strictEqual(wrap.removed, true);
  assert.strictEqual(openList.children[0].focused, true);

  // The sheet: focus in the search and back, and a slow older answer never replaces a newer one.
  const trigger = mkEl('button', { dataset: { fileName: 'misc.pdf', fileFolder: 'Castle', assignUrl: '/assign/1' } });
  root.emit('click', { target: { closest: (sel) => (sel === '[data-bw-folder-choose]' ? trigger : null) } });
  assert.strictEqual(parts.dialog.open, true);
  assert.strictEqual(parts['sheet-sub'].textContent, 'misc.pdf · Castle');
  assert.strictEqual(active, parts.search);
  let slow;
  const found = (number) => ({ items: [{ number, name: 'A set', image: 5, theme: 'Castle', year: 1992 }] });
  replies['/sets'] = (url) => (url.includes('old') ? new Promise((r) => { slow = () => r(found('1-1')); }) : found('6085-1'));
  const typed = async (text) => { parts.search.value = text; parts.search.emit('input'); timers[timers.length - 1].fn(); await settle(); };
  await typed('old'); await typed('new'); slow(); await settle();
  assert.strictEqual(parts.picks.children.length, 1);
  const [radio, picture, text] = parts.picks.children[0].children;
  assert.strictEqual(radio.value, '6085-1');
  assert.strictEqual(picture.src, '/manage/images/5?w=320');
  assert.strictEqual(text.children[2].textContent, 'Castle · 1992');
  parts.dialog.emit('cancel');
  assert.strictEqual(parts.dialog.open, false);
  assert.strictEqual(active, trigger);
})().catch((error) => { console.error(error); process.exit(1); });
'''
    result = subprocess.run([node, '-e', harness, str(js_path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_styles_and_template_avoid_frame_classes_and_important():
    css = (ROOT / 'static/web/toni/bw-instructions.css').read_text()
    tpl = (ROOT / 'templates/web/toni/web/instruction_folder_section.html').read_text()
    assert '!important' not in css
    assert not re.search(r'\.v-[a-z]', css)
    assert not re.search(r'\bv-[a-z]', tpl)


def _render_instruction_cards(app, row, *, can_edit=True):
    with app.app_context(), app.test_request_context('/collection/item/1'):
        tpl = app.jinja_env.from_string(
            "{% from 'web/toni/brickwork/collection_modules.html' import instruction_cards with context %}{{ instruction_cards(row) }}"
        )
        return tpl.render(row=row, can_edit=can_edit)


def test_instruction_files_sets_folder_flags(monkeypatch, tmp_path):
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.executescript('''
        CREATE TABLE item (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, born_key TEXT, merged_into INTEGER);
        CREATE TABLE instruction_file (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL,
            path TEXT NOT NULL,
            label TEXT,
            added_at TEXT,
            archived_at TEXT
        );
        CREATE TABLE instruction_folder_file (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL UNIQUE,
            size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            file_id INTEGER,
            ignored_at TEXT,
            missing_at TEXT
        );
    ''')
    db.execute("INSERT INTO item(id,kind,born_key) VALUES(1,'set','6085-1')")
    db.execute("INSERT INTO item(id,kind,born_key) VALUES(2,'instructions','6085-1')")
    upload = tmp_path / 'data/instructions/up.pdf'
    upload.parent.mkdir(parents=True)
    upload.write_bytes(b'x' * 2048)
    monkeypatch.setattr(media, 'media_root', lambda _db: tmp_path)

    f_live = db.execute("INSERT INTO instruction_file(item_id,path,label) VALUES(1,'folder:a.pdf','Booklet 1')").lastrowid
    f_miss = db.execute("INSERT INTO instruction_file(item_id,path,label) VALUES(1,'folder:b.pdf','Booklet 2')").lastrowid
    f_up = db.execute("INSERT INTO instruction_file(item_id,path,label) VALUES(1,'data/instructions/up.pdf','Upload')").lastrowid
    f_arch = db.execute(
        "INSERT INTO instruction_file(item_id,path,label,archived_at) VALUES(1,'folder:c.pdf','Removed','2026-12-28')"
    ).lastrowid
    db.execute('INSERT INTO instruction_folder_file(path,size,mtime_ns,file_id) VALUES(?,?,1,?)', ('a.pdf', 14 * 1024 * 1024, f_live))
    db.execute(
        "INSERT INTO instruction_folder_file(path,size,mtime_ns,file_id,missing_at) VALUES(?,?,1,?,'2026-12-28')",
        ('b.pdf', 5 * 1024 * 1024, f_miss),
    )
    db.execute('INSERT INTO instruction_folder_file(path,size,mtime_ns,file_id) VALUES(?,?,1,?)', ('c.pdf', 1024, f_arch))

    by_item = collection.instruction_files(db, [1, 2])
    assert [f['id'] for f in by_item[1]] == [f_live, f_miss, f_up]
    assert [f['id'] for f in by_item[2]] == [f_live, f_miss, f_up]
    assert not [k for f in by_item[1] for k in f if k.startswith('folder_')]
    live, miss, up = by_item[1]
    assert (live['from_folder'], live['missing_from_folder'], live['size_kb']) == (True, False, 14 * 1024)
    assert (miss['from_folder'], miss['missing_from_folder'], miss['size_kb']) == (True, True, None)
    assert (up['from_folder'], up['missing_from_folder'], up['size_kb']) == (False, False, 2)

    archived = collection.instruction_files(db, [1], archived=True)[1]
    assert [(f['id'], f['from_folder'], f['missing_from_folder']) for f in archived] == [(f_arch, True, False)]


def test_instruction_cards_linked_over_limit_and_missing(client_env):
    app, _, _, _, _ = client_env
    row = {
        'instructions': [
            {'id': 1, 'label': 'Booklet 1 of 3', 'path': 'folder:1.pdf', 'size_kb': 14 * 1024,
             'thumbnail_state': 'ready', 'from_folder': True, 'missing_from_folder': False},
            {'id': 2, 'label': 'Booklet 2 of 3', 'path': 'folder:2.pdf', 'size_kb': 32 * 1024,
             'thumbnail_state': 'pending', 'from_folder': True, 'missing_from_folder': False},
            {'id': 3, 'label': 'Booklet 3 of 3', 'path': 'folder:3.pdf', 'size_kb': None,
             'thumbnail_state': 'pending', 'from_folder': True, 'missing_from_folder': True},
            {'id': 4, 'label': 'At limit', 'path': 'folder:4.pdf', 'size_kb': 20 * 1024,
             'thumbnail_state': 'ready', 'from_folder': True, 'missing_from_folder': False},
        ],
        'archived_instructions': [],
    }
    html = _render_instruction_cards(app, row, can_edit=True)
    assert html.count('From your folder') == 4
    assert html.count('Remove from this set') == 4
    assert html.count('data-bc-action="instruction-archive"') == 4
    assert 'Rename' not in html
    assert '<summary>Archive</summary>' not in html
    assert html.count('No preview · larger than 20 MB') == 1
    assert 'data-file-id="2" data-thumbnail-state="failed"' in html
    assert 'data-file-id="3" data-thumbnail-state="failed"' in html
    assert 'Making preview' not in html
    assert 'Not in the folder now · it opens again when the file is back' in html
    assert '<div class="bc-booklet-tile bc-no-image">No preview</div>' in html
    assert 'Size unavailable' not in html
    assert html.count('>Open</a>') == 3
    assert 'thumbnail=1' in html
    assert 'alt="Page one · At limit"' in html
    assert not re.search(r'\bv-[a-z]', html)

    read_only = _render_instruction_cards(app, row, can_edit=False)
    assert 'From your folder' in read_only
    assert 'Remove from this set' not in read_only
    assert '<form' not in read_only


def test_instruction_cards_single_linked_vs_uploaded_and_archived(client_env):
    app, _, _, _, _ = client_env
    single_linked = {
        'instructions': [
            {'id': 10, 'label': '<img src=x onerror=1>', 'path': 'folder:a.pdf', 'size_kb': 512,
             'thumbnail_state': 'failed', 'from_folder': True, 'missing_from_folder': False},
        ],
        'archived_instructions': [
            {'id': 11, 'label': 'Old linked', 'path': 'folder:old.pdf', 'size_kb': 512,
             'thumbnail_state': 'ready', 'from_folder': True, 'missing_from_folder': False},
        ],
    }
    linked_html = _render_instruction_cards(app, single_linked, can_edit=True)
    assert 'bc-booklet-card' in linked_html
    assert 'Open PDF ·' not in linked_html
    assert 'From your folder' in linked_html
    assert 'Remove from this set' in linked_html
    assert '<div class="bc-booklet-tile bc-no-image">No preview</div>' in linked_html
    assert '<img src=x' not in linked_html
    assert '&lt;img src=x onerror=1&gt;' in linked_html
    assert 'Show archived · 1' in linked_html
    assert 'data-bc-action="instruction-restore"' in linked_html
    assert 'Restore' in linked_html

    for file_item in (
        {'id': 12, 'label': 'Uploaded', 'path': 'data/instructions/u.pdf', 'size_kb': 512,
         'from_folder': False, 'missing_from_folder': False},
        {'id': 13, 'label': 'Legacy', 'path': 'data/instructions/l.pdf', 'size_kb': 512},
    ):
        up_html = _render_instruction_cards(app, {'instructions': [file_item], 'archived_instructions': []}, can_edit=True)
        assert 'Open PDF · ' + file_item['label'] in up_html
        assert 'bc-booklet-card' not in up_html
        assert 'Remove from this set' not in up_html
