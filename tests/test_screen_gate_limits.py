"""The limits of the screenshot gate (ADR 0022, update of 2026-12-24): a visible change fails, a small one is only listed.

No Chrome and no app: the render is replaced by pictures drawn here, so these tests are fast and run everywhere."""
import subprocess

from PIL import Image
import pytest

from scripts import screen_gate as gate

SIZE = (1000, 1000)    # 1,000,000 pixels: 10,000 changed pixels are exactly 1 %
ENTRY = {'screen': '01-Test', 'section': 'x', 'state': 'small', 'built': True, 'approved': True, 'world': 'demo', 'path': '/', 'sizes': [390]}
DIFF_NAME = 'diff-01-Test-small-390-light.png'


def picture(changed=0, size=SIZE):
    """A white picture whose first `changed` pixels, row by row, are dark."""
    image = Image.new('RGB', size, (255, 255, 255))
    rows, rest = divmod(changed, size[0])
    if rows:
        image.paste((10, 10, 10), (0, 0, size[0], rows))
    if rest:
        image.paste((10, 10, 10), (0, rows, rest, rows + 1))
    return image


@pytest.fixture
def compare_with(tmp_path, monkeypatch):
    """Set the gate up in tmp_path with one approved state; call it with the rendered picture (and the baseline, None for a missing one)."""
    monkeypatch.setattr(gate, 'ROOT', tmp_path)
    monkeypatch.setattr(gate, 'BASELINES', tmp_path / 'baselines')
    monkeypatch.setattr(gate, 'DIFFS', tmp_path / 'diffs')
    monkeypatch.setattr(gate, 'THEMES', ('light',))
    monkeypatch.setattr(gate, 'load', lambda: {'states': [ENTRY]})
    monkeypatch.delenv('BW_GATE_KEEP', raising=False)

    def prepare(actual, baseline=picture()):
        if baseline is not None:
            for _, _, path in gate.variants(ENTRY):
                path.parent.mkdir(parents=True, exist_ok=True)
                baseline.save(path)

        def fake_render(entries, out_for, chrome):
            written = []
            for entry in entries:
                for width, theme, _ in gate.variants(entry):
                    target = out_for(entry, width, theme)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    actual.save(target)
                    written.append(target)
            return written
        monkeypatch.setattr(gate, 'render', fake_render)
    return prepare


@pytest.mark.parametrize('changed', [10_000, 9_999, 501])
def test_a_change_of_at_most_one_percent_is_listed_and_does_not_fail(compare_with, changed):
    compare_with(picture(changed))
    lines, checked, differ, listed = gate.run_compare('')
    assert checked == 1 and differ == []
    assert len(listed) == 1 and f'{changed} of 1000000 pixels differ' in listed[0] and DIFF_NAME in listed[0]
    assert (gate.DIFFS / '01-Test' / DIFF_NAME).is_file()
    assert '0 differ, 1 listed as small changes' in lines[0]
    assert f'  small change: {listed[0]}' in lines
    assert any('do not fail the gate' in line for line in lines)


@pytest.mark.parametrize('changed', [10_001, 11_000])
def test_a_change_of_more_than_one_percent_fails(compare_with, changed):
    compare_with(picture(changed))
    lines, _, differ, listed = gate.run_compare('')
    assert listed == []
    assert len(differ) == 1 and f'{changed} of 1000000 pixels differ' in differ[0]
    assert (gate.DIFFS / '01-Test' / DIFF_NAME).is_file()
    assert f'  differs: {differ[0]}' in lines
    assert not any('small change:' in line for line in lines)


@pytest.mark.parametrize('size', [(1000, 1001), (1001, 1000)])
def test_a_changed_size_fails_even_with_the_same_content(compare_with, size):
    compare_with(picture(size=size))
    _, _, differ, listed = gate.run_compare('')
    assert listed == []
    assert len(differ) == 1 and f'size {size} instead of {SIZE}' in differ[0]


def test_a_missing_baseline_fails(compare_with):
    compare_with(picture(), baseline=None)
    _, _, differ, listed = gate.run_compare('')
    assert listed == []
    assert len(differ) == 1 and 'is missing' in differ[0]


@pytest.mark.parametrize('changed', [0, 499, 500])
def test_a_change_within_the_strict_limit_is_not_mentioned(compare_with, changed):
    compare_with(picture(changed))
    lines, checked, differ, listed = gate.run_compare('')
    assert checked == 1 and differ == [] and listed == []
    assert len(lines) == 1
    assert not (gate.DIFFS / '01-Test' / DIFF_NAME).exists()


@pytest.mark.parametrize('changed, code, text', [(5_000, 0, 'small change: '), (11_000, 1, 'differs: ')])
def test_the_compare_command_fails_only_on_a_visible_change(compare_with, monkeypatch, capsys, changed, code, text):
    compare_with(picture(changed))
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args=[], returncode=0, stdout='/fake/chrome\n', stderr='')
    monkeypatch.setattr(gate.subprocess, 'run', fake_run)
    assert gate.main(['compare']) == code
    assert text in capsys.readouterr().out
    assert len(calls) == 1 and calls[0][-1] == 'pinned'    # only the chrome.py call, and that one is faked


@pytest.mark.parametrize('changed, found', [(500, 0), (501, 1), (5_000, 1)])
def test_two_renders_of_one_state_keep_the_strict_limit(compare_with, monkeypatch, changed, found):
    """`agree` renders each state twice: a difference the gate only lists is still one here, from 0.05 % on."""
    compare_with(picture())
    pictures = iter([picture(), picture(changed)])

    def fake_render(entries, out_for, chrome):
        target = out_for(ENTRY, 390, 'light')
        target.parent.mkdir(parents=True, exist_ok=True)
        next(pictures).save(target)
        return [target]
    monkeypatch.setattr(gate, 'render', fake_render)
    lines, total = gate.run_agree('')
    assert total == 1 and f'1 captures compared, {found} differ' in lines[0] and len(lines) == 1 + found
