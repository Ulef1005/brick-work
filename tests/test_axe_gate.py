"""The accessibility gate (scripts/axe_states.py, #1626): a planted fault is found, the parts hold every approved state, and --gate sets the exit code."""
import json

import pytest

from scripts import axe_states, screen_gate
from tests import axe_gate, rendered

SMALL = ('51-System-pages', 'not-found')   # a short page of the demo world, without a script of its own
PLANT = "const planted=document.createElement('img');planted.src='data:image/gif;base64,R0lGODlhAQABAAAAACw=';planted.width=40;planted.height=40;document.body.append(planted);"


def finding(impact, state='09-Collection', width=1440, theme='light', rule='image-alt', element='img'):
    return {'state': state, 'width': width, 'theme': theme, 'rule': rule, 'impact': impact, 'element': element, 'html': '<img>'}


@rendered.group
def test_a_planted_image_without_alt_is_found():
    chrome = rendered.chrome(pinned=True)
    entry = next(e for e in axe_gate.approved() if (e['screen'], e['state']) == SMALL)
    pair = axe_states.PR_PAIRS[:1]
    findings, captures = axe_states.measure([entry], chrome, pair)
    assert captures == 1 and axe_states.lines(axe_states.blocking(findings)) == []
    planted = {**entry, 'script': entry.get('script', '') + PLANT}   # a copy: states.json stays as it is
    findings, captures = axe_states.measure([planted], chrome, pair)
    found = axe_states.blocking(findings)
    assert captures == 1 and {f['rule'] for f in found} == {'image-alt'}
    text = axe_states.lines(found)
    assert len(text) == 1 and screen_gate.label(entry) in text[0] and 'image-alt' in text[0] and '1440 light' in text[0]


def test_the_parts_together_are_all_approved_states_once_each():
    states = axe_gate.approved()
    parts = [axe_states.part(states, number, axe_gate.PARTS) for number in range(1, axe_gate.PARTS + 1)]
    assert states and all(parts)
    assert all(e['approved'] and e['built'] and e.get('javascript') is not False for e in states)
    assert sorted(screen_gate.label(e) for p in parts for e in p) == sorted(screen_gate.label(e) for e in states)


def test_every_part_gets_a_like_share_of_each_world():
    entries = [{'world': 'ba'[i % 2], 'n': i} for i in range(16)]
    for number in range(1, 5):
        own = axe_states.part(entries, number, 4)
        assert [e['world'] for e in own] == ['a', 'a', 'b', 'b']
    assert [e['n'] for e in axe_states.part(entries, 1, 4)] == [1, 9, 0, 8]   # the order within a world is kept


def test_the_pairs():
    assert len(axe_states.ALL_PAIRS) == len(set(axe_states.ALL_PAIRS)) == 6
    assert set(axe_states.PR_PAIRS) == {(1440, 'light'), (1024, 'dark'), (390, 'dark')}
    assert set(axe_states.PR_PAIRS) < set(axe_states.ALL_PAIRS)


def test_blocking_keeps_critical_and_serious():
    findings = [finding(impact) for impact in ('minor', 'serious', None, 'critical', 'moderate')]
    assert [f['impact'] for f in axe_states.blocking(findings)] == ['serious', 'critical']


def test_lines_name_each_distinct_finding_once():
    text = axe_states.lines([finding('critical'), finding('critical', theme='dark'), finding('critical', width=390, theme='dark'),
                             finding('serious', rule='color-contrast', element='.price')])
    assert len(text) == 2
    assert all(word in text[0] for word in ('09-Collection', '1440 light/dark', '390 dark', 'image-alt', 'img'))
    assert all(word in text[1] for word in ('09-Collection', '1440 light', 'color-contrast', '.price'))


@pytest.fixture
def fake(monkeypatch):
    """Runs without Chrome: `findings` is what the measurement gives, `calls` holds the (entries, pairs) it was asked for."""
    class Fake:
        findings: list = []
        captures: int | None = None   # None: every capture that was asked for
        calls: list = []

    state = Fake()
    state.calls = []

    def measure(entries, chrome, pairs=None):
        state.calls.append((entries, pairs))
        if state.captures is not None:
            return state.findings, state.captures
        return state.findings, sum(len(pairs) if pairs else 2 * len(screen_gate.widths(e)) for e in entries)

    monkeypatch.setattr(axe_states, 'pinned_chrome', lambda: 'chrome')
    monkeypatch.setattr(axe_states, 'measure', measure)
    return state


@pytest.mark.parametrize('impact, options, code', [('critical', ['--gate'], 1), ('serious', ['--gate'], 1), ('moderate', ['--gate'], 0),
                                                   ('minor', ['--gate'], 0), ('critical', [], 0)])
def test_the_exit_code_of_the_gate(fake, tmp_path, capsys, impact, options, code):
    fake.findings = [finding(impact)]
    assert axe_states.main(['--out', str(tmp_path / 'out'), *options]) == code
    assert json.loads((tmp_path / 'out' / 'findings.json').read_text(encoding='utf-8'))['findings'] == fake.findings   # written before the gate fails
    assert (tmp_path / 'out' / 'summary.md').is_file()
    assert (axe_states.lines(fake.findings)[0] in capsys.readouterr().out) == bool(code)


@pytest.mark.parametrize('captures', [0, 1])
def test_missing_captures_fail_the_gate(fake, tmp_path, capsys, captures):
    fake.captures = captures
    assert axe_states.main(['--out', str(tmp_path), '--gate', '--approved', '--pairs', 'all']) == 1
    assert f'{captures} captures instead of' in capsys.readouterr().out


def test_the_options_choose_states_and_pairs(fake, tmp_path):
    out = ['--out', str(tmp_path)]
    assert axe_states.main(out) == 0
    assert axe_states.main([*out, '--approved', '--pairs', 'pr', '--part', '2/4']) == 0
    assert axe_states.main([*out, '--pairs', 'all']) == 0
    every = axe_states.chosen([])
    assert fake.calls == [(every, None), (axe_states.part(axe_gate.approved(), 2, 4), axe_states.PR_PAIRS), (every, axe_states.ALL_PAIRS)]


@pytest.mark.parametrize('text', ['', '3', '0/4', '5/4', 'a/b', '1/2/3'])
def test_a_bad_part_is_refused(fake, tmp_path, text):
    with pytest.raises(SystemExit):
        axe_states.main(['--out', str(tmp_path), '--part', text])
    assert fake.calls == []


def test_an_empty_part_does_not_pass(fake, tmp_path):
    assert axe_states.main(['--out', str(tmp_path), '--gate', '--part', '9999/9999']) == 1
    assert fake.calls == []
