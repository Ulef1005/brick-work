"""#1771: the words design/BRAND.md § 9 says are never used, looked for in the app's text and the user docs.

The list is read from the "Never" column of the table, so a new row there is enough. A phrase counts as whole words, in any case, also with a plural
"s". Read are the templates (text, spoken and shown attributes, strings in expressions), the strings of the scripts and of the Python the app shows,
and docs/{tutorials,how-to,concepts,reference}. Left out, as § 9 says: names in code, the API and the command line.
"""
import ast
from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCS = ('tutorials', 'how-to', 'concepts', 'reference')
SHOWN = re.compile(r'''\b(?:aria-label|aria-description|title|alt|placeholder|label|content|data-[\w-]*(?:label|text|title|message|confirm|empty|hint))\s*=\s*("[^"]*"|'[^']*')''', re.I)
PLAIN = re.compile(r'''[^/'"`]+''')
JINJA = re.compile(r'\{\{.*?\}\}|\{%.*?%\}', re.S)
QUOTED = re.compile(r"""'((?:\\.|[^'\\\n])*)'|"((?:\\.|[^"\\\n])*)\"""")
# § 9 names "part-out value" and "parted-out value" as never used; the value's name is "value of its parts" (#1818).
ALLOWED = re.compile(r'Lost Parts?')


def never_words():
    """{phrase: the term to use} from the table under § 9."""
    text = (ROOT / 'design' / 'BRAND.md').read_text(encoding='utf-8')
    table = text.split('| Term | Meaning | Never |', 1)[1].split('\n\n', 1)[0]
    found = {}
    for row in table.splitlines()[2:]:
        term, _, never = [cell.strip() for cell in row.strip().strip('|').split('|')]
        for phrase in re.findall(r'"([^"]+)"', never):
            found[phrase] = term
    return found


def pattern(phrases):
    words = '|'.join(r'[\s -]+'.join(map(re.escape, re.split(r'[\s-]+', p))) for p in sorted(phrases, key=len, reverse=True))
    return re.compile(rf'(?<![\w-])(?:{words})s?(?![\w-])', re.I)


def blank(text):
    """The same length and lines, no words: line numbers stay right."""
    return re.sub(r'[^\n]', ' ', text)


def script_strings(text):
    """(offset, string) of a script, comments skipped. A template literal is one string with its expressions in it."""
    i, n, last = 0, len(text), ''
    while i < n:
        c = text[i]
        if text.startswith('//', i):
            i = (text.find('\n', i) + 1 or n + 1) - 1
        elif text.startswith('/*', i):
            i = text.find('*/', i) + 2 if '*/' in text[i:] else n
        elif c in '\'"`':
            end = i + 1
            while end < n and text[end] != c and (c == '`' or text[end] != '\n'):
                end += 2 if text[end] == '\\' else 1
            yield i + 1, text[i + 1:end]
            i, last = end + 1, c
        elif c == '/' and last in '(,=:[!&|?{};+\n>':                       # a regular expression, which may hold quotes
            end, group = i + 1, False
            while end < n and text[end] != '\n' and (group or text[end] != '/'):
                group = text[end] == '[' or group and text[end] != ']'
                end += 2 if text[end] == '\\' else 1
            i, last = end + 1, '/'
        else:
            end = PLAIN.match(text, i).end() if c != '/' else i + 1
            last = text[i:end].rstrip()[-1:] or last
            i = end


def template_text(text):
    text = re.sub(r'\{#.*?#\}', lambda m: blank(m[0]), text, flags=re.S)
    text = re.sub(r'<!--.*?-->|<style\b.*?</style>', lambda m: blank(m[0]), text, flags=re.S)
    for m in re.finditer(r'<script\b[^>]*>(.*?)</script>', text, re.S):
        yield from ((m.start(1) + at, s) for at, s in script_strings(m[1]))
    text = re.sub(r'<script\b.*?</script>', lambda m: blank(m[0]), text, flags=re.S)
    for m in JINJA.finditer(text):
        yield from ((m.start() + q.start() + 1, q[1] if q[1] is not None else q[2]) for q in QUOTED.finditer(m[0]))
    text = JINJA.sub(lambda m: blank(m[0]), text)
    yield from ((m.start(1) + 1, m[1][1:-1]) for m in SHOWN.finditer(text))
    yield 0, re.sub(r'<[^>]*>', lambda m: blank(m[0]), text)


def python_strings(text):
    """(offset, string), without docstrings and without the names in code: keys of a dict and what stands in x['...']."""
    tree = ast.parse(text)
    names = {id(key) for node in ast.walk(tree) for key in ((node.keys if isinstance(node, ast.Dict) else [node.slice] if isinstance(node, ast.Subscript) else []))}
    docs = {id(node.body[0].value) for node in ast.walk(tree) if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body and isinstance(node.body[0], ast.Expr)}
    starts = [0]
    for line in text.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs | names:
            yield starts[node.lineno - 1] + node.col_offset, node.value


def doc_text(text):
    """A page without its code blocks, inline code and link targets."""
    text = re.sub(r'^(```|~~~).*?^\1', lambda m: blank(m[0]), text, flags=re.S | re.M)
    yield 0, re.sub(r'`[^`\n]*`|(?<=\])\([^)\n]*\)', lambda m: blank(m[0]), text)


def sources():
    for path in sorted((ROOT / 'templates').rglob('*.html')):
        yield path, template_text
    for path in sorted((ROOT / 'static' / 'web').rglob('*.js')):
        yield path, script_strings
    for path in sorted((ROOT / 'brickwork').rglob('*.py')):
        yield path, python_strings
    for folder in DOCS:
        for path in sorted((ROOT / 'docs' / folder).rglob('*.md')):
            yield path, doc_text


def hits(text, reader, looked_for):
    for at, string in reader(text):
        for m in looked_for.finditer(string):
            if ALLOWED.fullmatch(m[0]):
                continue
            yield text.count('\n', 0, at) + string.count('\n', 0, m.start()) + 1, m[0], ' '.join(string[max(0, m.start() - 50):m.end() + 50].split())


def test_the_table_is_read():
    words = never_words()
    assert words['needs evidence'] == 'price missing' and words['wish list'] == 'wish' and len(words) > 30


@pytest.mark.parametrize('reader,text', [
    (template_text, '<p>One</p>\n<p class="unpriced">2 parts, {{ n }} unpriced</p>'),
    (template_text, '<p>One</p>\n<button aria-label="Unpriced lines">x</button>'),
    (template_text, "<p>One</p>\n<p>{{ 'unpriced' if n else '' }}</p>"),
    (template_text, "<script>\nshow('unpriced')</script>"),
    (script_strings, "const a = b.replace(/['\"]/g, ''); // unpriced\nshow(`${n} unpriced`)"),
    (python_strings, "'Unpriced lines are described here.'\nx = f'{n} unpriced'"),
    (doc_text, 'One `unpriced`\n3 lines **unpriced**'),
])
def test_a_planted_word_is_found_once_with_its_line(reader, text):
    assert [(line, word.lower()) for line, word, _ in hits(text, reader, pattern(never_words()))] == [(2, 'unpriced')]


@pytest.mark.parametrize('reader,text', [
    (template_text, '{# unpriced #}<p class="unpriced" data-unpriced="1">{{ cost.unpriced }}</p>'),
    (script_strings, 'row.unpriced = 1 /* unpriced */'),
    (python_strings, "x = {'unpriced': y['unpriced']}  # unpriced"),
    (doc_text, '```\nunpriced\n```\nBring in **Lost Parts**, see [the price](unpriced.md)'),
])
def test_names_in_code_and_allowed_words_are_left_out(reader, text):
    assert not list(hits(text, reader, pattern(never_words())))


def test_every_kind_of_text_is_read():
    read = [reader for _, reader in sources()]
    assert all(read.count(kind) > 20 for kind in (template_text, script_strings, python_strings, doc_text))


def test_no_text_uses_a_word_that_brand_md_rules_out():
    words = never_words()
    looked = pattern(words)
    found = [f'{path.relative_to(ROOT)}:{line}: "{word}" in "{around}"' for path, reader in sources()
             for line, word, around in hits(path.read_text(encoding='utf-8'), reader, looked) if BRICKLINK not in around]
    assert not found, 'design/BRAND.md § 9 names the word to use:\n' + '\n'.join(found)


BRICKLINK = 'BrickLink calls it the part-out value.'     # the one sentence that may name it (#1818)


def test_the_value_of_its_parts_has_one_name():
    """#1818: the app and the docs call it "value of its parts"; one sentence of one guide says what BrickLink calls it, so sellers find it."""
    NAMED = [ROOT / p for p in (
        'templates/web/toni/brickwork/collection_modules.html', 'templates/web/toni/web/bw_planning.html', 'templates/web/toni/web/bw_figures.html',
        'templates/web/toni/brickwork/figure_comparison.html', 'brickwork/core/selling.py', 'brickwork/core/figures.py', 'brickwork/web/figure_views.py',
        'README.md')] + sorted(p for d in ('tutorials', 'how-to') for p in (ROOT / 'docs' / d).glob('*.md'))
    old = re.compile(r'part-out (?:value|figure|total|line|floor)|parted[- ]out value', re.I)
    found = {str(path.relative_to(ROOT)): old.findall(path.read_text(encoding='utf-8').replace(BRICKLINK, '', 1)) for path in NAMED}
    guide = (ROOT / 'docs/how-to/pictures-and-prices.md').read_text(encoding='utf-8')
    assert guide.count(BRICKLINK) == 1
    found = {name: words for name, words in found.items() if words}
    assert not found, 'The name is "value of its parts":\n' + '\n'.join(f'{name}: {words}' for name, words in found.items())
