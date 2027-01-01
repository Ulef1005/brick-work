"""The message catalogues of the translations (ADR 0069).

    python3 scripts/translations.py extract [FILE]      write the template catalogue (not committed)
    python3 scripts/translations.py update LANGUAGE     create or refresh brickwork/translations/LANGUAGE/LC_MESSAGES/messages.po
    python3 scripts/translations.py compile [LANGUAGE]  write messages.mo beside each messages.po
    python3 scripts/translations.py check               list what is wrong; exit code 1 when there is a finding

Babel is a developer's tool (requirements-dev.txt): it is imported inside the functions that need it, and without it the script ends with exit code 2.
"""
import argparse
import ast
import datetime as dt
import importlib
import io
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent

if __name__ == '__main__':    # only a run, never an import by a test, may start the process again
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import venv_python
    venv_python.ensure()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jinja2 import Environment, nodes  # noqa: E402

from brickwork.core import language  # noqa: E402

FUNCTIONS = ('gettext', '_', 'N_', 'ngettext')
KEYWORDS = {'_': None, 'gettext': None, 'N_': None, 'ngettext': (1, 2)}
COMMENT_TAGS = ('Translators:',)
# A date of "now" would change the files at every run.
DATE = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
_PLACEHOLDER = re.compile(r'%%|%\((?P<key>[^)]*)\)[-#0 +]*(?:\*|\d+)?(?:\.\d+)?(?P<kind>[diouxXeEfFgGcrsa])|%')


class NoBabel(Exception):
    """Babel is needed and is not installed."""

    findings = ()


class Refused(Exception):
    """A request the script does not carry out."""


class ExtractionError(Exception):
    """A source file that cannot be read for its messages."""


def _babel():
    try:
        importlib.import_module('babel')
    except ImportError:
        raise NoBabel('Babel is not installed: pip install -r requirements-dev.txt (scripts/translations.py, ADR 0069)') from None


def translations_folder(root=ROOT):
    return Path(root) / 'brickwork' / 'translations'


def po_path(root, code):
    return translations_folder(root) / code / 'LC_MESSAGES' / 'messages.po'


def catalogue_languages(root=ROOT):
    """The languages that have a messages.po."""
    folder = translations_folder(root)
    if not folder.is_dir():
        return []
    return sorted(entry.name for entry in folder.iterdir() if po_path(root, entry.name).is_file())


def _sources(root):
    """(path, name relative to the root, True for a template), in a stable order."""
    root = Path(root)
    found = []
    for folder, pattern, template in (('brickwork', '*.py', False), ('templates', '*.html', True)):
        found += [(path, path.relative_to(root).as_posix(), template) for path in (root / folder).rglob(pattern) if path.is_file()]
    return sorted(found, key=lambda item: item[1])


# ---------- sentences that are never extracted: no Babel ----------

def _imported_names(tree, name):
    """({local name: function}, {local names of the module}) of what a file takes from brickwork.core.language."""
    package = name[:-len('.py')].split('/')
    functions, modules = {}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = package[:-node.level] if node.level else []
            module = '.'.join(base + ([node.module] if node.module else []))
            for alias in node.names:
                local = alias.asname or alias.name
                if module == 'brickwork.core.language' and alias.name in FUNCTIONS:
                    functions[local] = alias.name
                elif module == 'brickwork.core' and alias.name == 'language':
                    modules.add(local)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == 'brickwork.core.language' and alias.asname:
                    modules.add(alias.asname)
                elif alias.name in ('brickwork', 'brickwork.core', 'brickwork.core.language') and not alias.asname:
                    # Each binds `brickwork`, and the full name works as soon as anything imported the module.
                    modules.add('brickwork.core.language')
    return functions, modules


def _dotted(node):
    """'a.b.c' for a chain of names, else None: a module is also called by its full name."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return '.'.join([node.id, *reversed(parts)]) if isinstance(node, ast.Name) else None


def _python_built(node):
    """True for a sentence that is put together in the call."""
    if isinstance(node, (ast.JoinedStr, ast.BinOp)):
        return True
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'format'


def _template_built(node):
    if isinstance(node, (nodes.Concat, nodes.Add, nodes.Mod)):
        return True
    return isinstance(node, nodes.Call) and isinstance(node.node, nodes.Getattr) and node.node.attr == 'format'


def _refusal(name, line, function):
    return (f'{name}: line {line}: {function}() gets a sentence that is never extracted; write the whole sentence as one string '
            'with named placeholders like %(name)s')


def _python_findings(path, name):
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except (SyntaxError, ValueError) as error:
        return [f'{name}: does not parse: {error}']
    functions, modules = _imported_names(tree, name)
    findings = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        called, function = node.func, None
        if isinstance(called, ast.Name):
            function = functions.get(called.id)
        elif isinstance(called, ast.Attribute) and _dotted(called.value) in modules:
            function = called.attr if called.attr in FUNCTIONS else None
        if not function:
            continue
        for argument in node.args[:2 if function == 'ngettext' else 1]:
            plain = isinstance(argument, ast.Constant) and isinstance(argument.value, str)
            if _python_built(argument) or (function in ('N_', 'ngettext') and not plain):
                findings.append(_refusal(name, node.lineno, function))
                break
    return findings


def _template_findings(path, name):
    environment = Environment(extensions=['jinja2.ext.i18n'])
    try:
        source = path.read_text(encoding='utf-8')
        findings, opened = [], False
        for line, kind, value in environment.lex(source):
            if opened and kind != 'whitespace':
                if value == 'trans':
                    findings.append(f'{name}: line {line}: {{% trans %}} is not used, write {{{{ _(\'…\') }}}} (ADR 0069)')
                opened = False
            if kind == 'block_begin':
                opened = True
        tree = environment.parse(source)
    except Exception as error:    # a broken template must be a finding, not a traceback
        return [f'{name}: does not parse: {error}']
    for node in tree.find_all(nodes.Call):
        if not (isinstance(node.node, nodes.Name) and node.node.name in FUNCTIONS):
            continue
        function = node.node.name
        for argument in node.args[:2 if function == 'ngettext' else 1]:
            plain = isinstance(argument, nodes.Const) and isinstance(argument.value, str)
            if _template_built(argument) or (function in ('N_', 'ngettext') and not plain):
                findings.append(_refusal(name, node.lineno, function))
                break
    return findings


def source_findings(root=ROOT):
    """Calls whose sentence the extraction cannot see, so it would stay English without anybody noticing."""
    findings = []
    for path, name, template in _sources(root):
        findings += (_template_findings if template else _python_findings)(path, name)
    return findings


# ---------- catalogues ----------

def _new_catalogue(code=None):
    from babel.messages.catalog import Catalog
    return Catalog(locale=code, project='Brick Work', version='1', creation_date=DATE, revision_date=DATE, fuzzy=False,
                   last_translator='Brick Work', language_team='Brick Work', header_comment='# Messages of Brick Work (ADR 0069).')


def template_catalogue(root=ROOT):
    """Every message of the sources. No line numbers: they would change the files with every edit."""
    _babel()
    from babel.messages.extract import extract
    catalogue = _new_catalogue()
    for path, name, template in _sources(root):
        method, options = ('jinja2.ext:babel_extract', {'silent': 'false'}) if template else ('python', {})
        try:
            with open(path, 'rb') as file:
                found = list(extract(method, file, keywords=KEYWORDS, comment_tags=COMMENT_TAGS, options=options))
        except Exception as error:    # every parser raises its own kind
            raise ExtractionError(f'{name}: cannot be extracted: {error}') from error
        for _line, message, comments, context in found:
            first = message[0] if isinstance(message, (list, tuple)) else message
            if first:
                catalogue.add(message, locations=[(name, 0)], auto_comments=comments, context=context)
    return catalogue


def load(data, code):
    _babel()
    from babel.messages.pofile import read_po
    return read_po(io.BytesIO(data), locale=code, abort_invalid=True)


def dump(catalogue):
    _babel()
    from babel.messages.pofile import write_po
    buffer = io.BytesIO()
    write_po(buffer, catalogue, include_lineno=False, ignore_obsolete=True)
    return buffer.getvalue()


def _forms(message):
    return list(message.string) if isinstance(message.string, (list, tuple)) else [message.string]


def _untranslated(message):
    return not all(_forms(message))


def compiled(data, code):
    """The bytes of the .mo of a .po. Fuzzy and untranslated messages are left out, so they read English."""
    catalogue = load(data, code)
    from babel.messages.mofile import write_mo
    for message in [m for m in catalogue if m.id and _untranslated(m)]:
        catalogue.delete(message.id, message.context)
    buffer = io.BytesIO()
    write_mo(buffer, catalogue, use_fuzzy=False)
    return buffer.getvalue()


def _language_code(code):
    """The code, when it is a plain language code that may have a catalogue."""
    _babel()
    from babel import Locale
    if code == language.ENGLISH:
        raise Refused('English reads no catalogue: the English sentence is the key (ADR 0069).')
    if not re.fullmatch('[a-z]{2,3}', code):
        raise Refused(f'{code!r} is not a plain language code like de or fr.')
    try:
        Locale.parse(code)
    except Exception:
        raise Refused(f'Babel does not know the language {code!r}.') from None
    return code


def _write_whole(path, data):
    """Write beside the file and rename over it, so a run that dies half way leaves the old file and never a part of the new one.

    A normal open, not mkstemp: its mode 0600 would go into the Docker image. The dot keeps a leftover of a killed run out of git.
    """
    temporary = path.with_name(f'.{path.name}.tmp')
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def update(code, root=ROOT):
    """Create or refresh a .po. Translations and translator comments stay; nothing is guessed and what is gone is dropped."""
    _language_code(code)
    template = template_catalogue(root)
    path = po_path(root, code)
    old = load(path.read_bytes(), code) if path.is_file() else None
    catalogue = _new_catalogue(code)
    for message in template:
        if not message.id:
            continue
        before = old.get(message.id, message.context) if old is not None else None
        same = before is not None and _key(before) == _key(message)
        flags = set(message.flags) | ({'fuzzy'} if same and before.fuzzy else set())
        catalogue.add(message.id, string=before.string if same else None, locations=message.locations, flags=flags,
                      auto_comments=message.auto_comments, user_comments=before.user_comments if before is not None else (),
                      context=message.context)
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_whole(path, dump(catalogue))
    return path


def compile_catalogues(code=None, root=ROOT):
    _babel()
    if code is not None:
        _language_code(code)
        if not po_path(root, code).is_file():
            raise Refused(f'There is no catalogue for {code}: run update {code}.')
    written = []
    for one in [code] if code else catalogue_languages(root):
        po = po_path(root, one)
        mo = po.with_suffix('.mo')
        _write_whole(mo, compiled(po.read_bytes(), one))
        written.append(mo)
    return written


# ---------- check ----------

def _placeholders(text):
    """({(name, type letter)}, True when a % stands alone)."""
    found, stray = set(), False
    for match in _PLACEHOLDER.finditer(text):
        if match['kind']:
            found.add((match['key'], match['kind']))
        elif match[0] == '%':
            stray = True
    return found, stray


def _placeholder_findings(name, message):
    plural = isinstance(message.id, (list, tuple))
    english = message.id if plural else (message.id,)
    expected = set().union(*(_placeholders(text)[0] for text in english))
    filled = plural or bool(expected) or '%%' in message.id
    optional = {item for item in expected if plural and item == ('num', 's')}
    shown = ', '.join(f'%({key}){kind}' for key, kind in sorted(expected)) or 'none'
    findings = []
    for form in _forms(message):
        if not form:
            continue
        found, stray = _placeholders(form)
        if not (expected - optional <= found <= expected):
            findings.append(f'{name}: {english[0]!r}: the translation {form!r} has other placeholders than the English sentence ({shown})')
        if filled and stray:
            findings.append(f'{name}: {english[0]!r}: the translation {form!r} has a single %, write %% in a sentence that is filled')
    return findings


def _babel_findings(name, message, catalogue):
    checked = message.clone()
    if isinstance(checked.id, (list, tuple)):
        checked.id = (checked.id[1], checked.id[1])    # a form may name the number although the English singular does not
    first = message.id[0] if isinstance(message.id, (list, tuple)) else message.id
    return [f'{name}: {first!r}: {error}' for error in checked.check(catalogue)]


def _key(message):
    return (tuple(message.id) if isinstance(message.id, (list, tuple)) else message.id, message.context or '')


def _catalogue_findings(root, code, template, offered):
    path = po_path(root, code)
    name = path.relative_to(root).as_posix()
    data = path.read_bytes()
    try:
        catalogue = load(data, code)
        binary = compiled(data, code)
    except Exception as error:    # a broken file must be a finding, not a traceback
        return [f'{name}: cannot be read: {error}']
    findings = []
    have = {_key(m): m for m in catalogue if m.id}
    want = {_key(m): m for m in template if m.id}
    findings += [f'{name}: the message {key[0]!r} is not in the file: run update {code}' for key in want if key not in have]
    findings += [f'{name}: the message {key[0]!r} is not in the sources any more: run update {code}' for key in have if key not in want]
    mo = path.with_suffix('.mo')
    mo_name = mo.relative_to(root).as_posix()
    if not mo.is_file():
        findings.append(f'{mo_name}: is missing: run compile {code}')
    elif mo.read_bytes() != binary:
        findings.append(f'{mo_name}: is not what {name} compiles to: run compile {code}')
    missing = []
    for message in have.values():
        if not message.fuzzy:
            findings += _placeholder_findings(name, message)
            findings += _babel_findings(name, message, catalogue)
        if message.fuzzy or _untranslated(message):
            missing.append(_key(message)[0])
    if code in offered:
        findings += [f'{name}: the message {key!r} is untranslated or fuzzy, but {code} is offered' for key in missing]
    elif missing:
        print(f'{code}: {len(missing)} messages are missing (the language is not offered yet)')
    return findings


def check(root=ROOT):
    """The findings of all catalogues and sources. Without Babel it raises NoBabel, which carries the findings of the sources."""
    findings = source_findings(root)
    try:
        template = template_catalogue(root)
    except NoBabel as error:
        error.findings = findings
        raise
    except ExtractionError as error:
        return findings + [str(error)]
    offered = [code for code in language.LANGUAGES if code != language.ENGLISH]
    folder = translations_folder(root)
    present = catalogue_languages(root)
    if folder.is_dir():
        for entry in sorted(folder.iterdir()):
            if entry.is_dir() and not entry.name.startswith(('.', '__')) and entry.name not in present:
                findings.append(f'{entry.relative_to(root).as_posix()}: the folder holds no LC_MESSAGES/messages.po')
    for code in offered:
        if code not in present:
            findings.append(f'{po_path(root, code).relative_to(root).as_posix()}: is missing, but {code} is offered: run update {code}')
    for code in present:
        findings += _catalogue_findings(root, code, template, offered)
    return findings


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description='The message catalogues of the translations (ADR 0069).')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('extract').add_argument('file', nargs='?')
    commands.add_parser('update').add_argument('language')
    commands.add_parser('compile').add_argument('language', nargs='?')
    commands.add_parser('check')
    args = parser.parse_args(argv)
    try:
        if args.command == 'extract':
            data = dump(template_catalogue(root))
            if args.file:
                Path(args.file).write_bytes(data)
            else:
                sys.stdout.write(data.decode('utf-8'))
        elif args.command == 'update':
            print(update(args.language, root))
        elif args.command == 'compile':
            for path in compile_catalogues(args.language, root):
                print(path)
        else:
            findings = check(root)
            for finding in findings:
                print(finding)
            if findings:
                return 1
    except NoBabel as error:
        for finding in error.findings:
            print(finding)
        print(error, file=sys.stderr)
        return 2
    except (Refused, ExtractionError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
