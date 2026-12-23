"""#1788 section C: a source on Catalogues & keys switches on or off at once.

The page's script runs in node against a small fake row (no browser, no network); the server side runs in a bare Flask app."""
import json
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest
from flask import Flask

ROOT = Path(__file__).resolve().parents[1]
ADMIN = (ROOT / 'templates/web/toni/web/bw_admin.html').read_text()

HARNESS = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
class Node {
  constructor(value) { this.value = value; this.textContent = ''; this.hidden = false; this.checked = false; this.listeners = {}; }
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  fire(name) { const event = {prevented: false, preventDefault() { this.prevented = true; }}; (this.listeners[name] || []).forEach(fn => fn(event)); return event; }
  focus() { document.activeElement = this; }
}
const document = {activeElement: null, addEventListener() {}, querySelectorAll: () => [], querySelector: () => null};
let now = 0, timers = [], ids = 0;
const calls = [];
const sandbox = {document, console, FormData, URLSearchParams, location: {pathname: '/manage/catalogues', hash: ''}, navigator: {onLine: true}, addEventListener() {},
  setTimeout(fn, ms) { timers.push({id: ++ids, at: now + ms, fn}); return ids; },
  clearTimeout(id) { timers = timers.filter(t => t.id !== id); },
  fetch: (url, init) => new Promise((ok, no) => calls.push({url, fields: Object.fromEntries(init.body), ok, no}))};
sandbox.window = sandbox;
vm.createContext(sandbox);
for (const name of ['bw-request.js', 'bw-admin.js']) vm.runInContext(fs.readFileSync(process.argv[1] + '/static/web/toni/' + name, 'utf8'), sandbox);
const flush = () => new Promise(done => setImmediate(done));
const advance = ms => {
  now += ms;
  const due = timers.filter(t => t.at <= now);
  timers = timers.filter(t => t.at > now);
  due.forEach(t => t.fn());
};
const reply = async (call, status = 200, body = {}) => { call.ok({status, redirected: false, url: '', json: async () => { if (body === null) throw new SyntaxError('html'); return body; }}); await flush(); };
const lose = async call => { call.no(new TypeError('Failed to fetch')); await flush(); };
const parts = {box: new Node('yes'), word: new Node(), failure: new Node(), error: new Node(), retry: new Node()};
parts.failure.hidden = parts.retry.hidden = true;
const {box, word, failure, error, retry} = parts;
const form = new Node();
form.querySelector = selector => ({'input[name="enabled"]': box, 'input[name="source"]': new Node('bricklink'), 'input[name="csrf_token"]': new Node('token')})[selector]
  || parts[/^\[data-source-(\w+)\]$/.exec(selector)[1]];
sandbox.BrickSourceSwitch(form);
const tap = async () => { box.checked = !box.checked; box.fire('change'); await flush(); };
"""


def run(body):
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is not installed')
    script = HARNESS + '(async () => {' + body + "})().then(() => console.log('finished'), error => { console.error(error); process.exit(1); });"
    done = subprocess.run([node, '-e', script, str(ROOT)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert 'finished' in done.stdout                                       # a promise that never settles ends node quietly


def test_a_tap_saves_at_once_and_says_saved_for_four_seconds():
    run("""
      await tap();
      assert.strictEqual(calls.length, 1);
      assert.strictEqual(calls[0].url, '/manage/catalogues');
      assert.deepStrictEqual(calls[0].fields, {action: 'source', source: 'bricklink', enabled: 'yes', reply: 'json', csrf_token: 'token'});
      assert.strictEqual(word.textContent, '');
      await reply(calls[0]);
      assert.strictEqual(word.textContent, 'Saved');
      assert.strictEqual(box.checked, true);
      assert.strictEqual(failure.hidden, true);
      advance(3999); assert.strictEqual(word.textContent, 'Saved');
      advance(1); assert.strictEqual(word.textContent, '');
    """)


def test_saving_shows_only_after_one_second_and_saved_goes_with_the_next_change():
    run("""
      await tap();
      advance(999); assert.strictEqual(word.textContent, '');
      advance(1); assert.strictEqual(word.textContent, 'Saving…');
      await reply(calls[0]);
      assert.strictEqual(word.textContent, 'Saved');
      await tap();
      assert.strictEqual(word.textContent, '');
      assert.strictEqual(calls[1].fields.enabled, 'no');
      await reply(calls[1]);
      advance(3999); assert.strictEqual(word.textContent, 'Saved');
    """)


def test_a_lost_reply_keeps_the_position_and_retry_sends_the_shown_one():
    run("""
      await tap();
      await lose(calls[0]);
      assert.strictEqual(error.textContent, 'No connection. It is not certain whether this was saved.');
      assert.strictEqual(failure.hidden, false);
      assert.strictEqual(retry.hidden, false);
      assert.strictEqual(box.checked, true);
      assert.strictEqual(word.textContent, '');
      retry.focus(); retry.fire('click'); await flush();
      assert.strictEqual(calls[1].fields.enabled, 'yes');
      assert.strictEqual(failure.hidden, false);   // the line goes when the answer arrives
      await reply(calls[1]);
      assert.strictEqual(failure.hidden, true);
      assert.strictEqual(word.textContent, 'Saved');
      assert.strictEqual(document.activeElement, box);
    """)


def test_a_server_fault_shows_its_line_and_a_tap_on_the_switch_saves_too():
    run("""
      await tap();
      await reply(calls[0], 500, null);
      assert.strictEqual(error.textContent, 'Something went wrong on the server. It is not certain whether this was saved.');
      assert.strictEqual(retry.hidden, false);
      assert.strictEqual(box.checked, true);
      await tap();
      assert.strictEqual(calls[1].fields.enabled, 'no');
      await reply(calls[1]);
      assert.strictEqual(failure.hidden, true);
      assert.strictEqual(word.textContent, 'Saved');
    """)


def test_a_refusal_puts_the_switch_back():
    run("""
      await tap();
      await reply(calls[0], 403, null);
      assert.strictEqual(box.checked, false);
      assert.strictEqual(error.textContent, 'The server did not accept this. Reload the page and try again.');
      assert.strictEqual(failure.hidden, false);
      assert.strictEqual(retry.hidden, true);
      await tap();
      await reply(calls[1], 400, {error: 'Unknown source'});
      assert.strictEqual(box.checked, false);
      assert.strictEqual(error.textContent, 'Unknown source');
    """)


def test_a_second_tap_waits_for_the_answer_and_the_last_position_wins():
    run("""
      await tap();
      await tap();
      assert.strictEqual(calls.length, 1);
      await reply(calls[0]);
      assert.strictEqual(calls.length, 2);
      assert.strictEqual(calls[1].fields.enabled, 'no');
      assert.strictEqual(word.textContent, '');
      await reply(calls[1]);
      assert.strictEqual(word.textContent, 'Saved');
      assert.strictEqual(box.checked, false);
      assert.strictEqual(calls.length, 2);
    """)


def test_enter_in_the_row_saves_without_leaving_the_page():
    run("""
      const event = form.fire('submit'); await flush();
      assert.strictEqual(event.prevented, true);
      assert.strictEqual(calls.length, 1);
      assert.strictEqual(calls[0].fields.enabled, 'no');
    """)


def test_the_row_keeps_save_only_without_scripts():
    row = re.search(r'\{% for s in v\.sources %\}(.*?)\{% endfor %\}', ADMIN, re.S)[1]
    assert re.search(r'<noscript><button class="bk-btn bk-quiet">Save<span', row)
    assert 'Save' not in re.sub(r'<noscript>.*?</noscript>', '', row, flags=re.S)
    assert re.search(r'<span[^>]*data-source-word[^>]*role="status"', row)
    assert re.search(r'<p[^>]*data-source-error[^>]*role="alert"', row)
    assert re.search(r'<button type="button"[^>]*data-source-retry hidden>Retry', row)


# ---------- the server ----------

@pytest.fixture
def server(monkeypatch):
    """The real write view in a bare app: (client, the positions written, a box for the error to raise)."""
    from brickwork.web import admin_ops, views
    written, fault = [], []

    def tools_write(name, **values):
        assert name == 'source'
        if fault:
            raise fault[0]
        written.append((values['source'], values['enabled']))

    monkeypatch.setattr(admin_ops, 'tools_write', tools_write)
    monkeypatch.setattr(views, '_same_origin', lambda: None)
    app = Flask(__name__)
    app.secret_key = 'test'
    app.add_url_rule('/manage/<page>', 'web.bw_admin', lambda page: page)
    app.add_url_rule('/manage/<page>', 'web.bw_admin_write', views.bw_admin_write.__wrapped__, methods=['POST'])
    client = app.test_client()
    with client.session_transaction() as session:
        session['bw_add_csrf'] = 'token'
    return client, written, fault


def send(client, **fields):
    return client.post('/manage/catalogues', data=dict(csrf_token='token', action='source', source='bricklink', **fields))


def test_the_position_sent_is_set_and_a_repeat_sets_the_same(server):
    client, written, _ = server
    for _ in range(2):
        response = send(client, enabled='no', reply='json')
        assert response.status_code == 200
        assert response.get_json() == dict(source='bricklink', enabled=False)
    assert written == [('bricklink', False)] * 2                           # set, never toggled
    with client.session_transaction() as session:
        assert not session.get('_flashes')                                 # the row says Saved; no notice waits for the next page


def test_the_plain_form_post_still_saves(server):
    client, written, _ = server
    for fields in (dict(enabled='yes'), {}):                               # an unchecked box sends nothing
        response = send(client, **fields)
        assert response.status_code == 302
        assert response.headers['Location'].endswith('/manage/catalogues')
    assert written == [('bricklink', True), ('bricklink', False)]


def test_a_script_post_without_a_position_is_refused(server):
    client, written, _ = server
    response = send(client, reply='json')
    assert response.status_code == 400 and response.get_json()['error']
    assert written == []


def test_refusals_and_faults_have_their_own_status(server):
    from brickwork.core import errors
    client, _, fault = server
    fault[:] = [errors.ValidationFailed('Unknown source')]
    response = send(client, enabled='yes', reply='json')
    assert response.status_code == 400
    assert 'Unknown source' in json.dumps(response.get_json())
    fault[:] = [sqlite3.OperationalError('database is locked')]
    response = send(client, enabled='yes', reply='json')
    assert response.status_code == 500
    assert 'locked' not in response.get_data(as_text=True)
