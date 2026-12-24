"""#1806: a time of day is sent as UTC, says so, and is written in the time zone of the device by static/web/toni/bw-time.js."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess

from markupsafe import Markup
import pytest

from brickwork.web.formatting import TIME_FORMS, local_time, short_date, short_stamp
from tests.rendered import need_node

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'static/web/toni/bw-time.js'

# A page with <time> elements, a fixed "now", and a part that arrives later through the observer.
PAGE = """
const fs = require('node:fs'), vm = require('node:vm');
const {now, later, times} = JSON.parse(process.argv[2]);
const element = ([datetime, form]) => ({nodeType: 1, attributes: {datetime, 'data-bw-time': form}, textContent: 'as sent',
  getAttribute(name) { return this.attributes[name]; }, matches: () => true, querySelectorAll: () => []});
const first = times.map(element), late = times.map(element), inside = times.map(element);
let changed, back, today = now;
class Clock extends Date { constructor(...given) { super(...(given.length ? given : [today])); } }
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {Date: Clock, document: {querySelectorAll: () => first, documentElement: {}, addEventListener: (name, act) => { back = act; }},
  MutationObserver: class { constructor(seen) { changed = seen; } observe() {} }});
changed([{addedNodes: [{nodeType: 3}, ...late, {nodeType: 1, matches: () => false, querySelectorAll: () => inside}]}]);
const words = list => JSON.stringify(list.map(e => e.textContent));
if (words(first) !== words(late) || words(first) !== words(inside)) throw new Error('a part that arrives later is written differently');
if (later) { today = later; back(); }
console.log(words(first));
"""


def on_device(zone, now, *times, later=None):
    done = subprocess.run([need_node(), '-e', PAGE, str(SCRIPT), json.dumps(dict(now=now, later=later, times=times))], capture_output=True, text=True,
                          env={**os.environ, 'TZ': zone})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_server_sends_utc_and_says_so():
    assert local_time('2026-10-14T21:10:33.000Z') == '<time datetime="2026-10-14T21:10:33Z" data-bw-time="stamp">14 Oct · 21:10 UTC</time>'
    assert local_time('2026-10-14T21:10:33+02:00', 'comma') == '<time datetime="2026-10-14T19:10:33Z" data-bw-time="comma">14 Oct, 19:10 UTC</time>'
    assert '>today, ' in short_date(datetime.now(timezone.utc), with_time=True)
    assert '>today, ' not in short_date(datetime.now(timezone.utc) - timedelta(days=1), with_time=True)
    assert short_stamp(None, True) == local_time('no time') == '—' and short_date('', True) == 'Date not recorded'


def test_a_plain_date_never_moves():
    assert short_date('2026-10-14') == '14 Oct 2026'
    assert '<time datetime="2026-10-14" data-bw-time="date">14 Oct' in short_stamp('2026-10-14')
    for zone in ('Pacific/Auckland', 'America/Los_Angeles'):
        assert on_device(zone, '2026-12-24T12:00:00Z', ['2026-10-14', 'date'], ['2025-10-16', 'date']) == ['14 Oct', '16 Oct 2025']


def test_a_date_of_another_year_names_the_year(monkeypatch):
    now = datetime(2027, 1, 1, 0, 30, tzinfo=timezone.utc)
    monkeypatch.setattr('brickwork.web.formatting.datetime', type('Clock', (datetime,), {'now': classmethod(lambda cls, zone=None: now)}))
    assert '>31 Dec 2026 · 23:50 UTC<' in short_stamp('2026-12-31T23:50:00Z', True) and '>01 Jan · 00:10 UTC<' in short_stamp('2027-01-01T00:10:00Z', True)
    assert '>31 Dec 2026<' in short_stamp('2026-12-31T23:50:00Z') and '>31 Dec 2026<' in short_stamp('2026-12-31') and '>01 Jan<' in short_stamp('2027-01-01')
    assert '>31 Dec 2026, 23:50 UTC<' in short_date('2026-12-31T23:50:00Z', with_time=True)


def test_the_year_is_the_one_on_the_device():
    """One moment around New Year: a device ahead of UTC is in 2027 already, one behind it still in 2026."""
    now, before, after = '2026-12-31T12:00:00Z', '2026-12-31T10:30:00Z', '2026-12-31T11:30:00Z'     # midnight in Auckland is 11:00 UTC
    assert on_device('Pacific/Auckland', now, [before, 'stamp'], [after, 'stamp'], [before, 'said'], [before, 'day'], ['2026-12-31', 'date']) == [
        '31 Dec 2026 · 23:30', '01 Jan · 00:30', '31 Dec 2026, 23:30', '31 Dec 2026', '31 Dec 2026']
    now = '2027-01-01T03:00:00Z'                                                                     # still the evening of the 31st in Los Angeles
    assert on_device('America/Los_Angeles', now, [before, 'stamp'], ['2027-01-01T02:00:00Z', 'comma'], ['2025-10-16T10:12:00Z', 'stamp']) == [
        '31 Dec · 02:30', '31 Dec, 18:00', '16 Oct 2025 · 03:12']


def test_a_device_ahead_of_utc_is_already_in_the_next_day():
    now, stamp = '2026-12-24T12:00:00Z', '2026-12-23T11:30:00Z'                    # Auckland is 13 hours ahead: 00:30 on the 24th, and now is 01:00 on the 25th
    assert on_device('Pacific/Auckland', now, [stamp, 'stamp'], [stamp, 'day'], [stamp, 'iso'], [stamp, 'said'], ['2026-12-24T11:05:00Z', 'said'],
                     ['2026-12-24T10:55:00Z', 'said'], ['2026-12-24T11:05:00Z', 'saved']) == [
        '24 Dec · 00:30', '24 Dec', '2026-12-24 · 00:30', '24 Dec, 00:30', 'today, 00:05', '24 Dec, 23:55', '00:05']


def test_a_device_behind_utc_is_still_in_the_day_before():
    now, stamp = '2027-01-01T03:00:00Z', '2027-01-01T02:15:00Z'                    # Los Angeles is 8 hours behind: 18:15 on the last day of the year
    assert on_device('America/Los_Angeles', now, [stamp, 'comma'], [stamp, 'iso'], [stamp, 'said'], ['2026-12-31T07:59:00Z', 'said'],
                     ['2026-12-31T07:59:00Z', 'saved']) == [
        '31 Dec, 18:15', '2026-12-31 · 18:15', 'today, 18:15', '30 Dec, 23:59', '30 Dec, 23:59']


@pytest.mark.parametrize('now', ['2026-10-04T09:00:00Z', '2026-10-05T09:00:00Z', '2027-02-05T09:00:00Z'])
def test_on_a_utc_device_only_the_word_utc_goes(now):
    """The script knows every form the server sends, and writes it the same way."""
    stamp = '2026-10-04T07:05:00Z'
    at = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    then = datetime.fromisoformat(now.replace('Z', '+00:00'))
    assert on_device('UTC', now, *([stamp[:10] if form == 'date' else stamp, form] for form in TIME_FORMS)) == [write(at, then) for write in TIME_FORMS.values()]


def test_a_page_left_open_over_new_year_is_right_when_it_is_seen_again():
    time = ['2026-12-31T21:00:00Z', 'said']
    assert on_device('UTC', '2026-12-31T22:00:00Z', time) == ['today, 21:00']
    assert on_device('UTC', '2026-12-31T22:00:00Z', time, later='2027-01-01T08:00:00Z') == ['31 Dec 2026, 21:00']


def test_every_page_with_the_base_template_loads_the_script():
    assert "bw_static('web/toni/bw-time.js')" in (ROOT / 'templates/web/toni/base.html').read_text(encoding='utf-8') and SCRIPT.is_file()


def test_no_template_cuts_a_time_out_of_a_stored_value():
    """`x_at[:16]` shows UTC without saying so: use toni_local_time."""
    found = [f'{p.name}:{n}' for p in (ROOT / 'templates').rglob('*.html') for n, line in enumerate(p.read_text(encoding='utf-8').splitlines(), 1)
             if re.search(r'_at\[:1[69]\]', line)]
    assert not found


def test_the_manage_pages_keep_a_time_a_time_and_still_redact_it():
    """admin.display cleans every text of a Manage page: the start time of a bulk action was shown as code after it."""
    from brickwork.core import admin
    shown = admin.display(dict(at=local_time('2026-10-12T08:00:00Z'), note='<b>key-1234</b>', kept=Markup('<i>{}</i>').format('key-1234')), ['key-1234'])
    assert Markup('{at}').format(**shown).startswith('<time ')
    assert 'key-1234' not in shown['note'] + shown['kept']
    assert not hasattr(shown['note'], '__html__') and str(Markup('{note}').format(**shown)).startswith('&lt;b&gt;')


@pytest.mark.parametrize('retry_at, when', [
    ('2026-10-28T00:00:00', '2026-10-28 00:00'), ('2026-10-28T00:00:00.000Z', '2026-10-28 00:00'), ('2026-10-28T01:30:00+02:00', '2026-10-27 23:30'),
    (None, 'midnight'), ('', 'midnight')])
def test_a_used_up_budget_says_utc_once_everywhere(retry_at, when):
    from brickwork.core.sources.base import WaitingForBudget
    from brickwork.core.sync import bricklink_run, run
    from brickwork.web import sync_views
    exc = WaitingForBudget(retry_at=retry_at)
    said = f' is paused: the daily budget is used up. Try again after {when} UTC.'
    assert bricklink_run._message(exc) == 'BrickLink' + said
    assert run._message(exc, 'brickset') == sync_views._message(exc, 'brickset') == 'Brickset' + said
