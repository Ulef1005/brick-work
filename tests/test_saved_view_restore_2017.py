"""#2017: what the Sets page restores on Back and reload, in Chrome on the page the server renders."""
from contextlib import closing
from pathlib import Path
import subprocess
import threading
import time
from uuid import uuid4

import pytest
from werkzeug.serving import make_server
from werkzeug.wrappers import Request

# The app fixtures come before any `brickwork.web` import, so the web package is loaded the way the other page tests load it.
from tests.app4 import app4, client, coll, csrf, pair, world  # noqa: F401 (fixtures)
from tests import rendered

from brickwork.core import collection, saved_views
from brickwork.core.connect import connect
from brickwork.core.transaction import transaction
from brickwork.store4.connect import now

RUNTIME = Path(__file__).resolve().parent / 'toni_saved_view_restore_browser.cjs'
CLONES = 150   # more than two pages of the Sets list


def shape_rows(monkeypatch, clones=0):
    """Give every set of the fixture a theme and a subtheme, and add copies of the first one for the pager."""
    real = collection.listing

    def listing(db, kind, *args, **kwargs):
        rows = real(db, kind, *args, **kwargs)
        if kind != 'S':
            return rows
        rows = [dict(row, theme='Space', properties={**(row.get('properties') or {}), 'subtheme': {'value': 'Castle'}}) for row in rows]    # the subtheme is a property
        for n in range(clones):
            first = rows[0]
            instances = [dict(i, id=f"{i['id']}-{n}") for i in first.get('instances', ())]
            rows.append(dict(first, id=f"{first.get('id')}-{n}", number=f'9{n:04d}-1', instances=instances))
        return rows

    monkeypatch.setattr(collection, 'listing', listing)


def insert(db, table, values):
    """Insert a row, filling the other required columns of `table` with neutral values."""
    for column in db.execute(f'PRAGMA main.table_info({table})').fetchall():
        _, name, kind, required, default, _ = tuple(column)
        if required and default is None and name not in values:
            values[name] = now() if name.endswith('_at') else 0 if 'INT' in kind.upper() else ''
    names = ','.join(values)
    marks = ','.join('?' * len(values))
    db.execute(f'INSERT INTO main.{table}({names}) VALUES({marks})', tuple(values.values()))


def add_flag(db, name, kind):
    """A flag of `kind` ('status', 'tag' or 'owner') on the first set copy; a live one of that name is reused. Returns its id."""
    found = db.execute('SELECT id FROM main.flag WHERE name=? AND kind=? AND archived_at IS NULL', (name, kind)).fetchone()
    identifier = found[0] if found else uuid4().hex
    copy_id = collection.listing(db, 'S')[0]['instances'][0]['id']
    tables = [r[0] for r in db.execute("SELECT name FROM main.sqlite_master WHERE type='table' ORDER BY name")]
    links = [t for t in tables if any(k[2] == 'flag' for k in db.execute(f'PRAGMA main.foreign_key_list({t})'))]
    links.sort(key=lambda t: 'copy' not in t)
    assert links, 'no table links a flag to a copy'
    columns = [r[1] for r in db.execute(f'PRAGMA main.table_info({links[0]})')]
    flag_column = next(k[3] for k in db.execute(f'PRAGMA main.foreign_key_list({links[0]})') if k[2] == 'flag')
    copy_column = next(c for c in ('copy_id', 'instance_id', 'entity_id', 'target_id') if c in columns)
    link = {flag_column: identifier, copy_column: copy_id}
    link.update({c: 'copy' for c in ('entity', 'entity_type', 'target_type') if c in columns})
    with transaction(db):
        if not found:
            insert(db, 'flag', dict(id=identifier, name=name, kind=kind))
        insert(db, links[0], link)
    on_copy = [f['id'] for row in collection.listing(db, 'S') for i in row['instances'] if i['id'] == copy_id for f in i.get('flags') or ()]
    assert identifier in on_copy, f'the flag did not reach the copy through {links[0]}'
    return identifier


def seed(db, scenario):
    """The saved view the scenario opens. Returns its id."""
    if scenario == 'stored_filter_without_control_is_live':
        checked = add_flag(db, 'Checked', 'status')
        return saved_views.create(db, 'Synthetic view', filters={'subtheme': 'Castle', 'flag': checked})['id']
    if scenario == 'recreated_tag_after_back_is_live':
        old = add_flag(db, 'Vintage', 'tag')
        identifier = saved_views.create(db, 'Synthetic view', filters={'tag': old})['id']
        with transaction(db):
            db.execute('UPDATE main.flag SET archived_at=? WHERE id=?', (now(), old))
        add_flag(db, 'Vintage', 'tag')
        return identifier
    if scenario == 'deleted_target_in_other_tab_shows_deleted_chip':
        rare = add_flag(db, 'Rare', 'status')
        return saved_views.create(db, 'Synthetic view', filters={'flag': rare})['id']
    if scenario == 'pre_deploy_saved_without_gone_keeps_server_gone':
        rare = add_flag(db, 'Rare', 'status')
        identifier = saved_views.create(db, 'Synthetic view', filters={'flag': rare})['id']
        with transaction(db):
            db.execute('UPDATE main.flag SET archived_at=? WHERE id=?', (now(), rare))
        return identifier
    if scenario == 'same_named_flag_and_tag_keep_ids_on_save':
        flag_id = add_flag(db, 'Rare', 'status')
        tag_id = add_flag(db, 'Rare', 'tag')
        return saved_views.create(db, 'Synthetic view', filters={'flag': flag_id, 'tag': tag_id})['id']
    return saved_views.create(db, 'Synthetic view', filters={'theme': 'Space'})['id']


@pytest.fixture
def served(client, pair):
    """The app on a local port; every request goes through the test client, with its session."""
    def application(environ, start_response):
        request = Request(environ)
        if request.method == 'POST' and request.path.startswith('/__test__/archive/'):
            flag_id = request.path.removeprefix('/__test__/archive/')
            with closing(connect(pair)) as db, transaction(db):
                db.execute('UPDATE main.flag SET archived_at=? WHERE id=?', (now(), flag_id))
            body = b'ok'
            start_response('200 OK', [('Content-Type', 'text/plain'), ('Content-Length', str(len(body)))])
            return [body]
        if request.method == 'POST' and request.path.startswith('/__test__/update_view/'):
            view_id = request.path.removeprefix('/__test__/update_view/')
            with closing(connect(pair)) as db:
                before = saved_views.get(db, view_id).get('updated_at')
                saved_views.change(db, view_id, filters={}, direction='desc')
                if saved_views.get(db, view_id).get('updated_at') == before:
                    time.sleep(1.1)
                    saved_views.change(db, view_id, filters={}, direction='desc')
            body = b'ok'
            start_response('200 OK', [('Content-Type', 'text/plain'), ('Content-Length', str(len(body)))])
            return [body]
        answer = client.open(request.full_path.rstrip('?'), method=request.method, data=request.get_data(),
                             content_type=request.content_type)
        body = answer.get_data()
        headers = [(k, v) for k, v in answer.headers.to_wsgi_list() if k.lower() != 'content-length']
        start_response(answer.status, headers + [('Content-Length', str(len(body)))])
        return [body]

    server = make_server('127.0.0.1', 0, application)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f'http://127.0.0.1:{server.server_port}'
    server.shutdown()
    thread.join()


@rendered.group
@pytest.mark.parametrize('scenario', [
    'back_restores_page_and_filters',
    'view_press_starts_from_the_view',
    'reload_restores_unsaved_changes',
    'stored_filter_without_control_is_live',
    'recreated_tag_after_back_is_live',
    'deleted_target_in_other_tab_shows_deleted_chip',
    'pre_deploy_saved_without_gone_keeps_server_gone',
    'stale_updated_at_dropped_on_reload',
    'same_named_flag_and_tag_keep_ids_on_save',
])
def test_saved_view_restore(scenario, world, coll, pair, served, monkeypatch):
    chrome = rendered.chrome()
    shape_rows(monkeypatch, CLONES if scenario == 'back_restores_page_and_filters' else 0)
    with closing(connect(pair)) as db:
        identifier = seed(db, scenario)
    result = subprocess.run([rendered.need_node(), str(RUNTIME), chrome, served, scenario, identifier],
                            capture_output=True, text=True, encoding='utf-8', timeout=180)
    assert result.returncode == 0, result.stderr or result.stdout
    if scenario == 'recreated_tag_after_back_is_live':
        with closing(connect(pair)) as db:
            live_id = db.execute("SELECT id FROM main.flag WHERE name='Vintage' AND kind='tag' AND archived_at IS NULL").fetchone()[0]
            view = saved_views.get(db, identifier)
            assert not (view.get('gone') or {}).get('tag')
            assert view['stored_filters'].get('tag') == live_id
