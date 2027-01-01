"""The switches of the full 3D view show on and off (#2095): computed styles in real Chrome, light and dark."""
import json

import pytest

from brickwork.core import build_scout
from tests import rendered
from tests.app4 import app4, coll, pair, world  # noqa: F401
from tests.test_model3d_controls_browser import _Proxy, _run_jobs, _setup_model, _shots_dir, _stub_sections
from tests.test_model_state import ties_env  # noqa: F401
from tests.web_fixtures import logged_in

pytestmark = rendered.group
THEMES = ('light', 'dark')
STATES = {'off': 'false', 'on': 'true'}
FULL_BUILD = '.bm-full-head [data-bm-build-switch]'
SET_BUILD = '[data-bm-build-switch]'
SECTIONS = '[data-bm-sections-switch]'


@pytest.fixture(autouse=True)
def _clear_scout_cache():
    build_scout._SCOUTS.clear()
    yield
    build_scout._SCOUTS.clear()


def _ready(selector):
    return {'waitFor': f"document.readyState === 'complete' && Boolean(document.querySelector({json.dumps(selector)}))"}


def _theme(theme):
    return {'eval': f"(() => {{ const c = document.documentElement.classList; c.remove('tw-light', 'tw-dark'); c.add('tw-{theme}'); }})()"}


def _checked(selector, value):
    return {'eval': f"document.querySelector({json.dumps(selector)}).setAttribute('aria-checked', '{value}')"}


def _style(selector, name):
    return {'as': name, 'eval': f"""(() => {{
      const el = document.querySelector({json.dumps(selector)});
      const dot = el.querySelector('.bm-switch-dot');
      const read = (node, pseudo, names) => Object.fromEntries(names.map(n => [n, getComputedStyle(node, pseudo).getPropertyValue(n)]));
      return {{
        switch: read(el, null, ['background-color', 'border-color', 'width', 'height']),
        text: read(el, null, ['color']),
        dot: read(dot, null, ['background-color', 'border-color', 'width', 'height']),
        knob: read(dot, '::after', ['left', 'background-color']),
      }};
    }})()"""}


def _both_states(selector, shot=None, shots=None, name=''):
    steps = [_ready(selector)]
    for theme in THEMES:
        steps.append(_theme(theme))
        for state, value in STATES.items():
            steps += [_checked(selector, value), {'sleep': 300}, _style(selector, f'{theme}-{state}')]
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
