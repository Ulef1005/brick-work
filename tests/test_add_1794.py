"""#1794: Add says where a search has results, keeps a review over a reload and settles many waiting lines at once.

bw-add.js runs in node against a small fake page (no browser, no network); the server side runs on a small sqlite file in memory and a bare Flask app."""
import re
import shutil
import sqlite3
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest
from flask import Flask

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const flush = () => new Promise(done => setImmediate(done));
class El {
  constructor(page, tag = 'div') {
    Object.assign(this, {page, tag, children: [], own: '', hidden: false, disabled: false, value: '', files: [], dataset: {}, style: {}, attributes: {}, listeners: {}, found: {}, parentElement: null, nextElementSibling: null});
    this.classList = {add() {}, remove() {}, toggle() {}};
  }
  get textContent() { return this.own + this.children.map(c => c.textContent).join(''); }
  set textContent(text) { this.children = []; this.own = String(text); }
  get childNodes() { return this.children; }
  get content() { return this; }
  cloneNode() { return new El(this.page); }
  adopt(nodes) { return nodes.map(n => { const node = n instanceof El ? n : Object.assign(new El(this.page, '#text'), {own: String(n)}); node.parentElement = this; return node; }); }
  append(...nodes) { this.children.push(...this.adopt(nodes)); }
  prepend(...nodes) { this.children.unshift(...this.adopt(nodes)); }
  replaceChildren(...nodes) { this.own = ''; this.children = this.adopt(nodes); }
  insertBefore(node) { node.parentElement = this; }
  before() {} replaceWith() {}
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  removeAttribute(name) { delete this.attributes[name]; }
  closest() { return null; }
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  fire(name) { (this.listeners[name] || []).forEach(fn => fn({preventDefault() {}})); }
  focus() { this.page.document.activeElement = this; }
  querySelector(selector) { return this.found[selector] ||= Object.assign(new El(this.page), {parentElement: this}); }
  querySelectorAll() { return []; }
  all(test) { return this.children.flatMap(c => [...(test(c) ? [c] : []), ...c.all(test)]); }
}
class Radio extends El {
  constructor(page, group, value) { super(page, 'input'); this.group = group; this.value = value; this.on = false; }
  get checked() { return this.on; }
  set checked(on) { if (on) this.group.forEach(r => { r.on = false; }); this.on = on; }
}
// One page load. `store` lives over a reload; `blocked` makes every use of the storage fail.
const load = ({store = new Map(), blocked = false, mode = 'search', type = 'set'} = {}) => {
  const page = {store, calls: [], timers: [], now: 0, ids: 0};
  page.document = {activeElement: null, addEventListener() {}, createElement: tag => new El(page, tag), createTextNode: text => Object.assign(new El(page, '#text'), {own: text})};
  const root = page.root = new El(page), radios = {mode: [], type: [], where: []};
  const values = {mode: ['search', 'paste', 'file', 'photo'], type: ['set', 'minifigure', 'part', 'instructions', 'box', 'gear', 'book', 'catalog'], where: ['owned', 'loose', 'wishlist']};
  for (const [name, list] of Object.entries(values)) for (const v of list) radios[name].push(new Radio(page, radios[name], v));
  const pick = page.pick = (name, v) => { const radio = radios[name].find(r => r.value === v); radio.checked = true; return radio; };
  pick('mode', mode); pick('type', type); pick('where', 'owned');
  const input = /^input\[name="?(\w+)"?\](?:\[value="?(\w+)"?\])?(:checked)?$/;
  const plain = root.querySelector.bind(root);
  root.querySelector = selector => {
    const m = input.exec(selector);
    return m ? radios[m[1]].find(r => (!m[2] || r.value === m[2]) && (!m[3] || r.checked)) : plain(selector);
  };
  root.querySelectorAll = selector => { const m = input.exec(selector); return m ? radios[m[1]] : []; };
  root.dataset = {url: '/manage/add', csrf: 'token', colours: '[]', wishlists: '[]', lots: '[]'};
  const $ = page.$ = name => root.querySelector(`[data-${name}]`);
  ['kept', 'waiting', 'review-panel', 'candidates', 'unresolved', 'jobs', 'result-count', 'booklet-hint'].forEach(name => { $(name).hidden = true; });
  page.document.querySelector = selector => selector === '#bw-add' ? root : null;
  const sandbox = {document: page.document, console, FormData, URLSearchParams, navigator: {onLine: true}, location: {href: ''}, addEventListener() {},
    CSS: {escape: String}, matchMedia: () => ({matches: false}), BrickWidths: {phoneOnly: ''}, BrickFormatting: {nowrapTail: text => text},
    setTimeout(fn, ms) { page.timers.push({id: ++page.ids, at: page.now + ms, fn}); return page.ids; },
    clearTimeout(id) { page.timers = page.timers.filter(t => t.id !== id); }, setInterval: () => 0, clearInterval() {},
    fetch: (url, init) => new Promise((ok, no) => page.calls.push({url, body: typeof init.body === 'string' ? JSON.parse(init.body) : null, ok, no}))};
  Object.defineProperty(sandbox, 'sessionStorage', {get() {
    if (blocked) throw new Error('The storage is blocked');
    return {getItem: key => store.get(key) ?? null, setItem: (key, text) => { store.set(key, text); }, removeItem: key => { store.delete(key); }};
  }});
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  for (const name of ['bw-request.js', 'bw-add.js']) vm.runInContext(fs.readFileSync(process.argv[1] + '/static/web/toni/' + name, 'utf8'), sandbox);
  page.advance = ms => { page.now += ms; const due = page.timers.filter(t => t.at <= page.now); page.timers = page.timers.filter(t => t.at > page.now); due.forEach(t => t.fn()); };
  page.search = async text => { $('search').value = text; $('search').fire('input'); page.advance(120); await flush(); return page.calls.at(-1); };
  page.press = async name => { $(name).fire('click'); await flush(); };
  page.review = async (items, more = {}) => {
    pick('mode', 'paste'); $('paste').value = '1'; await page.press('review');
    await reply(page.calls.at(-1), 200, {items, unresolved: [], token: 'signed', batch: 'batch-1', candidates: false, ...more});
  };
  page.choices = () => $('review-rows').all(e => (e.attributes['aria-label'] || '').startsWith('Choice for'));
  return page;
};
const reply = async (call, status, body) => { call.ok({status, redirected: false, url: '', json: async () => body}); await flush(); };
const lose = async call => { call.no(new TypeError('Failed to fetch')); await flush(); };
const row = (id, more = {}) => ({item_id: id, kind: 'set', type_name: 'Set', number: `${id}-1`, label: `${id}-1`, name: `Set ${id}`, image: 5, color_id: null, quantity: 1, where: 'owned',
  condition: 'used', completeness: '', decision: '', owned: 0, wished: false, ...more});
const UNSURE = 'It is not certain whether this was added. Press Add again; nothing is added twice. If you discard it, check your collection first.';
const WAITS = 'This review was kept. Nothing has been added yet.';
"""


def run(body):
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is not installed')
    script = HARNESS + '(async () => {' + body + "})().then(() => console.log('finished'), error => { console.error(error); process.exit(1); });"
    done = subprocess.run([node, '-e', script, str(ROOT)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert 'finished' in done.stdout                                       # a promise that never settles ends node quietly


# ---------- the search ----------

def test_no_result_here_offers_the_kinds_that_have_some_with_one_request():
    run("""
      const page = load(), {$} = page;
      await reply(await page.search('3001'), 200, {items: [], count: 0, others: ['part', 'gear']});
      assert.strictEqual(page.calls.length, 1);
      assert.strictEqual($('result-count').textContent, 'No set matches “3001”.');
      assert.strictEqual($('result-count').hidden, false);
      const buttons = $('results').all(e => e.tag === 'button');
      assert.deepStrictEqual(buttons.map(b => b.textContent), ['Search parts', 'Search gear']);
      assert.strictEqual(page.root.querySelector('input[name="type"]:checked').value, 'set');   // nothing switches by itself
      buttons[0].fire('click'); await flush();
      assert.strictEqual(page.root.querySelector('input[name="type"]:checked').value, 'part');
      assert.strictEqual(page.calls.length, 2);
      assert.match(page.calls[1].url, /type=part&q=3001/);
    """)


def test_no_result_in_any_kind():
    run("""
      const page = load(), {$} = page;
      await reply(await page.search('3001'), 200, {items: [], count: 0, others: []});
      assert.strictEqual($('result-count').textContent, 'Nothing matches “3001”.');
      assert.strictEqual($('results').children.length, 0);
    """)


def test_searching_shows_after_one_second_and_never_for_a_quick_answer():
    run("""
      const page = load(), {$} = page;
      const quick = await page.search('castle');
      page.advance(999);
      assert.strictEqual($('result-count').hidden, false);   // still the line of the empty search
      assert.doesNotMatch($('result-count').textContent, /Searching/);
      await reply(quick, 200, {items: [row(1)], count: 1});
      page.advance(5000);
      assert.doesNotMatch($('result-count').textContent, /Searching/);
      assert.strictEqual($('results').children.length, 1);
      const slow = await page.search('3001');
      page.advance(1000);
      assert.strictEqual($('result-count').textContent, 'Searching for “3001”…');
      assert.strictEqual($('result-count').hidden, false);
      assert.strictEqual($('results').children.length, 0);
      await reply(slow, 200, {items: [row(2)], count: 1});
      assert.strictEqual($('result-count').hidden, true);
      assert.strictEqual($('results').children.length, 1);
    """)


def test_a_stale_answer_never_replaces_a_newer_one():
    run("""
      const page = load(), {$} = page;
      const old = await page.search('30'), fresh = await page.search('3001');
      await reply(fresh, 200, {items: [row(2)], count: 1});
      await reply(old, 200, {items: [], count: 0, others: ['part']});
      assert.match($('results').textContent, /Set 2/);
      assert.strictEqual($('result-count').hidden, true);
    """)


def test_the_booklet_hint_shows_for_instructions_only():
    run("""
      const page = load({mode: 'paste', type: 'instructions'}), {$} = page;
      assert.strictEqual($('booklet-hint').hidden, false);
      page.pick('type', 'part').fire('change');
      assert.strictEqual($('booklet-hint').hidden, true);
      page.pick('type', 'instructions').fire('change');
      assert.strictEqual($('booklet-hint').hidden, false);
    """)


# ---------- the kept review ----------

def test_the_review_is_shown_again_after_a_reload_and_nothing_is_added():
    run("""
      const first = load();
      await first.review([row(1), row(2)]);
      assert.strictEqual(first.$('kept').hidden, true);
      const choice = first.choices()[1]; choice.value = 'skip'; choice.fire('change');
      assert.deepStrictEqual([...first.store.keys()], ['bw-add-review']);   // one key
      const saved = JSON.parse([...first.store.values()][0]);
      assert.strictEqual(saved.batch, 'batch-1');
      assert.strictEqual(saved.token, 'signed');
      const page = load({store: first.store}), {$} = page;
      assert.strictEqual($('review-panel').hidden, false);
      assert.strictEqual($('kept').hidden, false);
      assert.strictEqual($('kept-line').textContent, WAITS);
      assert.strictEqual(page.choices()[1].value, 'skip');
      assert.strictEqual(page.calls.length, 0);
      await page.press('confirm');
      assert.match(page.calls[0].url, /\\/confirm$/);
      assert.strictEqual(page.calls[0].body.token, 'signed');
      await reply(page.calls[0], 200, {receipts: [], batch: 'batch-1'});
      assert.strictEqual(page.store.size, 0);   // a successful add clears it
    """)


def test_a_lost_reply_is_said_after_the_reload_and_add_sends_the_same_batch():
    run("""
      const first = load();
      await first.review([row(1)]);
      await first.press('confirm');
      const early = load({store: new Map(first.store)});   // reloaded while the request runs
      assert.strictEqual(early.$('kept-line').textContent, UNSURE);
      await lose(first.calls.at(-1));
      const page = load({store: first.store}), {$} = page;
      assert.strictEqual($('kept-line').textContent, UNSURE);
      await page.press('confirm');
      assert.strictEqual(page.calls[0].body.token, 'signed');   // the token holds the batch
      await reply(page.calls[0], 400, {error: 'Could not add · check the review and try again', receipts: []});   // an expired signature
      assert.strictEqual($('message').textContent, 'Could not add · check the review and try again');
      assert.strictEqual($('kept-line').textContent, UNSURE);
      assert.strictEqual($('confirm').disabled, false);
    """)


def test_a_refusal_is_a_reply():
    run("""
      const first = load();
      await first.review([row(1)]);
      await first.press('confirm');
      await reply(first.calls.at(-1), 400, {error: 'Choose an active lot', receipts: []});
      assert.strictEqual(load({store: first.store}).$('kept-line').textContent, WAITS);
      await first.press('confirm');
      await reply(first.calls.at(-1), 400, {error: '1 items added · try again to finish this review', receipts: [{index: 0}]});
      assert.strictEqual(load({store: first.store}).$('kept-line').textContent, UNSURE);
    """)


def test_discard_clears_the_review_and_the_batch():
    run("""
      const first = load();
      await first.review([row(1)]);
      const page = load({store: first.store}), {$} = page;
      await page.press('kept-discard');
      assert.strictEqual($('kept').hidden, true);
      assert.strictEqual($('review-panel').hidden, true);
      assert.strictEqual($('intake').hidden, false);
      assert.strictEqual(page.store.size, 0);
      assert.strictEqual($('queued').textContent, 'Nothing selected yet');
      assert.strictEqual(load({store: first.store}).$('review-panel').hidden, true);
    """)


def test_a_photo_is_never_kept():
    run("""
      const first = load();
      await first.review([row(1)], {token: 'signed with the photo', kept_token: 'signed without'});
      assert.doesNotMatch([...first.store.values()][0], /with the photo/);
      await first.press('confirm');
      assert.strictEqual(first.calls.at(-1).body.token, 'signed with the photo');
      const page = load({store: first.store});
      await page.press('confirm');
      assert.strictEqual(page.calls[0].body.token, 'signed without');
    """)


def test_a_blocked_storage_does_not_break_add():
    run("""
      const page = load({blocked: true}), {$} = page;
      await page.review([row(1)]);
      assert.strictEqual($('review-panel').hidden, false);
      await page.press('confirm');
      await reply(page.calls.at(-1), 200, {receipts: [], batch: 'batch-1'});
      assert.strictEqual($('jobs').hidden, false);
      assert.strictEqual($('message').textContent, 'Added 0 items');
    """)


# ---------- Add all and Skip all ----------

def test_add_all_and_skip_all_touch_only_lines_without_a_choice():
    run("""
      for (const [button, decision] of [['waiting-add', 'another'], ['waiting-skip', 'skip']]) {
        const page = load(), {$} = page, other = decision === 'skip' ? 'another' : 'skip';
        await page.review([row(1, {owned: 1}), row(2, {wished: true, where: 'wishlist'}), row(3, {owned: 2}), row(4)]);
        assert.strictEqual($('waiting-line').textContent, '3 lines are already in your collection or wishlist.');
        assert.deepStrictEqual(page.choices().map(c => c.value), ['', '', '', '']);   // nothing is preselected
        const one = page.choices()[0]; one.value = other; one.fire('change');
        assert.strictEqual($('waiting').hidden, false);
        assert.strictEqual($('waiting-add').textContent, 'Add all 2');
        assert.strictEqual($('waiting-skip').textContent, 'Skip all 2');
        await page.press(button);
        assert.deepStrictEqual(page.choices().map(c => c.value), [other, decision, decision, '']);
        assert.strictEqual($('waiting').hidden, true);
        assert.strictEqual(page.document.activeElement, $('confirm'));
        assert.match($('confirm').textContent, /^Add \\d+ items?/);
      }
    """)


def test_one_waiting_line_has_no_buttons():
    run("""
      const page = load();
      await page.review([row(1, {owned: 1}), row(2)]);
      assert.strictEqual(page.$('waiting').hidden, true);
      assert.strictEqual(page.$('confirm').textContent, '1 needs a choice');
    """)


# ---------- the server ----------

@pytest.fixture
def store(monkeypatch):
    """The columns the existence check reads, with one part, one set and local items; `items.find` knows the born numbers."""
    from brickwork.core import items
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.executescript("""
        ATTACH ':memory:' AS catalogue;
        CREATE TABLE main.item(id INTEGER PRIMARY KEY, kind, name, born_key, merged_into, origin);
        CREATE TABLE main.custom_item(item_id INTEGER PRIMARY KEY, number TEXT COLLATE NOCASE, is_own INTEGER, designer TEXT, link TEXT, licence TEXT, created_at TEXT, updated_at TEXT, archived_at TEXT);
        CREATE TABLE catalogue.item(id INTEGER PRIMARY KEY, kind, name, born_key, name_key, size_key, retired_at);
        CREATE VIRTUAL TABLE catalogue.item_fts USING fts5(name, item_id UNINDEXED, kind UNINDEXED);
        INSERT INTO catalogue.item VALUES(1, 'part', 'Brick 2 x 4', '3001', 'brick 2 x 4', '2x4', NULL);
        INSERT INTO catalogue.item VALUES(2, 'set', 'Lion Castle', '10305-1', 'lion castle', NULL, NULL);
        INSERT INTO catalogue.item VALUES(3, 'gear', 'Old Watch', 'w1', 'old watch', NULL, '2020-01-01');
        INSERT INTO catalogue.item_fts SELECT name, id, kind FROM catalogue.item;
        INSERT INTO main.item VALUES(-1, 'book', 'Atlas', NULL, NULL, 'local');
        INSERT INTO main.item VALUES(-2, 'set', 'Mystery', NULL, NULL, 'local');
    """)
    monkeypatch.setattr(items, 'stores', lambda db: ('main', 'catalogue'))
    monkeypatch.setattr(items, 'find', lambda db, kind, query, limit=20, custom=False: [
        dict(item_id=r[0], matched_by='born') for r in db.execute('SELECT id FROM catalogue.item WHERE kind=? AND born_key=? LIMIT ?', (kind, query, limit))])
    yield db
    db.close()


def test_other_kinds_with_a_result(store):
    from brickwork.core import add
    assert add.other_kinds(store, 'set', '3001') == ['part']
    assert add.other_kinds(store, 'set', '2x4') == ['part']
    assert add.other_kinds(store, 'part', 'castle') == ['set', 'instructions', 'box']      # a box and instructions are offered from their set
    assert add.other_kinds(store, 'part', 'atlas') == ['book']                             # a local item
    assert add.other_kinds(store, 'part', 'mystery') == ['set']                            # a set without a number has no box to offer
    assert add.other_kinds(store, 'part', 'watch') == []                                   # retired, and the collection does not hold it
    assert add.other_kinds(store, 'set', 'nothing like it') == []
    assert add.other_kinds(store, 'set', ' ') == []


def test_a_set_without_a_number_offers_no_box_even_when_its_link_matches(store, monkeypatch):
    from brickwork.core import add
    from brickwork.core import items
    monkeypatch.setattr(items, 'find', lambda db, kind, query, limit=20, custom=False: [dict(item_id=-2, matched_by='link')] if (kind, query) == ('set', 'mys-1') else [])
    assert add.other_kinds(store, 'part', 'mys-1') == ['set']
    unnumbered = dict(item_id=-2, number=None, name='Mystery')
    monkeypatch.setattr(add, '_search_items', lambda db, kind, query, sort: dict(items=[], count=0))
    monkeypatch.setattr(add, 'search', lambda db, kind, query, sort: dict(items=[unnumbered], count=1))
    monkeypatch.setattr(add, '_existing_boxes', lambda db, kind, numbers: {})
    assert add._search_from_sets(store, 'instructions', 'Mystery', 'number') == dict(items=[], count=0)      # so the page offers the other kinds


def test_a_retired_item_counts_while_the_collection_holds_it(store):
    from brickwork.core import add
    store.execute("INSERT INTO main.item VALUES(3, 'gear', 'Old Watch', 'w1', NULL, 'catalogue')")
    assert add.other_kinds(store, 'part', 'watch') == ['gear']


def test_the_search_answer_names_the_other_kinds_only_without_a_result(monkeypatch):
    from brickwork.core import add
    from brickwork.web import views

    @contextmanager
    def database(read_only=False):
        yield None

    asked = []
    monkeypatch.setattr(views, '_add_database', database)
    monkeypatch.setattr(add, 'search', lambda db, kind, query, sort: dict(items=[], count=0 if query != 'castle' else 3))
    monkeypatch.setattr(add, 'other_kinds', lambda db, kind, query: asked.append((kind, query)) or ['part'])
    app = Flask(__name__)
    app.add_url_rule('/search', 'search', views.bw_add_search.__wrapped__)
    client = app.test_client()
    assert client.get('/search?type=set&q=3001').get_json() == dict(items=[], count=0, others=['part'])
    assert 'others' not in client.get('/search?type=set&q=castle').get_json()
    assert 'others' not in client.get('/search?type=set&q=').get_json()
    assert asked == [('set', '3001')]


def test_the_token_to_keep_holds_the_same_batch_without_the_photo():
    from brickwork.web import views
    app = Flask(__name__)
    app.secret_key = 'test'
    with app.test_request_context():
        proposal = dict(items=[dict(item_id=1)], unresolved=[])
        photo = views._review_tokens(proposal, 'photo', b'picture', None)
        read = views.bw_add_signer().loads
        full, small = read(photo['token']), read(photo['kept_token'])
        assert full['photo'] and small['photo'] is None
        assert full['batch'] == small['batch'] == photo['batch']
        assert {k: v for k, v in full.items() if k != 'photo'} == {k: v for k, v in small.items() if k != 'photo'}
        listed = views._review_tokens(proposal, 'file', None, 'bricklink_xml')
        assert 'kept_token' not in listed
        assert read(listed['token'])['origin'] == 'bricklink_xml'


# ---------- the templates ----------

def test_the_new_lines_stand_above_the_review_table():
    page = (ROOT / 'templates/web/toni/web/bw_add.html').read_text()
    assert page.index('data-kept hidden') < page.index('data-waiting hidden') < page.index('class="bw-add-table"')
    assert re.search(r'<button data-kept-discard type="button" class="button">Discard</button>', page)
    assert 'id="bw-add-booklet-hint"' in page


def test_the_booklet_row_stands_below_how_matching_works():
    tail = (ROOT / 'templates/web/toni/web/_bw_matcher_tail.html').read_text()
    row = tail[tail.index('</details>'):]
    assert "url_for('web.bw_add',mode='paste',type='instructions',where='loose')" in row
    assert 'Add instruction booklets<small>Opens Add. Booklets go to your loose stock.</small>' in row
