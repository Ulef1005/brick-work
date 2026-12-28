"""Bounded HTTPS transport for the OMR's list and its model files."""
from http.client import IncompleteRead
import os
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from brickwork.store4.omr import OmrHttpStatus

from .instruction_sources import RetryAfter, TOTAL_TIMEOUT
from .sources.base import NoRedirect, USER_AGENT

ADAPTER = None


LDRAW_HOST = 'library.ldraw.org'
SITE_HOST = 'www.backoftheboxbuilds.com'        # the website of the site builds; here, so `own_models` and `site_builds` both read it


class OverLimit(ValueError):
    """The body is longer than the caller's limit."""


class OmrSource:
    """HTTPS transport restricted to one host (library.ldraw.org unless said otherwise) with no redirects."""

    def __init__(self, *, host=LDRAW_HOST, opener=None, monotonic=None):
        self._host = host
        self._opener = opener
        self._monotonic = monotonic

    def fetch(self, url, limit, *, opener=None, monotonic=None):
        """The body of one file."""
        return self._request(url, limit, {}, opener, monotonic)[0]

    def fetch_list(self, url, limit, *, etag=None, last_modified=None, opener=None, monotonic=None):
        """`{'body', 'etag', 'last_modified'}`, or `None` when the list is still the one `etag` or `last_modified` names."""
        known = {'If-None-Match': etag, 'If-Modified-Since': last_modified}
        known = {name: value for name, value in known.items() if value}
        try:
            body, headers = self._request(url, limit, known, opener, monotonic)
        except OmrHttpStatus as error:
            if error.status == 304 and known:
                return None
            raise
        return {'body': body, 'etag': headers.get('ETag'), 'last_modified': headers.get('Last-Modified')}

    def _request(self, url, limit, extra_headers, opener, monotonic):
        """One GET: `(body, response headers)`."""
        refused = f'Choose an HTTPS {self._host} URL within the download limit'
        if not isinstance(url, str) or not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
            raise ValueError(refused)
        parts = urlsplit(url)
        if parts.scheme != 'https' or parts.netloc not in (self._host, f'{self._host}:443'):
            raise ValueError(refused)
        request = Request(url, headers={'User-Agent': USER_AGENT, **extra_headers})
        open_request = opener or self._opener or build_opener(NoRedirect()).open
        clock = monotonic or self._monotonic or time.monotonic
        deadline = clock() + TOTAL_TIMEOUT
        try:
            with open_request(request, timeout=20) as response:
                status = getattr(response, 'status', None)
                if status is None and hasattr(response, 'getcode'):
                    status = response.getcode()
                headers = response.headers if getattr(response, 'headers', None) is not None else {}
                if status is not None and status != 200:
                    retry_after = headers.get('Retry-After')
                    if status == 429 or (status == 503 and retry_after):
                        raise RetryAfter(retry_after)
                    raise self._status(status)
                size = headers.get('Content-Length')
                try:
                    size = int(size) if size else None
                except ValueError:
                    raise ValueError('Invalid Content-Length header') from None
                if size is not None and size > limit:
                    raise OverLimit('Response exceeds the download limit')
                read_fn = getattr(response, 'read1', response.read)
                chunks = []
                total = 0
                while True:
                    if clock() > deadline:
                        raise ValueError('Download took too long')
                    chunk = read_fn(min(65536, limit + 1 - total))
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > limit:
                        raise OverLimit('Response exceeds the download limit')
                    chunks.append(chunk)
                body = b''.join(chunks)
                if size is not None and total < size:        # `read1` ends without an error when the connection is cut
                    raise IncompleteRead(body, size - total)
                return body, headers
        except HTTPError as error:
            try:
                headers = error.headers if error.headers is not None else {}
                retry_after = headers.get('Retry-After')
                if error.code == 429 or (error.code == 503 and retry_after):
                    raise RetryAfter(retry_after) from None
                raise self._status(error.code) from None
            finally:
                error.close()

    def _status(self, status):
        """The error of a non-200 answer; another host than the OMR's is named."""
        return OmrHttpStatus(status, None if self._host == LDRAW_HOST else f'{self._host} returned HTTP {status}')


def allowed():
    """The one reader of `BW_OMR_FETCH`: live list and model requests are on only when it is exactly `1`."""
    return os.environ.get('BW_OMR_FETCH') == '1'


def adapter():
    """Return the active OMR adapter, or None when live fetching is disabled."""
    if ADAPTER is not None:
        return ADAPTER
    if allowed():
        return OmrSource()
    return None
