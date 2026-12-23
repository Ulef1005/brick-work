"""Versioned CSS and script files leave the app gzipped (#1778): an installation without a compressing proxy loads them about five times smaller.

Only the app's own static files with `?v=` are compressed, never a page or an API answer: those hold tokens and personal data, which a compressed
size could give away. A proxy that compresses (Caddy, nginx) leaves an answer alone that already has a Content-Encoding."""
import gzip
import posixpath

from flask import request

TYPES = ('text/css', 'text/javascript', 'application/javascript')
_packed: dict[str, tuple[str, bytes]] = {}   # file name -> (ETag of the plain file, gzip bytes); one entry per file, replaced when it changes


def pack(response):
    """The complete 200 answer of a versioned static file, gzipped when it is CSS or script and the browser takes gzip."""
    if response.mimetype not in TYPES or response.headers.get('Content-Encoding'):
        return response
    response.vary.add('Accept-Encoding')
    if not request.accept_encodings.quality('gzip') > 0:
        return response
    # The name as the static route resolves it: `./x.css` is the same file, so other spellings of a name never add an entry.
    name, etag = posixpath.normpath(request.view_args['filename']), response.get_etag()[0]
    known = _packed.get(name)
    if known is None or known[0] != etag:
        response.direct_passthrough = False
        known = _packed[name] = (etag, gzip.compress(response.get_data(), 6, mtime=0))
    response.direct_passthrough = False
    response.set_data(known[1])
    response.headers['Content-Encoding'] = 'gzip'
    response.headers.pop('Accept-Ranges', None)
    response.set_etag(f'{etag}-gzip')
    return response
