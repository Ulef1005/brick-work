"""Which set an instruction file is for (#1458): the matcher alone, with a small catalogue."""
import os

import pytest

from tests.app4 import coll, pair, world  # noqa: F401
from tests.test_instruction_folder_scan import files, own, put, rows
from tests.test_instruction_folder_serve import folder  # noqa: F401
from brickwork.core import collection, instruction_scan as scans
from brickwork.core.instruction_folder import Match, match_path

CATALOGUE = {
    '6085': ('6085-1', '6085-2'),
    '6090': ('6090-1',),
    '1929': ('1929-1',),
    '1930': ('1930-1',),
    '1988': ('1988-1',),
    '1999': ('1999-1',),
    '2024': ('2024-1',),
    '2039': ('2039-1',),
    '2040': ('2040-1',),
    '6249764': ('6249764-1',),
}
BOTH = ('6085-1', '6085-2')


def versions(number):
    return CATALOGUE.get(number, ())


def match(path, *owned):
    return match_path(path, versions, set(owned))


def matched(number):
    return Match('matched', number, (number,), 'number')


def listed(reason, *possible):
    return Match('listed', None, possible, reason)


# Rule 1: the file name and the direct folder only.
def test_reads_the_file_name_and_the_direct_folder():
    assert match('6090 Tower.pdf', '6090-1') == matched('6090-1')
    assert match('Sets/6090 Tower/manual.PdF', '6090-1') == matched('6090-1')
    assert match('6090/Castle/manual.pdf', '6090-1') == listed('no_number')


# Rule 2: what a number is.
@pytest.mark.parametrize('path', [
    '6249764.pdf', 'abc6085.pdf', '6085abc.pdf', '60851234.pdf', '60851234-1.pdf', 'é6085.pdf', '6085é.pdf',
    '\u0666\u0660\u0668\u0665.pdf', '\u06666085.pdf', '\u0666\u0660\u0668\u0665-1.pdf', '60.pdf',
])
def test_no_number_in_these_names(path):
    assert match(path, '6085-1', '6249764-1') == listed('no_number')


def test_seven_digits_count_with_a_version():
    assert match('6249764-1.pdf', '6249764-1') == matched('6249764-1')


@pytest.mark.parametrize('path', ['6085_Castle.pdf', 'Castle [6085].pdf', 'castle.6085.v.pdf', 'castle-6085-x.pdf'])
def test_separators_split_numbers(path):
    assert match(path, '6085-2') == Match('suggested', '6085-2', ('6085-2', '6085-1'), 'versions')


def test_versioned_number_in_brackets():
    assert match('Castle (6085-1).PDF', '6085-1') == matched('6085-1')


def test_a_leading_zero_makes_the_version_unclear():
    assert match('6085-01.pdf', '6085-1') == Match('suggested', '6085-1', BOTH, 'unclear_version')


def test_a_date_is_no_version():
    assert match('2024-1-15.pdf', '2024-1') == listed('year', '2024-1')
    assert match('6090 2024-1-15.pdf', '6090-1') == matched('6090-1')


@pytest.mark.parametrize('path', [
    '6090-2a.pdf', '6090-2-1.pdf', '6090-2-2024.pdf', '6090-02.pdf', '6090-1234.pdf',
    '6090-1/6090-2a.pdf', '6090-2a/6090-1.pdf', '6090/6090-2a.pdf', '6090-2a/manual.pdf',
])
def test_an_unclear_version_is_never_matched(path):
    assert match(path, '6090-1') == Match('suggested', '6090-1', ('6090-1',), 'unclear_version')
    assert match(path) == listed('unclear_version', '6090-1')


def test_an_unclear_version_with_two_versions():
    assert match('6085-2a.pdf', '6085-2') == Match('suggested', '6085-2', ('6085-2', '6085-1'), 'unclear_version')
    assert match('6085-2a.pdf', *BOTH) == listed('unclear_version', *BOTH)


def test_an_unclear_known_number_counts_beside_a_versioned_one():
    assert match('6085-1 6090-2a.pdf', '6085-1', '6090-1') == listed('several', '6085-1', '6090-1')
    assert match('6090-1 6090-2a.pdf', '6090-1') == listed('several', '6090-1')
    assert match('6090-234-1.pdf', '6090-1') == listed('several', '6090-1')


@pytest.mark.parametrize('path', [
    '6090-1 1234567-2a.pdf', '6090 1234567-2a.pdf', '6090-1/1234567-2a.pdf', '1234567-2a/6090-1.pdf',
    '6090-1 6249764-2a.pdf', '6090-1 1234567-02.pdf', '6090-1 1234567-2-1.pdf', '6090-1 1234567-1234.pdf',
])
def test_an_unclear_seven_digit_number_beside_a_set_is_never_matched(path):
    assert match(path, '6090-1', '6249764-1') == Match('suggested', '6090-1', ('6090-1',), 'unclear_version')
    assert match(path) == listed('unclear_version', '6090-1')


@pytest.mark.parametrize('path', ['1234567-2a.pdf', '6249764-2a.pdf', '1234567-2a/manual.pdf'])
def test_an_unclear_seven_digit_number_alone_names_no_set(path):
    assert match(path, '6090-1', '6249764-1') == listed('no_number')


def test_seven_digit_plain_and_readable_versions_and_eight_digits():
    assert match('6090-1 6249764.pdf', '6090-1', '6249764-1') == matched('6090-1')
    assert match('6090-1 6249764-1.pdf', '6090-1', '6249764-1') == listed('several', '6090-1', '6249764-1')
    assert match('6090-1 12345678-2a.pdf', '6090-1') == matched('6090-1')
    assert match('1234567-2a/6090-1/manual.pdf', '6090-1') == matched('6090-1')


def test_a_word_after_a_dash_leaves_a_plain_number():
    assert match('6085-booklet-1.pdf', '6085-2') == Match('suggested', '6085-2', ('6085-2', '6085-1'), 'versions')


def test_owned_may_be_a_list_or_a_generator():
    assert match_path('6085.pdf', versions, ['6085-2']) == Match('suggested', '6085-2', ('6085-2', '6085-1'), 'versions')
    assert match_path('6085.pdf', versions, (s for s in ['6085-2'])) == Match('suggested', '6085-2', ('6085-2', '6085-1'), 'versions')
    assert match_path('6090.pdf', versions, (s for s in ['6090-1'])) == matched('6090-1')


# Rule 3: a versioned number beats bare ones.
@pytest.mark.parametrize('path', ['6085-1 (1988).pdf', '6090 6085-1.pdf'])
def test_versioned_beats_bare_in_one_name(path):
    assert match(path, '6085-1', '6090-1', '1988-1') == matched('6085-1')


# Rule 4: unknown numbers.
def test_an_unknown_bare_number_is_ignored():
    assert match('12345 6090.pdf', '6090-1') == matched('6090-1')
    assert match('12345.pdf', '12345-1') == listed('no_number')


def test_an_unknown_version_is_never_matched():
    assert match('6085-3.pdf', '6085-3', '6085-2') == listed('unknown_version', '6085-2', '6085-1')
    assert match('9999-1.pdf', '9999-1') == listed('unknown_version')


# Rule 5: years.
@pytest.mark.parametrize('number', ['1930', '1999', '2039'])
def test_a_year_alone_is_never_matched(number):
    assert match(f'{number}.pdf', f'{number}-1') == listed('year', f'{number}-1')


@pytest.mark.parametrize('number', ['1929', '2040'])
def test_outside_the_year_bounds_is_a_set(number):
    assert match(f'{number}.pdf', f'{number}-1') == matched(f'{number}-1')


def test_a_year_beside_another_set_is_ignored():
    assert match('6090 (1999).pdf', '6090-1', '1999-1') == matched('6090-1')
    assert match('6085 (1988).pdf', '6085-1', '1988-1') == Match('suggested', '6085-1', BOTH, 'versions')


@pytest.mark.parametrize('path', ['1999/6085-1.pdf', '1999/6085-1 Castle.pdf'])
def test_a_year_folder_does_not_contradict(path):
    assert match(path, '6085-1') == matched('6085-1')


def test_a_year_folder_alone_is_a_year():
    assert match('1999/manual.pdf', '1999-1') == listed('year', '1999-1')


# Rule 6: several numbers.
def test_several_numbers_in_one_name():
    assert match('6085 6090.pdf', '6090-1') == listed('several', '6090-1', '6085-1', '6085-2')
    assert match('6085-1 6085-2.pdf', '6085-2') == listed('several', '6085-2', '6085-1')
    assert match('6085-1 6085-2 Castle/6085.pdf', '6085-2') == listed('several', '6085-2', '6085-1')


def test_the_same_number_twice_is_one():
    assert match('6090 - 6090.pdf', '6090-1') == matched('6090-1')


# Rule 7: the folder speaks for a silent file name.
@pytest.mark.parametrize('path', ['6090/manual.pdf', '6090/12345.pdf'])
def test_the_folder_is_used_when_the_file_names_nothing(path):
    assert match(path, '6090-1') == matched('6090-1')


def test_an_unknown_version_in_the_file_name_is_not_silent():
    assert match('6090/9999-1.pdf', '6090-1') == listed('disagree', '6090-1')


# Rule 8: the file and the folder.
def test_file_and_folder_disagree():
    assert match('6090/6085-1.pdf') == listed('disagree', '6085-1', '6090-1')
    assert match('6090/6085-1.pdf', '6090-1') == listed('disagree', '6090-1', '6085-1')
    assert match('6090/1999.pdf', '1999-1') == listed('disagree', '1999-1', '6090-1')


@pytest.mark.parametrize('path, number', [
    ('6085-2 Castle/6085.pdf', '6085-2'),
    ('6085/6085-2.pdf', '6085-2'),
    ('6085 6090/6090.pdf', '6090-1'),
    ('1999-1/1999.pdf', '1999-1'),
])
def test_what_file_and_folder_share_decides(path, number):
    assert match(path, '6085-1', '6085-2', '6090-1', '1999-1') == matched(number)


def test_file_and_folder_with_the_same_bare_number():
    assert match('6085/6085.pdf', '6085-2') == Match('suggested', '6085-2', ('6085-2', '6085-1'), 'versions')


def test_an_unknown_version_counts_as_another_set():
    assert match('6085/6085-3.pdf') == listed('disagree', *BOTH)
    assert match('6085-3/6085.pdf') == listed('disagree', *BOTH)
    assert match('6085-3 Castle/6085-3.pdf') == listed('unknown_version', *BOTH)


# Rule 9: one set.
def test_one_set_is_matched_only_when_owned():
    assert match('6090.pdf', '6090-1') == matched('6090-1')
    assert match('6090.pdf') == listed('not_owned', '6090-1')
    assert match('6085-1.pdf', '6085-2') == listed('not_owned', '6085-1')


# Rule 10: one bare number with more versions.
def test_one_owned_version_is_suggested():
    assert match('6085.pdf', '6085-2') == Match('suggested', '6085-2', ('6085-2', '6085-1'), 'versions')


@pytest.mark.parametrize('owned', [(), BOTH])
def test_no_or_several_owned_versions_are_listed(owned):
    assert match('6085.pdf', *owned) == listed('versions', *BOTH)


# Rule 11: nothing found.
def test_no_number():
    assert match('Castle/manual.pdf', '6090-1') == listed('no_number')


# Rule 12: paths that are no readable PDF name.
@pytest.mark.parametrize('path', [os.fsdecode(b'6085-1 \xff.pdf'), '\ud800/6090.pdf'])
def test_not_utf8(path):
    assert match(path, '6085-1', '6090-1') == listed('not_utf8')


@pytest.mark.parametrize('path', ['6090.txt', '6090', '6090.pdf.bak', '', '6090.pdf/'])
def test_not_pdf(path):
    assert match(path, '6090-1') == listed('not_pdf')


@pytest.mark.parametrize('path', ['.pdf', '/.pdf', '\0.pdf', '9' * 10000 + '.pdf'])
def test_odd_names_do_not_raise(path):
    assert match(path) == listed('no_number')


def test_the_catalogue_is_only_asked_for_ascii_digits():
    asked = []

    def lookup(number):
        asked.append(number)
        return versions(number)

    match_path('\u0666\u0660\u0668\u0665 Castle 6085-1/\uff16\uff10\uff19\uff10 6090 abc.pdf', lookup, set())
    assert sorted(asked) == ['6085', '6090']
    assert all(number.isascii() and number.isdigit() for number in asked)


# Linking a file that was marked missing.
def test_linking_a_row_marked_missing_clears_the_mark_and_undo_unlinks_it(coll, folder, tmp_path):
    item = own(coll)
    path = put(folder, 'castle.pdf')
    put(folder, 'kept.pdf')
    scans.scan(coll.db)
    path.rename(tmp_path / 'aside.pdf')
    scans.scan(coll.db)
    before = rows(coll)['castle.pdf']
    assert before['missing_at'] and before['file_id'] is None
    (tmp_path / 'aside.pdf').rename(path)      # back again, and no scan since
    event = scans.assign(coll.db, before['id'], item)
    row = rows(coll)['castle.pdf']
    assert row['missing_at'] is None and row['file_id'] == files(coll)[0]['id']
    collection.undo(coll.db, event)
    # Undo releases the file; the mark stays cleared, as the file was just seen.
    assert rows(coll)['castle.pdf'] == dict(before, missing_at=None) and not files(coll)
