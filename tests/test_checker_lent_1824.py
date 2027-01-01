"""#1824 review round 1: the checker's lent notes. The page script runs in node against a small stand-in DOM."""
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess

import pytest

from brickwork.core import checker, endcard
from tests.jinja_env import environment

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'static' / 'web' / 'toni' / 'bw-checker.js'
TEMPLATE = ROOT / 'templates' / 'web' / 'toni' / 'web' / 'bw_checker.html'

HARNESS = r'''
const fs = require('fs');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.own = ''; this.className = ''; this.dataset = {}; this.style = {}; }
  get textContent() { return this.own + this.children.map(c => typeof c === 'string' ? c : c.textContent).join(''); }
  set textContent(v) { this.own = String(v); this.children = []; }
  append(...n) { this.children.push(...n); }
  prepend(...n) { this.children.unshift(...n); }
  replaceChildren(...n) { this.own = ''; this.children = n; }
  setAttribute() {}
  addEventListener() {}
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
const parts = {};
for (const name of ['check-state', 'chk-big', 'progress', 'legend', 'chk-cells-label', 'stage', 'history', 'check-body', 'save-status', 'retry', 'save-undo'])
  parts['[data-' + name + ']'] = new Node('div');
parts['[data-check-state]'].textContent = JSON.stringify(input.state);
const root = new Node('div');
root.dataset = {checkStage: 'running', imageUrl: '/i/0', endpoint: '/check', copyUrl: '/copy', lentUrl: '/lent', orderUrl: '/order', csrf: 'x'};
root.querySelector = s => parts[s] || null;
let ready;
global.document = {addEventListener: (name, f) => { if (name === 'DOMContentLoaded') ready = f; }, querySelectorAll: () => [],
  querySelector: s => s === '#bw-checker' ? root : null};
const stored = new Map(Object.entries(input.storage || {}));
Object.defineProperty(globalThis, 'localStorage', {configurable: true,
  value: {getItem: k => stored.has(k) ? stored.get(k) : null, setItem: (k, v) => stored.set(k, String(v))}});
global.window = {addEventListener() {}, BrickFormatting: {nowrapTail: t => t},
  BrickRequest: {
    el: (tag, text, cls) => { const n = new Node(tag); if (text != null) n.textContent = text; if (cls) n.className = cls; return n; },
    say: () => 'failed', RequestError: class extends Error {}, send: async () => ({state: input.reply})}};
eval(fs.readFileSync(process.argv[1], 'utf8'));
ready();
const dump = n => typeof n === 'string' ? {cls: '', text: n, kids: []} : {cls: n.className, text: n.textContent, kids: n.children.map(dump)};
setTimeout(() => {
  const out = {big: dump(parts['[data-chk-big]']), legend: dump(parts['[data-legend]']), stage: dump(parts['[data-stage]'])};
  process.stdout.write(JSON.stringify(out), () => process.exit(0));
}, 20);
'''


def _page(state, reply=None, storage=None):
    node = shutil.which('node')
    assert node, 'node is needed for the page script'
    done = subprocess.run([node, '-e', HARNESS, str(SCRIPT)], input=json.dumps(dict(state=state, reply=reply, storage=storage)),
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _all(node, cls):
    found = [node['text']] if cls in node['cls'].split() else []
    for kid in node['kids']:
        found += _all(kid, cls)
    return found


def _legend(out):
    return [kid['text'] for kid in out['legend']['kids']]


def _row(token, quantity, **extra):
    return dict(dict(token=token, kind='part', id=int(token[2:]), quantity=quantity, missing=0, damaged=0, checked=0,
                     name='Brick 2 x 4', item_no='3001', color_name='Red'), **extra)


def _lent(token, quantity, to, **extra):
    return dict(dict(token=token, kind='part', quantity=quantity, to=to, to_copy='Copy 1', name='Brick 2 x 4', item_no='3001', color_name='Red'), **extra)


def _session(**extra):
    return dict(dict(id='s1', order=['p:1'], cursor=0, answers={}, misses=[], undo=[], finished=False, sort='inventory', spares=None, scope=None,
                     members=None, sections=None), **extra)


def _state(rows, session, **extra):
    return dict(dict(copy=dict(id='c1', completeness='incomplete', set_checked=False), rows=rows, session=session), **extra)


def _server_reply(monkeypatch, inventory, lent_lines, session, lendings=(), open_lent=None):
    """The reply of `saved_view` to an answer of p:2, over rows and lendings as the server has them now. `lendings` are the ids of the lines the
    copy has lent, now or ever; `open_lent` is `{copy_part id: lent pieces}` of the open ones."""
    db = sqlite3.connect(':memory:')                      # what the real `_lent_in_full` reads: the copy's part lines
    db.execute('CREATE TABLE copy_part(id INTEGER, copy_id TEXT, copy_figure_id INTEGER, is_spare INTEGER, retired_at TEXT)')
    db.executemany("INSERT INTO copy_part VALUES(?, 'c1', NULL, 0, NULL)", [(1,), (2,)])
    def fake_rows(_db, _copy, tokens=None, **_kw):
        return [dict(r) for r in inventory if tokens is None or r['token'] in tokens]

    monkeypatch.setattr(checker, 'rows', fake_rows)
    monkeypatch.setattr(checker, 'session', lambda *_a: json.loads(json.dumps(session)))
    monkeypatch.setattr(checker, 'copy', lambda *_a: dict(id='c1', completeness='incomplete'))
    monkeypatch.setattr(checker, 'shown', lambda *_a: {'c1': 'incomplete'})
    monkeypatch.setattr(checker, 'checked', lambda *_a: False)
    monkeypatch.setattr(checker, '_lent_lines', lambda *_a: lent_lines)
    monkeypatch.setattr(checker.lending, 'open_by_line', lambda *_a: dict(open_lent or {}))
    monkeypatch.setattr(checker.lending, 'lines_ever_lent', lambda *_a: list(lendings))
    return checker.saved_view(db, 'c1', ['p:2'])


def _flush(monkeypatch, inventory, lent_lines):
    """A page loaded with 2 pieces of p:1 lent and an unsent answer of p:2 in the queue; the server has `lent_lines` by the time it is sent."""
    order = ['p:2', 'p:1']
    loaded = _state([_row('p:1', 8, lent=2), _row('p:2', 3)], _session(order=order), lent_lines=[_lent('p:1', 2, 'Old Set')])
    queued = [dict(action='answer', token='p:2', found=3, operation='op-1', session='s1')]
    cached = dict(loaded, session=_session(order=order, cursor=1, answers={'p:2': 'answered'}))
    reply = _server_reply(monkeypatch, inventory, lent_lines, cached['session'])
    return _page(loaded, reply, {'bw-checker:c1:s1': json.dumps(queued), 'bw-checker:c1:s1:state': json.dumps(cached)})


def test_the_flushed_queue_shows_the_lent_totals_of_the_server(monkeypatch):
    out = _flush(monkeypatch, [_row('p:1', 6, lent=4), _row('p:2', 3)], [_lent('p:1', 4, 'Highway Diner')])
    assert out['big']['text'] == '3 of 9 parts'
    assert '4 parts lent, not asked' in _legend(out)
    assert '10 in the set · 4 lent to Highway Diner · Copy 1' in _all(out['stage'], 'chk-note')


def test_the_flushed_queue_drops_lent_pieces_that_came_back(monkeypatch):
    out = _flush(monkeypatch, [_row('p:1', 10), _row('p:2', 3)], [])
    assert out['big']['text'] == '3 of 13 parts'
    assert not [t for t in _legend(out) if 'lent' in t]
    assert not [t for t in _all(out['stage'], 'chk-note') if 'lent' in t]


def test_a_line_lent_completely_at_load_gets_its_row_when_it_comes_back(monkeypatch):
    lendings, session = [1], _session(order=['p:2'])
    part = _server_reply(monkeypatch, [_row('p:1', 3, lent=7), _row('p:2', 3)], [_lent('p:1', 7, 'Highway Diner')], session, lendings, {1: 7})
    row = {r['token']: r for r in part['rows']}['p:1']
    assert (row['quantity'], row['lent'], part['lent']) == (3, 7, 0)
    whole = _server_reply(monkeypatch, [_row('p:1', 10), _row('p:2', 3)], [], session, lendings)       # the lending has ended
    row = {r['token']: r for r in whole['rows']}['p:1']
    assert (row['quantity'], row.get('lent', 0), whole['lent_lines']) == (10, 0, [])


@pytest.mark.parametrize('checked_damaged, words', [(0, '5 found'), (2, '5 found, 2 of them damaged')])
def test_count_text_names_the_damaged_of_checked_lines_only(checked_damaged, words):
    progress = dict(total=8, found=5, missing_pieces=0, damaged_pieces=2, checked_damaged_pieces=checked_damaged, to_check=0, lent=3, checked_lines=1)
    assert endcard.count_text(progress, None, (), 'incomplete') == words + ' · 3 lent'


@pytest.mark.parametrize('completeness, tag', [('sealed', ''), ('complete', ' <span class="tag" data-chk-build>Built</span>')])
def test_a_sealed_copy_has_no_build_tag(completeness, tag):
    macro = next(line for line in TEMPLATE.read_text(encoding='utf-8').splitlines() if line.startswith('{% macro build_tag'))
    render = environment().from_string(macro + '{{ build_tag(copy) }}').render
    assert render(copy=dict(completeness=completeness, build_state='built')) == tag


def test_end_rows_have_a_name_and_no_empty_colour():
    rows = [_row('p:1', 2, missing=1, name='', color_name=None), _row('p:2', 2, damaged=1, name=None, item_no='')]
    lent = [_lent('p:3', 1, 'Highway Diner', name='  ', item_no=None, color_name=None)]
    out = _page(_state(rows, _session(finished=True), lent_lines=lent))
    assert _all(out['stage'], 'chk-fn') == ['3001', 'Unidentified part', 'Unidentified part']
    assert _all(out['stage'], 'chk-fs') == ['3001', 'Red', 'to Highway Diner']
    assert 'null' not in out['stage']['text']
