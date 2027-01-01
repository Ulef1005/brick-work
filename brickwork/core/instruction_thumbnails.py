"""Derived page previews, parsed only by a bounded job child process."""
from contextlib import closing, nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys

from .instruction_folder import LINKED_PREFIX, FolderError, open_file
from .pipeline import Pipeline
from .transaction import transaction
from ..store4.connect import now

KIND = 'instruction_thumbnail'
MAX_BYTES = 20 * 1024 * 1024
TIMEOUT = 10
MEMORY_LIMIT = 1024 * 1024 * 1024  # address space of the render child
CPU_LIMIT = 20  # CPU seconds of the render child
CHILD_ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}


def limit_child(memory=MEMORY_LIMIT, cpu=CPU_LIMIT):
    """Cap the child process's memory and CPU before it parses untrusted input.

    Runs inside the child itself (not as the parent's preexec_fn, which is unsafe in a threaded server). A platform that
    refuses a limit (macOS does not enforce RLIMIT_AS) keeps running without it.
    """
    import resource
    for name, value in (('RLIMIT_AS', memory), ('RLIMIT_CPU', cpu)):
        try:
            resource.setrlimit(getattr(resource, name), (value, value))
        except (ValueError, OSError, AttributeError):
            pass


def render(source, target):
    """Render page one without document actions or JavaScript; used only in the job child.

    `source` is a path, or `fd:N` for a descriptor the parent opened: a linked file is never opened again by its path.
    """
    import pypdfium2 as pdfium
    descriptor = int(str(source)[3:]) if str(source).startswith('fd:') else None
    with nullcontext(str(source)) if descriptor is None else os.fdopen(descriptor, 'rb') as pdf:
        size = Path(source).stat().st_size if descriptor is None else os.fstat(descriptor).st_size
        if size > MAX_BYTES:
            raise ValueError('PDF exceeds preview limit')
        with pdfium.PdfDocument(pdf) as document:
            with closing(document[0]) as page:
                width, height = page.get_size()
                if width <= 0 or height <= 0 or height / width > 10:
                    raise ValueError('Unsupported page dimensions')
                with closing(page.render(scale=240 / width)) as bitmap:
                    bitmap.to_pil().convert('RGB').save(target, format='PNG')


def queue(db, identifier):
    """Queue exactly one active preview job inside the attachment transaction."""
    row = db.execute('''SELECT f.item_id,f.path,l.size FROM main.instruction_file f LEFT JOIN main.instruction_folder_file l ON l.file_id=f.id
        WHERE f.id=?''', (identifier,)).fetchone()
    if row is None:
        return
    # SQLite can reuse the id of a deleted row (Undo of a linked PDF), so the job names the row's path too.
    payload = json.dumps({'file_id': identifier, 'path': row[1]})
    old_payload = json.dumps({'file_id': identifier})
    if db.execute("SELECT 1 FROM main.job WHERE kind=? AND payload IN (?,?) AND state IN ('queued','running')",
                  (KIND, payload, old_payload)).fetchone():
        return
    if row[2] is not None and row[2] > MAX_BYTES:      # a linked file this large opens, but has no preview
        db.execute("UPDATE main.instruction_file SET thumbnail_state='failed',thumbnail_path=NULL WHERE id=?", (identifier,))
        return
    stamp = now()
    job = db.execute("""INSERT INTO main.job(source,kind,item_id,state,payload,via,created_at,updated_at)
        VALUES('import',?,?,'queued',?,'app',?,?)""", (KIND, row[0], payload, stamp, stamp)).lastrowid
    db.execute("INSERT INTO main.job_step(job_id,name,position,sources,updated_at) VALUES(?,'thumbnail',0,'[]',?)", (job, stamp))
    db.execute("UPDATE main.instruction_file SET thumbnail_state='pending',thumbnail_path=NULL WHERE id=?", (identifier,))


def queue_missing(db):
    """Restore derived data on worker startup, without retrying corrupt PDFs forever."""
    from .media import can_stat, media_root, stored_path
    root = media_root(db)
    with transaction(db):
        for row in db.execute("""SELECT f.*, l.file_id AS linked FROM main.instruction_file f
                LEFT JOIN main.instruction_folder_file l ON l.file_id=f.id
                WHERE f.archived_at IS NULL AND (f.thumbnail_state IS NULL OR f.thumbnail_state='ready') AND l.missing_at IS NULL""").fetchall():
            if row['thumbnail_path'] and (root / row['thumbnail_path']).is_file():
                continue
            # A PDF of the app's folder that is not there would only turn `failed`; left as it is, a start after it is back queues it.
            if row['linked'] is None:
                path = stored_path(root, row['path'])
                if path is None or not can_stat(path):
                    continue
            queue(db, row['id'])


class Thumbnails(Pipeline):
    kind = KIND

    def queue_retry(self, job, step=None):
        with transaction(self.db):
            super().queue_retry(job, step)
            payload = json.loads(self.status(job)['payload'])
            identifier, path = payload['file_id'], payload.get('path')
            if path is None:
                self.db.execute("UPDATE main.instruction_file SET thumbnail_state='pending' WHERE id=?", (identifier,))
            else:
                self.db.execute("UPDATE main.instruction_file SET thumbnail_state='pending' WHERE id=? AND path=?", (identifier, path))

    def _no_preview(self, job, saved, identifier, path, message):
        with transaction(self.db):
            self.db.execute("UPDATE main.instruction_file SET thumbnail_path=NULL,thumbnail_state='failed' WHERE id=? AND path=?",
                            (identifier, path))
            self._put(job['id'], saved['name'], 'failed', code='invalid_reply', error=message)

    def _step(self, job, saved):
        from .media import media_root
        payload = json.loads(job['payload'])
        identifier, expected_path = payload['file_id'], payload.get('path')
        row = self.db.execute('''SELECT f.*,l.path AS folder_path FROM main.instruction_file f
            LEFT JOIN main.instruction_folder_file l ON l.file_id=f.id WHERE f.id=?''', (identifier,)).fetchone()
        path = row['path'] if row else None
        target = temporary = descriptor = None
        try:
            if not row or expected_path is not None and path != expected_path:
                self._put(job['id'], saved['name'], 'done', count=0)
                return
            # An archived file is rendered too: Undo or restore brings it back, and a skipped job would leave it 'pending' for good.
            root = media_root(self.db).resolve()
            source = (root / path).resolve()
            if not source.is_relative_to(root / 'data/instructions'):
                raise ValueError('PDF has an invalid path')
            linked = row['folder_path']
            if linked is None:
                argument, handed, size = str(source), {}, source.stat().st_size
            else:
                descriptor = open_file(linked)
                argument, handed, size = f'fd:{descriptor}', {'pass_fds': (descriptor,)}, os.fstat(descriptor).st_size
            if size > MAX_BYTES:
                raise ValueError('PDF exceeds preview limit')
            target = source.with_suffix('.thumb.png')
            if linked is not None:
                target.parent.mkdir(parents=True, exist_ok=True)      # no PDF is stored there, so nothing else makes the folder
            temporary = target.with_name(target.name + f'.{job["id"]}.tmp')
            subprocess.run([sys.executable, '-m', __name__, argument, str(temporary)],
                           timeout=TIMEOUT, check=True, env=CHILD_ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **handed)
            temporary.replace(target)
            with transaction(self.db):
                updated = self.db.execute("UPDATE main.instruction_file SET thumbnail_path=?,thumbnail_state='ready' WHERE id=? AND path=?",
                                          (target.relative_to(root).as_posix(), identifier, path)).rowcount
                self._put(job['id'], saved['name'], 'done', count=1)
            if not updated and path.startswith(LINKED_PREFIX):
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass  # Cleanup failure must not replace the recorded render result.
        except FolderError:
            self._no_preview(job, saved, identifier, path, 'Preview unavailable · the PDF is not in the folder now')
        except Exception:
            self._no_preview(job, saved, identifier, path, 'Preview unavailable · the PDF still opens')
        finally:
            if descriptor is not None:
                os.close(descriptor)
            if temporary:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass  # Cleanup failure must not replace the recorded render result.


def runner_for(db, kind):
    """Select the durable runner for a job, including preview retries."""
    from .instructions import Downloads, DOWNLOAD_KIND
    from .instruction_scan import Scans, KIND as SCAN_KIND
    if kind == SCAN_KIND:
        return Scans(db)
    return Thumbnails(db) if kind == KIND else Downloads(db) if kind == DOWNLOAD_KIND else Pipeline(db)


if __name__ == '__main__':
    try:
        limit_child()
        render(sys.argv[1], sys.argv[2])
    except Exception:
        sys.exit(1)
