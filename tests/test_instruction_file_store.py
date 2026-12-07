from hashlib import sha256

import pytest

from brickwork.core import admin
from brickwork.core.admin import store_instruction_file

PDF = b'%PDF-1.4\nno links\n'


def test_store_instruction_file_writes_pdf_and_cleans_part(tmp_path):
    content = b'%PDF-1.4\nhello world\n'
    relative, created = store_instruction_file(tmp_path, 'Booklet 1', content)
    expected = f'data/instructions/{sha256(content).hexdigest()}.pdf'
    assert relative == expected
    assert created is True
    target = tmp_path / relative
    assert target.is_file()
    assert target.read_bytes() == content
    assert list((tmp_path / 'data/instructions').glob('*.part')) == []


def test_store_instruction_file_existing_returns_false_and_preserves_file(tmp_path):
    content = b'%PDF-1.4\nsame bytes\n'
    relative, created = store_instruction_file(tmp_path, 'Booklet 1', content)
    assert created is True
    target = tmp_path / relative
    before_inode = target.stat().st_ino
    before_mtime_ns = target.stat().st_mtime_ns

    second_relative, second_created = store_instruction_file(tmp_path, 'Booklet 1', content)
    assert second_relative == relative
    assert second_created is False
    assert target.read_bytes() == content
    assert target.stat().st_ino == before_inode
    assert target.stat().st_mtime_ns == before_mtime_ns
    assert list((tmp_path / 'data/instructions').glob('*.part')) == []


def test_store_instruction_file_link_error_leaves_no_files(tmp_path, monkeypatch):
    def fail_link(src, dst):
        raise OSError('link failed')

    monkeypatch.setattr('brickwork.core.admin.os.link', fail_link)
    monkeypatch.setattr('brickwork.core.admin.os.replace', fail_link)      # no hard link and no rename: the write fails
    with pytest.raises(OSError):
        store_instruction_file(tmp_path, 'Booklet 1', b'%PDF-1.4\nfail\n')
    folder = tmp_path / 'data/instructions'
    assert list(folder.glob('*.pdf')) == []
    assert list(folder.glob('*.part')) == []


def test_store_instruction_file_rejects_non_pdf(tmp_path):
    with pytest.raises(ValueError):
        store_instruction_file(tmp_path, 'Not a PDF', b'NOTPDF-1.4')


def test_a_file_system_without_hard_links_still_stores_the_booklet(tmp_path, monkeypatch):
    def refused(*args):
        raise OSError('no hard links here')

    monkeypatch.setattr(admin.os, 'link', refused)
    relative, created = admin.store_instruction_file(tmp_path, 'Booklet', PDF)
    assert created and (tmp_path / relative).read_bytes() == PDF
    assert admin.store_instruction_file(tmp_path, 'Booklet', PDF) == (relative, False)
    assert [p.name for p in (tmp_path / relative).parent.iterdir()] == [(tmp_path / relative).name]
