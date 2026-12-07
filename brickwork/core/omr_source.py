"""Bounded HTTPS transport for OMR set pages and model files."""
import os
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from brickwork.store4.omr import OmrHttpStatus, PAGE_LIMIT

from .instruction_sources import RetryAfter, TOTAL_TIMEOUT
from .sources.base import NoRedirect, USER_AGENT

ADAPTER = None


class OmrSource:
    """HTTPS transport restricted to library.ldraw.org with no redirects."""

    def __init__(self, *, opener=None, monotonic=None):
        self._opener = opener
        self._monotonic = monotonic

    def fetch(self, url, limit=PAGE_LIMIT, *, opener=None, monotonic=None):
        if not isinstance(url, str) or not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
            raise ValueError('Choose an HTTPS library.ldraw.org URL within the download limit')
        parts = urlsplit(url)
        if parts.scheme != 'https' or parts.netloc not in ('library.ldraw.org', 'library.ldraw.org:443'):
            raise ValueError('Choose an HTTPS library.ldraw.org URL within the download limit')
        request = Request(url, headers={'User-Agent': USER_AGENT})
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
                    raise OmrHttpStatus(status)
                size = headers.get('Content-Length')
                try:
                    too_big = bool(size) and int(size) > limit
                except ValueError:
                    raise ValueError('Invalid Content-Length header') from None
                if too_big:
                    raise ValueError('Response exceeds the download limit')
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
                        raise ValueError('Response exceeds the download limit')
                    chunks.append(chunk)
                return b''.join(chunks)
        except HTTPError as error:
            try:
                headers = error.headers if error.headers is not None else {}
                retry_after = headers.get('Retry-After')
                if error.code == 429 or (error.code == 503 and retry_after):
                    raise RetryAfter(retry_after) from None
                raise OmrHttpStatus(error.code) from None
            finally:
                error.close()


def adapter():
    """Return the active OMR adapter, or None when live fetching is disabled."""
    if ADAPTER is not None:
        return ADAPTER
    if os.environ.get('BW_OMR_FETCH') == '1':
        return OmrSource()
    return None
