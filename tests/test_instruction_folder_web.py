"""The browser's writes on the instruction folder (#1458), and the retry of a failed scan. The folder is only read."""
import pytest

from tests.api2 import stored_token, write
from tests.app4 import app4, client, coll, csrf, pair, post, world  # noqa: F401
from tests.test_instruction_folder_serve import folder  # noqa: F401
from tests.test_instruction_thumbnails import pdf
from brickwork.core import drainer, instruction_scan as scans
from brickwork.web import admin_ops

BASE = '/manage/instructions/folder/'


@pytest.fixture(autouse=True)
def starts(monkeypatch):
    """The worker never starts; the list counts how often a route asked for it."""
    asked = []
    monkeypatch.setattr('brickwork.web.views.bw_start_worker', lambda: asked.append(1))
    return asked


def put(folder, name, content=None):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pdf() if content is None else content)
    return path


def send(client, token, path, **data):
    return client.post(BASE + path, data=dict(csrf_token=token, **data))


def rows(coll):
    return {r['path']: dict(r) for r in coll.db.execute('SELECT * FROM instruction_folder_file')}


def files(coll):
    return [dict(r) for r in coll.db.execute('SELECT * FROM instruction_file WHERE archived_at IS NULL ORDER BY id')]


def stored(coll):
    return (rows(coll), files(coll), coll.db.execute('SELECT count(*) FROM job').fetchone()[0],
            coll.db.execute('SELECT count(*) FROM event').fetchone()[0])


def undo(client, token, event):
    response = post(client, token, 'undo', event_id=event)
    assert response.status_code == 200, response.get_data(as_text=True)


def state(coll, job):
    return coll.db.execute('SELECT state FROM job WHERE id=?', (job,)).fetchone()[0]


def test_scan_queues_one_job_and_links_the_owned_set(client, coll, pair, folder, starts):
    coll.add_copy('1000-1')
    put(folder, '1000-1.pdf')
    token = csrf(client)
    first = send(client, token, 'scan')
    assert first.status_code == 200 and first.json['message'] == 'Scan queued'
    assert send(client, token, 'scan').json['job_id'] == first.json['job_id']
    assert len(starts) == 2
    assert coll.db.execute('SELECT count(*) FROM job WHERE kind=?', (scans.KIND,)).fetchone()[0] == 1
    drainer.drain_once(pair)
    assert state(coll, first.json['job_id']) == 'done'
    [file] = files(coll)
    assert file['item_id'] == coll.item('sets', '1000-1') and rows(coll)['1000-1.pdf']['file_id'] == file['id']
    assert client.get(f"/collection/item/{file['item_id']}").status_code == 200


def test_assign_undo_and_assign_again(client, coll, folder, starts):
    coll.add_copy('1000-1')
    put(folder, 'castle.pdf')
    scans.scan(coll.db)
    token = csrf(client)
    path = f"{rows(coll)['castle.pdf']['id']}/assign"
    first = send(client, token, path, number='1000-1')
    assert first.status_code == 200 and first.json['message'] == 'Linked to the set' and len(starts) == 1
    assert [f['item_id'] for f in files(coll)] == [coll.item('sets', '1000-1')]
    undo(client, token, first.json['event_id'])
    assert not files(coll) and rows(coll)['castle.pdf']['file_id'] is None
    assert send(client, token, path, number='1000-1').status_code == 200
    assert len(files(coll)) == 1


def test_assign_suggested_has_one_undo(client, coll, folder, starts):
    coll.add_copy('1000-1')
    put(folder, '1000.pdf')
    put(folder, 'more/1000.pdf')
    put(folder, 'broken/1000.pdf', b'nope')
    scans.scan(coll.db)
    token = csrf(client)
    first = send(client, token, 'assign-suggested')
    assert first.status_code == 200
    assert first.json['message'] == '2 files linked to their sets · 1 is not a PDF inside'
    assert len(files(coll)) == 2 and len(starts) == 1
    undo(client, token, first.json['event_id'])
    assert not files(coll) and all(r['file_id'] is None for r in rows(coll).values())
    assert send(client, token, 'assign-suggested').status_code == 200
    assert len(files(coll)) == 2


def test_assign_suggested_with_one_file(client, coll, folder):
    coll.add_copy('1000-1')
    put(folder, '1000.pdf')
    scans.scan(coll.db)
    assert send(client, csrf(client), 'assign-suggested').json['message'] == '1 file linked to its set'


def test_assign_suggested_limit_and_removed_file(client, coll, folder, monkeypatch):
    coll.add_copy('1000-1')
    gone = put(folder, 'a/1000.pdf')
    put(folder, 'b/1000.pdf')
    put(folder, 'c/1000.pdf')
    scans.scan(coll.db)
    gone.unlink()
    monkeypatch.setattr(scans, 'ASSIGN_LIMIT', 1)
    response = send(client, csrf(client), 'assign-suggested')
    assert response.status_code == 200
    assert response.json['message'] == '1 file linked to its set · 1 was left out: scan the folder again · 1 left, tap again'


def test_unreachable_folder_on_assign_answers_400(client, coll, folder, tmp_path, starts):
    coll.add_copy('1000-1')
    put(folder, '1000.pdf')
    scans.scan(coll.db)
    identifier = rows(coll)['1000.pdf']['id']
    folder.rename(tmp_path / 'aside')
    token = csrf(client)
    for path, data in ((f'{identifier}/assign', {'number': '1000-1'}), ('assign-suggested', {})):
        response = send(client, token, path, **data)
        assert response.status_code == 400, path
        assert response.json['message'] == scans.NO_FOLDER
        assert str(folder) not in response.get_data(as_text=True)
    assert not starts


def test_ignore_and_stop_ignoring_with_undo(client, coll, folder, starts):
    put(folder, 'a.pdf')
    scans.scan(coll.db)
    token = csrf(client)
    identifier = rows(coll)['a.pdf']['id']
    ignored = send(client, token, f'{identifier}/ignore')
    assert ignored.status_code == 200 and ignored.json['message'] == 'Ignored' and rows(coll)['a.pdf']['ignored_at']
    undo(client, token, ignored.json['event_id'])
    assert rows(coll)['a.pdf']['ignored_at'] is None
    assert send(client, token, f'{identifier}/ignore').status_code == 200
    listed = send(client, token, f'{identifier}/stop-ignoring')
    assert listed.status_code == 200 and listed.json['message'] == 'Listed again' and rows(coll)['a.pdf']['ignored_at'] is None
    undo(client, token, listed.json['event_id'])
    assert rows(coll)['a.pdf']['ignored_at']
    assert not starts


def _every_route(coll, folder):
    """A scanned folder, and for each route a call that would write."""
    coll.add_copy('1000-1')
    for name in ('castle.pdf', 'open.pdf', 'aside.pdf', '1000.pdf'):
        put(folder, name)
    scans.scan(coll.db)
    found = rows(coll)
    scans.ignore(coll.db, found['aside.pdf']['id'], True)
    return (('scan', {}), (f"{found['castle.pdf']['id']}/assign", {'number': '1000-1'}), ('assign-suggested', {}),
            (f"{found['open.pdf']['id']}/ignore", {}), (f"{found['aside.pdf']['id']}/stop-ignoring", {}))


def test_no_write_without_login(app4, coll, folder, starts):
    calls = _every_route(coll, folder)
    before = stored(coll)
    stranger = app4.test_client()
    for path, data in calls:
        assert stranger.post(BASE + path, data=data).status_code in (302, 401)
    assert stored(coll) == before and not starts


def test_no_write_without_the_form_token(client, coll, folder, starts):
    calls = _every_route(coll, folder)
    csrf(client)
    before = stored(coll)
    for path, data in calls:
        assert client.post(BASE + path, data=data).status_code in (400, 403)
    assert stored(coll) == before and not starts


def test_read_only_instance_stores_nothing_and_still_opens(app4, client, coll, folder, monkeypatch, starts):
    calls = _every_route(coll, folder)
    coll.add_wish(coll.item('sets', '1000-2'))
    put(folder, '1000-2.pdf')
    scans.scan(coll.db)
    linked = rows(coll)['1000-2.pdf']['file_id']
    token = csrf(client)
    monkeypatch.setenv('BW_READ_ONLY', '1')
    monkeypatch.setitem(app4.config, 'BW_READ_ONLY', True)
    before = stored(coll)
    for path, data in calls:
        assert send(client, token, path, **data).status_code == 403
    assert stored(coll) == before and not starts
    response = client.get(f'/manage/instructions/{linked}/download', buffered=True)
    assert response.status_code == 200 and response.data == (folder / '1000-2.pdf').read_bytes()


def test_refusals_answer_400_and_never_name_the_folder(client, coll, folder, starts):
    coll.add_copy('1000-1')
    gone = put(folder, 'castle.pdf')
    scans.scan(coll.db)
    token = csrf(client)
    identifier = rows(coll)['castle.pdf']['id']
    gone.unlink()
    before = stored(coll)
    cases = ((f'{identifier}/assign', {'number': '1000-1'}, scans.NOT_THERE),
             (f'{identifier + 1000}/ignore', {}, scans.GONE),
             (f'{identifier}/stop-ignoring', {}, 'This file is not ignored'),
             (f'{identifier}/assign', {'number': '0000-9'}, 'Choose an existing set'),
             ('assign-suggested', {}, scans.NO_SUGGESTION))
    for path, data, text in cases:
        response = send(client, token, path, **data)
        assert response.status_code == 400, path
        assert response.json['message'] == text
        assert str(folder) not in response.get_data(as_text=True)
    assert stored(coll) == before and not starts


def failed_scan(coll, folder, tmp_path):
    """The id of a scan that failed because the folder was away; the folder is back afterwards."""
    folder.rename(tmp_path / 'aside')
    job = scans.queue_scan(coll.db)
    scans.Scans(coll.db).drain()
    (tmp_path / 'aside').rename(folder)
    assert state(coll, job) == 'failed'
    return job


def test_command_line_retries_a_failed_scan(app4, coll, folder, tmp_path):
    job = failed_scan(coll, folder, tmp_path)
    admin_ops.jobs_retry(job)
    assert state(coll, job) == 'done'


def test_api_retries_a_failed_scan(app4, coll, pair, folder, tmp_path):
    job = failed_scan(coll, folder, tmp_path)
    secret = stored_token(pair, ['read', 'write'])
    response = write(app4.test_client(), f'/jobs/{job}/retry', body={'step': scans.STEP}, token=secret)
    assert response.status_code == 202, response.get_data(as_text=True)
    drainer.drain_once(pair)
    assert state(coll, job) == 'done'


def test_api_drains_a_queued_scan(app4, coll, pair, folder):
    coll.add_copy('1000-1')
    put(folder, '1000-1.pdf')
    job = scans.queue_scan(coll.db)
    secret = stored_token(pair, ['read', 'write'])
    response = write(app4.test_client(), '/jobs/drain', token=secret)
    assert response.status_code == 200, response.get_data(as_text=True)
    assert job in [item['id'] for item in response.json['data']['jobs']]
    assert state(coll, job) == 'done'
    [file] = files(coll)
    assert file['item_id'] == coll.item('sets', '1000-1') and rows(coll)['1000-1.pdf']['file_id'] == file['id']


# ---------- the page itself (#1995) ----------

def scanned(coll):
    """A scan as the app runs it: the page reads its state from the job."""
    job = scans.queue_scan(coll.db, via='app')
    scans.Scans(coll.db).run(job)
    assert state(coll, job) == 'done'


def page(client):
    response = client.get('/manage/instructions')
    assert response.status_code == 200
    return response.get_data(as_text=True)


def test_the_page_shows_the_folder_and_the_linked_booklet(client, coll, folder):
    coll.add_copy('1000-1')
    put(folder, 'Castle/1000-1.pdf')
    put(folder, 'castle-booklet.pdf')
    scanned(coll)
    html = page(client)
    assert 'data-bw-folder-section' in html and 'To assign · 1' in html and 'castle-booklet.pdf' in html
    assert 'From your folder' in html and 'PDF available' in html and '1 of 1 booklets have a PDF' in html
    assert 'bw-instructions.js' in html and 'bw-instructions.css' in html
    assert 'Every PDF belongs to a set or is ignored.' not in html


def test_a_booklet_that_left_the_folder_is_not_available(client, coll, folder):
    coll.add_copy('1000-1')
    gone = put(folder, '1000-1.pdf')
    put(folder, 'other.pdf')
    scanned(coll)
    gone.unlink()
    scanned(coll)
    html = page(client)
    assert 'Not in the folder now' in html and 'No PDF' in html and 'PDF available' not in html and '0 of 1 booklets have a PDF' in html
    assert 'data-state="to_check"' in html and 'data-state="done"' not in html     # the list's filter agrees with the pill


def test_the_all_done_sentence_is_not_said_for_a_removed_booklet(client, coll, folder):
    coll.add_copy('1000-1')
    put(folder, '1000-1.pdf')
    scanned(coll)
    assert 'Every PDF belongs to a set or is ignored.' in page(client)
    assert post(client, csrf(client), 'instruction-archive', identifier=files(coll)[0]['id']).status_code == 200
    html = page(client)
    assert '0 linked to a set · 0 to assign' in html and 'Every PDF belongs to a set or is ignored.' not in html


def test_the_set_page_loads_the_styles_of_a_linked_booklet(client, coll, folder):
    copy = coll.add_copy('1000-1')
    item = coll.db.execute('SELECT item_id FROM copy').fetchone()[0]
    assert copy and 'bw-instructions.css' not in client.get(f'/collection/item/{item}').get_data(as_text=True)
    put(folder, '1000-1.pdf')
    scanned(coll)
    html = client.get(f'/collection/item/{item}').get_data(as_text=True)
    assert 'Remove from this set' in html and 'bw-instructions.css' in html


def test_the_sheet_finds_sets_with_theme_and_year(client, coll, folder):
    found = client.get(BASE + 'sets?q=1000').json['items']
    assert '1000-1' in [row['number'] for row in found]
    assert all(set(row) == {'number', 'name', 'image', 'theme', 'year'} for row in found)
    year = coll.db.execute("SELECT year FROM catalogue.item WHERE kind='set' AND born_key='1000-1'").fetchone()[0]
    assert next(row for row in found if row['number'] == '1000-1')['year'] == year
    assert client.get(BASE + 'sets?q=').json['items'] == []


def test_the_sheet_leaves_out_a_set_without_a_number(coll, monkeypatch):
    from brickwork.core import instruction_folder_page
    item = coll.db.execute("SELECT id FROM catalogue.item WHERE kind='set' AND born_key='1000-1'").fetchone()[0]
    row = dict(item_id=item, name='A set', image=None)
    monkeypatch.setattr(instruction_folder_page.add, 'search', lambda *a: dict(items=[dict(row, number=None), dict(row, number='1000-1')]))
    assert [found['number'] for found in instruction_folder_page.sets(coll.db, 'set')] == ['1000-1']


def test_a_busy_database_does_not_stop_the_scan(coll, folder, monkeypatch):
    import sqlite3
    monkeypatch.setattr(scans, 'BATCH', 1)
    for name in ('a.pdf', 'b.pdf'):
        put(folder, name)
    job = scans.queue_scan(coll.db, via='app')
    real, refused = scans.Scans._put, []

    def put_step(self, *args, **kwargs):
        if args[2] == 'running' and kwargs.get('count'):
            refused.append(1)
            raise sqlite3.OperationalError('database is locked')
        return real(self, *args, **kwargs)

    monkeypatch.setattr(scans.Scans, '_put', put_step)
    scans.Scans(coll.db).run(job)
    assert refused and state(coll, job) == 'done' and len(rows(coll)) == 2
