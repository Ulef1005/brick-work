"""#2060: scripts/translations.py, the checks of the message catalogues (ADR 0069). Invented files in tmp_path, no network."""
import os
from pathlib import Path
import sys

import pytest

from brickwork.core import language
from scripts import translations

ROOT = Path(__file__).resolve().parents[1]

WORDS = '''from brickwork.core.language import N_, _, ngettext

# Translators: the title of the box
TITLE = N_('Storage box')


def show(count):
    return _('Saved'), _('Hello %(name)s', name='Alex'), ngettext('%(num)s set', '%(num)s sets', count), _(TITLE)
'''
PAGE = "<h1>{{ _('Your sets') }}</h1>\n<p>{{ ngettext('%(num)s part', '%(num)s parts', n) }}</p>\n"
GERMAN = {
    'Storage box': 'Lagerbox', 'Saved': 'Gespeichert', 'Hello %(name)s': 'Hallo %(name)s', 'Your sets': 'Deine Sets',
    '%(num)s set': ('Ein Satz', '%(num)s Sätze'), '%(num)s part': ('%(num)s Teil', '%(num)s Teile'),
}


def plant(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


# ---------- sentences that are never extracted: no Babel ----------

def test_a_sentence_built_in_the_call_is_found(tmp_path):
    plant(tmp_path, 'brickwork/web/bad.py', '''from ..core.language import N_, _, gettext as tr, ngettext
from brickwork.core import language

def f(name, key):
    _(f'Hello {name}')
    tr('Hello ' + name)
    language._('Hello %s' % name)
    language.gettext('Hello {}'.format(name))
    N_(name)
    ngettext('one', key, 2)
''')
    findings = translations.source_findings(tmp_path)
    assert len(findings) == 6
    assert all(finding.startswith('brickwork/web/bad.py: ') for finding in findings)


@pytest.mark.parametrize('module', ['brickwork.core.language', 'brickwork.core', 'brickwork'])
def test_a_call_by_the_full_name_of_the_module_is_found(tmp_path, module):
    plant(tmp_path, 'brickwork/web/bad.py', f"import {module}\n\ndef f(name):\n    brickwork.core.language._(f'Hello {{name}}')\n")
    [finding] = translations.source_findings(tmp_path)
    assert finding.startswith('brickwork/web/bad.py: line 4: _()')


def test_another_object_called_brickwork_is_not_reported(tmp_path):
    plant(tmp_path, 'brickwork/web/good.py', "def f(brickwork, name):\n    brickwork.core.language._(f'Hello {name}')\n")
    assert translations.source_findings(tmp_path) == []


def test_names_and_other_functions_do_not_disturb(tmp_path):
    plant(tmp_path, 'brickwork/web/good.py', '''from ..core.language import _, gettext, ngettext

def f(row, table, name):
    _(name)
    _(row.label)
    gettext(table['a'])
    _(row.get('a'))
    ngettext('one', 'many', len(table))
''')
    plant(tmp_path, 'brickwork/other.py', '''def gettext(value):
    return value

def f(name):
    for _ in range(3):
        gettext('a' + name)
    _ = lambda value: value
    _(f'{name}')
''')
    assert translations.source_findings(tmp_path) == []


def test_templates_are_checked_through_their_syntax_tree(tmp_path):
    plant(tmp_path, 'templates/bad.html', "{{ _('a' ~ b) }}\n{{ _('a' + b) }}\n{{ gettext('%s' % b) }}\n"
                                          "{{ ngettext(one, 'many', 2) }}\n{% trans %}Saved{% endtrans %}\n")
    findings = translations.source_findings(tmp_path)
    assert len(findings) == 5
    assert any('trans' in finding for finding in findings)
    plant(tmp_path, 'templates/bad.html', "{{ _(label) }} {{ _(row.label) }} {{ _('Hello %(n)s', n=a ~ b) }} {% raw %}{% trans %}{% endraw %}\n")
    assert translations.source_findings(tmp_path) == []


def test_the_repo_has_no_such_sentence():
    assert translations.source_findings(ROOT) == []


def test_without_babel_the_script_says_so(tmp_path, monkeypatch, capsys):
    plant(tmp_path, 'brickwork/words.py', "from brickwork.core.language import _\n_(f'{1}')\n")
    monkeypatch.setitem(sys.modules, 'babel', None)
    for command in (['check'], ['extract'], ['update', 'de'], ['compile', 'de']):
        assert translations.main(command, root=tmp_path) == 2
        shown = capsys.readouterr()
        assert 'Babel is not installed' in shown.err
        if command == ['check']:
            assert 'brickwork/words.py' in shown.out


# ---------- with Babel ----------

@pytest.fixture
def app_root(tmp_path, monkeypatch):
    """A planted little app: one template and one Python file."""
    pytest.importorskip('babel', reason='Babel is not installed: pip install -r requirements-dev.txt (scripts/translations.py, ADR 0069)')
    monkeypatch.setattr(language, 'LANGUAGES', ('en',))
    monkeypatch.setattr(language, '_catalogues', {})
    plant(tmp_path, 'brickwork/words.py', WORDS)
    plant(tmp_path, 'templates/page.html', PAGE)
    return tmp_path


def translate(root, changes):
    path = translations.po_path(root, 'de')
    catalogue = translations.load(path.read_bytes(), 'de')
    for message, string in changes.items():
        catalogue[message].string = string
    path.write_bytes(translations.dump(catalogue))


def finished(root):
    translations.update('de', root)
    translate(root, GERMAN)
    translations.compile_catalogues('de', root)
    return root


def test_from_the_sources_to_the_page(app_root, monkeypatch):
    template = app_root / 'messages.pot'
    assert translations.main(['extract', str(template)], root=app_root) == 0
    text = template.read_text(encoding='utf-8')
    assert '#. Translators: the title of the box' in text
    assert '#: brickwork/words.py\n' in text and '#: templates/page.html\n' in text
    assert all(f'"{message}"' in text for message in GERMAN)
    finished(app_root)
    assert translations.check(app_root) == []
    monkeypatch.setattr(language, 'FOLDER', translations.translations_folder(app_root))
    with language.using('de'):
        assert language.gettext('Saved') == 'Gespeichert'
        assert language.gettext('Hello %(name)s', name='Alex') == 'Hallo Alex'
        assert [language.ngettext('%(num)s set', '%(num)s sets', n) for n in (0, 1, 2)] == ['0 Sätze', 'Ein Satz', '2 Sätze']
        assert language.ngettext('%(num)s part', '%(num)s parts', 1) == '1 Teil'


def test_an_untranslated_message_reads_english(app_root, monkeypatch):
    translations.update('de', app_root)
    translations.compile_catalogues(None, app_root)
    monkeypatch.setattr(language, 'FOLDER', translations.translations_folder(app_root))
    with language.using('de'):
        assert language.gettext('Saved') == 'Saved'
        assert language.ngettext('%(num)s set', '%(num)s sets', 2) == '2 sets'


def test_update_and_compile_write_the_same_bytes_again(app_root):
    finished(app_root)
    po = translations.po_path(app_root, 'de')
    po.write_bytes(po.read_bytes().replace(b'msgid "Saved"', b'# ask Alex\nmsgid "Saved"'))
    translations.update('de', app_root)
    first = po.read_bytes()
    assert b'# ask Alex' in first and 'Lagerbox'.encode() in first
    translations.update('de', app_root)
    assert po.read_bytes() == first
    translations.compile_catalogues('de', app_root)
    mo = po.with_suffix('.mo').read_bytes()
    translations.compile_catalogues('de', app_root)
    assert po.with_suffix('.mo').read_bytes() == mo


@pytest.mark.parametrize('dies_at', ['write', 'replace'])
@pytest.mark.parametrize('command', ['update', 'compile'])
def test_a_write_that_dies_leaves_the_old_file(app_root, monkeypatch, command, dies_at):
    finished(app_root)
    po = translations.po_path(app_root, 'de')
    plant(app_root, 'brickwork/words.py', WORDS.replace("_('Saved')", "_('Saved'), _('All saved')"))    # update has other bytes to write
    translate(app_root, {'Saved': 'Gesichert'})                                                        # and so has compile
    target = po if command == 'update' else po.with_suffix('.mo')
    old = target.read_bytes()
    real = Path.write_bytes

    def half(path, data):
        real(path, data[:len(data) // 2])
        raise OSError('the disk is full')

    def refuse(source, goal):
        raise OSError('no rename')

    if dies_at == 'write':
        monkeypatch.setattr(Path, 'write_bytes', half)
    else:
        monkeypatch.setattr(os, 'replace', refuse)
    with pytest.raises(OSError):
        if command == 'update':
            translations.update('de', app_root)
        else:
            translations.compile_catalogues('de', app_root)
    assert target.read_bytes() == old
    assert sorted(entry.name for entry in po.parent.iterdir()) == ['messages.mo', 'messages.po']


def test_a_written_file_has_the_mode_of_a_normal_file(app_root):
    mask = os.umask(0o022)
    try:
        finished(app_root)
        normal = app_root / 'normal'
        normal.write_bytes(b'')
    finally:
        os.umask(mask)
    po = translations.po_path(app_root, 'de')
    assert po.stat().st_mode == po.with_suffix('.mo').stat().st_mode == normal.stat().st_mode


def test_a_changed_sentence_fails_until_update(app_root):
    finished(app_root)
    plant(app_root, 'brickwork/words.py', WORDS.replace("_('Saved')", "_('All saved')"))
    findings = translations.check(app_root)
    assert any("'All saved'" in f and 'run update' in f for f in findings)
    assert any("'Saved'" in f and 'run update' in f for f in findings)
    translations.update('de', app_root)
    translations.compile_catalogues('de', app_root)
    assert translations.check(app_root) == []
    assert b'Gespeichert' not in translations.po_path(app_root, 'de').read_bytes()


def test_a_stale_or_missing_mo_is_found(app_root):
    finished(app_root)
    translate(app_root, {'Saved': 'Gesichert'})
    assert any('messages.mo' in f and 'run compile' in f for f in translations.check(app_root))
    translations.po_path(app_root, 'de').with_suffix('.mo').unlink()
    assert any('is missing' in f and 'run compile' in f for f in translations.check(app_root))


@pytest.mark.parametrize('message, string', [
    ('Hello %(name)s', 'Hallo'),
    ('Hello %(name)s', 'Hallo %(nom)s'),
    ('Hello %(name)s', 'Hallo %(name)d'),
    ('Hello %(name)s', 'Hallo %(name)s, 100 %'),
    ('%(num)s set', ('Ein Satz', '%(anzahl)s Sätze')),
    ('%(num)s set', ('Ein Satz', '100 % Sätze')),
])
def test_wrong_placeholders_are_found(app_root, message, string):
    finished(app_root)
    translate(app_root, {message: string})
    translations.compile_catalogues('de', app_root)
    findings = translations.check(app_root)
    assert findings and all(repr(message) in finding and 'messages.po' in finding for finding in findings)


def test_a_plural_form_may_leave_out_the_number(app_root):
    finished(app_root)
    translate(app_root, {'%(num)s set': ('Ein Satz', 'Viele Sätze')})
    translations.compile_catalogues('de', app_root)
    assert translations.check(app_root) == []


def test_only_an_offered_language_must_be_complete(app_root, monkeypatch, capsys):
    finished(app_root)
    translate(app_root, {'Saved': ''})
    translations.compile_catalogues('de', app_root)
    assert translations.check(app_root) == []
    assert 'de: 1 messages are missing' in capsys.readouterr().out
    monkeypatch.setattr(language, 'LANGUAGES', ('en', 'de'))
    findings = translations.check(app_root)
    assert len(findings) == 1 and "'Saved'" in findings[0]
    monkeypatch.setattr(language, 'LANGUAGES', ('en', 'de', 'fr'))
    assert any('fr/LC_MESSAGES/messages.po: is missing' in f for f in translations.check(app_root))


def test_a_folder_without_a_catalogue_is_found(app_root):
    (translations.translations_folder(app_root) / 'fr').mkdir(parents=True)
    findings = translations.check(app_root)
    assert len(findings) == 1 and 'brickwork/translations/fr' in findings[0]


def test_a_template_that_does_not_parse_stops(app_root, capsys):
    plant(app_root, 'templates/broken.html', '{% if %}')
    assert translations.main(['extract'], root=app_root) == 1
    assert 'templates/broken.html' in capsys.readouterr().err
    assert any('templates/broken.html' in f for f in translations.check(app_root))


@pytest.mark.parametrize('code', ['en', 'zz', 'de_DE', '../x'])
def test_other_codes_are_refused(app_root, code):
    assert translations.main(['update', code], root=app_root) == 1
    assert not translations.translations_folder(app_root).exists()


def test_the_repo_is_clean():
    pytest.importorskip('babel', reason='Babel is not installed: pip install -r requirements-dev.txt (scripts/translations.py, ADR 0069)')
    assert translations.check(ROOT) == []
