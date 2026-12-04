"""#523 slice 5, step 3: re-import of Brick Work's own zip. Invented data, no network, no browser.

The zip is built from a seeded source collection with ``own_export.build``; it is then re-imported into a
fresh target collection (core tests) or into the app's collection (web tests). Target rows are arranged so
one file row is new here, one has the same id but a changed field, and one is already identical.
"""
from contextlib import closing, contextmanager
import io
import json
import re
import zipfile

import pytest

from brickwork.core import import_page, own_export, own_import
from brickwork.core.connect import connect
from tests.app4 import app4, client, coll, make_pair, pair, world  # noqa: F401

ACTIVE_TABLES = {'copy', 'stock', 'wish', 'lot', 'storage', 'place', 'flag', 'wishlist'}


@pytest.fixture(autouse=True)
def no_worker(monkeypatch):
    monkeypatch.setattr('brickwork.web.views.bw_start_worker', lambda: None)


# ---- web helpers (copied from tests/test_import_page.py) ----

def token(client):
    assert client.get('/manage/add').status_code == 200
    with client.session_transaction() as session:
        return session['bw_add_csrf']


def flashes(client):
    with client.session_transaction() as session:
        return [message for _category, message in session.get('_flashes', [])]


def upload(client, csrf, fmt, name, data=None, text=None):
    payload = {'csrf_token': csrf, 'format': fmt}
    if text is not None:
        payload['text'] = text
        return client.post('/workbench/sync/import/file', data=payload)
    payload['file'] = (io.BytesIO(data), name)
    return client.post('/workbench/sync/import/file', data=payload, content_type='multipart/form-data')


def ident_of(response):
    assert response.status_code == 302, response.status_code
    assert '/workbench/sync/import/' in response.location, response.location
    ident = response.location.rstrip('/').rsplit('/', 1)[1]
    assert import_page.ID.fullmatch(ident), response.location
    return ident


def load_meta(pair, ident):
    with closing(connect(pair)) as db:
        return import_page.load(db, ident)


def step(client, ident, screen):
    path = f'/workbench/sync/import/{ident}' + ('' if screen == 'choose' else f'/{screen}')
    response = client.get(path)
    assert response.status_code == 200, response.status_code
    assert f'data-screen="{screen}"'.encode() in response.data
    return response


def start_run(client, csrf, ident):
    return client.post(f'/workbench/sync/import/{ident}/run', data={'csrf_token': csrf})


def start_undo(client, csrf, ident):
    return client.post(f'/workbench/sync/import/{ident}/undo', data={'csrf_token': csrf})


def refused_undo(client, csrf, ident):
    assert start_undo(client, csrf, ident).status_code == 302
    assert any('already undone' in message for message in flashes(client))


def preview_of(pair, ident):
    with closing(connect(pair)) as db:
        return import_page.preview(db, ident)


def totals(pair, *tables):
    with closing(connect(pair)) as db:
        return counts(db, *tables)


def counts(db, *tables):
    return {
        table: db.execute(
            f'SELECT count(*) FROM main.{table}' + (' WHERE archived_at IS NULL' if table in ACTIVE_TABLES else '')
        ).fetchone()[0]
        for table in tables
    }


# ---- zip / target arrangement ----

@pytest.fixture
def zip_data(coll, world):
    """Build the export from the seeded source; remember the storage rows and the place row it contains."""
    coll.storage('Shelf B')
    coll.storage('Shelf C')
    coll.storage('Shelf D')
    content = own_export.build(coll.db)['content']
    storages = {row['name']: dict(row) for row in coll.db.execute(
        'SELECT id, name, type, parent_id, note, created_at FROM main.storage WHERE archived_at IS NULL')}
    place = dict(coll.db.execute('SELECT id, name, kind, created_at FROM main.place WHERE archived_at IS NULL LIMIT 1').fetchone())
    return dict(content=content, storages=storages, place=place, shelf_a=world.shelf)


def _insert_storage(db, row, name=None):
    db.execute(
        'INSERT INTO main.storage(id, name, type, parent_id, note, created_at) VALUES(?,?,?,?,?,?)',
        (row['id'], row['name'] if name is None else name, row['type'], row['parent_id'], row['note'], row['created_at']),
    )


@contextmanager
def _target_db(tmp_path, zip_data, *, renamed=(), dropped=()):
    """A fresh target install: every exported storage is already there except `dropped`; `renamed` ones differ."""
    target_dir = tmp_path / 'reimport-target'
    target_dir.mkdir()                                  # make_pair needs its directory to exist already
    target = make_pair(target_dir, rich=True)
    with closing(connect(target)) as db:
        for name, row in zip_data['storages'].items():
            if name in dropped:
                continue                                   # this file row will be added by the import
            _insert_storage(db, row, 'Renamed ' + name if name in renamed else None)
        place = zip_data['place']
        db.execute('INSERT INTO main.place(id, name, kind, created_at) VALUES(?,?,?,?)',
                   (place['id'], place['name'], place['kind'], place['created_at']))
        db.commit()
        yield db


def _create(db, content):
    return import_page.create(db, 'brickwork_zip', 'export.zip', data=content)


def _plan_names(db, content, section='places'):
    """The real names and order used by the core summary helper, read from a fresh classification."""
    plan = own_import.plan(db, content, sections=[section], store=False)
    changed_ids = {row['id'] for row in plan['rows'].get('storage') or ()}
    new_names = [own_import.row_name(row) for row in plan['tables']['storage'] if row['id'] not in changed_ids]
    diff_names = [own_import.row_name(row) for row in plan['rows'].get('storage') or () if row['status'] == 'difference']
    return new_names, diff_names


def _zip_rows(content, table):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return [json.loads(line) for line in archive.read(f'data/{table}.jsonl').splitlines() if line.strip()]


def _zip_with_rows(content, table, rows):
    """Copy an export zip, replacing one data member (and its manifest count) with invented rows."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as source, zipfile.ZipFile(out, 'w') as target:
        for name in source.namelist():
            if name == 'manifest.json':
                manifest = json.loads(source.read(name))
                manifest.setdefault('counts', {})[table] = len(rows)
                data = json.dumps(manifest).encode('utf-8')
            elif name == f'data/{table}.jsonl':
                data = b''.join(json.dumps(row).encode('utf-8') + b'\n' for row in rows)
            else:
                data = source.read(name)
            target.writestr(name, data)
    return out.getvalue()


def _many_shelves(zip_data, coll):
    """Seven exported storages: six already in the target and one that will be new there."""
    for name in ('Shelf E', 'Shelf F', 'Shelf G'):
        coll.storage(name)
    zip_data['content'] = own_export.build(coll.db)['content']
    zip_data['storages'] = {row['name']: dict(row) for row in coll.db.execute(
        'SELECT id, name, type, parent_id, note, created_at FROM main.storage WHERE archived_at IS NULL')}


# ---- 1. plan and preview counts ----

def test_plan_and_preview_counts_for_new_here_and_difference(zip_data, tmp_path):
    with _target_db(tmp_path, zip_data, renamed=('Shelf A',), dropped=('Shelf D',)) as db:
        planned = own_import.plan(db, zip_data['content'], store=False)
        assert planned['counts']['storage'] == {'new': 1, 'here': 2, 'difference': 1, 'unresolved': 0}

        meta = _create(db, zip_data['content'])
        view = import_page.preview(db, meta['id'])
        c = planned['counts']
        assert view['counts'] == dict(
            read=sum(len(rows) for rows in planned['tables'].values()),
            new=sum(row['new'] for row in c.values()),
            changed=sum(row['difference'] for row in c.values()),
            same=sum(row['here'] for row in c.values()),
            not_matched=sum(row['unresolved'] for row in c.values()),
        )


# ---- 2. apply ----

def test_run_writes_the_added_row_keeps_the_difference_and_skips_the_same(zip_data, tmp_path):
    with _target_db(tmp_path, zip_data, renamed=('Shelf A',), dropped=('Shelf D',)) as db:
        meta = _create(db, zip_data['content'])
        result = import_page.run(db, meta['id'], ticks=['places'])
        assert (result['counts']['new'], result['counts']['changed'], result['counts']['same']) == (1, 1, 3)
        assert db.execute('SELECT name FROM main.storage WHERE id=?', (zip_data['storages']['Shelf D']['id'],)).fetchone()[0] == 'Shelf D'
        assert db.execute('SELECT name FROM main.storage WHERE id=?', (zip_data['shelf_a'],)).fetchone()[0] == 'Renamed Shelf A'
        assert db.execute('SELECT archived_at FROM main.storage WHERE id=?', (zip_data['storages']['Shelf C']['id'],)).fetchone()[0] is None


# ---- 3. the summary sentence ----

def test_summary_uses_the_real_names_and_keeps_all_clauses(zip_data, tmp_path):
    with _target_db(tmp_path, zip_data, renamed=('Shelf A', 'Shelf B'), dropped=('Shelf D',)) as db:
        new_names, diff_names = _plan_names(db, zip_data['content'])
        meta = _create(db, zip_data['content'])
        done = import_page.run(db, meta['id'], ticks=['places'])
        counts = done['counts']
        assert (counts['read'], counts['new'], counts['changed'], counts['same']) == (5, 1, 2, 2)
        assert done['summary'] == (
            f"{counts['read']} rows read: {counts['new']} added ({', '.join(new_names)}). "
            f"{counts['changed']} differ from Brick Work and were kept as they are ({', '.join(diff_names)}). "
            f"{counts['same']} same and skipped."
        )


def test_summary_drops_the_differ_clause_when_nothing_differs(zip_data, tmp_path):
    with _target_db(tmp_path, zip_data, dropped=('Shelf D',)) as db:
        new_names, _diff_names = _plan_names(db, zip_data['content'])
        meta = _create(db, zip_data['content'])
        done = import_page.run(db, meta['id'], ticks=['places'])
        counts = done['counts']
        assert counts['changed'] == 0
        assert 'differ' not in done['summary'] and done['summary'].endswith('same and skipped.')
        assert done['summary'] == (
            f"{counts['read']} rows read: {counts['new']} added ({', '.join(new_names)}). "
            f"{counts['same']} same and skipped."
        )


def test_summary_names_four_added_rows_with_and_more(zip_data, tmp_path):
    with _target_db(tmp_path, zip_data, dropped=tuple(zip_data['storages'])) as db:
        new_names, _diff_names = _plan_names(db, zip_data['content'])
        assert len(new_names) == 4
        shown = ', '.join(new_names[:3]) + f' and {len(new_names) - 3} more'
        meta = _create(db, zip_data['content'])
        done = import_page.run(db, meta['id'], ticks=['places'])
        counts = done['counts']
        assert counts['new'] == 4 and counts['same'] == 1
        assert done['summary'] == f"{counts['read']} rows read: 4 added ({shown}). 1 same and skipped."


# ---- 4. undo ----

def test_undo_takes_back_the_added_row_and_leaves_the_difference(zip_data, tmp_path):
    with _target_db(tmp_path, zip_data, renamed=('Shelf A',), dropped=('Shelf D',)) as db:
        meta = _create(db, zip_data['content'])
        import_page.run(db, meta['id'], ticks=['places'])
        import_page.undo(db, meta['id'])
        assert db.execute('SELECT archived_at FROM main.storage WHERE id=?', (zip_data['storages']['Shelf D']['id'],)).fetchone()[0] is not None
        assert db.execute('SELECT name FROM main.storage WHERE id=?', (zip_data['shelf_a'],)).fetchone()[0] == 'Renamed Shelf A'
        with pytest.raises(ValueError, match='already undone'):
            import_page.undo(db, meta['id'])


# ---- 5. undo refuses after an edit ----

def test_undo_refuses_after_an_added_row_is_edited(zip_data, tmp_path):
    with _target_db(tmp_path, zip_data, renamed=('Shelf A',), dropped=('Shelf D',)) as db:
        meta = _create(db, zip_data['content'])
        done = import_page.run(db, meta['id'])                  # all sections: a copy is added
        event = db.execute('SELECT new_value FROM main.event WHERE id=?', (done['event_id'],)).fetchone()[0]
        copy_id = json.loads(event)['copies'][0]
        db.execute("UPDATE main.copy SET note='Edited later' WHERE id=?", (copy_id,))
        db.commit()
        with pytest.raises(ValueError) as error:
            import_page.undo(db, meta['id'])
        assert str(error.value) == own_import.CHANGED_ERROR


# ---- 6. the locked CSV ----

def test_brickwork_csv_is_locked_in_core_and_on_the_web(client, pair):
    def work_dirs():
        with closing(connect(pair)) as db:
            root = import_page._work_root(db)
        return set(root.iterdir()) if root.is_dir() else set()

    before = work_dirs()
    with closing(connect(pair)) as db:
        with pytest.raises(ValueError, match='Choose a file format'):
            import_page.create(db, 'brickwork_csv', 'x.csv', data=b'a,b')
    assert work_dirs() == before

    csrf = token(client)
    response = upload(client, csrf, 'brickwork_csv', 'x.csv', b'a,b')
    assert response.status_code == 302 and response.location.endswith('/workbench/sync/import')
    assert any('format' in message.lower() for message in flashes(client))
    assert work_dirs() == before


# ---- 7. a bad zip ----

def test_a_bad_zip_is_refused_with_a_friendly_message(pair):
    with closing(connect(pair)) as db:
        root = import_page._work_root(db)
        before = set(root.iterdir()) if root.is_dir() else set()
        with pytest.raises(ValueError) as error:
            import_page.create(db, 'brickwork_zip', 'bad.zip', data=b'not a zip')
    assert 'not a Brick Work export file' in str(error.value)
    assert 'Traceback' not in str(error.value) and 'zipfile' not in str(error.value)
    assert (set(root.iterdir()) if root.is_dir() else set()) == before


# ---- 8. sections ----

def test_ticks_limit_the_written_tables_and_no_tick_is_refused(zip_data, tmp_path):
    with _target_db(tmp_path, zip_data, dropped=tuple(zip_data['storages'])) as db:
        db.execute('DELETE FROM main.place WHERE id=?', (zip_data['place']['id'],))
        db.commit()
        meta = _create(db, zip_data['content'])
        with pytest.raises(ValueError, match='Tick at least one section'):
            import_page.preview(db, meta['id'], ticks=[])
        before = counts(db, 'storage', 'place', 'lot', 'copy', 'stock', 'wish', 'flag', 'wishlist')
        import_page.run(db, meta['id'], ticks=['places'])
        after = counts(db, 'storage', 'place', 'lot', 'copy', 'stock', 'wish', 'flag', 'wishlist')
        assert (after['storage'], after['place']) == (4, 1)
        for table in ('lot', 'copy', 'stock', 'wish', 'flag', 'wishlist'):
            assert after[table] == before[table]


# ---- 9. the same plan applied twice ----

def test_applying_the_same_ticked_plan_twice_writes_nothing(zip_data, tmp_path):
    with _target_db(tmp_path, zip_data, renamed=('Shelf A',), dropped=('Shelf D',)) as db:
        meta = _create(db, zip_data['content'])
        first = import_page.run(db, meta['id'], ticks=['places'])
        before = counts(db, 'storage', 'place', 'event')
        again = own_import.apply(db, first['plan_id'], via='app')   # the same stored, ticked plan
        duplicate = again['already_applied']                        # the core's duplicate flag
        assert duplicate is True
        assert counts(db, 'storage', 'place', 'event') == before
        stored = import_page.run(db, meta['id'], ticks=['places'])  # same meta, same file
        assert stored['stage'] == 'done' and counts(db, 'storage', 'place', 'event') == before


# ---- 10. the web flow ----

def test_web_choose_preview_run_result_and_undo(client, pair, coll, zip_data):
    coll.sql('UPDATE storage SET name=? WHERE id=?', ('Renamed Shelf A', zip_data['shelf_a']))
    coll.sql('DELETE FROM storage WHERE id=?', (zip_data['storages']['Shelf D']['id'],))
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'brickwork_zip', 'export.zip', zip_data['content']))
    assert load_meta(pair, ident)['format'] == 'brickwork_zip'
    step(client, ident, 'choose')
    view = preview_of(pair, ident)
    assert view['counts']['new'] >= 1 and view['counts']['changed'] == 1
    step(client, ident, 'preview')
    done = start_run(client, csrf, ident)
    assert done.status_code == 302 and done.location.endswith(f'/workbench/sync/import/{ident}/result')

    text = step(client, ident, 'result').get_data(as_text=True)
    final = load_meta(pair, ident)
    assert re.search(r'<h1[^>]*>.*?Re-import.*?</h1>', text, re.S)
    assert final['summary'] in text
    assert 'Open sync log' in text
    log_links = re.findall(r'href="([^"]*#sy-log-title)"', text)
    assert log_links and '/workbench/sync' in log_links[0]
    assert 'Not changed' in text
    assert 'Keys are not included: re-enter your keys on each site page.' in text

    assert start_undo(client, csrf, ident).status_code == 302
    assert load_meta(pair, ident)['undone'] is True
    with closing(connect(pair)) as db:
        assert db.execute('SELECT archived_at FROM main.storage WHERE id=?', (zip_data['storages']['Shelf D']['id'],)).fetchone()[0] is not None
        assert db.execute('SELECT name FROM main.storage WHERE id=?', (zip_data['shelf_a'],)).fetchone()[0] == 'Renamed Shelf A'


# ---- 11. the picker ----

def test_the_picker_marks_brickwork_csv_as_not_built(client):
    page = client.get('/workbench/sync/import')
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    option = next(o for o in re.findall(r'<option\b[^>]*>.*?</option>', text, re.S) if 'Brick Work CSV' in o)
    assert 'Not built yet' in option and 'disabled' in option


# ---- 12. review round 1: applied plans, full new set, notes and result card ----

def test_rerun_after_apply_returns_the_same_event_and_writes_nothing(zip_data, tmp_path):
    with _target_db(tmp_path, zip_data, dropped=('Shelf D',)) as db:
        ident = _create(db, zip_data['content'])['id']
        first = import_page.run(db, ident, ticks=['places'])
        assert first['event_id']
        before = counts(db, 'storage', 'place', 'event')
        loaded = import_page.load(db, ident)                     # the stored meta is done now
        assert loaded['stage'] == 'done' and loaded['plan_id'] == first['plan_id']
        for meta in (loaded, dict(loaded, stage='preview')):
            again = import_page._run_brickwork_zip(db, meta, ['places'])
            assert again['duplicate'] is True
            assert again['event_id'] == first['event_id']
            assert counts(db, 'storage', 'place', 'event') == before


def test_run_killed_after_apply_keeps_the_first_receipt(zip_data, tmp_path):
    with _target_db(tmp_path, zip_data, dropped=('Shelf D',)) as db:
        ident = _create(db, zip_data['content'])['id']
        first = import_page.run(db, ident, ticks=['places'])
        work = import_page._work(db, ident)
        meta = import_page._read_meta(work)
        for key in ('result', 'event_id', 'counts', 'summary'):
            meta.pop(key, None)
        meta['stage'] = 'file'                                    # as on disk when the process died after apply's commit
        import_page._write_meta(work, meta)
        (work / 'file').write_bytes(zip_data['content'])
        before = counts(db, 'storage', 'place', 'event')
        again = import_page.run(db, ident, ticks=['places', 'collection'])
        assert again['duplicate'] is True
        assert again['event_id'] == first['event_id']
        assert 'already ran' in again['summary']
        assert counts(db, 'storage', 'place', 'event') == before


def test_names_come_from_the_full_new_set_not_the_capped_rows(zip_data, coll, tmp_path, monkeypatch):
    monkeypatch.setattr(own_import, 'ROW_CAP', 5)
    _many_shelves(zip_data, coll)
    with _target_db(tmp_path, zip_data, dropped=('Shelf G',)) as db:
        meta = _create(db, zip_data['content'])
        view = import_page.preview(db, meta['id'], ticks=['places'])
        assert view['items'][0]['state'] == 'new'
        assert view['items'][0]['name'] == 'Shelf G'
        done = import_page.run(db, meta['id'], ticks=['places'])
        assert done['counts']['new'] == 1 and done['counts']['same'] == 7
        assert re.search(r'1 added \(Shelf G\)', done['summary'])


def test_preview_lists_new_rows_first_and_notes_real_totals(zip_data, coll, tmp_path, monkeypatch):
    monkeypatch.setattr(own_import, 'ROW_CAP', 5)
    _many_shelves(zip_data, coll)
    with _target_db(tmp_path, zip_data, dropped=('Shelf G',)) as db:
        view = import_page.preview(db, _create(db, zip_data['content'])['id'], ticks=['places'])
    c = view['counts']
    assert view['items'][0]['state'] == 'new'
    missing = c['new'] + c['changed'] + c['same'] + c['not_matched'] - len(view['items'])
    assert missing > 0 and len(view['items']) < c['read']
    assert view['notes'] == [f'and {missing} more']


def test_summary_adds_not_matched_and_unresolved_lines(zip_data, tmp_path):
    def ghost(i):
        return dict(id=f'syn-ghost-{i}', name=f'Ghost {i}', parent_id='syn-absent-parent', note=None)

    content = _zip_with_rows(zip_data['content'], 'storage', [ghost(0)])   # invented row in a copy of the zip
    with _target_db(tmp_path, zip_data) as db:
        done = import_page.run(db, _create(db, content)['id'], ticks=['places'])
        assert done['counts']['not_matched'] == 1
        assert '1 not matched and skipped' in done['summary']
        assert done['unresolved_lines'] == ['Ghost 0 · Parent storage not found']

        many = _zip_with_rows(zip_data['content'], 'storage', [ghost(i) for i in range(11)])
        second = import_page.run(db, _create(db, many)['id'], ticks=['places'])
        assert second['counts']['not_matched'] == 11
        assert second['unresolved_lines'][:10] == [f'Ghost {i} · Parent storage not found' for i in range(10)]
        assert second['unresolved_lines'][-1] == 'and 1 more'
        assert len(second['unresolved_lines']) == 11


def test_catalogue_line_only_when_copies_were_added(zip_data, tmp_path):
    with _target_db(tmp_path, zip_data, dropped=('Shelf D',)) as db:
        places = import_page.run(db, _create(db, zip_data['content'])['id'], ticks=['places'])
        assert not any('Catalogue data' in line for line in places['not_changed'])
        copies = import_page.run(db, _create(db, zip_data['content'])['id'], ticks=['collection'])
        assert copies['applied']['copies'] > 0
        assert any('Catalogue data' in line for line in copies['not_changed'])


def test_missing_part_marks_not_matched_clause(zip_data, tmp_path):
    rows = _zip_rows(zip_data['content'], 'copy')
    index = next(i for i, row in enumerate(rows) if (row.get('lines') or {}).get('parts'))
    row = dict(rows[index])
    lines = dict(row['lines'])
    parts = [dict(part) for part in lines['parts']]
    parts[0] = dict(parts[0], item=dict(provider='rebrickable', namespace='parts', key='syn-no-such-part', kind='part'))
    lines['parts'] = parts
    row['lines'] = lines
    rows[index] = row
    content = _zip_with_rows(zip_data['content'], 'copy', rows)   # invented part id in a copy of the zip
    with _target_db(tmp_path, zip_data) as db:
        done = import_page.run(db, _create(db, content)['id'], ticks=['collection'])
        assert done['applied']['lines_unmatched'] >= 1
        assert 'missing-part mark' in done['summary']
        assert 'not matched' in done['summary']


def test_result_card_heading_is_the_file_name(client, pair, coll, zip_data):
    copies = _zip_rows(zip_data['content'], 'copy')
    extra = dict(copies[0], id='syn-web-copy', lines={}, flags=[])
    content = _zip_with_rows(zip_data['content'], 'copy', copies + [extra])
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'brickwork_zip', 'syn-export.zip', content))
    step(client, ident, 'choose')
    assert start_run(client, csrf, ident).status_code == 302
    text = step(client, ident, 'result').get_data(as_text=True)
    assert re.search(r'<h1[^>]*>.*?Re-import.*?</h1>', text, re.S)
    heading = next(h for h in re.findall(r'<h2\b[^>]*>(.*?)</h2>', text, re.S) if 'syn-export.zip' in h)
    assert text.index(heading) < text.index('Not changed')
    assert 'Catalogue data' in text                             # the added copy is in the result
    keys, catalogue = text.index('Keys are not included'), text.index('Catalogue data')
    assert '</p>' not in text[keys:catalogue]                    # both lines are one paragraph


def test_a_repeated_page_run_asks_for_the_pictures_the_first_run_did_not_reach(zip_data, tmp_path, monkeypatch):
    # #1250 (item 11): the page answers an applied plan itself, so it asks for the pictures there too
    from brickwork.core import own_import
    with _target_db(tmp_path, zip_data, dropped=('Shelf D',)) as db:
        ident = _create(db, zip_data['content'])['id']
        first = import_page.run(db, ident, ticks=['places'])
        asked = []
        monkeypatch.setattr(own_import, 'applied_again', lambda db, done, **kw: asked.append(done['event_id']))
        again = import_page._run_brickwork_zip(db, import_page.load(db, ident), ['places'])
        assert again['duplicate'] is True and asked == [first['event_id']]
