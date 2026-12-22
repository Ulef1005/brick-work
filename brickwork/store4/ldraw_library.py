"""Download and manage the LDraw parts library."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import http.client
import json
import logging
import os
from pathlib import Path
import re
import shutil
import tempfile
import urllib.error
import urllib.request
import zipfile
import zlib

from brickwork.version import __version__
from brickwork.store4.cli import BuildBusy, Paths, download_lock
from brickwork.store4.errors import Store4Error

PTRELEASES_URL = 'https://library.ldraw.org/ptreleases/tab'
ALLOWED_URL_PREFIX = 'https://library.ldraw.org/'

MAX_TEXT_BYTES = 5 * 1024 * 1024
DOWNLOAD_LIMIT_BYTES = 300 * 1024 * 1024
MAX_ZIP_MEMBERS = 100_000
MAX_UNPACKED_BYTES = int(1.5 * 1024 * 1024 * 1024)
REQUEST_TIMEOUT = 30
CHUNK_SIZE = 64 * 1024

USER_AGENT = f'BrickWork/{__version__} (+self-hosted)'   # as brickwork/core/sources/base.py; store4 does not import core

_RELEASE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}$')
_RELEASE_PREFIX_RE = re.compile(r'([0-9]{4})-([0-9]{1,2})(?![0-9])')
_MD5_RE = re.compile(r'^[0-9a-fA-F]{32}$')
_DRIVE_PREFIX_RE = re.compile(r'^[A-Za-z]:')
_SYMLINK_MODE = 0o120000
_TYPE_MASK = 0o170000

logger = logging.getLogger(__name__)


class LdrawError(Store4Error):
    """Raised when fetching, validating, or unpacking the LDraw library fails."""


def _check_response_url(resp) -> None:
    final_url = resp.geturl()
    if not isinstance(final_url, str) or not final_url.startswith(ALLOWED_URL_PREFIX):
        raise LdrawError('Disallowed LDraw response URL')


class _LdrawOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not isinstance(newurl, str) or not newurl.startswith(ALLOWED_URL_PREFIX):
            raise LdrawError('Disallowed LDraw redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_LdrawOnlyRedirect)


def _urlopen(req, timeout=None):
    return _OPENER.open(req, timeout=timeout)


def fetch_text(url: str) -> str:
    """Fetch a small UTF-8/text response from an LDraw URL."""
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    try:
        with _urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            _check_response_url(resp)
            chunks = []
            total = 0
            while True:
                to_read = min(CHUNK_SIZE, MAX_TEXT_BYTES - total + 1)
                chunk = resp.read(to_read)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_TEXT_BYTES:
                    raise LdrawError(f'Response exceeds {MAX_TEXT_BYTES} byte limit')
                chunks.append(chunk)
            headers = getattr(resp, 'headers', None)
            charset = (headers.get_content_charset() if headers else None) or 'utf-8'
            return b''.join(chunks).decode(charset)
    except LdrawError:
        raise
    except urllib.error.HTTPError as exc:
        address = url.removeprefix('https://')
        raise LdrawError(f'Failed to fetch {address} (HTTP {exc.code})') from None
    except (OSError, urllib.error.URLError, http.client.HTTPException, ValueError, LookupError) as exc:
        address = url.removeprefix('https://')
        raise LdrawError(f'Failed to fetch {address} ({type(exc).__name__})') from None


def fetch_file(url: str, target: Path | str, *, limit: int) -> None:
    """Stream a remote file to target, stopping if more than limit bytes arrive."""
    target_path = Path(target)
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    try:
        with _urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            _check_response_url(resp)
            with open(target_path, 'wb') as out:
                total = 0
                while True:
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > limit:
                        raise LdrawError(f'Download exceeds {limit} byte limit')
                    out.write(chunk)
    except LdrawError:
        raise
    except urllib.error.HTTPError as exc:
        address = url.removeprefix('https://').split('?', 1)[0]
        raise LdrawError(f'Failed to download LDraw archive from {address} (HTTP {exc.code})') from None
    except (OSError, urllib.error.URLError, http.client.HTTPException, ValueError) as exc:
        raise LdrawError(f'Failed to download LDraw archive ({type(exc).__name__})') from None


def _validate_release(release: object) -> str:
    if not isinstance(release, str) or not _RELEASE_RE.fullmatch(release):
        raise LdrawError('Invalid LDraw release identifier')
    return release


def _parse_complete_row(tab_text: str, release: str) -> dict:
    for line in tab_text.splitlines():
        if not line.strip():
            continue
        parts = line.split('\t')
        if len(parts) < 4 or parts[0].strip() != 'COMPLETE' or parts[1].strip() != release:
            continue
        if parts[3].strip().upper() != 'ZIP':
            continue
        if len(parts) < 7:
            raise LdrawError('Invalid COMPLETE release row')
        url = parts[4].strip()
        if not url.startswith(ALLOWED_URL_PREFIX):
            raise LdrawError('Disallowed LDraw download URL')
        size_str = parts[5].strip()
        if not re.fullmatch(r'[0-9]{1,12}', size_str):
            raise LdrawError('Invalid LDraw archive size')
        size = int(size_str)
        if size <= 0:
            raise LdrawError('Invalid LDraw archive size')
        md5_str = parts[6].strip()
        if not _MD5_RE.fullmatch(md5_str):
            raise LdrawError('Invalid LDraw archive MD5')
        return {
            'release': release,
            'url': url,
            'bytes': size,
            'md5': md5_str.lower(),
        }
    raise LdrawError(f'Missing COMPLETE release row for {release}')


def latest(fetch_text=fetch_text) -> dict:
    """Return metadata for the latest COMPLETE LDraw release.

    Raises if an invalid COMPLETE ZIP row is newer than the newest valid
    candidate (or cannot be ordered before it) instead of falling back.
    """
    tab_text = fetch_text(PTRELEASES_URL)
    candidates = []
    failures: list[tuple[str, LdrawError]] = []
    for line in tab_text.splitlines():
        if not line.strip():
            continue
        parts = line.split('\t')
        if parts[0].strip() != 'COMPLETE':
            continue
        if len(parts) < 4:   # cut off before the format column: it may be the newest release
            failures.append((parts[1].strip() if len(parts) > 1 else '', LdrawError('Invalid LDraw release row')))
            continue
        if parts[3].strip().upper() != 'ZIP':
            continue
        release_id = parts[1].strip()
        try:
            release = _validate_release(release_id)
            candidates.append(_parse_complete_row(line, release))
        except LdrawError as exc:
            failures.append((release_id, exc))
    if not candidates:
        if failures:
            raise failures[-1][1]
        raise LdrawError('No COMPLETE release in the LDraw release list')
    newest = max(candidates, key=lambda row: row['release'])
    newest_release = newest['release']
    newest_ym = (int(newest_release[:4]), int(newest_release[5:7]))
    for release_id, exc in failures:
        if _RELEASE_RE.fullmatch(release_id):
            if release_id > newest_release:
                raise exc
        else:
            match = _RELEASE_PREFIX_RE.match(release_id)
            if match is None or (int(match.group(1)), int(match.group(2))) >= newest_ym:
                raise exc
    return newest


def _parse_manifest_data(release_dir: Path) -> dict | None:
    manifest_path = release_dir / 'manifest.json'
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or data.get('release') != release_dir.name:
        return None
    downloaded_at = data.get('downloaded_at')
    if not isinstance(downloaded_at, str) or not downloaded_at:
        return None
    ldraw_dir = release_dir / 'ldraw'
    ldconfig = ldraw_dir / 'LDConfig.ldr'
    if (
        ldraw_dir.is_symlink()
        or not ldraw_dir.is_dir()
        or ldconfig.is_symlink()
        or not ldconfig.is_file()
    ):
        return None
    return data


def _read_manifest(release_dir: Path) -> dict | None:
    data = _parse_manifest_data(release_dir)
    if data is None:
        return None
    return {
        'release': release_dir.name,
        'dir': release_dir / 'ldraw',
        'downloaded_at': data['downloaded_at'],
    }


def current(paths: Paths) -> dict | None:
    """Return {release, dir, downloaded_at} for the newest valid LDraw release, or None."""
    try:
        entries = list(paths.ldraw.iterdir())
    except OSError:
        return None
    candidates = [
        entry
        for entry in entries
        if not entry.is_symlink() and entry.is_dir() and _RELEASE_RE.fullmatch(entry.name)
    ]
    candidates.sort(key=lambda entry: entry.name, reverse=True)
    for entry in candidates:
        manifest = _read_manifest(entry)
        if manifest is not None:
            return manifest
    return None


def _stream_md5_and_size(path: Path) -> tuple[int, str]:
    size = 0
    digest = hashlib.md5()
    try:
        with open(path, 'rb') as handle:
            while True:
                chunk = handle.read(CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                digest.update(chunk)
    except OSError:
        raise LdrawError('Failed to read downloaded archive') from None
    return size, digest.hexdigest()


def _validate_zip_members(infos: list[zipfile.ZipInfo]) -> None:
    if len(infos) > MAX_ZIP_MEMBERS:
        raise LdrawError('Archive exceeds member limit')
    declared_total = 0
    has_ldconfig = False
    for info in infos:
        name = info.filename
        if not name or name.startswith('/') or '\\' in name or _DRIVE_PREFIX_RE.match(name):
            raise LdrawError('Archive contains an unsafe member path')
        raw_parts = name.rstrip('/').split('/')
        if '' in raw_parts or '.' in raw_parts or '..' in raw_parts:
            raise LdrawError('Archive contains an unsafe member path')
        if raw_parts[0] != 'ldraw' or (not info.is_dir() and len(raw_parts) < 2):
            raise LdrawError('Archive contains a member outside ldraw/')
        if ((info.external_attr >> 16) & _TYPE_MASK) == _SYMLINK_MODE:
            raise LdrawError('Archive contains a symlink member')
        if info.file_size < 0:
            raise LdrawError('Archive contains an invalid member size')
        declared_total += info.file_size
        if declared_total > MAX_UNPACKED_BYTES:
            raise LdrawError('Archive exceeds unpacked size limit')
        if not info.is_dir() and name == 'ldraw/LDConfig.ldr':
            has_ldconfig = True
    if not has_ldconfig:
        raise LdrawError('Archive missing ldraw/LDConfig.ldr')


def _unpack_zip(zip_path: Path, release_dir: Path) -> int:
    try:
        with zipfile.ZipFile(zip_path, 'r') as zf:
            infos = zf.infolist()
            _validate_zip_members(infos)
            real_total = 0
            file_count = 0
            for info in infos:
                parts = info.filename.rstrip('/').split('/')
                target = release_dir.joinpath(*parts)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, 'r') as src, open(target, 'wb') as dst:
                    while True:
                        chunk = src.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        real_total += len(chunk)
                        if real_total > MAX_UNPACKED_BYTES:
                            raise LdrawError('Unpacked archive exceeds size limit')
                        dst.write(chunk)
                file_count += 1
            return file_count
    except LdrawError:
        raise
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        zlib.error,
        EOFError,
        OSError,
        RuntimeError,
        ValueError,
        NotImplementedError,
    ) as exc:
        raise LdrawError(f'Failed to unpack LDraw archive ({type(exc).__name__})') from None


def _remove_tree_if_exists(path: Path) -> None:
    if path.is_symlink():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink(missing_ok=True)


def _remove_manifest_tmps(release_dir: Path) -> None:
    for entry in release_dir.iterdir():
        if entry.name.startswith('.manifest-') and entry.name.endswith('.tmp'):
            _remove_tree_if_exists(entry)


def _cleanup_failed_run(release_dir: Path, part_path: Path, ldraw_dir: Path) -> None:
    for cleanup_fn in (
        lambda: part_path.unlink(missing_ok=True) if (part_path.is_symlink() or part_path.exists()) else None,
        lambda: _remove_tree_if_exists(ldraw_dir),
        lambda: _remove_manifest_tmps(release_dir),
    ):
        try:
            cleanup_fn()
        except OSError as exc:
            logger.warning('Failed to clean up LDraw staging files (%s)', type(exc).__name__)
    if release_dir.is_dir() and not release_dir.is_symlink():
        try:
            release_dir.rmdir()
        except OSError:
            pass


def _write_manifest(release_dir: Path, manifest: dict) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            'w',
            dir=release_dir,
            prefix='.manifest-',
            suffix='.tmp',
            encoding='utf-8',
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            json.dump(manifest, handle, indent=2)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, release_dir / 'manifest.json')
    except OSError:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise LdrawError('Failed to write LDraw manifest') from None


def _remove_older_releases(ldraw_root: Path, keep_release: str) -> None:
    try:
        entries = list(ldraw_root.iterdir())
    except Exception as exc:
        logger.warning('Failed to list LDraw releases for cleanup (%s)', type(exc).__name__)
        return
    for entry in entries:
        try:
            if entry.is_symlink() or not entry.is_dir():
                continue
            if _RELEASE_RE.fullmatch(entry.name) and entry.name < keep_release:
                shutil.rmtree(entry)
        except Exception as exc:
            logger.warning('Failed to remove older LDraw release %s (%s)', entry.name, type(exc).__name__)


def download(paths: Paths, fetch_text=fetch_text, fetch_file=fetch_file) -> dict:
    """Download, verify, and unpack the latest LDraw library if not already current."""
    try:
        with download_lock(paths):
            info = latest(fetch_text=fetch_text)
            existing = current(paths)
            if existing is not None and existing['release'] >= info['release']:
                _remove_older_releases(paths.ldraw, existing['release'])
                return {
                    'release': existing['release'],
                    'dir': existing['dir'],
                    'downloaded_at': existing['downloaded_at'],
                    'downloaded': False,
                }

            paths.ldraw.mkdir(parents=True, exist_ok=True)
            release_dir = paths.ldraw / info['release']
            if release_dir.is_symlink():
                raise LdrawError('Invalid LDraw release directory')
            if release_dir.is_dir():
                complete = _read_manifest(release_dir)
                if complete is not None:
                    _remove_older_releases(paths.ldraw, complete['release'])
                    return {
                        'release': complete['release'],
                        'dir': complete['dir'],
                        'downloaded_at': complete['downloaded_at'],
                        'downloaded': False,
                    }
            release_dir.mkdir(exist_ok=True)

            part_path = release_dir / 'complete.zip.part'
            ldraw_dir = release_dir / 'ldraw'
            manifest_path = release_dir / 'manifest.json'
            # Clear any leftover state from an interrupted run before starting fresh.
            _remove_tree_if_exists(part_path)
            _remove_tree_if_exists(ldraw_dir)
            _remove_tree_if_exists(manifest_path)
            _remove_manifest_tmps(release_dir)

            try:
                fetch_file(info['url'], part_path, limit=DOWNLOAD_LIMIT_BYTES)

                actual_size, actual_md5 = _stream_md5_and_size(part_path)
                if actual_size != info['bytes'] or actual_md5 != info['md5']:
                    raise LdrawError('Downloaded LDraw archive failed verification')

                file_count = _unpack_zip(part_path, release_dir)
                part_path.unlink(missing_ok=True)

                downloaded_at = datetime.now(timezone.utc).isoformat()
                manifest = {
                    'release': info['release'],
                    'bytes': info['bytes'],
                    'md5': info['md5'],
                    'downloaded_at': downloaded_at,
                    'file_count': file_count,
                }
                _write_manifest(release_dir, manifest)
            except Exception:
                try:
                    _cleanup_failed_run(release_dir, part_path, ldraw_dir)
                except Exception as cleanup_exc:
                    logger.warning(
                        'Cleanup after failed LDraw download raised %s',
                        type(cleanup_exc).__name__,
                    )
                raise

            _remove_older_releases(paths.ldraw, info['release'])
            return {
                'release': info['release'],
                'dir': ldraw_dir,
                'downloaded_at': downloaded_at,
                'downloaded': True,
            }
    except (BuildBusy, LdrawError):
        raise
    except Exception as exc:
        raise LdrawError(f'LDraw download failed ({type(exc).__name__})') from None
