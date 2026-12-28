"""Sending a linked instruction PDF (#1458): from the open descriptor, never by a path, with range requests."""
import os

from flask import request, send_file

from ..core.instruction_folder import open_file


def send_linked(path):
    """The answer that streams the file at `path` in the instruction folder. Raises FolderError when it cannot be opened; the caller answers 404."""
    descriptor = open_file(path)
    file = None
    try:
        file = os.fdopen(descriptor, 'rb')
        info = os.fstat(file.fileno())
        response = send_file(file, mimetype='application/pdf', as_attachment=True, download_name='instructions.pdf', conditional=False,
                             etag=f'{info.st_mtime_ns:x}-{info.st_size:x}', last_modified=info.st_mtime)
        response.call_on_close(file.close)
        # werkzeug cannot measure a plain file, and without the length it ignores a range; a partial answer then replaces this header.
        response.content_length = info.st_size
        response.make_conditional(request.environ, accept_ranges=True, complete_length=info.st_size)
    except BaseException:
        if file is None:
            os.close(descriptor)
        else:
            file.close()
        raise
    return response
