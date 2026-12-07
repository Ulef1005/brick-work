"""Download and manage the LDraw parts library."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import urllib.error
import urllib.request
import zipfile
import zlib

from brickwork.core.sources.base import USER_AGENT
from brickwork.store4.cli import Paths, download_lock

LATEST_URL = 'https://library.ldraw.org/update/latest'
PTRELEASES_URL = 'https://library.ldraw.org/ptreleases/tab'
ALLOWED_URL_PREFIX = 'https://library.ldraw.org/'

DOWNLOAD_LIMIT_BYTES = 300 * 1024 * 1024
MAX_ZIP_MEMBERS = 100_000
MAX_UNPACKED_BYTES = int(1.5 * 1024 * 1024 * 1024)
REQUEST_TIMEOUT = 30
CHUNK_SIZE = 64 * 1024

_RELEASE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}$')
_MD5_RE = re.compile(r'^[0-9a-fA-F]{32}$')
_DRIVE_PREFIX_RE = re.compile(r'^[A-Za-z]:')
_SYMLINK_MODE = 0o120000
_TYPE_MASK = 0o170000


class LdrawError(Exception):
    """Raised when fetching, validating, or unpacking the LDraw library fails."""


def fetch_text(url: str) -> str:
    """Fetch a small UTF-8/text response from an LDraw URL."""
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            headers = getattr(resp, 'headers', None)
            charset = (headers.get_content_charset() if headers else None) or 'utf-8'
            return resp.read().decode(charset)
    except (OSError, urllib.error.URLError, ValueError) as exc:
        raise LdrawError(f'Failed to fetch {url}') from exc


def fetch_file(url: str, target: Path | str, *, limit: int) -> None:
    """Stream a remote file to target, stopping if more than limit bytes arrive."""
    target_path = Path(target)
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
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
    except (OSError, urllib.error.URLError, ValueError) as exc:
        raise LdrawError('Failed to download LDraw archive') from exc


def _validate_release(release: object) -> str:
    if not isinstance(release, str) or not _RELEASE_RE.fullmatch(release):
        raise LdrawError('Invalid LDraw release identifier')
    return release


def _parse_complete_row(tab_text: str, release: str) -> dict:
    for line in tab_text.splitlines():
        if not line.strip():
            continue
        parts = line.split('\t')
        if len(parts) < 2 or parts[0].strip() != 'COMPLETE' or parts[1].strip() != release:
            continue
        if len(parts) < 7 or parts[3].strip().upper() != 'ZIP':
            raise LdrawError('Invalid COMPLETE release row')
        url = parts[4].strip()
        if not url.startswith(ALLOWED_URL_PREFIX):
            raise LdrawError('Disallowed LDraw download URL')
        size_str = parts[5].strip()
        if not re.fullmatch(r'[0-9]+', size_str):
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
    """Return metadata for the latest COMPLETE LDraw release."""
    raw_latest = fetch_text(LATEST_URL)
    try:
        payload = json.loads(raw_latest)
    except (TypeError, ValueError) as exc:
        raise LdrawError('Invalid latest release JSON') from exc
    if not isinstance(payload, dict) or not isinstance(payload.get('data'), dict):
        raise LdrawError('Invalid latest release payload')
    release = _validate_release(payload['data'].get('name'))
    tab_text = fetch_text(PTRELEASES_URL)
    return _parse_complete_row(tab_text, release)


def _read_manifest(release_dir: Path) -> dict | None:
    manifest_path = release_dir / 'manifest.json'
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get('release') != release_dir.name:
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
    return {
        'release': release_dir.name,
        'dir': ldraw_dir,
        'downloaded_at': downloaded_at,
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
    except OSError as exc:
        raise LdrawError('Failed to read downloaded archive') from exc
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
    except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, OSError, RuntimeError, ValueError) as exc:
        raise LdrawError('Failed to unpack LDraw archive') from exc


def _remove_tree_if_exists(path: Path) -> None:
    if path.is_symlink():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    elif path.exists():
        path.unlink(missing_ok=True)


def _cleanup_failed_run(release_dir: Path, part_path: Path, ldraw_dir: Path) -> None:
    if part_path.is_symlink() or part_path.exists():
        part_path.unlink(missing_ok=True)
    _remove_tree_if_exists(ldraw_dir)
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
    except OSError as exc:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise LdrawError('Failed to write LDraw manifest') from exc


def _remove_older_releases(ldraw_root: Path, new_release: str) -> None:
    for entry in ldraw_root.iterdir():
        if entry.is_symlink() or not entry.is_dir():
            continue
        if _RELEASE_RE.fullmatch(entry.name) and entry.name < new_release:
            shutil.rmtree(entry)


def download(paths: Paths, fetch_text=fetch_text, fetch_file=fetch_file) -> dict:
    """Download, verify, and unpack the latest LDraw library if not already current."""
    with download_lock(paths):
        info = latest(fetch_text=fetch_text)
        existing = current(paths)
        if existing is not None and existing['release'] == info['release']:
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
        release_dir.mkdir(exist_ok=True)

        part_path = release_dir / 'complete.zip.part'
        ldraw_dir = release_dir / 'ldraw'
        manifest_path = release_dir / 'manifest.json'
        # Clear any leftover state from an interrupted run before starting fresh.
        _remove_tree_if_exists(part_path)
        _remove_tree_if_exists(ldraw_dir)
        _remove_tree_if_exists(manifest_path)

        try:
            try:
                fetch_file(info['url'], part_path, limit=DOWNLOAD_LIMIT_BYTES)
            except LdrawError:
                raise
            except Exception as exc:
                raise LdrawError('Failed to download LDraw archive') from exc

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
            _cleanup_failed_run(release_dir, part_path, ldraw_dir)
            raise

        _remove_older_releases(paths.ldraw, info['release'])
        return {
            'release': info['release'],
            'dir': ldraw_dir,
            'downloaded_at': downloaded_at,
            'downloaded': True,
        }
