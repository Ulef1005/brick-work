"""#1877: the text functions for the "New version" screen of a custom set."""
import pytest

from brickwork.web.custom_version_page import copies_text, older_text


def _entry(label='Copy 1', *, kept=0, check=0, usable=0, damaged=0, figures=0, never=0, extra=True):
    entry = dict(label=label, lines_kept=kept, lines_to_check=check, usable=usable, damaged=damaged, figures=figures, never_checked=never)
    if extra:
        entry.update(copy_id=label, pieces_to_check=check * 2)
    return entry


@pytest.mark.parametrize('copies, first, expected', [
    ([], False, ['You have no copy of this set. Only the parts list changes.']),
    ([], True, []),
    ([_entry(kept=199, check=9, usable=2, never=2)], False, [
        'Copy 1 keeps its check marks on the 199 lines that stay the same. '
        'The 9 new and different lines need a check again. '
        'Parts it no longer needs move to your loose stock; 2 of them were never checked.',
    ]),
    ([_entry(kept=1, check=1, usable=1, never=1)], False, [
        'Copy 1 keeps its check marks on the 1 line that stays the same. '
        'The 1 new or different line needs a check again. '
        'Parts it no longer needs move to your loose stock; 1 of them was never checked.',
    ]),
    ([_entry(kept=10, check=2, usable=3, never=0)], False, [
        'Copy 1 keeps its check marks on the 10 lines that stay the same. '
        'The 2 new and different lines need a check again. '
        'Parts it no longer needs move to your loose stock.',
    ]),
    ([_entry(kept=10, check=0, damaged=1, never=0)], False, [
        'Copy 1 keeps its check marks on the 10 lines that stay the same. '
        'Parts it no longer needs move to your loose stock.',
    ]),
    ([_entry(kept=10, check=0, figures=1, never=0)], False, [
        'Copy 1 keeps its check marks on the 10 lines that stay the same. '
        'Parts it no longer needs move to your loose stock.',
    ]),
    ([_entry(kept=10, check=0, never=4)], False, [
        'Copy 1 keeps its check marks on the 10 lines that stay the same.',
    ]),
    ([_entry(kept=0, check=9, usable=1, never=0)], False, [
        'The 9 new and different lines need a check again. '
        'Parts it no longer needs move to your loose stock.',
    ]),
    ([_entry(kept=0, check=1)], False, [
        'The 1 new or different line needs a check again.',
    ]),
    ([_entry(kept=0, check=0, usable=2, never=1)], False, [
        'Parts it no longer needs move to your loose stock; 1 of them was never checked.',
    ]),
    ([_entry()], False, []),
    ([_entry(kept=1234, check=2345, usable=1, never=3456)], False, [
        'Copy 1 keeps its check marks on the 1,234 lines that stay the same. '
        'The 2,345 new and different lines need a check again. '
        'Parts it no longer needs move to your loose stock; 3,456 of them were never checked.',
    ]),
    ([_entry(check=214)], True, ['The 214 lines of Copy 1 need a check.']),
    ([_entry(check=1)], True, ['The 1 line of Copy 1 needs a check.']),
    ([_entry(check=214, usable=1, never=1)], True, [
        'The 214 lines of Copy 1 need a check. '
        'Parts it no longer needs move to your loose stock; 1 of them was never checked.',
    ]),
    ([_entry(kept=0, check=0, usable=1)], True, [
        'Parts it no longer needs move to your loose stock.',
    ]),
    ([_entry()], True, []),
    ([_entry(kept=2, check=3)], True, [
        'Copy 1 keeps its check marks on the 2 lines that stay the same. '
        'The 3 lines of Copy 1 need a check.',
    ]),
    ([_entry('Copy 1', kept=199, check=9, usable=1, never=2), _entry('Copy 2', kept=199, check=9, damaged=1, never=3)], False, [
        'Your 2 copies keep their check marks on the 199 lines that stay the same. '
        'The 9 new and different lines need a check again. '
        'Parts they no longer need move to your loose stock; 5 of them were never checked.',
    ]),
    ([_entry('Copy 1', kept=199, check=9, usable=1, never=1), _entry('Copy 2', kept=199, check=9)], False, [
        'Copy 1 keeps its check marks on the 199 lines that stay the same. '
        'The 9 new and different lines need a check again. '
        'Parts it no longer needs move to your loose stock; 1 of them was never checked.',
        'Copy 2 keeps its check marks on the 199 lines that stay the same. '
        'The 9 new and different lines need a check again.',
    ]),
    ([_entry('Copy 1', kept=199, check=9, usable=1), _entry('Copy 2', kept=199, check=9, figures=1)], False, [
        'Your 2 copies keep their check marks on the 199 lines that stay the same. '
        'The 9 new and different lines need a check again. '
        'Parts they no longer need move to your loose stock.',
    ]),
    ([_entry('Copy 1', kept=0, check=9), _entry('Copy 2', kept=0, check=9)], False, [
        'The 9 new and different lines need a check again.',
    ]),
    ([_entry('Copy 1', kept=0, check=1), _entry('Copy 2', kept=0, check=1)], False, [
        'The 1 new or different line needs a check again.',
    ]),
    ([_entry('Copy 1', usable=1), _entry('Copy 2')], False, [
        'Parts Copy 1 no longer needs move to your loose stock.',
    ]),
    ([_entry('Copy 1', check=9), _entry('Copy 2', usable=1)], False, [
        'The 9 new and different lines of Copy 1 need a check again.',
        'Parts Copy 2 no longer needs move to your loose stock.',
    ]),
    ([_entry('Copy 1', check=1), _entry('Copy 2')], False, [
        'The 1 new or different line of Copy 1 needs a check again.',
    ]),
    ([_entry('Copy 1'), _entry('Copy 2')], False, []),
    ([_entry('Copy 1', check=214), _entry('Copy 2', check=214)], True, [
        'The 214 lines of each of your 2 copies need a check.',
    ]),
    ([_entry('Copy 1', kept=5, check=1), _entry('Copy 2', kept=4, check=2, usable=1), _entry('Copy 3')], False, [
        'Copy 1 keeps its check marks on the 5 lines that stay the same. '
        'The 1 new or different line needs a check again.',
        'Copy 2 keeps its check marks on the 4 lines that stay the same. '
        'The 2 new and different lines need a check again. '
        'Parts it no longer needs move to your loose stock.',
    ]),
])
def test_copies_text(copies, first, expected):
    assert copies_text(copies, first=first) == expected


@pytest.mark.parametrize('labels, expected', [
    ([], None),
    (['Copy 2'], 'Copy 2 still has an older parts list. Import the parts list again to bring it up to date.'),
    (['Copy 2', 'Copy 3'], 'Copy 2 and Copy 3 still have an older parts list. Import the parts list again to bring them up to date.'),
    (['Copy 2', 'Copy 3', 'Copy 4'],
     'Copy 2, Copy 3 and Copy 4 still have an older parts list. Import the parts list again to bring them up to date.'),
])
def test_older_text(labels, expected):
    assert older_text(labels) == expected
