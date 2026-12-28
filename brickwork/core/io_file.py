"""Read the LDraw model inside a BrickLink Studio .io file (#1496)."""

import io
import zipfile
import zlib

MAX_MODEL_BYTES = 5 * 1024 * 1024   # the same limit model_parts uses
MAX_ENTRIES = 1000
MAX_UNPACKED_BYTES = 100 * 1024 * 1024   # all entries together, by the sizes the archive's directory states
LOCKED = 'This file is locked. Save it again in a current Studio or export it as LDraw.'
MODEL_NAMES = ('model.ldr', 'modelv2.ldr', 'modelv1.ldr', 'model v1.ldr')


class Locked(ValueError):
    """The Studio file has a password."""


def model_text(data: bytes) -> str:
    """Return the LDraw model text held in a Studio .io file."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        raise ValueError('This file is not a BrickLink Studio file.') from None
    with zf:
        infos = zf.infolist()
        if any(info.flag_bits & 0x1 for info in infos):
            raise Locked(LOCKED)
        if len(infos) > MAX_ENTRIES:
            raise ValueError('This Studio file has too many entries to read.')
        if sum(info.file_size for info in infos) > MAX_UNPACKED_BYTES:
            raise ValueError('This Studio file is too large when unpacked.')

        chosen = None
        for wanted in MODEL_NAMES:
            for info in infos:
                filename = info.filename
                if '/' in filename or '\\' in filename:
                    continue
                if filename.lower() == wanted:
                    chosen = info
                    break
            if chosen is not None:
                break
        if chosen is None:
            raise ValueError('This Studio file holds no model that Brick Work can read.')
        if chosen.file_size > MAX_MODEL_BYTES:
            raise ValueError('Model file exceeds the 5 MB size limit')
        try:
            with zf.open(chosen) as handle:
                raw = handle.read(MAX_MODEL_BYTES + 1)
        except RuntimeError:
            raise Locked(LOCKED) from None            # zipfile: the entry is encrypted (only its local header said so); nothing is tried to unlock it
        except (zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error):
            raise ValueError('This file is not a BrickLink Studio file.') from None
    if len(raw) > MAX_MODEL_BYTES:
        raise ValueError('Model file exceeds the 5 MB size limit')
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValueError('Model file must be valid UTF-8 text') from None
