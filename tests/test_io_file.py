"""Tests for reading BrickLink Studio .io files (#1496)."""

import io
import re
import zipfile

import pytest

from brickwork.core.io_file import model_text

SAMPLE_LDR = '1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n'


def _zip_bytes(entries, compression=zipfile.ZIP_STORED):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=compression) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _set_flag_bit(data: bytes) -> bytes:
    patched = bytearray(data)
    for sig, offset in ((b'PK\x03\x04', 6), (b'PK\x01\x02', 8)):
        pos = patched.find(sig)
        while pos != -1:
            patched[pos + offset] |= 0x01
            pos = patched.find(sig, pos + 4)
    return bytes(patched)


def test_reads_model_ldr():
    data = _zip_bytes({'model.ldr': SAMPLE_LDR})
    assert model_text(data) == SAMPLE_LDR


def test_model_v2_used_when_model_ldr_absent():
    data = _zip_bytes({'modelv2.ldr': SAMPLE_LDR})
    assert model_text(data) == SAMPLE_LDR


def test_model_ldr_has_priority_over_model_v2():
    v1_text = '1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n'
    v2_text = '1 2 0 0 0 1 0 0 0 1 0 0 0 1 3002.dat\n'
    data = _zip_bytes({'modelv2.ldr': v2_text, 'model.ldr': v1_text})
    assert model_text(data) == v1_text


def test_entry_in_subfolder_is_ignored():
    data = _zip_bytes({'sub/model.ldr': SAMPLE_LDR})
    with pytest.raises(ValueError, match='holds no model'):
        model_text(data)


def test_locked_entry_refused_with_exact_message():
    expected = 'This file is locked. Save it again in a current Studio or export it as LDraw.'
    data = _set_flag_bit(_zip_bytes({'model.ldr': SAMPLE_LDR}))
    with pytest.raises(ValueError, match=re.escape(expected)) as exc:
        model_text(data)
    assert str(exc.value) == expected


def test_no_model_entry_raises():
    data = _zip_bytes({'readme.txt': 'hello\n'})
    with pytest.raises(ValueError, match='holds no model'):
        model_text(data)


def test_not_zip_raises():
    with pytest.raises(ValueError, match=re.escape('This file is not a BrickLink Studio file.')):
        model_text(b'not a zip at all')


def test_oversized_model_entry_refused_without_expanding():
    data = _zip_bytes({'model.ldr': ' ' * (6 * 1024 * 1024)}, compression=zipfile.ZIP_DEFLATED)
    with pytest.raises(ValueError, match='Model file exceeds the 5 MB size limit'):
        model_text(data)


def test_too_many_entries_refused():
    entries = {f'f{i}.txt': '' for i in range(1001)}
    entries['model.ldr'] = SAMPLE_LDR
    data = _zip_bytes(entries)
    with pytest.raises(ValueError, match='too many entries'):
        model_text(data)


def test_bom_is_removed():
    data = _zip_bytes({'model.ldr': b'\xef\xbb\xbf' + SAMPLE_LDR.encode('utf-8')})
    result = model_text(data)
    assert result.startswith(SAMPLE_LDR)
    assert '\ufeff' not in result


def test_invalid_utf8_refused():
    data = _zip_bytes({'model.ldr': b'\xff\xfe\xfd'})
    with pytest.raises(ValueError, match='must be valid UTF-8 text'):
        model_text(data)


def test_model_v1_with_space_name():
    assert model_text(_zip_bytes({'model v1.ldr': SAMPLE_LDR})) == SAMPLE_LDR
    assert model_text(_zip_bytes({'MODEL.LDR': SAMPLE_LDR})) == SAMPLE_LDR


def test_locked_with_too_many_entries_still_says_locked():
    entries = {f'part{n}.dat': '0\n' for n in range(1005)}
    entries['model.ldr'] = SAMPLE_LDR
    with pytest.raises(ValueError) as exc:
        model_text(_set_flag_bit(_zip_bytes(entries)))
    assert str(exc.value).startswith('This file is locked.')
