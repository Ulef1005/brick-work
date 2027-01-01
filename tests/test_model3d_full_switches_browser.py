"""The switches of the full 3D view show on and off (#2095): computed styles in real Chrome, light and dark."""
import json

import pytest

from brickwork.core import build_scout
from tests import rendered
from tests.app4 import app4, coll, pair, world  # noqa: F401
from tests.test_model3d_controls_browser import _Proxy, _brick_line, _run_jobs, _setup_model, _shots_dir, _stub_sections
from tests.test_model_state import ties_env  # noqa: F401
from tests.web_fixtures import logged_in

pytestmark = rendered.group
THEMES = ('light', 'dark')
STATES = {'off': 'false', 'on': 'true'}
FULL_BUILD = '.bm-full-head [data-bm-build-switch]'
SET_BUILD = '[data-bm-build-switch]'
SECTIONS = '[data-bm-sections-switch]'
MISSING = '[data-bm-missing-switch]'


@pytest.fixture(autouse=True)
def _clear_scout_cache():
    build_scout._SCOUTS.clear()
    yield
    build_scout._SCOUTS.clear()


def _ready(selector):
    return {'waitFor': f"document.readyState === 'complete' && Boolean(document.querySelector({json.dumps(selector)}))"}


def _theme(theme):
    return {'eval': f"(() => {{ const c = document.documentElement.classList; c.remove('tw-light', 'tw-dark'); c.add('tw-{theme}'); }})()"}


def _checked(selector, value, attribute='aria-checked'):
    return {'eval': f"document.querySelector({json.dumps(selector)}).setAttribute('{attribute}', '{value}')"}


def _shown(selector, value, attribute):
    """JavaScript that unhides the element and its hidden ancestors, so that computed sizes are real, and sets its state."""
    return f"""const target = document.querySelector({json.dumps(selector)});
      for (let node = target; node; node = node.parentElement) node.hidden = false;
      target.setAttribute('{attribute}', '{value}');"""


def _style(selector, name, before=''):
    return {'as': name, 'eval': f"""(() => {{
      {before}
      const el = document.querySelector({json.dumps(selector)});
      const dot = el.querySelector('.bm-switch-dot');
      const read = (node, pseudo, names) => Object.fromEntries(names.map(n => [n, getComputedStyle(node, pseudo).getPropertyValue(n)]));
      return {{
        switch: read(el, null, ['background-color', 'border-color', 'width', 'height']),
        box: read(el, null, ['display']),
        text: read(el, null, ['color']),
        dot: read(dot, null, ['background-color', 'border-color', 'width', 'height']),
        knob: read(dot, '::after', ['left', 'background-color']),
      }};
    }})()"""}


def _both_states(selector, shot=None, shots=None, name='', attribute='aria-checked', unhide=False):
    steps = [_ready(selector)]
    for theme in THEMES:
        steps.append(_theme(theme))
        for state, value in STATES.items():
            before = _shown(selector, value, attribute) if unhide else ''   # again right before reading: the viewer may hide or reset
            steps += [{'eval': f'(() => {{ {before} }})()'} if unhide else _checked(selector, value, attribute),
                      {'sleep': 300}, _style(selector, f'{theme}-{state}', before)]
            if shot:
                steps.append({'shot': shot, 'out': str(shots / f'full-{name}-{state}-{theme}.png')})
    return steps


def test_build_switch_shows_its_state_as_on_the_set_page(ties_env, app4, tmp_path):
    chrome = rendered.chrome()
    shots = _shots_dir(tmp_path)
    set_id = ties_env['set_id']
    with _Proxy(logged_in(app4)) as proxy:
        full, own = _run_jobs(chrome, [
            {'url': f'{proxy.url}/collection/item/{set_id}/3d', 'waitViewer': False, 'steps': _both_states(FULL_BUILD, '.bm-full-head', shots, 'build')},
            {'url': f'{proxy.url}/collection/item/{set_id}', 'waitViewer': False, 'steps': _both_states(SET_BUILD)},
        ], tmp_path)
    for theme in THEMES:
        off, on = full['values'][f'{theme}-off'], full['values'][f'{theme}-on']
        assert off['dot'] != on['dot'] and off['knob'] != on['knob'], (theme, off, on)
        for state in STATES:
            mine, twin = full['values'][f'{theme}-{state}'], own['values'][f'{theme}-{state}']
            for part in ('switch', 'dot', 'knob'):
                assert mine[part] == twin[part], (theme, state, part, mine[part], twin[part])


def test_sections_switch_shows_its_state(app4, pair, coll, world, tmp_path, monkeypatch):
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _stub_sections(monkeypatch)
    shots = _shots_dir(tmp_path)
    button = ('<button type="button" id="bw-test-switch" class="bm-missing-switch" role="switch" aria-checked="true">'
              '<span class="bm-switch-dot" aria-hidden="true"></span><span>Colour by section</span></button>')
    twin_steps = [_ready('#bw-collection'), {'eval': f"document.getElementById('bw-collection').insertAdjacentHTML('beforeend', {json.dumps(button)})"}]
    for theme in THEMES:
        twin_steps += [_theme(theme), {'sleep': 300}, _style('#bw-test-switch', theme)]
    with _Proxy(logged_in(app4)) as proxy:
        page = f'{proxy.url}/collection/item/{world.keep}'
        full, own = _run_jobs(chrome, [
            {'url': f'{page}/3d?tab=model&copy={world.copy_a}', 'waitViewer': False, 'steps': _both_states(SECTIONS, '.bm-sections', shots, 'sections')},
            {'url': f'{page}?copy={world.copy_a}', 'waitViewer': False, 'steps': twin_steps},
        ], tmp_path)
    for theme in THEMES:
        off, on, twin = full['values'][f'{theme}-off'], full['values'][f'{theme}-on'], own['values'][theme]
        assert off['switch']['background-color'] != on['switch']['background-color'], (theme, off, on)
        assert off['text'] != on['text'], (theme, off, on)
        for part, name in (('switch', 'background-color'), ('switch', 'border-color'), ('text', 'color'), ('dot', 'background-color')):
            assert on[part][name] == twin[part][name], (theme, part, name, on, twin)


def test_missing_switch_shows_its_state_as_on_the_set_page(app4, pair, coll, world, tmp_path, monkeypatch):
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _brick_line(coll, world, missing=2)
    _stub_sections(monkeypatch)
    shots = _shots_dir(tmp_path)
    steps = _both_states(MISSING, '.bm-model-actions', shots, 'missing', attribute='aria-pressed', unhide=True)
    steps.append({'as': 'hidden', 'eval': f"""(() => {{
      const el = document.querySelector({json.dumps(MISSING)});
      el.hidden = true;
      return getComputedStyle(el).display;
    }})()"""})
    with _Proxy(logged_in(app4)) as proxy:
        page = f'{proxy.url}/collection/item/{world.keep}'
        full, own = _run_jobs(chrome, [
            {'url': f'{page}/3d?tab=model&copy={world.copy_a}', 'waitViewer': False, 'steps': steps},
            {'url': f'{page}?copy={world.copy_a}', 'waitViewer': False, 'steps': _both_states(MISSING, attribute='aria-pressed', unhide=True)},
        ], tmp_path)
    compared = (('switch', 'background-color'), ('switch', 'border-color'), ('switch', 'height'), ('box', 'display'), ('text', 'color'),
                ('dot', 'background-color'), ('dot', 'width'), ('dot', 'height'), ('dot', 'border-color'))
    for theme in THEMES:
        off, on = full['values'][f'{theme}-off'], full['values'][f'{theme}-on']
        assert off['switch']['background-color'] != on['switch']['background-color'], (theme, off, on)
        assert off['text'] != on['text'], (theme, off, on)
        for state in STATES:
            mine, twin = full['values'][f'{theme}-{state}'], own['values'][f'{theme}-{state}']
            assert mine['dot']['width'] == mine['dot']['height'] == '8px', (theme, state, mine)
            for part, name in compared:
                assert mine[part][name] == twin[part][name], (theme, state, part, name, mine, twin)
    assert full['values']['hidden'] == 'none'
