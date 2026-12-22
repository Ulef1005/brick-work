"""Tests for brickwork.store4.ldraw_library."""

from __future__ import annotations

from datetime import datetime
import email.message
import hashlib
import http.client
import io
import json
import logging
from pathlib import Path
import shutil
import urllib.error
import urllib.request
import urllib.response
import zipfile

import pytest

from brickwork.core.sources.base import USER_AGENT
from brickwork.store4 import ldraw_library
from brickwork.store4.cli import BuildBusy, Paths, download_lock
from brickwork.store4.ldraw_library import (
    LdrawError,
    PTRELEASES_URL,
    current,
    download,
    fetch_file,
    fetch_text,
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
    tab = f'COMPLETE\t{release}\t2026-11-29\tZIP\t{archive_url}\t{len(zip_bytes)}\t{md5}\n'

    def fake_fetch_text(req_url: str) -> str:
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
    ptreleases = (FIXTURES_DIR / 'ptreleases.tab').read_text(encoding='utf-8')

    def fake_fetch_text(url: str) -> str:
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
    tab = (
        f'COMPLETE\t{bad_release}\t2026-11-29\tZIP\t'
        f'https://library.ldraw.org/library/updates/complete.zip\t10\t'
        + 'a' * 32
        + '\n'
    )

    def fake_fetch_text(url: str) -> str:
        assert url == PTRELEASES_URL
        return tab

    with pytest.raises(LdrawError):
        latest(fetch_text=fake_fetch_text)


def test_latest_rejects_foreign_url_and_bad_rows():
    def run_with_tab(tab_text: str):
        def fake_fetch_text(url: str) -> str:
            assert url == PTRELEASES_URL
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


@pytest.mark.parametrize('valid_first', [False, True])
def test_latest_raises_for_invalid_newer_row(valid_first):
    md5 = 'a' * 32
    valid = f'COMPLETE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/2026-11.zip\t123\t{md5}\n'
    invalid = f'COMPLETE\t2026-12\t2026-12-01\tZIP\thttps://library.ldraw.org/2026-12.zip\t123\tnot-md5\n'
    tab = (valid + invalid) if valid_first else (invalid + valid)
    with pytest.raises(LdrawError, match='Invalid LDraw archive MD5'):
        latest(fetch_text=lambda url: tab)


@pytest.mark.parametrize('bad_release', ['2027-01a', 'latest'])
def test_latest_raises_for_unparsable_newer_or_unordered_row(bad_release):
    md5 = 'a' * 32
    tab = (
        f'COMPLETE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/2026-11.zip\t123\t{md5}\n'
        f'COMPLETE\t{bad_release}\t2027-01-01\tZIP\thttps://library.ldraw.org/bad.zip\t10\t{md5}\n'
    )
    with pytest.raises(LdrawError, match='Invalid LDraw release identifier'):
        latest(fetch_text=lambda url: tab)


def test_latest_raises_for_cut_off_newer_row():
    md5 = 'a' * 32
    tab = (
        f'COMPLETE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/2026-11.zip\t123\t{md5}\n'
        'COMPLETE\t2026-12\t2026-12-01'
    )
    with pytest.raises(LdrawError, match='Invalid LDraw release row'):
        latest(fetch_text=lambda url: tab)


def test_latest_ignores_invalid_duplicate_of_valid_release():
    md5 = 'a' * 32
    tab = (
        f'COMPLETE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/bad.zip\t10\tnot-md5\n'
        f'COMPLETE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/2026-11.zip\t123\t{md5}\n'
    )
    assert latest(fetch_text=lambda url: tab) == {
        'release': '2026-11',
        'url': 'https://library.ldraw.org/2026-11.zip',
        'bytes': 123,
        'md5': md5,
    }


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
        assert url == PTRELEASES_URL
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
    fetch_txt, _, _ = _make_fakes('2026-11', zip_bytes)

    class FakeResponse:
        def __init__(self, payload: bytes, final_url: str):
            self._stream = io.BytesIO(payload)
            self._final_url = final_url
            self.headers = None

        def geturl(self) -> str:
            return self._final_url

        def read(self, size: int = -1) -> bytes:
            return self._stream.read(size)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(
        ldraw_library,
        '_urlopen',
        lambda req, timeout=None: FakeResponse(zip_bytes, req.full_url),
    )
    monkeypatch.setattr(ldraw_library, 'DOWNLOAD_LIMIT_BYTES', 20)
    monkeypatch.setattr(ldraw_library, 'CHUNK_SIZE', 8)

    with pytest.raises(LdrawError):
        download(paths, fetch_text=fetch_txt)
    assert not (paths.ldraw / '2026-11').exists()


def test_default_fetch_file_stops_past_limit(tmp_path, monkeypatch):
    seen_headers = {}

    class FakeResponse:
        def __init__(self, payload: bytes):
            self._stream = io.BytesIO(payload)
            self.headers = None

        def geturl(self) -> str:
            return 'https://library.ldraw.org/library/updates/complete.zip'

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

    monkeypatch.setattr(ldraw_library, '_urlopen', fake_urlopen)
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


def test_newer_installed_release_not_downgraded_or_cleared(tmp_path):
    paths = Paths(tmp_path)
    new_zip = _build_zip_bytes({'ldraw/LDConfig.ldr': b'v2026-12\n'})
    new_txt, new_fl, _ = _make_fakes('2026-12', new_zip)
    first = download(paths, fetch_text=new_txt, fetch_file=new_fl)

    old_txt, _, _ = _make_fakes('2026-11', _build_zip_bytes({'ldraw/LDConfig.ldr': b'v2026-11\n'}))

    def fail_if_called(url: str, target: Path, *, limit: int) -> None:
        raise AssertionError('fetch_file must not be called when newer release is installed')

    result = download(paths, fetch_text=old_txt, fetch_file=fail_if_called)
    assert result == {
        'release': '2026-12',
        'dir': first['dir'],
        'downloaded_at': first['downloaded_at'],
        'downloaded': False,
    }
    assert (paths.ldraw / '2026-12' / 'manifest.json').is_file()
    assert (paths.ldraw / '2026-12' / 'ldraw' / 'LDConfig.ldr').read_bytes() == b'v2026-12\n'


def test_complete_target_folder_never_cleared(tmp_path):
    paths = Paths(tmp_path)
    release_dir = paths.ldraw / '2026-11'
    (release_dir / 'ldraw').mkdir(parents=True)
    (release_dir / 'ldraw' / 'LDConfig.ldr').write_bytes(b'keep\n')
    (release_dir / 'manifest.json').write_text(
        json.dumps({'release': '2026-11', 'downloaded_at': '2026-11-01T00:00:00+00:00'}),
        encoding='utf-8',
    )

    fetch_txt, _, _ = _make_fakes('2026-11', _build_zip_bytes({'ldraw/LDConfig.ldr': b'new\n'}))

    def fail_if_called(url: str, target: Path, *, limit: int) -> None:
        raise AssertionError('fetch_file must not be called for complete folder')

    result = download(paths, fetch_text=fetch_txt, fetch_file=fail_if_called)

    assert result['downloaded'] is False
    assert result['downloaded_at'] == '2026-11-01T00:00:00+00:00'
    assert (release_dir / 'manifest.json').is_file()
    assert (release_dir / 'ldraw' / 'LDConfig.ldr').read_bytes() == b'keep\n'


@pytest.mark.parametrize(
    'manifest',
    [{'release': '2026-11'}, {'release': '2026-11', 'downloaded_at': ''}],
)
def test_manifest_without_downloaded_at_is_replaced(tmp_path, manifest):
    paths = Paths(tmp_path)
    release_dir = paths.ldraw / '2026-11'
    (release_dir / 'ldraw').mkdir(parents=True)
    (release_dir / 'ldraw' / 'LDConfig.ldr').write_bytes(b'old\n')
    (release_dir / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    assert current(paths) is None

    zip_bytes = _build_zip_bytes({'ldraw/LDConfig.ldr': b'new\n'})
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', zip_bytes)
    result = download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)

    assert result['downloaded'] is True
    assert (release_dir / 'ldraw' / 'LDConfig.ldr').read_bytes() == b'new\n'
    assert current(paths)['downloaded_at'] == result['downloaded_at']


def test_early_return_removes_older_releases(tmp_path):
    paths = Paths(tmp_path)
    zip_bytes = _build_zip_bytes({'ldraw/LDConfig.ldr': b'v2026-11\n'})
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', zip_bytes)
    download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)

    leftover_old = paths.ldraw / '2026-10'
    (leftover_old / 'ldraw').mkdir(parents=True)
    (leftover_old / 'ldraw' / 'LDConfig.ldr').write_bytes(b'old\n')

    def fail_if_called(url: str, target: Path, *, limit: int) -> None:
        raise AssertionError('fetch_file should not be called on early return')

    result = download(paths, fetch_text=fetch_txt, fetch_file=fail_if_called)
    assert result['downloaded'] is False
    assert result['release'] == '2026-11'
    assert not leftover_old.exists()


def test_remove_older_releases_error_warns_name_only(tmp_path, monkeypatch, caplog):
    paths = Paths(tmp_path)
    zip_bytes = _build_zip_bytes({'ldraw/LDConfig.ldr': b'v2026-11\n'})
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', zip_bytes)
    download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)

    leftover_old = paths.ldraw / '2026-10'
    leftover_old.mkdir()
    monkeypatch.setattr(
        shutil,
        'rmtree',
        lambda path: (_ for _ in ()).throw(PermissionError(13, 'denied', str(path))),
    )

    with caplog.at_level(logging.WARNING):
        result = download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)

    assert result['downloaded'] is False
    assert leftover_old.exists()
    assert '2026-10' in caplog.text
    assert str(tmp_path) not in caplog.text


def test_latest_chooses_zip_among_complete_rows_and_rejects_missing_zip():
    md5_a = 'a' * 32
    md5_b = 'b' * 32
    tab_with_multiple = (
        f'COMPLETE\t2026-11\t2026-11-29\tEXE\thttps://library.ldraw.org/c.exe\t10\t{md5_a}\n'
        f'COMPLETE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/c.zip\t123\t{md5_b}\n'
    )
    info = latest(fetch_text=lambda url: tab_with_multiple)
    assert info == {
        'release': '2026-11',
        'url': 'https://library.ldraw.org/c.zip',
        'bytes': 123,
        'md5': md5_b,
    }

    tab_no_zip = f'COMPLETE\t2026-11\t2026-11-29\tEXE\thttps://library.ldraw.org/c.exe\t10\t{md5_a}\n'
    with pytest.raises(LdrawError):
        latest(fetch_text=lambda url: tab_no_zip)


@pytest.mark.parametrize(
    'order',
    [
        ('2026-09', '2026-11', '2026-10'),
        ('2026-11', '2026-10', '2026-09'),
        ('2026-09', '2026-10', '2026-11'),
    ],
)
def test_latest_picks_newest_complete_row_regardless_of_order(order):
    md5 = 'a' * 32
    tab = ''.join(
        f'COMPLETE\t{rel}\t2026-11-29\tZIP\thttps://library.ldraw.org/{rel}.zip\t123\t{md5}\n'
        for rel in order
    )
    tab += f'UPDATE\t2026-12\t2026-12-01\tZIP\thttps://library.ldraw.org/u.zip\t10\t{md5}\n'
    tab += f'BASE\t0.27\t2026-11-09\tZIP\thttps://library.ldraw.org/b.zip\t10\t{md5}\n'
    info = latest(fetch_text=lambda url: tab)
    assert info == {
        'release': '2026-11',
        'url': 'https://library.ldraw.org/2026-11.zip',
        'bytes': 123,
        'md5': md5,
    }


@pytest.mark.parametrize(
    'tab',
    [
        '',
        f'BASE\t0.27\t2026-11-09\tZIP\thttps://library.ldraw.org/b.zip\t10\t{"a" * 32}\n'
        f'UPDATE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/u.zip\t10\t{"a" * 32}\n',
    ],
)
def test_latest_raises_when_no_complete_row(tab):
    with pytest.raises(LdrawError, match='COMPLETE'):
        latest(fetch_text=lambda url: tab)


@pytest.mark.parametrize('bad_size', ['1000000000000', '9' * 5000])
def test_latest_rejects_oversized_digit_string(bad_size):
    tab = f'COMPLETE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/c.zip\t{bad_size}\t' + 'a' * 32
    with pytest.raises(LdrawError):
        latest(fetch_text=lambda url: tab)


@pytest.mark.parametrize('valid_first', [False, True])
def test_latest_skips_invalid_older_rows(valid_first):
    md5 = 'a' * 32
    valid = f'COMPLETE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/2026-11.zip\t123\t{md5}\n'
    invalid = (
        f'COMPLETE\t2026-1\t2026-10-01\tZIP\thttps://library.ldraw.org/bad-rel.zip\t10\t{md5}\n'
        f'COMPLETE\t2026-10\t2026-10-01\tZIP\thttps://library.ldraw.org/bad-md5.zip\t10\tnot-md5\n'
        f'COMPLETE\t2026-09\t2026-09-01\tZIP\thttps://evil.example.com/c.zip\t10\t{md5}\n'
    )
    tab = (valid + invalid) if valid_first else (invalid + valid)
    assert latest(fetch_text=lambda url: tab) == {
        'release': '2026-11',
        'url': 'https://library.ldraw.org/2026-11.zip',
        'bytes': 123,
        'md5': md5,
    }


def test_latest_only_invalid_rows_raises_last_error():
    md5 = 'a' * 32
    tab = (
        f'COMPLETE\t2026-1\t2026-10-01\tZIP\thttps://library.ldraw.org/bad-rel.zip\t10\t{md5}\n'
        f'COMPLETE\t2026-10\t2026-10-01\tZIP\thttps://library.ldraw.org/bad-md5.zip\t10\tnot-md5\n'
        f'COMPLETE\t2026-09\t2026-09-01\tZIP\thttps://evil.example.com/c.zip\t10\t{md5}\n'
    )
    with pytest.raises(LdrawError, match='Disallowed LDraw download URL'):
        latest(fetch_text=lambda url: tab)


def test_latest_ignores_newer_non_zip_complete_row():
    md5_a = 'a' * 32
    md5_b = 'b' * 32
    tab = (
        f'COMPLETE\t2026-12\t2026-12-01\tEXE\thttps://library.ldraw.org/c.exe\t10\t{md5_a}\n'
        f'COMPLETE\t2026-11\t2026-11-29\tZIP\thttps://library.ldraw.org/c.zip\t123\t{md5_b}\n'
    )
    assert latest(fetch_text=lambda url: tab) == {
        'release': '2026-11',
        'url': 'https://library.ldraw.org/c.zip',
        'bytes': 123,
        'md5': md5_b,
    }


def test_download_wraps_unexpected_errors_and_preserves_interrupt(tmp_path):
    paths = Paths(tmp_path)

    with pytest.raises(LdrawError) as exc_http:
        download(
            paths,
            fetch_text=lambda url: (_ for _ in ()).throw(http.client.HTTPException('bad http')),
        )
    assert 'HTTPException' in str(exc_http.value)
    assert str(tmp_path) not in str(exc_http.value)

    paths.ldraw.mkdir(parents=True)
    (paths.ldraw / '2026-11').write_text('not-a-dir', encoding='utf-8')
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', _build_zip_bytes({'ldraw/LDConfig.ldr': b'x'}))
    with pytest.raises(LdrawError) as exc_exists:
        download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)
    assert 'FileExistsError' in str(exc_exists.value)
    assert str(tmp_path) not in str(exc_exists.value)
    (paths.ldraw / '2026-11').unlink()

    raw_zip = bytearray(_build_zip_bytes({'ldraw/LDConfig.ldr': b'x'}))
    lh_idx = raw_zip.index(b'PK\x03\x04')
    cd_idx = raw_zip.index(b'PK\x01\x02')
    raw_zip[lh_idx + 8 : lh_idx + 10] = (99).to_bytes(2, 'little')
    raw_zip[cd_idx + 10 : cd_idx + 12] = (99).to_bytes(2, 'little')
    bad_comp_zip = bytes(raw_zip)
    comp_txt, comp_fl, _ = _make_fakes('2026-11', bad_comp_zip)
    with pytest.raises(LdrawError) as exc_comp:
        download(paths, fetch_text=comp_txt, fetch_file=comp_fl)
    assert 'NotImplementedError' in str(exc_comp.value)
    assert str(tmp_path) not in str(exc_comp.value)
    assert not (paths.ldraw / '2026-11').exists()

    with pytest.raises(KeyboardInterrupt):
        download(paths, fetch_text=lambda url: (_ for _ in ()).throw(KeyboardInterrupt()))


def test_failing_cleanup_never_replaces_original_error(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    zip_bytes = _build_zip_bytes({
        'ldraw/LDConfig.ldr': b'12345',
        'ldraw/parts/a.dat': b'123456',
    })
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', zip_bytes)
    rmtree_calls = []

    def failing_rmtree(path, *args, **kwargs):
        rmtree_calls.append(Path(path))
        raise OSError('rmtree boom')

    def failing_write_manifest(release_dir, manifest):
        raise LdrawError('manifest boom')

    monkeypatch.setattr(shutil, 'rmtree', failing_rmtree)
    monkeypatch.setattr(ldraw_library, '_write_manifest', failing_write_manifest)

    with pytest.raises(LdrawError) as exc_info:
        download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)

    assert str(exc_info.value) == 'manifest boom'
    assert rmtree_calls == [paths.ldraw / '2026-11' / 'ldraw']


def test_failing_cleanup_non_os_error_never_replaces_original_error(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    zip_bytes = _build_zip_bytes({
        'ldraw/LDConfig.ldr': b'12345',
        'ldraw/parts/a.dat': b'123456',
    })
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', zip_bytes)
    rmtree_calls = []

    def failing_rmtree(path, *args, **kwargs):
        rmtree_calls.append(Path(path))
        raise RuntimeError('rmtree boom')

    def failing_write_manifest(release_dir, manifest):
        raise LdrawError('manifest boom')

    monkeypatch.setattr(shutil, 'rmtree', failing_rmtree)
    monkeypatch.setattr(ldraw_library, '_write_manifest', failing_write_manifest)

    with pytest.raises(LdrawError) as exc_info:
        download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)

    assert str(exc_info.value) == 'manifest boom'
    assert rmtree_calls == [paths.ldraw / '2026-11' / 'ldraw']


def test_wrapped_os_error_drops_exception_chain(tmp_path):
    with pytest.raises(LdrawError) as excinfo:
        ldraw_library._stream_md5_and_size(tmp_path / 'missing.zip')
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__ is True
    assert str(tmp_path) not in str(excinfo.value)


def test_preclean_failure_on_half_ldraw_fails_download(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    stale = paths.ldraw / '2026-11' / 'ldraw' / 'stale.ldr'
    stale.parent.mkdir(parents=True)
    stale.write_text('stale', encoding='utf-8')

    fetch_txt, _, _ = _make_fakes('2026-11', _build_zip_bytes({'ldraw/LDConfig.ldr': b'fresh'}))
    monkeypatch.setattr(
        shutil,
        'rmtree',
        lambda path: (_ for _ in ()).throw(PermissionError(13, 'denied', str(path))),
    )

    with pytest.raises(LdrawError) as exc_info:
        download(
            paths,
            fetch_text=fetch_txt,
            fetch_file=lambda *a, **kw: (_ for _ in ()).throw(AssertionError('must not download')),
        )
    assert 'PermissionError' in str(exc_info.value)
    assert str(tmp_path) not in str(exc_info.value)
    assert stale.exists()


def test_preclean_removes_leftover_manifest_tmp(tmp_path):
    paths = Paths(tmp_path)
    release_dir = paths.ldraw / '2026-11'
    release_dir.mkdir(parents=True)
    stale_tmp = release_dir / '.manifest-stale.tmp'
    stale_tmp.write_text('partial', encoding='utf-8')

    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', _build_zip_bytes({'ldraw/LDConfig.ldr': b'ok'}))
    download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)
    assert not stale_tmp.exists()


def test_fetch_text_limits_and_redirect_checks(tmp_path, monkeypatch):
    class FakeHeaders:
        def __init__(self, charset: str):
            self._charset = charset

        def get_content_charset(self):
            return self._charset

    class FakeResponse:
        def __init__(self, payload: bytes, final_url: str, charset: str = 'utf-8', fail_read: bool = False):
            self._stream = io.BytesIO(payload)
            self._final_url = final_url
            self._fail_read = fail_read
            self.headers = FakeHeaders(charset)

        def geturl(self) -> str:
            return self._final_url

        def read(self, size: int = -1) -> bytes:
            if self._fail_read:
                raise AssertionError('body must not be read for disallowed URL')
            return self._stream.read(size)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(
        ldraw_library,
        '_urlopen',
        lambda req, timeout=None: FakeResponse(b'x' * (ldraw_library.MAX_TEXT_BYTES + 1), PTRELEASES_URL),
    )
    with pytest.raises(LdrawError):
        fetch_text(PTRELEASES_URL)

    monkeypatch.setattr(
        ldraw_library,
        '_urlopen',
        lambda req, timeout=None: FakeResponse(b'hello', PTRELEASES_URL, charset='no-such-charset'),
    )
    with pytest.raises(LdrawError):
        fetch_text(PTRELEASES_URL)

    monkeypatch.setattr(
        ldraw_library,
        '_urlopen',
        lambda req, timeout=None: (_ for _ in ()).throw(http.client.HTTPException('conn reset')),
    )
    with pytest.raises(LdrawError):
        fetch_text(PTRELEASES_URL)

    monkeypatch.setattr(
        ldraw_library,
        '_urlopen',
        lambda req, timeout=None: FakeResponse(b'', 'https://evil.example.com/p', fail_read=True),
    )
    with pytest.raises(LdrawError):
        fetch_text(PTRELEASES_URL)

    target = tmp_path / 'out.zip.part'
    with pytest.raises(LdrawError):
        fetch_file('https://library.ldraw.org/complete.zip', target, limit=100)
    assert not target.exists()


def test_fetch_text_http_error_names_address_and_status(monkeypatch):
    def fail(req, timeout=None):
        raise urllib.error.HTTPError(PTRELEASES_URL, 404, 'Not Found', email.message.Message(), None)

    monkeypatch.setattr(ldraw_library, '_urlopen', fail)
    with pytest.raises(LdrawError) as exc_info:
        fetch_text(PTRELEASES_URL)
    message = str(exc_info.value)
    assert 'library.ldraw.org/ptreleases/tab' in message
    assert 'HTTP 404' in message
    assert 'https://' not in message


@pytest.mark.parametrize('status', [404, 503])
def test_fetch_file_http_error_names_address_and_status_without_query(tmp_path, monkeypatch, status):
    url = 'https://library.ldraw.org/library/updates/complete.zip?token=secret&v=1'

    def fail(req, timeout=None):
        raise urllib.error.HTTPError(url, status, 'Error', email.message.Message(), None)

    monkeypatch.setattr(ldraw_library, '_urlopen', fail)
    target = tmp_path / 'out.zip.part'
    with pytest.raises(LdrawError) as exc_info:
        fetch_file(url, target, limit=100)
    message = str(exc_info.value)
    assert 'library.ldraw.org/library/updates/complete.zip' in message
    assert f'HTTP {status}' in message
    assert 'https://' not in message
    assert '?' not in message
    assert 'token' not in message
    assert 'secret' not in message
    assert not target.exists()


def test_unpack_real_byte_cap_stops_small_declared_member(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    zip_bytes = _build_zip_bytes({'ldraw/LDConfig.ldr': b'A' * 5})
    fetch_txt, fetch_fl, _ = _make_fakes('2026-11', zip_bytes)
    monkeypatch.setattr(ldraw_library, 'MAX_UNPACKED_BYTES', 20)
    monkeypatch.setattr(ldraw_library, 'CHUNK_SIZE', 8)
    monkeypatch.setattr(
        zipfile.ZipFile,
        'open',
        lambda self, *args, **kwargs: io.BytesIO(b'A' * 200),
    )

    with pytest.raises(LdrawError) as exc_info:
        download(paths, fetch_text=fetch_txt, fetch_file=fetch_fl)
    assert 'Unpacked archive exceeds' in str(exc_info.value)
    assert not (paths.ldraw / '2026-11').exists()


def test_redirect_off_host_refused_before_follow_1652(tmp_path, monkeypatch):
    seen = []

    def fake_https_open(self, req):
        seen.append(req.full_url)
        headers = email.message.Message()
        if req.full_url.startswith('https://library.ldraw.org/'):
            headers['Location'] = 'https://evil.example.com/complete.zip'
            code = 302
            msg = 'Found'
        else:
            code = 200
            msg = 'OK'
        resp = urllib.response.addinfourl(io.BytesIO(b'x'), headers, req.full_url, code)
        resp.msg = msg
        return resp

    monkeypatch.setattr(urllib.request.HTTPSHandler, 'https_open', fake_https_open)

    with pytest.raises(LdrawError):
        fetch_text(PTRELEASES_URL)
    assert seen == [PTRELEASES_URL]

    seen.clear()
    archive_url = 'https://library.ldraw.org/library/updates/complete.zip'
    with pytest.raises(LdrawError):
        ldraw_library.fetch_file(archive_url, tmp_path / 'out.zip.part', limit=100)
    assert seen == [archive_url]


def test_redirect_same_host_is_followed_1652(monkeypatch):
    seen = []
    moved_url = 'https://library.ldraw.org/moved'

    def fake_https_open(self, req):
        seen.append(req.full_url)
        headers = email.message.Message()
        if req.full_url == PTRELEASES_URL:
            headers['Location'] = moved_url
            resp = urllib.response.addinfourl(io.BytesIO(b'x'), headers, req.full_url, 302)
            resp.msg = 'Found'
        elif req.full_url == moved_url:
            resp = urllib.response.addinfourl(io.BytesIO(b'hello'), headers, req.full_url, 200)
            resp.msg = 'OK'
        else:
            raise AssertionError(f'Unexpected URL: {req.full_url}')
        return resp

    monkeypatch.setattr(urllib.request.HTTPSHandler, 'https_open', fake_https_open)

    assert fetch_text(PTRELEASES_URL) == 'hello'
    assert seen == [PTRELEASES_URL, moved_url]
