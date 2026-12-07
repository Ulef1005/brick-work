"""Tests for brickwork.store4.ldraw_library."""

from __future__ import annotations

from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import urllib.request
import zipfile

import pytest

from brickwork.core.sources.base import USER_AGENT
from brickwork.store4 import ldraw_library
from brickwork.store4.cli import BuildBusy, Paths, download_lock
from brickwork.store4.ldraw_library import (
    LATEST_URL,
    LdrawError,
    PTRELEASES_URL,
    current,
    download,
    fetch_file,
    latest,
)

FIXTURES_DIR = Path(__file__).resolve().parent / 'fixtures' / 'ldraw'


def _build_zip_bytes(entries: dict[str, bytes], symlinks: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
        for name, target in (symlinks or {}).items():
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o120777 << 16
            zf.writestr(info, target)
    return buf.getvalue()


def _make_fakes(release: str, zip_bytes: bytes, *, url: str | None = None):
    archive_url = url or f'https://library.ldraw.org/library/updates/complete-{release}.zip'
    md5 = hashlib.md5(zip_bytes).hexdigest()
    latest_json = json.dumps({'data': {'name': release}})
    tab = f'COMPLETE\t{release}\t2026-11-29\tZIP\t{archive_url}\t{len(zip_bytes)}\t{md5}\n'

    def fake_fetch_text(req_url: str) -> str:
        if req_url == LATEST_URL:
            return latest_json
        if req_url == PTRELEASES_URL:
            return tab
        raise AssertionError(f'Unexpected URL: {req_url}')

    def fake_fetch_file(req_url: str, target: Path, *, limit: int) -> None:
        assert req_url == archive_url
        if len(zip_bytes) > limit:
            raise LdrawError('Download exceeds limit')
        Path(target).write_bytes(zip_bytes)

    return fake_fetch_text, fake_fetch_file, md5


def test_latest_reads_saved_answers():
    latest_json = (FIXTURES_DIR / 'latest.json').read_text(encoding='utf-8')
    ptreleases = (FIXTURES_DIR / 'ptreleases.tab').read_text(encoding='utf-8')

    def fake_fetch_text(url: str) -> str:
        if url == LATEST_URL:
            return latest_json
        if url == PTRELEASES_URL:
            return ptreleases
        raise AssertionError(f'Unexpected URL: {url}')

    info = latest(fetch_text=fake_fetch_text)
    assert info == {
        'release': '2026-11',
        'url': 'https://library.ldraw.org/library/updates/complete.zip',
        'bytes': 137100624,
        'md5': '5a7dad0b0c380167e91312a8bd1ab15b',
    }


@pytest.mark.parametrize('bad_release', ['2026-1', '26-11', '../2026-11', '2026-11/x', ''])
def test_latest_rejects_bad_release(bad_release):
    def fake_fetch_text(url: str) -> str:
        if url == LATEST_URL:
            return json.dumps({'data': {'name': bad_release}})
        return ''

    with pytest.raises(LdrawError):
        latest(fetch_text=fake_fetch_text)


def test_latest_rejects_foreign_url_and_bad_rows():
    def run_with_tab(tab_text: str):
        def fake_fetch_text(url: str) -> str:
            if url == LATEST_URL:
                return json.dumps({'data': {'name': '2026-11'}})
            return tab_text

        with pytest.raises(LdrawError):
            latest(fetch_text=fake_fetch_text)

    run_with_tab(
        'COMPLETE\t2026-11\t2026-11-29\tZIP\thttps://evil.example.com/complete.zip\t10\t'
        + 'a' * 32
    )
    run_with_tab('UPDATE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/u.zip\t10\t' + 'a' * 32)
    run_with_tab('COMPLETE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/c.zip\t0\t' + 'a' * 32)
    run_with_tab(
        'COMPLETE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/c.zip\t10\tnot-md5'
    )


def test_download_good_zip_sets_current(tmp_path):
    paths = Paths(tmp_path)
    zip_bytes = _build_zip_bytes({
        'ldraw/LDConfig.ldr': b'0 // config\n',
        'ldraw/parts/3001.dat': b'0 Brick 2 x 4\n',
    })
    fetch_txt, fetch_fl, md5 = _make_fakes('2026-11', zip_bytes)

    result = download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)
    expected_dir = paths.ldraw / '2026-11' / 'ldraw'

    assert result['release'] == '2026-11'
    assert result['dir'] == expected_dir
    assert result['downloaded'] is True
    dt = datetime.fromisoformat(result['downloaded_at'])
    assert dt.utcoffset().total_seconds() == 0

    cur = current(paths)
    assert cur == {
        'release': '2026-11',
        'dir': expected_dir,
        'downloaded_at': result['downloaded_at'],
    }
    assert (expected_dir / 'LDConfig.ldr').read_bytes() == b'0 // config\n'
    assert (expected_dir / 'parts' / '3001.dat').read_bytes() == b'0 Brick 2 x 4\n'
    assert not (paths.ldraw / '2026-11' / 'complete.zip.part').exists()

    manifest = json.loads((paths.ldraw / '2026-11' / 'manifest.json').read_text(encoding='utf-8'))
    assert manifest['release'] == '2026-11'
    assert manifest['bytes'] == len(zip_bytes)
    assert manifest['md5'] == md5
    assert manifest['file_count'] == 2


@pytest.mark.parametrize('mismatch', ['md5', 'size'])
def test_wrong_md5_or_size_leaves_no_folder_and_keeps_existing(tmp_path, mismatch):
    paths = Paths(tmp_path)
    old_zip = _build_zip_bytes({'ldraw/LDConfig.ldr': b'old\n'})
    old_txt, old_fl, _ = _make_fakes('2026-10', old_zip)
    download(paths, fetch_text=old_txt, fetch_file=old_fl)

    new_zip = _build_zip_bytes({'ldraw/LDConfig.ldr': b'new\n'})
    real_md5 = hashlib.md5(new_zip).hexdigest()
    bad_md5 = ('0' if real_md5[0] != '0' else '1') + real_md5[1:]
    claimed_size = len(new_zip) + (5 if mismatch == 'size' else 0)
    claimed_md5 = bad_md5 if mismatch == 'md5' else real_md5

    def fake_fetch_text(url: str) -> str:
        if url == LATEST_URL:
            return json.dumps({'data': {'name': '2026-11'}})
        return (
            f'COMPLETE\t2026-11\t2026-11-29\tZIP\t'
            f'https://library.ldraw.org/library/updates/complete.zip\t{claimed_size}\t{claimed_md5}\n'
        )

    def fake_fetch_file(url: str, target: Path, *, limit: int) -> None:
        Path(target).write_bytes(new_zip)

    with pytest.raises(LdrawError) as exc_info:
        download(paths, fetch_text=fake_fetch_text, fetch_file=fake_fetch_file)

    assert str(tmp_path) not in str(exc_info.value)
    assert not (paths.ldraw / '2026-11').exists()
    assert current(paths)['release'] == '2026-10'


@pytest.mark.parametrize(
    'entries,symlinks',
    [
        ({'ldraw/LDConfig.ldr': b'x', '../evil.ldr': b'x'}, None),
        ({'ldraw/LDConfig.ldr': b'x', 'ldraw/../evil.ldr': b'x'}, None),
        ({'/ldraw/LDConfig.ldr': b'x'}, None),
        ({'ldraw\\LDConfig.ldr': b'x'}, None),
        ({'C:ldraw/LDConfig.ldr': b'x'}, None),
        ({'ldraw/LDConfig.ldr': b'x', 'outside/file.ldr': b'x'}, None),
        ({'ldraw/parts/3001.dat': b'x'}, None),
        ({'ldraw/LDConfig.ldr': b'x'}, {'ldraw/parts/link.dat': '../LDConfig.ldr'}),
    ],
)
def test_unsafe_zip_members_fail_and_unpack_nothing(tmp_path, entries, symlinks):
    paths = Paths(tmp_path)
    zip_bytes = _build_zip_bytes(entries, symlinks=symlinks)
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', zip_bytes)

    with pytest.raises(LdrawError) as exc_info:
        download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)

    assert str(tmp_path) not in str(exc_info.value)
    assert not (paths.ldraw / '2026-11').exists()
    assert current(paths) is None


def test_interrupted_download_not_current_and_replaced(tmp_path):
    paths = Paths(tmp_path)
    release_dir = paths.ldraw / '2026-11'
    (release_dir / 'ldraw').mkdir(parents=True)
    (release_dir / 'ldraw' / 'stale.ldr').write_text('stale', encoding='utf-8')
    (release_dir / 'complete.zip.part').write_bytes(b'partial')

    assert current(paths) is None

    zip_bytes = _build_zip_bytes({'ldraw/LDConfig.ldr': b'fresh\n'})
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', zip_bytes)
    res = download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)

    assert res['downloaded'] is True
    assert not (release_dir / 'ldraw' / 'stale.ldr').exists()
    assert (release_dir / 'ldraw' / 'LDConfig.ldr').read_bytes() == b'fresh\n'
    assert current(paths)['release'] == '2026-11'


def test_newer_release_removes_older_release_only(tmp_path):
    paths = Paths(tmp_path)
    old_zip = _build_zip_bytes({'ldraw/LDConfig.ldr': b'old\n'})
    old_txt, old_fl, _ = _make_fakes('2026-10', old_zip)
    download(paths, fetch_text=old_txt, fetch_file=old_fl)

    notes_dir = paths.ldraw / 'notes'
    notes_dir.mkdir()
    (notes_dir / 'keep.txt').write_text('keep', encoding='utf-8')
    symlink_old = paths.ldraw / '2026-09'
    symlink_old.symlink_to(notes_dir)

    new_zip = _build_zip_bytes({'ldraw/LDConfig.ldr': b'new\n'})
    new_txt, new_fl, _ = _make_fakes('2026-11', new_zip)
    download(paths, fetch_text=new_txt, fetch_file=new_fl)

    assert not (paths.ldraw / '2026-10').exists()
    assert (paths.ldraw / '2026-11').is_dir()
    assert (notes_dir / 'keep.txt').exists()
    assert symlink_old.is_symlink()
    assert current(paths)['release'] == '2026-11'


def test_same_release_not_downloaded_twice(tmp_path):
    paths = Paths(tmp_path)
    zip_bytes = _build_zip_bytes({'ldraw/LDConfig.ldr': b'v1\n'})
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', zip_bytes)
    first = download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)
    assert first['downloaded'] is True

    def fail_if_called(url: str, target: Path, *, limit: int) -> None:
        raise AssertionError('fetch_file should not be called for current release')

    second = download(paths, fetch_text=fetch_txt, fetch_file=fail_if_called)
    assert second == {
        'release': '2026-11',
        'dir': first['dir'],
        'downloaded_at': first['downloaded_at'],
        'downloaded': False,
    }


def test_zip_member_and_unpacked_limits(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    zip_bytes = _build_zip_bytes({
        'ldraw/LDConfig.ldr': b'12345',
        'ldraw/parts/a.dat': b'12345',
        'ldraw/parts/b.dat': b'12345',
    })
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', zip_bytes)

    monkeypatch.setattr(ldraw_library, 'MAX_ZIP_MEMBERS', 2)
    with pytest.raises(LdrawError):
        download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)
    assert not (paths.ldraw / '2026-11').exists()

    monkeypatch.setattr(ldraw_library, 'MAX_ZIP_MEMBERS', 100)
    monkeypatch.setattr(ldraw_library, 'MAX_UNPACKED_BYTES', 10)
    with pytest.raises(LdrawError):
        download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)
    assert not (paths.ldraw / '2026-11').exists()


def test_download_limit_stops_fetch_file(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    zip_bytes = _build_zip_bytes({'ldraw/LDConfig.ldr': b'0' * 100})
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', zip_bytes)
    monkeypatch.setattr(ldraw_library, 'DOWNLOAD_LIMIT_BYTES', 20)

    with pytest.raises(LdrawError):
        download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)
    assert not (paths.ldraw / '2026-11').exists()


def test_default_fetch_file_stops_past_limit(tmp_path, monkeypatch):
    seen_headers = {}

    class FakeResponse:
        def __init__(self, payload: bytes):
            self._stream = io.BytesIO(payload)
            self.headers = None

        def read(self, size: int = -1) -> bytes:
            return self._stream.read(size)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    def fake_urlopen(req, timeout=None):
        seen_headers['user_agent'] = req.get_header('User-agent')
        seen_headers['timeout'] = timeout
        return FakeResponse(b'x' * 50)

    monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)
    monkeypatch.setattr(ldraw_library, 'CHUNK_SIZE', 8)

    target = tmp_path / 'out.zip.part'
    with pytest.raises(LdrawError):
        fetch_file('https://library.ldraw.org/library/updates/complete.zip', target, limit=20)

    assert seen_headers['user_agent'] == USER_AGENT
    assert seen_headers['timeout'] == ldraw_library.REQUEST_TIMEOUT
    assert target.stat().st_size <= 20


def test_current_skips_broken_manifest(tmp_path):
    paths = Paths(tmp_path)
    old_zip = _build_zip_bytes({'ldraw/LDConfig.ldr': b'old\n'})
    old_txt, old_fl, _ = _make_fakes('2026-10', old_zip)
    download(paths, fetch_text=old_txt, fetch_file=old_fl)

    broken_dir = paths.ldraw / '2026-11'
    (broken_dir / 'ldraw').mkdir(parents=True)
    (broken_dir / 'ldraw' / 'LDConfig.ldr').write_text('ok', encoding='utf-8')
    (broken_dir / 'manifest.json').write_text('{not-json', encoding='utf-8')
    assert current(paths)['release'] == '2026-10'

    (broken_dir / 'manifest.json').write_text(
        json.dumps({'release': '2026-09', 'downloaded_at': '2026-11-01T00:00:00+00:00'}),
        encoding='utf-8',
    )
    assert current(paths)['release'] == '2026-10'

    (broken_dir / 'ldraw' / 'LDConfig.ldr').unlink()
    (broken_dir / 'manifest.json').write_text(
        json.dumps({'release': '2026-11', 'downloaded_at': '2026-11-01T00:00:00+00:00'}),
        encoding='utf-8',
    )
    assert current(paths)['release'] == '2026-10'


def test_download_lock_raises_build_busy(tmp_path):
    paths = Paths(tmp_path)
    zip_bytes = _build_zip_bytes({'ldraw/LDConfig.ldr': b'ok\n'})
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', zip_bytes)

    with download_lock(paths):
        with pytest.raises(BuildBusy):
            download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)
