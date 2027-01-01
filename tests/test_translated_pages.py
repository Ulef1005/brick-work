"""#2060: the pages of every converted slice show no text that did not go through the catalogue (ADR 0069).

The pages are rendered in the test language `xx`, whose messages all stand in ⟦ ⟧; visible text outside the marks fails. Invented data, no network.
"""
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
import re
import sqlite3
import tomllib

from flask import Flask, render_template_string
import pytest

from tests.app4 import app4, client, coll, pair  # noqa: F401 (fixtures)
from tests.marked_language import offer_marked
from tests.web_fixtures import logged_in

ROOT = Path(__file__).resolve().parents[1]
XX = {'Accept-Language': 'xx'}
# Words that are the same in every language. Each needs a reason.
ALLOWED = (
    'Brick Work',                                            # the product's own name
    'BrickLink', 'Rebrickable', 'Brickset', 'Brick Owl',     # names of the sites the app talks to
    'BrickTracker',                                          # the name of the program the app can import from
    'LDraw',                                                 # the name of the 3D part library
    'LEGO',                                                  # the trademark
    'CSV', 'JSON', 'PDF', 'XML', 'ZIP', 'PNG', 'JPG',        # file types
    'kB', 'MB', 'GB', 'mm', 'cm', 'ms',                      # units
)
_SILENT = ('script', 'style', 'template', 'noscript')
_ATTRIBUTES = ('title', 'alt', 'placeholder', 'aria-label', 'aria-description', 'aria-valuetext')
_WORD = re.compile(r'[^\W\d_]{2,}')    # single letters, digits, punctuation and symbols are no text
UNBALANCED = 'the marks ⟦ ⟧ do not balance'


def _outside(text, depth):
    """(the pieces outside the marks, the depth after the text, True when a mark closed that was not open)."""
    pieces, current, broken = [], '', False
    for character in text:
        if character in '⟦⟧':
            pieces.append(current)
            current = ''
            depth += 1 if character == '⟦' else -1
            if depth < 0:
                depth, broken = 0, True
        elif not depth:
            current += character
    return pieces + [current], depth, broken


class _Visible(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.texts, self.attributes, self.silent, self.head, self.title = [], [], 0, False, False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in _SILENT:
            self.silent += 1
        elif tag in ('head', 'body'):
            self.head = tag == 'head'
        elif tag == 'title':
            self.title = True
        self.attributes += [attrs[name] for name in _ATTRIBUTES if attrs.get(name)]
        button = tag == 'input' and (attrs.get('type') or '').lower() in ('submit', 'button', 'reset')
        if button and attrs.get('value'):
            self.attributes.append(attrs['value'])
        if tag == 'meta' and (attrs.get('name') or '').lower() == 'description' and attrs.get('content'):
            self.attributes.append(attrs['content'])

    def handle_endtag(self, tag):
        if tag in _SILENT:
            self.silent = max(0, self.silent - 1)
        elif tag == 'head':
            self.head = False
        elif tag == 'title':
            self.title = False

    def handle_data(self, data):
        if not self.silent and (self.title or not self.head):
            self.texts.append(data)


def unmarked(html, data, allowed):
    """The visible texts of a page that stand outside the marks. `data` (catalogue data) and `allowed` (names) are no interface text.

    An English label that is equal to a data string slips through here.
    """
    page = _Visible()
    page.feed(html)
    page.close()
    known = sorted({word for word in data if len(word) >= 3} | set(allowed), key=lambda word: (-len(word), word))
    found = []

    def judge(piece):
        rest = text = ' '.join(piece.split())
        for word in known:
            if word in rest:
                rest = re.sub(r'(?<!\w)' + re.escape(word) + r'(?!\w)', ' ', rest)
        if _WORD.search(rest):
            found.append(text)

    depth, broken = 0, False
    for node in page.texts:    # a sentence with a link inside has its marks in different nodes
        pieces, depth, closed = _outside(node, depth)
        broken = broken or closed
        for piece in pieces:
            judge(piece)
    for value in page.attributes:
        pieces, left, closed = _outside(value, 0)
        broken = broken or closed or bool(left)
        for piece in pieces:
            judge(piece)
    if broken or depth:
        found.append(UNBALANCED)    # an open mark would hide the rest of the page
    return found


def catalogue_data(store):
    """Every string of the store and its catalogue: names, colours, notes, places."""
    strings = set()
    for path in (store, store.parent / 'catalogue.db'):
        with closing(sqlite3.connect(f'file:{path}?mode=ro', uri=True)) as db:
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
                for row in db.execute(f'SELECT * FROM "{table}"'):
                    strings.update(value.strip() for value in row if isinstance(value, str))
    return strings


def done_pages():
    slices = tomllib.loads((ROOT / 'scripts' / 'translation-slices.toml').read_text(encoding='utf-8'))['slice']
    return [page for one in slices if one['done'] for page in one['pages']]


def test_the_pages_of_done_slices_are_marked(tmp_path, monkeypatch):
    pages = done_pages()
    if not pages:
        return    # no slice is converted yet
    from brickwork.app import setup_app
    from scripts.screen_gate import build_store
    store = tmp_path / 'brickwork.db'
    build_store('real', store)
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '0')
    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', 'synthetic-password')
    monkeypatch.setenv('BW_DB_PATH', str(store))
    app = Flask('translated-pages', template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
    setup_app(app)
    app.config.update(TESTING=True, SECRET_KEY='synthetic-session')
    offer_marked(monkeypatch, app)
    browser, data = logged_in(app), catalogue_data(store)
    findings = {}
    for page in pages:
        response = browser.get(page, headers=XX, follow_redirects=True)
        assert response.status_code == 200, page
        found = unmarked(response.get_data(as_text=True), data, ALLOWED)
        if found:
            findings[page] = found
    assert not findings


@pytest.mark.parametrize('html, found', [
    ('<p>Plain words</p>', ['Plain words']),
    ('<p>⟦Marked words⟧</p>', []),
    ('<p>⟦Read <a href="/x">the guide</a> first⟧.</p>', []),
    ('<p>⟦Saved⟧ and gone</p>', ['and gone']),
    ('<button aria-label="Close it">×</button>', ['Close it']),
    ('<img alt="⟦A box⟧" title="A lid">', ['A lid']),
    ('<input type="submit" value="Save now"><input type="text" value="typed text">', ['Save now']),
    ('<meta name="description" content="About this"><title>A title</title>', ['A title', 'About this']),
    ('<head><style>.a{}</style><title>⟦T⟧</title></head><script>var words = 1</script><template><p>later</p></template><noscript>off</noscript>', []),
    ('<p>1,200 · 50 % x 3 ×</p>', []),
    ('<p>Dark Bluish Gray</p><p>2 × Dark Bluish Gray</p>', []),
    ('<p>Grayish</p>', ['Grayish']),
    ('<p>Brick Work · BrickLink</p>', []),
    ('<p>⟦open</p><p>hidden words</p>', [UNBALANCED]),
    ('<p>closed⟧</p>', ['closed', UNBALANCED]),
    ('<img alt="⟦open">', [UNBALANCED]),
    ('<p data-translate="no">Still plain</p>', ['Still plain']),
])
def test_unmarked(html, found):
    assert unmarked(html, {'Dark Bluish Gray', 'Gray', 'pl'}, ALLOWED) == found


def test_exactly_the_plain_sentence_of_a_page_is_reported(app4, client, monkeypatch):
    offer_marked(monkeypatch, app4)
    app4.add_url_rule('/marked-probe', 'marked_probe',
                      lambda: render_template_string("<p>{{ _('Wrapped sentence') }}</p><p>Plain sentence</p>"))
    html = client.get('/marked-probe', headers=XX).get_data(as_text=True)
    assert unmarked(html, (), ALLOWED) == ['Plain sentence']


def test_a_page_that_is_not_converted_is_reported(app4, monkeypatch):
    offer_marked(monkeypatch, app4)
    response = app4.test_client().get('/login', headers=XX)
    assert response.status_code == 200
    assert unmarked(response.get_data(as_text=True), (), ALLOWED)
