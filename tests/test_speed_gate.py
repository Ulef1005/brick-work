"""The speed gate (scripts/speed_measure.py --gate, #1626): the limits, a missing value and the exit code, without Chrome."""
import pytest

from scripts import speed_measure

NAME = speed_measure.SCREENS[0][0]


def records(lcp=(1000, 1000, 1000), inp=(100, 100, 100)):
    """Three runs of every screen and width at 1000 and 100 ms; the first screen at 390 gets the given values."""
    result = []
    for name, path, _ in speed_measure.SCREENS:
        for width in speed_measure.WIDTHS:
            special = (name, width) == (NAME, 390)
            for run in range(3):
                result.append({'screen': name, 'path': path, 'width': width, 'run': run + 1, 'lcp': lcp[run] if special else 1000,
                               'inp': inp[run] if special else 100, 'interactions': 1})
    return result


def test_the_screens_and_widths_of_the_gate():
    assert speed_measure.WIDTHS == (1440, 390)
    assert [name for name, _, _ in speed_measure.SCREENS] == ['Collection', 'Set detail', 'Workbench (Sync)', 'Planning (Wishlist)', 'Complete sets', 'Add', 'Set Inspector']


def test_one_missing_value_of_three_leaves_a_median():
    assert speed_measure.over(records(inp=(100, None, 100)), 3) == []


def test_a_median_at_the_limit_passes():
    at = records(lcp=(2500, 2500, 9000), inp=(200, 200, 900))   # one slow run does not move the median
    assert speed_measure.over(at, 3) == []
    assert speed_measure.over(records(), 3, lcp=1000, inp=100) == []


@pytest.mark.parametrize('values, word', [({'lcp': (2501, 2501, 100)}, 'LCP'), ({'inp': (201, 201, 8)}, 'INP')])
def test_a_median_over_the_limit_fails(values, word):
    failed = speed_measure.over(records(**values), 3)
    assert len(failed) == 1 and all(text in failed[0] for text in (NAME, '390', word))


def test_a_limit_below_the_measured_values_fails_every_screen_and_width():
    count = len(speed_measure.SCREENS) * len(speed_measure.WIDTHS)
    assert len(speed_measure.over(records(), 3, lcp=999)) == count
    assert len(speed_measure.over(records(), 3, inp=99)) == count


@pytest.mark.parametrize('values, word', [({'lcp': (None, None, None)}, 'LCP'), ({'inp': (None, None, None)}, 'INP'), ({'inp': (None, 100, None)}, 'INP')])
def test_a_missing_value_fails(values, word):
    failed = speed_measure.over(records(**values), 3)
    assert len(failed) == 1 and all(text in failed[0] for text in (NAME, '390', word, 'of 3 runs'))


def test_a_screen_without_any_run_fails():
    failed = speed_measure.over([r for r in records() if (r['screen'], r['width']) != (NAME, 390)], 3)
    assert len(failed) == 1 and NAME in failed[0]


@pytest.mark.parametrize('values, options, code', [({}, ['--gate'], 0), ({'lcp': (3000, 3000, 3000)}, ['--gate'], 1),
                                                   ({'inp': (None, None, None)}, ['--gate'], 1), ({'lcp': (3000, 3000, 3000)}, [], 0)])
def test_the_exit_code(monkeypatch, tmp_path, capsys, values, options, code):
    measured = records(**values)
    monkeypatch.setattr(speed_measure, 'pinned_chrome', lambda: 'chrome')
    monkeypatch.setattr(speed_measure, 'measure', lambda runs, throttle, chrome: measured)
    assert speed_measure.main(['--out', str(tmp_path / 'out'), '--runs', '3', *options]) == code
    table = (tmp_path / 'out' / 'table.md').read_text(encoding='utf-8')   # written before the gate fails
    printed = capsys.readouterr().out
    assert printed.startswith(table) and (tmp_path / 'out' / 'runs.json').is_file()
    assert printed[len(table):].splitlines() == (speed_measure.over(measured, 3) if options else [])
