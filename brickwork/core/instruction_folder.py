"""Your own instruction PDFs in a mounted folder (#1458): which set a file name points to, and how to open one safely.

The folder belongs to the user. Brick Work only reads it, and a path from it is never trusted: it may
hold links, pipes or names that change while we look.
"""
import errno
import os
import re
import stat
from pathlib import Path
from typing import NamedTuple

DEFAULT_FOLDER = '/app/instructions'
LINKED_PREFIX = 'data/instructions/folder/'  # the random keys of linked rows

# [^\W_] is a letter or digit of any script, so `_` separates numbers like a space does.
_VERSIONED = re.compile(r'(?<![^\W_])([0-9]{3,7})-[1-9][0-9]{0,2}(?![^\W_]|-[0-9])')
_BARE = re.compile(r'(?<![^\W_])[0-9]{3,6}(?![^\W_])')
_SEVEN = re.compile(r'(?<![^\W_])[0-9]{7}(?=-[0-9])')


def instruction_folder():
    """Read at every call, so a changed environment counts; links are resolved only by opening."""
    try:
        return Path(os.environ.get('BW_INSTRUCTION_FOLDER', '').strip() or DEFAULT_FOLDER).expanduser()
    except RuntimeError as error:
        raise FolderError('no_folder', 'the instruction folder cannot be opened') from error


class Match(NamedTuple):
    kind: str                  # 'matched', 'suggested' or 'listed'
    set_number: str | None     # the set of a matched or suggested file, None for a listed one
    possible: tuple[str, ...]  # the sets it may be, owned ones first, otherwise in the catalogue's order; no duplicates
    reason: str                # a short code, see match_path


class _Name(NamedTuple):
    """What one file or folder name says."""
    numbers: tuple[str, ...]
    bare: bool
    sets: tuple[str, ...]
    unknown: frozenset[str]  # versioned numbers the catalogue does not have
    unclear: bool            # one of the kept numbers has a dash and digit where no version is read


def match_path(path, versions, owned):
    """Say which set a file is for, and why; only a sure and owned answer is 'matched'.

    `owned` is a set of set numbers; pass a frozenset when matching many files, which is used as it is.
    Reasons: 'number' (matched), 'versions' (suggested or listed), 'unclear_version' (suggested or
    listed when a version cannot be read), 'not_owned', 'year', 'several', 'disagree',
    'unknown_version', 'no_number', 'not_utf8' and 'not_pdf'.
    """
    owned = frozenset(owned)
    try:
        path.encode('utf-8')
    except UnicodeEncodeError:
        return _listed('not_utf8')
    if not path.lower().endswith('.pdf'):
        return _listed('not_pdf')
    *folders, filename = path.split('/')
    file_text = filename[:-4]
    folder_text = folders[-1] if folders else ''
    file = _read_name(file_text, versions)
    folder = _read_name(folder_text, versions) if folders else None
    unclear = _unclear_seven(file_text) or _unclear_seven(folder_text)
    if file and folder and _is_year(folder):
        folder = None  # a folder named after a year sorts files, it does not contradict them
    if file and folder:
        return _match_both(file, folder, owned, unclear)
    name = file or folder
    return _match_one(name, owned, unclear) if name else _listed('no_number')


def _unclear_seven(text):
    """Whether `text` holds a seven-digit number followed by '-' and an ASCII digit where `_VERSIONED` reads no version."""
    versioned_starts = {match.start() for match in _VERSIONED.finditer(text)}
    return any(match.start() not in versioned_starts for match in _SEVEN.finditer(text))


def _has_unclear_version(text, match, versioned_starts):
    """A bare number directly followed by '-' and an ASCII digit where _VERSIONED read no version."""
    end = match.end()
    return match.start() not in versioned_starts and end + 1 < len(text) and text[end] == '-' and '0' <= text[end + 1] <= '9'


def _read_name(text, versions):
    """None when the name names nothing."""
    versioned = list(_VERSIONED.finditer(text))
    versioned_starts = {match.start() for match in versioned}
    bare = list(_BARE.finditer(text))
    unclear = {
        match.group() for match in bare
        if not _may_be_year(match.group()) and _has_unclear_version(text, match, versioned_starts)
    }
    found = {match.group(): match.group(1) for match in versioned}
    if found:
        sets, unknown, by_base = [], set(), {}
        for number, base in found.items():
            if base not in by_base:
                by_base[base] = tuple(versions(base))
            known = by_base[base]
            if number in known:
                sets.append(number)
            else:
                unknown.add(number)
                sets.extend(known)
        extra = []
        for number in dict.fromkeys(match.group() for match in bare):
            if number in unclear:
                if number not in by_base:
                    by_base[number] = tuple(versions(number))
                if by_base[number]:
                    extra.append(number)
                    sets.extend(by_base[number])
        return _Name(tuple(found) + tuple(extra), False, tuple(sets), frozenset(unknown), bool(extra))
    known = {number: tuple(versions(number)) for number in dict.fromkeys(match.group() for match in bare)}
    numbers = [number for number, sets in known.items() if sets]
    numbers = [number for number in numbers if not _may_be_year(number)] or numbers
    if not numbers:
        return None
    return _Name(
        tuple(numbers), True, tuple(s for number in numbers for s in known[number]),
        frozenset(), any(number in unclear for number in numbers),
    )


def _may_be_year(number):
    return len(number) == 4 and '1930' <= number <= '2039'


def _is_year(name):
    """Years are only left in a name when it has no other number."""
    return name.bare and _may_be_year(name.numbers[0])


def _match_one(name, owned, unclear=False):
    possible = _owned_first(name.sets, owned)
    if len(name.numbers) > 1:
        return _listed('several', possible)
    if name.unknown:
        return _listed('unknown_version', possible)
    if _is_year(name):
        return _listed('year', possible)
    return _decide(possible, owned, name.unclear or unclear)


def _match_both(file, folder, owned, unclear=False):
    """The file and its folder both name something: what they share decides."""
    either = _owned_first(file.sets + folder.sets, owned)
    if file.unknown - set(folder.numbers) or folder.unknown - set(file.numbers):
        return _listed('disagree', either)
    if file.unknown or folder.unknown:
        several = len(file.numbers) > 1 or len(folder.numbers) > 1
        return _listed('several' if several else 'unknown_version', either)
    common = _owned_first([s for s in file.sets if s in folder.sets], owned)
    if not common:
        return _listed('disagree', either)
    one_number = file.bare and folder.bare and len({s.rsplit('-', 1)[0] for s in common}) == 1
    if len(common) > 1 and not one_number:
        return _listed('several', common)
    return _decide(common, owned, file.unclear or folder.unclear or unclear)


def _decide(possible, owned, unclear=False):
    """One set, or the versions of one number: only ownership can settle it."""
    live = [s for s in possible if s in owned]
    if unclear:
        return Match('suggested', live[0], possible, 'unclear_version') if len(live) == 1 else _listed('unclear_version', possible)
    if len(possible) == 1:
        return Match('matched', possible[0], possible, 'number') if live else _listed('not_owned', possible)
    if len(live) == 1:
        return Match('suggested', live[0], possible, 'versions')
    return _listed('versions', possible)


def _owned_first(sets, owned):
    return tuple(sorted(dict.fromkeys(sets), key=lambda s: s not in owned))


def _listed(reason, possible=()):
    return Match('listed', None, possible, reason)


def linked_path(db, file_id):
    """The path in the folder of a linked `instruction_file` row, or None when the row is not linked."""
    row = db.execute('SELECT path FROM main.instruction_folder_file WHERE file_id=?', (file_id,)).fetchone()
    return row[0] if row else None


class FolderError(OSError):
    """Why a file was not opened or a scan refused; `reason` is 'bad_path', 'no_folder', 'empty', 'missing', 'refused' or 'unreadable'."""

    def __init__(self, reason, message, number=None):
        if number is None:
            super().__init__(message)
        else:
            super().__init__(number, message)
        self.reason = reason


def open_file(path, folder=None):
    """Open a file below the instruction folder for reading; the caller closes the descriptor.

    Each part is opened from its parent's descriptor without following links, so nothing that is
    renamed or swapped in the meantime can lead outside the folder.
    """
    parts = path.split('/')
    _check_parts(parts)
    parent = open_directory(parts[:-1], folder)
    try:
        return _open_regular(parts[-1], parent)
    finally:
        os.close(parent)


def open_directory(parts, folder=None):
    """Open a directory below the instruction folder, the folder itself for no parts; the caller closes the descriptor."""
    _check_parts(parts)
    parent = _open_folder(instruction_folder() if folder is None else folder)
    keep = False
    try:
        for part in parts:
            child = _open_below(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, parent)
            previous, parent = parent, child
            os.close(previous)
        keep = True
        return parent
    finally:
        if not keep:
            os.close(parent)


def _check_parts(parts):
    if any(part in ('', '.', '..') or '\0' in part for part in parts):
        raise FolderError('bad_path', 'not a plain path inside the instruction folder')


def _open_folder(folder):
    """The mounted folder itself may be a link: the user chose it."""
    try:
        return os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except (OSError, ValueError) as error:
        raise FolderError('no_folder', 'the instruction folder cannot be opened', getattr(error, 'errno', None)) from error


def _open_below(name, flags, parent):
    try:
        return os.open(name, flags, dir_fd=parent)
    except OSError as error:
        raise _failure(error) from error
    except ValueError as error:
        raise FolderError('bad_path', 'not a usable file name') from error


def _open_regular(name, parent):
    """Non-blocking, so a pipe cannot hang the open; the type is checked on the descriptor, not the path."""
    descriptor = _open_below(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, parent)
    keep = False
    try:
        try:
            mode = os.fstat(descriptor).st_mode
        except OSError as error:
            raise _failure(error) from error
        if not stat.S_ISREG(mode):
            raise FolderError('refused', 'not a regular file')
        keep = True
        return descriptor
    finally:
        if not keep:
            os.close(descriptor)


def _failure(error):
    """Turn an OSError into a FolderError without its path in the message."""
    if error.errno == errno.ENOENT:
        return FolderError('missing', 'the file is not there', error.errno)
    if error.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENXIO, errno.EOPNOTSUPP):
        return FolderError('refused', 'a link or a special file is not opened', error.errno)
    return FolderError('unreadable', 'the file cannot be read', error.errno)
