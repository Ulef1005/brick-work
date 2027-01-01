"""#2060: the language of a page request, the translation functions and where English stays (ADR 0069). Invented data, no network."""
import ast
from concurrent.futures import ThreadPoolExecutor
import gettext
import logging
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import threading
import time

from jinja2 import TemplateSyntaxError
from markupsafe import Markup
import pytest

from brickwork.core import language
from brickwork.web import admin_ops, cli
from tests.app4 import app4, client, coll, pair, world  # noqa: F401 (fixtures)
from tests.jinja_env import environment
from tests.marked_language import offer_marked
from tests.web_fixtures import logged_in

ROOT = Path(__file__).resolve().parents[1]
OFFERED = ('en', 'de', 'fr')
XX = {'Accept-Language': 'xx'}


@pytest.mark.parametrize('setting, header, offered, chosen', [
    ('fr', 'de', OFFERED, 'fr'),
    ('it', 'de', OFFERED, 'de'),
    (None, 'fr;q=0.5, de;q=0.9', OFFERED, 'de'),
    (None, 'de;q=0.5, fr;q=0.5', OFFERED, 'de'),
    (None, 'de-AT', OFFERED, 'de'),
    (None, 'DE-at', OFFERED, 'de'),
    (None, '*', OFFERED, 'en'),
    (None, '*, fr;q=0.1', OFFERED, 'fr'),
    (None, 'de;q=0', OFFERED, 'en'),
    (None, None, OFFERED, 'en'),
    (None, '', OFFERED, 'en'),
    (None, 'de;q=2, fr;q=-1', OFFERED, 'en'),
    (None, ';q=0.9, fr', OFFERED, 'fr'),
    (None, 'it', ('de', 'fr'), 'de'),
    (None, 'de', (), 'en'),
])
def test_resolve(setting, header, offered, chosen):
    assert language.resolve(setting, header, offered) == chosen


BROKEN = [';;;,,,', 'de;q=', 'de;q=nan', 'de;q=inf', 'xx;q=١', '\x00', ',' * 100000, 'de-' * 100000, 'a' * 1000000]


@pytest.mark.parametrize('header', BROKEN, ids=range(len(BROKEN)))
def test_a_broken_header_does_not_raise(header):
    assert language.resolve(None, header, ('en', 'xx', 'de')) in ('en', 'de')


def test_broken_headers_take_no_time():
    started = time.perf_counter()
    for header in BROKEN:
        language.resolve(None, header, ('en', 'xx', 'de'))
    assert time.perf_counter() - started < 0.5


def test_english_is_the_default_and_reads_no_catalogue(monkeypatch):
    def refuse(_):
        raise AssertionError('English read a catalogue')

    monkeypatch.setattr(language, 'catalogue', refuse)
    assert language.current() == 'en'
    assert language.gettext('Saved') == language._('Saved') == language.N_('Saved') == 'Saved'
    assert language.gettext('Hello %(name)s', name='Alex') == 'Hello Alex'
    assert [language.ngettext('%(num)s set', '%(num)s sets', n) for n in (0, 1, 2)] == ['0 sets', '1 set', '2 sets']
    assert language.ngettext('%(num)s part', '%(num)s parts', 1200, num='1,200') == '1,200 parts'
    assert language.ngettext('One set', 'Many sets', 1) == 'One set'
    assert language.ngettext('%(num)s %% done', '%(num)s %% done', 5) == '5 % done'
    assert language.gettext('100 %') == '100 %'
    assert language.gettext('') == '' and language.ngettext('', '', 2) == ''


def test_the_empty_message_is_not_the_catalogue_header(monkeypatch):
    offer_marked(monkeypatch)
    with language.using('xx'):
        assert language.gettext('') == ''
        assert language.gettext('Saved') == '⟦Saved⟧'
        assert language.ngettext('%(num)s set', '%(num)s sets', 2) == '⟦2 sets⟧'


def write_mo(path, messages):
    """A minimal .mo file: the seven words of the head, the two tables of (length, offset), then the texts."""
    keys = sorted(messages)
    ids, texts = [key.encode() for key in keys], [messages[key].encode() for key in keys]
    count = len(keys)
    offset = 28 + 16 * count
    tables, data = [], b''
    for text in ids + texts:
        tables += [len(text), offset + len(data)]
        data += text + b'\0'
    head = struct.pack('<7I', 0x950412de, 0, count, 28, 28 + 8 * count, 0, offset)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(head + struct.pack(f'<{len(tables)}I', *tables) + data)


def test_a_mo_file_is_read_and_brings_its_own_plural_rule(tmp_path, monkeypatch):
    write_mo(tmp_path / 'yy' / 'LC_MESSAGES' / 'messages.mo', {
        '': 'Content-Type: text/plain; charset=UTF-8\nPlural-Forms: nplurals=2; plural=(n > 1);\n',
        'Saved': 'Gespeichert',
        '%(num)s set\x00%(num)s sets': '%(num)s Satz\x00%(num)s Saetze',
    })
    monkeypatch.setattr(language, 'FOLDER', tmp_path)
    monkeypatch.setattr(language, '_catalogues', {})
    with language.using('yy'):
        assert language.gettext('Saved') == 'Gespeichert'
        assert language.gettext('Not there') == 'Not there'
        assert [language.ngettext('%(num)s set', '%(num)s sets', n) for n in (0, 1, 2)] == ['0 Satz', '1 Satz', '2 Saetze']
    assert list(language._catalogues) == ['yy']


def test_a_missing_catalogue_is_english_and_logged_once(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(language, 'FOLDER', tmp_path)
    monkeypatch.setattr(language, '_catalogues', {})
    with caplog.at_level(logging.WARNING), language.using('yy'):
        assert language.gettext('Saved') == 'Saved'
        assert language.ngettext('%(num)s set', '%(num)s sets', 2) == '2 sets'
    assert len([r for r in caplog.records if r.name == language.__name__]) == 1


def truncated_mo(path):
    write_mo(path, {'Saved': 'Gespeichert'})
    path.write_bytes(path.read_bytes()[:-5])    # the end of the last text is gone


DAMAGE = {
    'empty': lambda path: path.write_bytes(b''),
    'truncated': truncated_mo,
    'random': lambda path: path.write_bytes(random.Random(0).randbytes(200)),
}


@pytest.mark.parametrize('damage', DAMAGE)
def test_a_damaged_catalogue_is_english_logged_once_and_read_once(tmp_path, monkeypatch, caplog, damage):
    path = tmp_path / 'yy' / 'LC_MESSAGES' / 'messages.mo'
    path.parent.mkdir(parents=True)
    DAMAGE[damage](path)
    opened = []

    def counting(file, mode):
        opened.append(file)
        return open(file, mode)

    monkeypatch.setattr(language, 'FOLDER', tmp_path)
    monkeypatch.setattr(language, '_catalogues', {})
    monkeypatch.setattr(language, 'open', counting, raising=False)
    with caplog.at_level(logging.WARNING), language.using('yy'):
        assert language.gettext('Saved') == 'Saved'
        assert language.gettext('Saved') == 'Saved'
        assert language.ngettext('%(num)s set', '%(num)s sets', 2) == '2 sets'
    [record] = [r for r in caplog.records if r.name == language.__name__]
    assert record.levelno == logging.WARNING and str(path) in record.getMessage()
    assert opened == [path]


class Hostile(gettext.NullTranslations):
    """A translation that carries HTML."""

    def gettext(self, message):
        return '<b>x</b> & y' if message == 'Saved' else message

    def ngettext(self, singular, plural, n):
        return '<b>x</b> & y'


ESCAPED = '&lt;b&gt;x&lt;/b&gt; &amp; y'


@pytest.mark.parametrize('expression', ["_('Saved')", "gettext('Saved')", "ngettext('%(num)s set', '%(num)s sets', 2)"])
def test_the_app_escapes_a_translation(app4, monkeypatch, expression):
    monkeypatch.setitem(language._catalogues, 'xx', Hostile())
    template = app4.jinja_env.from_string('<a title="{{ ' + expression + ' }}">{{ ' + expression + ' }}</a>')
    with language.using('xx'):
        assert template.render() == f'<a title="{ESCAPED}">{ESCAPED}</a>'


def test_values_are_escaped_and_markup_keeps_its_own(app4):
    template = app4.jinja_env.from_string("{{ _('Hello %(name)s', name=name) }}")
    assert template.render(name='<i>') == 'Hello &lt;i&gt;'
    mixed = language.gettext('<s> %(link)s & %(name)s', link=Markup('<a>go</a>'), name='<i>')
    assert isinstance(mixed, Markup) and mixed == '&lt;s&gt; <a>go</a> &amp; &lt;i&gt;'
    plain = language.gettext('<s> %(name)s', name='<i>')
    assert type(plain) is str and plain == '<s> <i>'
    assert type(language.ngettext('%(num)s set', '%(num)s sets', 2)) is str


@pytest.mark.parametrize('source', ['{% trans %}Saved{% endtrans %}', '{% trans count=2 %}set{% pluralize %}sets{% endtrans %}'])
def test_trans_blocks_are_refused(app4, source):
    for env in (app4.jinja_env, environment()):
        with pytest.raises(TemplateSyntaxError, match=r"Write \{\{ _\('…'\) \}\}.*ADR 0069"):
            env.from_string(source)


def test_the_shared_environment_renders_the_functions():
    assert environment().from_string("{{ _('Saved') }} · {{ ngettext('%(num)s set', '%(num)s sets', 1) }}").render() == 'Saved · 1 set'


@pytest.fixture
def probes(app4, monkeypatch):
    """Probe routes on the app, added before its first request, with `xx` offered. Returns what the routes saw."""
    offer_marked(monkeypatch, app4)
    seen = []
    barrier = threading.Barrier(2, timeout=10)

    def probe():
        return language.gettext('Saved')

    def boom():
        seen.append(language.current())
        raise RuntimeError('probe failed')

    def others():
        import gevent    # a run-time dependency: without it this test must fail
        thread_saw = []
        thread = threading.Thread(target=lambda: thread_saw.append(language.current()))
        thread.start()
        thread.join()
        with ThreadPoolExecutor(1) as pool:
            thread_saw.append(pool.submit(language.current).result())
        greenlet = gevent.spawn(language.current)
        greenlet.join()
        thread_saw.append(greenlet.value)
        seen.extend(thread_saw)
        return language.current()

    def meet():
        barrier.wait()                                  # both requests have set their language
        first = language.gettext('Saved')
        barrier.wait()
        return f'{first} {language.gettext("Saved")}'

    app4.add_url_rule('/language-probe', 'language_probe', probe, methods=['GET', 'POST'])
    app4.add_url_rule('/api/v2/language-probe', 'language_probe_api', probe)
    app4.add_url_rule('/language-boom', 'language_boom', boom)
    app4.add_url_rule('/language-others', 'language_others', others)
    app4.add_url_rule('/language-meet', 'language_meet', meet)
    return seen


def test_a_page_request_has_the_browsers_language_and_the_api_stays_english(app4, client, probes, monkeypatch):
    assert client.get('/language-probe', headers=XX).get_data(as_text=True) == '⟦Saved⟧'
    assert language.current() == 'en'
    assert client.get('/language-probe').get_data(as_text=True) == 'Saved'
    assert client.get('/api/v2/language-probe', headers=XX).get_data(as_text=True) == 'Saved'
    monkeypatch.setitem(app4.config, 'LANGUAGES', ('en',))
    assert client.get('/language-probe', headers=XX).get_data(as_text=True) == 'Saved'


def test_a_request_that_raised_leaves_english(client, probes):
    with pytest.raises(RuntimeError, match='probe failed'):
        client.get('/language-boom', headers=XX)
    assert probes == ['xx']
    assert language.current() == 'en'


def test_an_early_refusal_has_a_language_and_leaves_none_behind(client, probes, monkeypatch):
    calls = []
    real = language.set_current

    def record(value):
        calls.append(value)
        real(value)

    monkeypatch.setattr(language, 'set_current', record)
    response = client.post('/language-probe', data=b' ' * (4 * 1024 * 1024 + 1), content_type='application/json', headers=XX)
    assert response.status_code == 413
    assert calls == ['xx', 'en']
    assert language.current() == 'en'


def test_an_api_answer_is_the_same_in_every_language(app4, client, world, monkeypatch):
    offer_marked(monkeypatch, app4)

    def answer(path, headers):
        response = client.get(path, headers=headers)
        differs_by_nature = ('date', 'set-cookie', 'x-request-id')
        kept = sorted((name, value) for name, value in response.headers if name.lower() not in differs_by_nature)
        return response.status_code, kept, response.get_data()

    # The first GET of the API without an argument that answers, and answers the same twice.
    paths = sorted(rule.rule for rule in app4.url_map.iter_rules()
                   if rule.rule.startswith('/api/v2/') and 'GET' in rule.methods and not rule.arguments)
    for path in paths:
        client.get(path)                                # what only a first request does is done
        plain = answer(path, {})
        if plain[0] == 200 and answer(path, {}) == plain:
            break
    else:
        pytest.fail(f'no GET of /api/v2 answers 200 and the same twice: {paths}')
    assert answer(path, XX) == plain

    refused = answer('/api/v2/no-such-resource', {})
    assert refused[0] == 404
    assert answer('/api/v2/no-such-resource', XX) == refused


def test_other_threads_and_greenlets_read_english(client, probes):
    assert client.get('/language-others', headers=XX).get_data(as_text=True) == 'xx'
    assert probes and set(probes) == {'en'}


def test_two_requests_at_once_keep_their_own_language(app4, probes):
    browsers = [logged_in(app4), logged_in(app4)]
    with ThreadPoolExecutor(2) as pool:
        marked, english = [pool.submit(browser.get, '/language-meet', headers=headers) for browser, headers in zip(browsers, (XX, {}))]
        assert marked.result(timeout=30).get_data(as_text=True) == '⟦Saved⟧ ⟦Saved⟧'
        assert english.result(timeout=30).get_data(as_text=True) == 'Saved Saved'


def test_using_puts_the_old_language_back():
    with language.using('xx'):
        with language.using(language.ENGLISH):
            assert language.current() == 'en'
        assert language.current() == 'xx'
        with pytest.raises(ValueError):
            with language.using('yy'):
                raise ValueError('inside')
        assert language.current() == 'xx'
    assert language.current() == 'en'


def test_the_app_starts_without_babel(tmp_path):
    code = '''
from pathlib import Path
import sys

class Refuse:
    def find_spec(self, name, path=None, target=None):
        if name == 'babel' or name.startswith('babel.'):
            raise ModuleNotFoundError('babel is refused', name=name)

sys.meta_path.insert(0, Refuse())
import brickwork.app
from flask import Flask

app = Flask('without-babel', template_folder=str(Path.cwd() / 'templates'), static_folder=str(Path.cwd() / 'static'))
brickwork.app.setup_app(app)
app.config.update(TESTING=True, SECRET_KEY='synthetic-session')
response = app.test_client().get('/login', headers={'Accept-Language': 'de'})
assert response.status_code == 200, response.status_code
assert 'babel' not in sys.modules
'''
    env = {key: value for key, value in os.environ.items() if not key.startswith('BW_')}
    env.update(BW_EMBEDDED_WORKER='0', BW_AUTHENTICATION_PASSWORD='synthetic-password', BW_DB_PATH=str(tmp_path / 'brickwork.db'))
    done = subprocess.run([sys.executable, '-c', code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr


def test_no_module_of_the_app_imports_babel():
    found = []
    for path in (ROOT / 'brickwork').rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names = [node.module]
            else:
                continue
            found += [str(path.relative_to(ROOT)) for name in names if name.split('.')[0] == 'babel']
    assert not found


def test_the_command_line_reads_english(app4, monkeypatch, capsys):
    offer_marked(monkeypatch)
    for name in ('LANG', 'LC_ALL', 'LANGUAGE'):
        monkeypatch.setenv(name, 'xx')    # the shell's language must not count
    real = admin_ops.brickwork_check
    seen = []

    def record(**arguments):
        seen.append((language.current(), language.gettext('Saved')))
        return real(**arguments)

    monkeypatch.setattr(admin_ops, 'brickwork_check', record)
    assert cli.main(['check']) == 0
    assert seen == [('en', 'Saved')]
    assert 'integrity_check:' in capsys.readouterr().out
