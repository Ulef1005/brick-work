"""Linked instruction PDFs (#1458): served and previewed from a mounted folder, which is only read. The rows are inserted by hand."""
import builtins
import hashlib
import io
import os
from pathlib import Path
import subprocess
from uuid import uuid4

import pytest

from tests.app4 import app4, client, coll, csrf, pair, world  # noqa: F401
from tests.test_instruction_thumbnails import attach, pdf
from brickwork.core import admin, collection, instruction_folder, instruction_thumbnails as thumbs
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction
from brickwork.store4.connect import now
from brickwork.web import instruction_serve as serve

NAME = 'Secret booklet name.pdf'
BIG = 21 * 1024 * 1024
GONE = 'Preview unavailable · the PDF is not in the folder now'


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / 'mounted'
    path.mkdir()
    monkeypatch.setenv('BW_INSTRUCTION_FOLDER', str(path))
    return path


@pytest.fixture
def api(client, pair):
    """The headers of a read token."""
    from tests.api2 import stored_token
    return {'Authorization': 'Bearer ' + stored_token(pair, ['read'])}


def write_big(path):
    with path.open('wb') as file:
        file.write(b'%PDF-1.4\n')
        file.seek(BIG - 9)
        file.write(b'tail-end\n')


def link(coll, item, folder, name=NAME, content=None):
    """A linked row of the file `name`, which is written first when `content` is given."""
    path = folder / name
    if content is not None:
        path.write_bytes(content)
    info = path.stat()
    with transaction(coll.db):
        identifier = coll.db.execute('INSERT INTO instruction_file(item_id,path,label,added_at) VALUES(?,?,?,?)',
                                     (item, f'data/instructions/folder/{uuid4().hex}.pdf', 'Linked booklet', now())).lastrowid
        coll.db.execute('INSERT INTO instruction_folder_file(path,size,mtime_ns,file_id) VALUES(?,?,?,?)', (name, info.st_size, info.st_mtime_ns, identifier))
    return identifier


def row_of(coll, identifier):
    return coll.db.execute('SELECT * FROM instruction_file WHERE id=?', (identifier,)).fetchone()


def jobs(coll):
    return coll.db.execute('SELECT count(*) FROM job WHERE kind=?', (thumbs.KIND,)).fetchone()[0]


def queue(coll, identifier):
    with transaction(coll.db):
        thumbs.queue(coll.db, identifier)


def web_url(identifier):
    return f'/manage/instructions/{identifier}/download'


def api_url(identifier):
    return f'/api/v2/instruction-files/{identifier}/content'


def routes(identifier, api):
    return ((web_url(identifier), {}), (api_url(identifier), api))


def opened(client, url, **kwargs):
    """A whole answer, closed as a server closes it."""
    return client.get(url, buffered=True, **kwargs)


def noted(monkeypatch, module):
    """The descriptors `module` gets from open_file."""
    seen, real = [], module.open_file

    def note(path):
        descriptor = real(path)
        seen.append(descriptor)
        return descriptor

    monkeypatch.setattr(module, 'open_file', note)
    return seen


def is_closed(descriptor, path):
    """The number may be taken again by another file, so an open one only counts when it is still this file."""
    try:
        info = os.fstat(descriptor)
    except OSError:
        return True
    return info.st_ino != path.stat().st_ino


def snapshot(folder):
    return {p.relative_to(folder).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None)
            for p in folder.rglob('*')}


def records(value, identifier):
    """Every record with this id that carries a content_url, wherever the answer puts it."""
    if isinstance(value, dict):
        if value.get('id') == identifier and 'content_url' in value:
            yield value
        for child in value.values():
            yield from records(child, identifier)
    elif isinstance(value, list):
        for child in value:
            yield from records(child, identifier)


def test_large_linked_pdf_and_ranges(client, coll, world, folder, api):
    write_big(folder / NAME)
    identifier = link(coll, world.keep, folder)
    uploaded = attach(coll, world.keep, pdf())
    content = (folder / NAME).read_bytes()
    for (url, headers), (uploaded_url, uploaded_headers) in zip(routes(identifier, api), routes(uploaded, api)):
        whole = opened(client, url, headers=headers)
        assert whole.status_code == 200 and whole.mimetype == 'application/pdf'
        assert whole.content_length == BIG and whole.data == content
        assert 'instructions.pdf' in whole.headers['Content-Disposition'] and whole.headers['Accept-Ranges'] == 'bytes'
        for asked, start, end in (('bytes=0-7', 0, 8), (f'bytes={BIG - 20}-{BIG - 11}', BIG - 20, BIG - 10), ('bytes=-100', BIG - 100, BIG)):
            part = opened(client, url, headers={**headers, 'Range': asked})
            assert part.status_code == 206 and part.data == content[start:end]
            assert part.content_length == end - start and part.headers['Content-Range'] == f'bytes {start}-{end - 1}/{BIG}'
        beyond = opened(client, url, headers={**headers, 'Range': f'bytes={BIG}-'})
        uploaded_beyond = opened(client, uploaded_url, headers={**uploaded_headers, 'Range': f'bytes={BIG}-'})
        assert beyond.status_code == uploaded_beyond.status_code == 416 and beyond.mimetype == uploaded_beyond.mimetype
        if url == api_url(identifier):
            assert beyond.mimetype == 'application/problem+json'
        again = opened(client, url, headers={**headers, 'If-None-Match': whole.headers['ETag']})
        assert again.status_code == 304 and again.data == b''


@pytest.mark.parametrize('debug', [False, True])
@pytest.mark.parametrize('reason', ['missing', 'no_folder', 'refused', 'unreadable'])
def test_folder_errors_are_404(client, coll, world, folder, api, tmp_path, monkeypatch, caplog, reason, debug):
    if reason == 'unreadable' and os.geteuid() == 0:
        pytest.skip("root ignores the folder's permissions, so nothing would be unreadable")
    identifier = link(coll, world.keep, folder, content=pdf())
    monkeypatch.setitem(client.application.config, 'DEBUG', debug)
    file, aside = folder / NAME, tmp_path / 'aside'
    if reason == 'missing':
        file.rename(aside)
    elif reason == 'no_folder':
        folder.rename(aside)
    elif reason == 'refused':
        file.rename(aside)
        file.symlink_to(aside)
    else:
        file.chmod(0)
    for url, headers in routes(identifier, api):
        response = opened(client, url, headers=headers)
        assert response.status_code == 404
        told = response.get_data(as_text=True) + str(response.headers)
        assert str(folder) not in told and 'Secret booklet' not in told
    assert not [r for r in caplog.records if r.exc_info] and 'Traceback' not in caplog.text
    if reason == 'missing':
        aside.rename(file)
    elif reason == 'no_folder':
        aside.rename(folder)
    elif reason == 'refused':
        file.unlink()
        aside.rename(file)
    else:
        file.chmod(0o644)
    for url, headers in routes(identifier, api):
        assert opened(client, url, headers=headers).status_code == 200


def test_lists_do_not_touch_the_folder(client, coll, world, folder, api, monkeypatch):
    identifier = link(coll, world.keep, folder, content=b'%PDF' + b'x' * 5000)
    touched = []

    def check(there):
        found = [f for f in collection.instruction_files(coll.db, [world.keep])[world.keep] if f['id'] == identifier][0]
        assert found['size_kb'] == (5 if there else None) and not [k for k in found if k.startswith('folder_')]
        for url in ('/api/v2/instruction-files', f'/api/v2/instruction-files/{identifier}'):
            response = client.get(url, headers=api)
            assert response.status_code == 200
            found = list(records(response.get_json(), identifier))
            assert found and all(r['content_url'] == (api_url(identifier) if there else None) for r in found)
        for wanted in (True, False):
            response = client.get(f'/api/v2/instruction-files?has_file={str(wanted).lower()}', headers=api)
            assert bool(list(records(response.get_json(), identifier))) == (wanted == there)
        admin.instruction_overview(coll.db)
        assert client.get(f'/collection/item/{world.keep}').status_code == 200

    # A context of its own: undoing the test's monkeypatch would also undo what the app's fixtures set.
    with monkeypatch.context() as watched:
        def watch(owner, name, every=False):
            real = getattr(owner, name)

            def looked(*args, **kwargs):
                path = args[0] if args else kwargs.get('path', kwargs.get('file'))
                if isinstance(path, (str, bytes, os.PathLike)):
                    text = os.fsdecode(path)
                    if every or text.startswith(str(folder)) or 'data/instructions/folder' in text:
                        touched.append((name, text))
                return real(*args, **kwargs)

            watched.setattr(owner, name, looked)

        for module in (serve, thumbs, instruction_folder):
            watch(module, 'open_file', every=True)
        for owner, name in ((builtins, 'open'), (io, 'open'), (os, 'scandir'), (os, 'listdir'),
                            (os, 'open'), (os, 'stat'), (Path, 'stat'), (Path, 'is_file')):
            watch(owner, name)
        check(True)
        with transaction(coll.db):
            coll.db.execute('UPDATE instruction_folder_file SET missing_at=? WHERE file_id=?', (now(), identifier))
        check(False)
        assert not touched
        with open(folder / NAME, 'rb'):
            pass
        with os.scandir(folder):
            pass
        os.listdir(folder)
        assert {'open', 'scandir', 'listdir'} <= {name for name, _ in touched}
        touched.clear()
    assert not touched
    for url, headers in routes(identifier, api):
        assert opened(client, url, headers=headers).status_code == 200        # back before the next scan


def test_descriptors_are_closed(client, coll, world, folder, api, monkeypatch):
    write_big(folder / NAME)
    identifier = link(coll, world.keep, folder)
    seen = noted(monkeypatch, serve)

    def all_closed(count):
        assert len(seen) == count and all(is_closed(d, folder / NAME) for d in seen)
        seen.clear()

    for url, headers in routes(identifier, api):
        etag = opened(client, url, headers=headers).headers['ETag']
        all_closed(1)
        for extra, status in (({'Range': 'bytes=10-19'}, 206), ({'If-None-Match': etag}, 304), ({'Range': f'bytes={BIG}-'}, 416)):
            assert opened(client, url, headers={**headers, **extra}).status_code == status
            all_closed(1)
        assert client.head(url, headers=headers, buffered=True).status_code == 200
        all_closed(1)
        for extra in ({}, {'Range': 'bytes=0-1000000'}):
            response = client.get(url, headers={**headers, **extra}, buffered=False)
            assert next(response.iter_encoded())
            response.close()
            all_closed(1)


@pytest.mark.parametrize('where', ['send_file', 'fdopen'])
def test_descriptor_is_closed_after_an_exception(client, coll, world, folder, monkeypatch, where):
    identifier = link(coll, world.keep, folder, content=pdf())
    seen = noted(monkeypatch, serve)
    real = os.fdopen

    def broken(*args, **kwargs):
        if where == 'send_file' or args[0] in seen:
            raise RuntimeError('broken on the way')
        return real(*args, **kwargs)

    if where == 'send_file':
        monkeypatch.setattr(serve, 'send_file', broken)
    else:
        monkeypatch.setattr(serve.os, 'fdopen', broken)
    try:
        assert opened(client, web_url(identifier)).status_code == 500
    except RuntimeError:
        pass
    assert len(seen) == 1 and is_closed(seen[0], folder / NAME)


def test_preview_of_a_linked_pdf(client, coll, world, folder, monkeypatch):
    identifier = link(coll, world.keep, folder, content=pdf())
    root = media_root(coll.db)
    assert not (root / 'data/instructions/folder').exists()
    seen, commands, real = noted(monkeypatch, thumbs), [], subprocess.run

    def run(command, **kwargs):
        commands.append((command, kwargs))
        return real(command, **kwargs)

    monkeypatch.setattr(thumbs.subprocess, 'run', run)
    queue(coll, identifier)
    assert thumbs.Thumbnails(coll.db).drain()[0]['state'] == 'done'
    row = row_of(coll, identifier)
    assert row['thumbnail_state'] == 'ready' and row['thumbnail_path'] == row['path'].removesuffix('.pdf') + '.thumb.png'
    assert (root / row['thumbnail_path']).is_file() and not (root / row['path']).exists()
    command, kwargs = commands[0]
    assert command[-2] == f'fd:{seen[0]}' and kwargs['pass_fds'] == (seen[0],)
    assert str(folder) not in ' '.join(command) and 'Secret booklet' not in ' '.join(command)
    assert is_closed(seen[0], folder / NAME)
    assert opened(client, web_url(identifier) + '?thumbnail=1').mimetype == 'image/png'


def test_preview_timeout_closes_the_descriptor(coll, world, folder, monkeypatch):
    identifier = link(coll, world.keep, folder, content=pdf())
    seen = noted(monkeypatch, thumbs)

    def slow(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 10)

    monkeypatch.setattr(thumbs.subprocess, 'run', slow)
    queue(coll, identifier)
    assert thumbs.Thumbnails(coll.db).drain()[0]['state'] == 'failed'
    assert len(seen) == 1 and is_closed(seen[0], folder / NAME)
    assert row_of(coll, identifier)['thumbnail_state'] == 'failed'


def test_large_linked_pdf_has_no_preview(client, coll, world, folder):
    write_big(folder / NAME)
    identifier = link(coll, world.keep, folder)
    thumbs.queue_missing(coll.db)
    thumbs.queue_missing(coll.db)
    queue(coll, identifier)
    row = row_of(coll, identifier)
    assert jobs(coll) == 0 and row['thumbnail_state'] == 'failed' and row['thumbnail_path'] is None
    assert opened(client, web_url(identifier)).content_length == BIG


def test_a_file_that_grew_starts_no_child(coll, world, folder, monkeypatch):
    identifier = link(coll, world.keep, folder, content=pdf())
    queue(coll, identifier)
    write_big(folder / NAME)
    monkeypatch.setattr(thumbs.subprocess, 'run', lambda *a, **kw: pytest.fail('Parser must not start'))
    assert thumbs.Thumbnails(coll.db).drain()[0]['state'] == 'failed'
    assert row_of(coll, identifier)['thumbnail_state'] == 'failed'


def test_missing_linked_file(coll, world, folder):
    identifier = link(coll, world.keep, folder, content=pdf())
    queue(coll, identifier)
    (folder / NAME).unlink()
    job = thumbs.Thumbnails(coll.db).drain()[0]
    assert job['state'] == 'failed'
    assert [r[0] for r in coll.db.execute('SELECT error FROM job_step WHERE job_id=?', (job['id'],))] == [GONE]
    thumbs.queue_missing(coll.db)
    thumbs.queue_missing(coll.db)
    assert jobs(coll) == 1
    with transaction(coll.db):
        coll.db.execute('UPDATE instruction_folder_file SET missing_at=? WHERE file_id=?', (now(), identifier))
        coll.db.execute('UPDATE instruction_file SET thumbnail_state=NULL WHERE id=?', (identifier,))
    thumbs.queue_missing(coll.db)
    assert jobs(coll) == 1


def test_the_folder_is_only_read(client, coll, world, folder, api):
    (folder / 'sub').mkdir()
    write_big(folder / 'large.pdf')
    small = link(coll, world.keep, folder, f'sub/{NAME}', pdf())
    large = link(coll, world.keep, folder, 'large.pdf')
    paths = [folder / 'large.pdf', folder / 'sub' / NAME]
    for path in paths:
        path.chmod(0o444)
    before = snapshot(folder)
    (folder / 'sub').chmod(0o555)
    folder.chmod(0o555)
    try:
        thumbs.queue_missing(coll.db)
        assert [j['state'] for j in thumbs.Thumbnails(coll.db).drain()] == ['done']
        for identifier in (small, large):
            for url, headers in routes(identifier, api):
                assert opened(client, url, headers=headers).status_code == 200
                assert opened(client, url, headers={**headers, 'Range': 'bytes=0-3'}).data == b'%PDF'
        assert snapshot(folder) == before
    finally:
        folder.chmod(0o755)
        (folder / 'sub').chmod(0o755)


def test_read_only_instance_opens_linked_pdfs(client, coll, world, folder, api, monkeypatch):
    identifier = link(coll, world.keep, folder, content=pdf())
    monkeypatch.setenv('BW_READ_ONLY', '1')
    for url, headers in routes(identifier, api):
        assert opened(client, url, headers=headers).data == (folder / NAME).read_bytes()


def test_unlinked_and_archived_rows_are_404(client, coll, world, folder, api):
    unlinked = link(coll, world.keep, folder, content=pdf())
    archived = link(coll, world.keep, folder, 'other.pdf', pdf())
    with transaction(coll.db):
        coll.db.execute('DELETE FROM instruction_folder_file WHERE file_id=?', (unlinked,))
        coll.db.execute('UPDATE instruction_file SET archived_at=? WHERE id=?', (now(), archived))
    for identifier in (unlinked, archived):
        for url, headers in routes(identifier, api):
            assert opened(client, url, headers=headers).status_code == 404


def test_uploaded_pdf_never_opens_the_folder(client, coll, world, folder, api, monkeypatch):
    content = pdf()
    identifier = attach(coll, world.keep, content)
    for module in (serve, thumbs, instruction_folder):
        monkeypatch.setattr(module, 'open_file', lambda *a, **kw: pytest.fail('An uploaded PDF is not in the folder'))
    assert thumbs.Thumbnails(coll.db).drain()[0]['state'] == 'done'
    for url, headers in routes(identifier, api):
        response = opened(client, url, headers=headers)
        assert response.status_code == 200 and response.mimetype == 'application/pdf' and response.data == content
        assert 'instructions.pdf' in response.headers['Content-Disposition']
    assert opened(client, web_url(identifier) + '?thumbnail=1').mimetype == 'image/png'
