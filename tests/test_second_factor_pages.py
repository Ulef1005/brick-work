"""#2039: the second factor pages in a real Chrome: size, contrast, "Copy all" and use without page scripts."""
import base64
from contextlib import contextmanager
import json
import subprocess
import threading

import pytest
from werkzeug.serving import make_server

from brickwork.core import signin, throttle
from tests import rendered
from tests.test_second_factor import clock, code_at, turn_on  # noqa: F401
from tests.web_fixtures import app, apps, ROOT  # noqa: F401

PASSWORD = 'synthetic-password'
RECORDER = ('window.__bwErrors=[];'
            "addEventListener('error',e=>window.__bwErrors.push(String(e.message)));"
            "addEventListener('unhandledrejection',e=>window.__bwErrors.push(String(e.reason)));")
RECORDING_CLIPBOARD = RECORDER + 'window.__bwCopied=[];navigator.clipboard.writeText=async text=>{window.__bwCopied.push(text);};'
COPY_EVENTS = "window.__bwSelected=[];addEventListener('copy',()=>window.__bwSelected.push(String(getSelection())));"
NO_CLIPBOARD = RECORDER + COPY_EVENTS + "Object.defineProperty(navigator,'clipboard',{configurable:true,get:()=>undefined});"
REFUSED_CLIPBOARD = (RECORDER + "navigator.clipboard.writeText=async()=>{throw new Error('synthetic refusal');};"
                     'document.execCommand=()=>false;')
OLD_COPY = (RECORDER + "navigator.clipboard.writeText=async()=>{throw new Error('synthetic refusal');};"
            "document.execCommand=command=>{if(command!=='copy')return false;window.__bwStored=String(getSelection());return true;};")
SHOWN = "[...document.querySelectorAll('.bw-signin-codes code')].map(e=>e.textContent)"
# Page: its h1 and the targets it must have.
PAGES = {
    'code': ('Enter your code', {'code', 'Sign in', 'Use a recovery code'}),
    'devices-off': ('Sign-in and devices', {'Set up second factor', 'Sign out everywhere'}),
    'set-up': ('Set up second factor', {'password', 'code', 'Turn on second factor', 'Cancel'}),
    'recovery-codes': ('Second factor is on', {'I have saved them', 'Copy all'}),
    'devices-on': ('Sign-in and devices', {'password', 'code', 'New recovery codes', 'Turn off', 'Sign out everywhere'}),
    'confirm': ('Confirm it is you', {'password', 'code', 'Confirm', 'Cancel'}),
}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ('BW_SECRET_KEY', 'BW_SECOND_FACTOR', 'BW_READ_ONLY', 'BW_LOGIN_MAX_FAILURES', 'BW_LOGIN_MAX_DELAY'):
        monkeypatch.delenv(name, raising=False)
    # A standing clock: a wait of one second must not run out in the middle of a test.
    monkeypatch.setattr(throttle.LOGIN, 'clock', lambda: 1000.0)
    throttle.LOGIN.clients.clear()
    yield
    throttle.LOGIN.clients.clear()


@contextmanager
def serving(application):
    server = make_server('127.0.0.1', 0, application, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def run(node, chrome, base, *jobs):
    result = subprocess.run([node, 'tests/toni_second_factor_pages.cjs', chrome, base, json.dumps(jobs)],
                            cwd=ROOT, capture_output=True, text=True, timeout=240)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout)


def goto(path):
    return {'do': 'goto', 'path': path}


def fill(selector, value):
    return {'do': 'fill', 'selector': selector, 'value': value}


def click(selector, text=None):
    return {'do': 'click', 'selector': selector, 'text': text}


def measure(name):
    return {'do': 'measure', 'name': name}


def evaluate(name, expression):
    return {'do': 'eval', 'name': name, 'expression': expression}


def password_step():
    return [goto('/login'), fill('#password', PASSWORD), click('.login-panel button[type=submit]')]


def set_up(clock):  # noqa: F811
    """The steps from a fresh browser to the recovery codes page; the set-up is begun here, so that its code is known."""
    key = base64.b32decode(signin.begin_set_up().secret)
    return [*password_step(), goto('/manage/sign-in/set-up'), fill('#password', PASSWORD), fill('#code', code_at(key, clock, -1)),
            click('.bw-signin button.primary')]


@rendered.group
def test_the_six_pages_fit_and_can_be_read(app, clock):  # noqa: F811
    node = rendered.need_node()
    chrome = rendered.chrome()
    *start, fill_password, fill_code, turn_it_on = set_up(clock)
    *sign_in, open_set_up = start
    steps = [*sign_in, goto('/manage/sign-in'), measure('devices-off'),
             open_set_up, measure('set-up'), fill_password, fill_code, turn_it_on, measure('recovery-codes'),
             goto('/manage/sign-in'), measure('devices-on'),
             goto('/manage/confirm'), measure('confirm')]
    with serving(app) as base:
        # The second job starts without cookies: the password step now leads to the code page.
        signed_in, half = run(node, chrome, base, {'steps': steps}, {'steps': [*password_step(), measure('code')]})
    measured = {**signed_in, **half}
    assert set(measured) == set(PAGES)

    failures = []
    for name, (heading, expected) in PAGES.items():
        assert len(measured[name]) == 4
        panels = {}
        for seen in measured[name]:
            where = f'{name} at {seen["width"]} px, {seen["scheme"]}'
            assert seen['h1'] == heading, where
            assert expected <= {target['name'] for target in seen['targets']}, (where, seen['targets'])
            assert seen['texts'] and seen['panel'], where
            panels[seen['width'], seen['scheme']] = seen['panel']
            if seen['scrollWidth'] > seen['innerWidth']:
                failures.append(f'{where}: sideways scrolling, {seen["scrollWidth"]} > {seen["innerWidth"]}')
            failures += [f'{where}: target too small {target}' for target in seen['targets']
                         if min(target['width'], target['height']) < 43.5]
            failures += [f'{where}: contrast too low {text}' for text in seen['texts'] if text['contrast'] < 4.5]
            if name == 'set-up':
                assert seen['qr'], where
                if not seen['qr']['fill'] < seen['qr']['background']:
                    failures.append(f'{where}: the QR picture is not dark on light {seen["qr"]}')
        failures += [f'{name} at {width} px: light and dark have the same panel background'
                     for width in (390, 1440) if panels[width, 'light'] == panels[width, 'dark']]
    assert not failures, '\n'.join(failures)


@rendered.group
@pytest.mark.parametrize('init', [RECORDING_CLIPBOARD, NO_CLIPBOARD, REFUSED_CLIPBOARD, OLD_COPY],
                         ids=['recorder', 'missing', 'refused', 'old-command'])
def test_copy_all(app, clock, init):  # noqa: F811
    node = rendered.need_node()
    chrome = rendered.chrome()
    button = "document.querySelector('[data-copy-codes]')"
    steps = [*set_up(clock),
             {'do': 'press', 'selector': '[data-copy-codes]', 'until': f"{button}.textContent!=='Copy all'"},
             evaluate('shown', SHOWN), evaluate('label', f'{button}.textContent'),
             evaluate('copied', 'window.__bwCopied||null'), evaluate('errors', 'window.__bwErrors'),
             evaluate('selected', 'String(getSelection())'), evaluate('events', 'window.__bwSelected||null'),
             evaluate('stored', 'window.__bwStored||null')]
    with serving(app) as base:
        seen, = run(node, chrome, base, {'steps': steps, 'init': init})
    assert len(set(seen['shown'])) == 10 and seen['errors'] == []
    if init == RECORDING_CLIPBOARD:
        assert seen['copied'] == ['\n'.join(seen['shown'])] and seen['label'] == 'Copied'
        return
    if init == OLD_COPY:
        assert seen['label'] == 'Copied' and seen['stored'].strip().split('\n') == seen['shown']
        return

    def lines(text):
        return [line.strip() for line in text.splitlines() if line.strip()]

    assert lines(seen['selected']) == seen['shown']
    if init == REFUSED_CLIPBOARD:
        assert seen['label'] == 'Select and copy'
    else:
        assert seen['label'] in ('Copied', 'Select and copy')
        if seen['label'] == 'Copied':
            assert seen['events'] and lines(seen['events'][-1]) == seen['shown']


@rendered.group
def test_going_back_does_not_bring_the_codes_again(app, clock):  # noqa: F811
    node = rendered.need_node()
    chrome = rendered.chrome()
    show = "dispatchEvent(new PageTransitionEvent('pageshow',{{persisted:{}}}))"
    html = 'document.documentElement.outerHTML'
    steps = [*set_up(clock),
             evaluate('kept', f"({show.format('false')},{SHOWN})"),
             evaluate('cleared', f"({show.format('true')},{html})"),
             {'do': 'wait', 'until': "location.pathname==='/manage/sign-in'&&document.readyState==='complete'"},
             evaluate('arrived', html)]
    with serving(app) as base:
        seen, = run(node, chrome, base, {'steps': steps})
    assert len(set(seen['kept'])) == 10
    for name in ('cleared', 'arrived'):
        assert not [code for code in seen['kept'] if code in seen[name]], name


@rendered.group
def test_a_recovery_code_signs_in_without_page_scripts(app, clock):  # noqa: F811
    node = rendered.need_node()
    chrome = rendered.chrome()
    _, codes = turn_on(clock)
    steps = [*password_step(), click('.bw-signin a', 'Use a recovery code'), fill('#code', codes[0]),
             click('.bw-signin button[type=submit]', 'Sign in'), evaluate('arrived', 'location.pathname'),
             goto('/manage/sign-in'), evaluate('path', 'location.pathname')]
    with serving(app) as base:
        seen, = run(node, chrome, base, {'steps': steps, 'javascript': False})
    assert not seen['arrived'].startswith('/login') and seen['path'] == '/manage/sign-in'
    assert signin.recovery_codes_left() == 9


@rendered.group
def test_set_up_without_page_scripts(app, clock):  # noqa: F811
    node = rendered.need_node()
    chrome = rendered.chrome()
    visible = 'e=>e.checkVisibility({checkVisibilityCSS:true})&&e.getBoundingClientRect().height>0'
    steps = [*set_up(clock),
             evaluate('codes', f"[...document.querySelectorAll('.bw-signin-codes code')].filter({visible}).length"),
             evaluate('copy', f"[...document.querySelectorAll('[data-copy-codes]')].map({visible})")]
    with serving(app) as base:
        seen, = run(node, chrome, base, {'steps': steps, 'javascript': False})
    assert seen == {'codes': 10, 'copy': [False]}
    assert signin.second_factor_on()
