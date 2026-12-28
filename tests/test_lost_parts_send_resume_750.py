"""The Lost Parts send with its lock off (#1960 part A): the id lookup while planning, a cut-off send that settles, and the end of a job the
lock came in front of. Every end state is read from the fake's own list."""
import json
from urllib.parse import parse_qs

import pytest
from werkzeug.datastructures import MultiDict

from brickwork.core import sync
from brickwork.core.sources import base, rebrickable
from brickwork.core.sync import adapters, lost_parts_send, run as sync_run, run_job
from tests.app4 import app4, client  # noqa: F401
from tests.test_bw_sync_lost_parts import copy_of, raw
from tests.test_sync_rebrickable_page import connected, db_of, pair, remote, soup, start  # noqa: F401

SET = '1000-1'
KEY = lost_parts_send.row_key(SET, '3001', 4, False)
OTHER = lost_parts_send.row_key(SET, '3023', 15, False)
PAST = '2026-01-01T00:00:00.000Z'
SECOND = '2000-1'
SECOND_KEY = lost_parts_send.row_key(SECOND, '3023', 15, False)
NOT_YET = 'Rebrickable inventory part id unknown: not looked up yet. Start a new run to go on.'


class Crash(BaseException):
    """The process dies: nothing may catch this."""


class Stateful:
    """The fake Rebrickable with a Lost Parts list that changes, and the set part lists."""

    def __init__(self, remote):  # noqa: F811
        self.remote = remote
        self.catalogue = {1: (SET, '3001', 4, False)}      # inventory part id -> the part it stands for
        self.next_id = 500
        self.lookups = self.reads = 0
        self.asked = []      # (set, page) of each part list request
        self.per_page, self.endless = None, False
        self.posts, self.deletes = [], []
        self.refuse = set()
        self.crash = None      # (method, 'before' or 'after' the call takes effect), used once

    def _die(self, method, when):
        if self.crash == (method, when):
            self.crash = None
            raise Crash()

    def __call__(self, request):
        url = request.full_url.split('?')[0]
        method = request.get_method()
        if '/lego/sets/' in url and url.endswith('/parts/'):
            self.lookups += 1
            set_no = url.rstrip('/').split('/')[-2]
            page = int(parse_qs(request.full_url.partition('?')[2])['page'][0])
            self.asked.append((set_no, page))
            results = [dict(inv_part_id=n, part=dict(part_num=p), color=dict(id=c), is_spare=s)
                       for n, (found, p, c, s) in self.catalogue.items() if found == set_no]
            size = self.per_page or len(results) or 1
            more = self.endless or page * size < len(results)
            return dict(next='more' if more else None, results=results[(page - 1) * size:page * size])
        parts = url.split('/api/v3/users/', 1)[-1].strip('/').split('/')[1:]
        if not parts or parts[0] != 'lost_parts':
            return self.remote(request)
        if method == 'GET':
            self.reads += 1
            return self.remote(request)
        self._die(method, 'before')
        reply = self._add(request) if method == 'POST' else self._remove(int(parts[1]))
        self._die(method, 'after')
        return reply

    def list_entry(self, inv, quantity):
        set_no, part, colour, spare = self.catalogue[inv]
        self.next_id += 1
        entry = raw(set_no, part, colour, quantity, spare=spare, number=self.next_id)
        entry['inv_part']['inv_part_id'] = inv
        self.remote.lost.append(entry)
        return entry

    def _add(self, request):
        form = parse_qs(request.data.decode())
        inv, quantity = int(form['inv_part_id'][0]), int(form['lost_quantity'][0])
        if inv in self.refuse or any(e.get('inv_part', {}).get('inv_part_id') == inv for e in self.remote.lost):
            return {'non_field_errors': ['already exists']}
        self.posts.append((inv, quantity))
        return {'lost_part_id': self.list_entry(inv, quantity)['lost_part_id']}

    def _remove(self, lost_id):
        kept = [e for e in self.remote.lost if e['lost_part_id'] != lost_id]
        if len(kept) == len(self.remote.lost):
            return {'detail': 'Not found.'}
        self.remote.lost = kept
        self.deletes.append(lost_id)
        return ''

    def listed(self):
        return sorted((e['inv_part']['inv_part_id'], e['lost_quantity']) for e in self.remote.lost if 'inv_part' in e)


@pytest.fixture
def fake(remote, monkeypatch):  # noqa: F811
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', False)
    stateful = Stateful(remote)
    monkeypatch.setattr(adapters, 'transport', stateful)
    return stateful


@pytest.fixture
def csrf(client, pair, fake):  # noqa: F811
    return connected(client, pair)


def owing(pair, fake, *, listed=None, marks=(('3001', '4', 3),)):  # noqa: F811
    """A copy of the set that misses parts, and what Rebrickable lists for 3001 (`listed`: its count, or None)."""
    with db_of(pair) as db:
        copy_of(db, SET, marks=list(marks))
    fake.remote.lists[1] = {SET: 1}
    fake.remote.lost = []
    if listed:
        fake.remote.lost = [raw(SET, '3001', 4, listed, number=1)]


def two_owing(pair, fake):  # noqa: F811
    """Two parts of the set are missing (two of 3001, one of 3023) and neither is listed: the keys of their rows."""
    owing(pair, fake, marks=(('3001', '4', 2), ('3023', '15', 1)))
    fake.catalogue = {1: (SET, '3001', 4, False), 2: (SET, '3023', 15, False)}
    return [KEY, OTHER]


def planned(client, csrf, rule='per_part'):  # noqa: F811
    return start(client, csrf, lost_dir='to', owned_dir='off', wishlist_dir='off', send_rule=rule)


def queued(pair, run_id, keys=(KEY,)):  # noqa: F811
    with db_of(pair) as db:
        return run_job.queue(db, run_id, MultiDict([('lostsend', k) for k in keys]))


def drain(pair):  # noqa: F811
    with db_of(pair) as db:
        run_job.drain(db)


def crash(pair):  # noqa: F811
    with pytest.raises(Crash):
        drain(pair)


def stage_of(pair, run_id):  # noqa: F811
    with db_of(pair) as db:
        return sync_run.load(db, run_id)[0]['stages']['lost_out']


def rows_of(pair, run_id):  # noqa: F811
    with db_of(pair) as db:
        return {r['key']: r for r in sync_run.load(db, run_id)[0]['lost_out']['rows']}


def job_of(pair, job_id):  # noqa: F811
    with db_of(pair) as db:
        job = db.execute('SELECT state, error FROM job WHERE id=?', (job_id,)).fetchone()
        step = db.execute("SELECT state, count, error FROM job_step WHERE job_id=? AND name='lost_out'", (job_id,)).fetchone()
        return dict(job), dict(step)


def named(stage, had='had 1.'):
    reason = stage['failed'][0]['reason']
    return '3001' in reason and SET in reason and had in reason


def test_ids_are_looked_up_once_per_set_while_planning(client, csrf, fake, pair):  # noqa: F811
    keys = two_owing(pair, fake)
    run_id = planned(client, csrf)
    assert fake.lookups == 1
    assert all(rows_of(pair, run_id)[k]['tickable'] for k in keys)
    with db_of(pair) as db:
        assert db.execute("SELECT count(*) FROM source_record WHERE source='rebrickable' AND kind=?", (f'/sets/{SET}/parts/',)).fetchone()[0] == 1
    again = planned(client, csrf)
    assert fake.lookups == 1 and all(rows_of(pair, again)[k]['tickable'] for k in keys)
    queued(pair, run_id, keys)
    drain(pair)
    assert fake.listed() == [(1, 2), (2, 1)] and fake.lookups == 1


def test_a_kept_list_resolves_with_the_budget_used_up(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    keys = two_owing(pair, fake)
    planned(client, csrf)
    real = adapters.RebrickableUser.lost_parts

    def read_then_spent(self):
        found = real(self)
        self.daily_budget = 0
        return found

    monkeypatch.setattr(adapters.RebrickableUser, 'lost_parts', read_then_spent)
    run_id = planned(client, csrf)
    assert fake.lookups == 1 and all(rows_of(pair, run_id)[k]['tickable'] for k in keys)


def second_set(monkeypatch, *, blocked=False, own_set=True):
    """The row of 3023 goes to a set of its own (`own_set`) and, when `blocked`, misses more than one copy's line holds."""
    real_plan, real_translate = sync_run._plan_lost, sync.translate

    def translate(db, numbers, *args, **kwargs):
        numbers = set(numbers)
        out = real_translate(db, {SET if n == SECOND else n for n in numbers}, *args, **kwargs)
        return {**out, SECOND: out.get(SET)} if SECOND in numbers else out

    def plan(db, read):
        found = {((SET, *k[1:]) if k[0] == SECOND else k): v for k, v in (read.get('inv_parts') or {}).items()}
        out = real_plan(db, dict(read, inv_parts=found))
        for row in out['rows']:
            if row['part_no'] != '3023':
                continue
            if own_set:
                row.update(set_no=SECOND, key=SECOND_KEY)
            if blocked:
                row.update(after=99, copies=row['copies'] * 2)
        return out

    monkeypatch.setattr(sync, 'translate', translate)
    monkeypatch.setattr(sync_run, '_plan_lost', plan)


def test_the_lookups_of_a_run_stop_at_the_limit_and_a_new_run_goes_on(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    two_owing(pair, fake)
    fake.catalogue[2] = (SECOND, '3023', 15, False)
    second_set(monkeypatch)
    monkeypatch.setattr(lost_parts_send, 'LOOKUP_CAP', 1)
    first = planned(client, csrf)
    rows = rows_of(pair, first)
    assert fake.asked == [(SET, 1)] and rows[KEY]['tickable']
    assert not rows[SECOND_KEY]['tickable'] and rows[SECOND_KEY]['reason'] == NOT_YET
    assert client.get(f'/workbench/sync/rebrickable/run/{first}/preview').status_code == 200
    run_id = planned(client, csrf)
    assert fake.asked == [(SET, 1), (SECOND, 1)] and all(rows_of(pair, run_id)[k]['tickable'] for k in (KEY, SECOND_KEY))
    queued(pair, run_id, (KEY, SECOND_KEY))
    drain(pair)
    assert fake.listed() == [(1, 2), (2, 1)]


def test_an_incomplete_kept_list_is_not_used_and_the_next_run_asks_the_missing_page(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    keys = two_owing(pair, fake)
    fake.per_page = 1
    monkeypatch.setattr(lost_parts_send, 'LOOKUP_CAP', 1)
    first = planned(client, csrf)
    assert fake.asked == [(SET, 1)]
    assert [rows_of(pair, first)[k]['reason'] for k in keys] == [NOT_YET, NOT_YET]
    run_id = planned(client, csrf)
    assert fake.asked == [(SET, 1), (SET, 2)] and all(rows_of(pair, run_id)[k]['tickable'] for k in keys)


@pytest.mark.parametrize('own_set', [True, False])
def test_no_lookup_is_spent_on_a_blocked_row(client, csrf, fake, pair, monkeypatch, own_set):  # noqa: F811
    two_owing(pair, fake)
    if own_set:
        fake.catalogue[2] = (SECOND, '3023', 15, False)
    second_set(monkeypatch, blocked=True, own_set=own_set)
    run_id = planned(client, csrf)
    rows = rows_of(pair, run_id)
    blocked = rows[SECOND_KEY if own_set else OTHER]
    assert fake.asked == [(SET, 1)] and rows[KEY]['tickable']
    assert not blocked['tickable'] and blocked['reason'].startswith('The copies together miss 99')


def test_every_page_of_a_set_part_list_is_used(client, csrf, fake, pair):  # noqa: F811
    keys = two_owing(pair, fake)
    fake.per_page = 1
    run_id = planned(client, csrf)
    assert fake.asked == [(SET, 1), (SET, 2)] and all(rows_of(pair, run_id)[k]['tickable'] for k in keys)


def test_a_set_part_list_without_an_end_leaves_a_preview(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake)
    fake.endless = True
    monkeypatch.setattr(rebrickable, 'SET_PART_PAGES', 3)
    run_id = planned(client, csrf)
    assert fake.lookups == 3 and rows_of(pair, run_id)[KEY]['reason'] == lost_parts_send.UNKNOWN_ID
    assert client.get(f'/workbench/sync/rebrickable/run/{run_id}/preview').status_code == 200


@pytest.mark.parametrize('set_no', ['', '.', '..', '1000/1'])
def test_what_is_no_set_number_makes_no_call(client, csrf, fake, pair, set_no):  # noqa: F811
    with db_of(pair) as db:
        with pytest.raises(ValueError):
            adapters.adapter(db, 'rebrickable', fake).set_parts(set_no)
    assert fake.lookups == 0


def test_a_row_tried_again_after_a_pause_and_cut_off_says_so_afresh(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    keys = two_owing(pair, fake)
    run_id = planned(client, csrf)
    job_id = queued(pair, run_id, keys)
    fake.refuse = {1}
    with db_of(pair) as db:
        used = db.execute("SELECT max(used) FROM source_budget WHERE source='rebrickable'").fetchone()[0]
    monkeypatch.setenv('BW_REBRICKABLE_DAILY_BUDGET', str(used + 1))      # the first row's call, and no more
    drain(pair)
    first = rows_of(pair, run_id)[KEY]
    assert job_of(pair, job_id)[0]['state'] == 'waiting_for_budget' and first['outcome'] == 'failed' and first['reason']
    monkeypatch.setenv('BW_REBRICKABLE_DAILY_BUDGET', '1000')
    with db_of(pair) as db:
        db.execute('UPDATE job SET retry_at=? WHERE id=?', (PAST, job_id))
        db.commit()

    def marks_then_fails(db, sender, plan, ticked=None, **kwargs):
        sender.mark(next(r for r in plan['rows'] if r['key'] in set(ticked)))
        raise RuntimeError('boom')

    monkeypatch.setattr(lost_parts_send, 'apply', marks_then_fails)
    drain(pair)
    said = f'Part 3001 of set {SET}: the send was cut off. Rebrickable had 0. Check it there.'
    assert said != first['reason'] and rows_of(pair, run_id)[KEY]['reason'] == said


def test_a_used_up_budget_leaves_a_preview_that_says_why(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    real = adapters.RebrickableUser.lost_parts

    def read_then_spent(self):
        found = real(self)
        self.daily_budget = 0
        return found

    monkeypatch.setattr(adapters.RebrickableUser, 'lost_parts', read_then_spent)
    owing(pair, fake)
    run_id = planned(client, csrf)
    row = rows_of(pair, run_id)[KEY]
    assert not row['tickable'] and 'daily budget is used up' in row['reason']
    page = client.get(f'/workbench/sync/rebrickable/run/{run_id}/preview')
    assert page.status_code == 200 and 'daily budget is used up' in soup(page).get_text()
    assert fake.lookups == 0 and fake.posts == []


@pytest.mark.parametrize('at', [('DELETE', 'before'), ('DELETE', 'after'), ('POST', 'after')])
def test_a_change_cut_off_ends_at_the_new_count_once(client, csrf, fake, pair, at):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    queued(pair, run_id)
    fake.crash = at
    crash(pair)
    drain(pair)
    assert fake.listed() == [(1, 3)] and len(fake.posts) == 1 and len(fake.deletes) == 1
    assert stage_of(pair, run_id)['status'] == 'done' and 'tried' not in rows_of(pair, run_id)[KEY]


@pytest.mark.parametrize('when', ['before', 'after'])
def test_an_add_cut_off_ends_with_one_entry(client, csrf, fake, pair, when):  # noqa: F811
    owing(pair, fake)
    run_id = planned(client, csrf)
    queued(pair, run_id)
    fake.crash = ('POST', when)
    crash(pair)
    drain(pair)
    assert fake.listed() == [(1, 3)] and len(fake.posts) == 1
    assert stage_of(pair, run_id)['status'] == 'done'


@pytest.mark.parametrize('when', ['before', 'after'])
def test_a_remove_cut_off_ends_with_no_entry(client, csrf, fake, pair, when):  # noqa: F811
    owing(pair, fake, listed=1, marks=())
    run_id = planned(client, csrf, rule='everything')
    queued(pair, run_id)
    fake.crash = ('DELETE', when)
    crash(pair)
    drain(pair)
    assert fake.listed() == [] and len(fake.deletes) == 1 and fake.posts == []
    assert stage_of(pair, run_id)['status'] == 'done'


def test_the_old_count_put_back_under_a_new_id_is_replaced(client, csrf, fake, pair):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    queued(pair, run_id)
    fake.crash = ('DELETE', 'after')
    crash(pair)
    fake.list_entry(1, 1)
    drain(pair)
    assert fake.listed() == [(1, 3)]
    assert stage_of(pair, run_id)['status'] == 'done'


def test_add_only_leaves_another_count_and_says_so(client, csrf, fake, pair):  # noqa: F811
    owing(pair, fake)
    run_id = planned(client, csrf, rule='add_only')
    queued(pair, run_id)
    fake.crash = ('POST', 'before')
    crash(pair)
    fake.list_entry(1, 2)
    drain(pair)
    assert fake.listed() == [(1, 2)] and fake.posts == [] and fake.deletes == []
    stage = stage_of(pair, run_id)
    said = f'Rebrickable lists 2 of part 3001 of set {SET}. Add only removes nothing, so it was not sent.'
    assert stage['status'] == 'failed' and stage['message'] == said and stage['failed'][0]['reason'] == said


@pytest.mark.parametrize('rule', ['per_part', 'per_set', 'everything'])
def test_an_add_now_listed_with_another_count_is_refused_under_every_rule(client, csrf, fake, pair, rule):  # noqa: F811
    owing(pair, fake)
    run_id = planned(client, csrf, rule=rule)
    queued(pair, run_id)
    fake.crash = ('POST', 'before')
    crash(pair)
    fake.list_entry(1, 2)
    drain(pair)
    assert fake.listed() == [(1, 2)] and fake.posts == [] and fake.deletes == []
    said = f'Rebrickable lists 2 of part 3001 of set {SET}, so it was not sent.'
    stage = stage_of(pair, run_id)
    assert stage['failed'][0]['reason'] == said and stage['message'] == said


def test_settle_changes_the_mark_with_the_old_count():
    row = dict(state='change', set_no=SET, part_no='3001', before=1, after=3, ids=[1], tried=dict(set_no=SET, part_no='3001', before=1))
    assert lost_parts_send.settle(row, dict(ids=[7], quantity=2), 'per_part') is None
    assert row['before'] == 2 and row['tried'] == dict(set_no=SET, part_no='3001', before=2)


def refuse_store(db, plan, **kwargs):
    raise OSError('disk full')


def test_a_row_that_cannot_be_marked_again_keeps_its_mark(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    queued(pair, run_id)
    fake.crash = ('DELETE', 'after')
    crash(pair)
    real = sync_run._Recorder.mark

    def refused(self, row):
        with monkeypatch.context() as patch:
            patch.setattr(sync, '_store_plan', refuse_store)
            real(self, row)

    monkeypatch.setattr(sync_run._Recorder, 'mark', refused)
    drain(pair)
    stage = stage_of(pair, run_id)
    assert named(stage) and stage['failed'][0]['reason'] != lost_parts_send.NOT_MARKED
    assert rows_of(pair, run_id)[KEY]['tried'] == dict(part_no='3001', set_no=SET, before=1)
    assert fake.posts == []


def test_a_mark_that_cannot_be_saved_restores_the_earlier_one(monkeypatch):
    earlier = dict(part_no='3001', set_no=SET, before=1)
    row = dict(key=KEY, tried=dict(earlier), outcome='failed', reason='Refused earlier.')
    run = dict(lost_out=dict(rows=[dict(row)]))
    monkeypatch.setattr(sync, '_store_plan', refuse_store)
    with pytest.raises(OSError):
        sync_run._Recorder(None, None, run).mark(dict(key=KEY, part_no='3001', set_no=SET, before=2))
    assert run['lost_out']['rows'][0] == row


def test_a_stop_does_not_overwrite_why_a_marked_row_failed():
    row = dict(key=KEY, set_no=SET, part_no='3001', tried=dict(part_no='3001', set_no=SET, before=0), outcome='failed', reason='Listed with another count.')
    assert sync_run._fail_tried(dict(lost_out=dict(rows=[row])), [KEY]) == ['Listed with another count.']
    assert row['reason'] == 'Listed with another count.'


def test_a_cut_off_stage_counts_and_lists_every_failed_row(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    keys = two_owing(pair, fake)
    run_id = planned(client, csrf)
    queued(pair, run_id, keys)
    with db_of(pair) as db:
        run = sync_run.load(db, run_id)[0]
        by_key = {r['key']: r for r in run['lost_out']['rows']}
        by_key[KEY].update(outcome='failed', reason='Refused earlier.')
        by_key[OTHER]['tried'] = dict(part_no='3023', set_no=SET, before=0)
        run['stages'] = {'lost_out': dict(status='started')}
        sync._store_plan(db, run)
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', True)
    drain(pair)
    stage = stage_of(pair, run_id)
    assert stage['counts'] == dict(sent=0, failed=2, waiting=0)
    assert [f['key'] for f in stage['failed']] == keys
    assert stage['failed'][0]['reason'] == 'Refused earlier.' and 'cut off' in stage['failed'][1]['reason']


def test_a_stop_while_waiting_for_the_budget_leaves_nothing_waiting(client, csrf, fake, pair):  # noqa: F811
    keys = two_owing(pair, fake)
    run_id = planned(client, csrf)
    job_id = queued(pair, run_id, keys)
    with db_of(pair) as db:
        run = sync_run.load(db, run_id)[0]
        by_key = {r['key']: r for r in run['lost_out']['rows']}
        by_key[KEY].update(outcome='waiting', gone='It may be gone.')
        by_key[OTHER]['outcome'] = 'waiting'
        run['stages'] = {'lost_out': dict(status='waiting', counts=dict(sent=0, failed=0, waiting=2), message='Rebrickable is paused: 2 Lost Parts wait.')}
        sync._store_plan(db, run)
        db.execute("UPDATE job SET state='waiting_for_budget', retry_at=? WHERE id=?", (PAST, job_id))
        db.execute("UPDATE job_step SET state='waiting_for_budget' WHERE job_id=?", (job_id,))
        db.commit()
        run_job.request_stop(db, run_id)
    drain(pair)
    stage = stage_of(pair, run_id)
    assert stage['status'] == 'stopped' and stage['counts'] == dict(sent=0, failed=2, waiting=0)
    assert [f['reason'] for f in stage['failed']] == ['Stopped at your request. It may be gone.', 'Stopped at your request']
    assert stage['message'] == 'Stopped at your request. It may be gone.' and fake.posts == []


def test_a_call_that_cannot_be_made_fails_the_rows_left(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    keys = two_owing(pair, fake)
    run_id = planned(client, csrf)
    queued(pair, run_id, keys)
    fake.crash = ('POST', 'before')
    crash(pair)
    fake.list_entry(1, 5)      # the settle refuses the first row

    def unreachable(*args, **kwargs):
        raise adapters.SourceError('down')

    monkeypatch.setattr(lost_parts_send, 'apply', unreachable)
    drain(pair)
    rows, stage = rows_of(pair, run_id), stage_of(pair, run_id)
    assert rows[KEY]['outcome'] == 'failed' and 'lists 5' in rows[KEY]['reason']
    assert rows[OTHER]['outcome'] == 'failed' and 'could not be reached' in rows[OTHER]['reason']
    assert stage['counts'] == dict(sent=0, failed=2, waiting=0) and 'could not be reached' in stage['message']


def test_a_cut_off_stage_reads_the_list_once_and_sends_the_unmarked_row(client, csrf, fake, pair):  # noqa: F811
    keys = two_owing(pair, fake)
    run_id = planned(client, csrf)
    queued(pair, run_id, keys)
    fake.crash = ('POST', 'after')
    crash(pair)
    fake.reads = 0
    drain(pair)
    assert fake.reads == 1 and fake.listed() == [(1, 2), (2, 1)] and len(fake.posts) == 2
    assert stage_of(pair, run_id)['counts'] == dict(sent=2, failed=0, waiting=0)


def test_a_budget_used_up_at_the_settling_read_waits_and_finishes_once(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    job_id = queued(pair, run_id)
    fake.crash = ('DELETE', 'after')
    crash(pair)
    with db_of(pair) as db:
        used = db.execute("SELECT max(used) FROM source_budget WHERE source='rebrickable'").fetchone()[0]
    monkeypatch.setenv('BW_REBRICKABLE_DAILY_BUDGET', str(used))
    drain(pair)
    assert job_of(pair, job_id)[0]['state'] == 'waiting_for_budget' and rows_of(pair, run_id)[KEY]['tried']
    assert fake.posts == []
    monkeypatch.setenv('BW_REBRICKABLE_DAILY_BUDGET', '1000')
    with db_of(pair) as db:
        db.execute('UPDATE job SET retry_at=? WHERE id=?', (PAST, job_id))
        db.commit()
    drain(pair)
    drain(pair)
    assert fake.listed() == [(1, 3)] and len(fake.posts) == 1


def test_a_remove_that_gets_no_answer_keeps_the_mark_and_names_the_row(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    queued(pair, run_id)
    real = fake._remove

    def applied_then_silent(lost_id):
        real(lost_id)
        raise TimeoutError()

    monkeypatch.setattr(fake, '_remove', applied_then_silent)
    drain(pair)
    row, stage = rows_of(pair, run_id)[KEY], stage_of(pair, run_id)
    assert fake.listed() == [] and fake.posts == []
    assert row['outcome'] == 'failed' and row['tried']['before'] == 1 and named(stage)


def test_a_put_back_that_gets_no_answer_keeps_the_mark(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    queued(pair, run_id)
    real, adds = fake._add, []

    def refused_then_silent(request):
        adds.append(1)
        if len(adds) == 1:
            return {'detail': 'refused'}
        real(request)
        raise TimeoutError()

    monkeypatch.setattr(fake, '_add', refused_then_silent)
    drain(pair)
    row = rows_of(pair, run_id)[KEY]
    assert fake.listed() == [(1, 1)] and len(adds) == 2
    assert row['outcome'] == 'failed' and row['tried']['before'] == 1 and named(stage_of(pair, run_id), 'it had 1.')


@pytest.mark.parametrize('error', [adapters.WaitingForBudget(), adapters.KeyRejected('refused')])
def test_the_settling_read_and_the_lock_leave_an_earlier_reason(client, csrf, fake, pair, monkeypatch, error):  # noqa: F811
    keys = two_owing(pair, fake)
    run_id = planned(client, csrf)

    def no_read(self):
        raise error

    monkeypatch.setattr(adapters.RebrickableUser, 'lost_parts', no_read)
    with db_of(pair) as db:
        run = sync_run.load(db, run_id)[0]
        run['job_form'] = dict(lostsend=keys)
        rows = {r['key']: r for r in run['lost_out']['rows']}
        rows[KEY].update(outcome='failed', reason='Rebrickable lists 2.', tried=dict(part_no='3001', set_no=SET, before=0))
        sync_run._settle_tried(db, run, keys, None, None, None)
        assert (rows[KEY]['outcome'], rows[KEY]['reason']) == ('failed', 'Rebrickable lists 2.')
        assert rows[OTHER]['outcome'] == ('waiting' if isinstance(error, adapters.WaitingForBudget) else 'failed')
        stage = sync_run.lost_out_unavailable(run, {})
    assert rows[KEY]['reason'] == 'Rebrickable lists 2.' and 'Rebrickable lists 2.' in stage['message']


def test_an_unreadable_list_names_the_marked_row_and_sends_the_other(client, csrf, fake, pair):  # noqa: F811
    keys = two_owing(pair, fake)
    run_id = planned(client, csrf)
    queued(pair, run_id, keys)
    fake.crash = ('POST', 'before')
    crash(pair)
    fake.remote.lost.append({'lost_part_id': 999})
    drain(pair)
    assert fake.listed() == [(2, 1)]
    stage = stage_of(pair, run_id)
    assert stage['status'] == 'partial' and named(stage, 'had 0.')


def test_an_unexpected_error_after_the_remove_names_the_row(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    queued(pair, run_id)

    def removes_then_fails(db, sender, plan, ticked=None, **kwargs):
        row = next(r for r in plan['rows'] if r['key'] in set(ticked))
        sender.mark(row)
        sender.lost_part_remove(row['ids'][0])
        raise RuntimeError('boom')

    monkeypatch.setattr(lost_parts_send, 'apply', removes_then_fails)
    drain(pair)
    stage = stage_of(pair, run_id)
    assert fake.listed() == [] and stage['status'] == 'failed' and stage['message'] == sync_run.INTERRUPTED_MESSAGE and named(stage)


def test_the_lock_back_on_after_a_crash_names_the_row_and_sends_nothing(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    job_id = queued(pair, run_id)
    fake.crash = ('DELETE', 'after')
    crash(pair)
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', True)
    drain(pair)
    assert fake.listed() == [] and fake.posts == [] and named(stage_of(pair, run_id))
    job, step = job_of(pair, job_id)
    assert 'may be gone' in job['error'] and (step['state'], step['count']) == ('failed', 0)


def forget_before(pair, run_id):  # noqa: F811
    """The stored run's planned row no longer knows the old count."""
    with db_of(pair) as db:
        run = sync_run.load(db, run_id)[0]
        next(r for r in run['lost_out']['rows'] if r['key'] == KEY).pop('before')
        sync._store_plan(db, run)


def test_a_row_with_no_known_old_count_is_sent(client, csrf, fake, pair):  # noqa: F811
    owing(pair, fake)
    run_id = planned(client, csrf)
    queued(pair, run_id)
    forget_before(pair, run_id)
    drain(pair)
    assert fake.listed() == [(1, 3)] and len(fake.posts) == 1
    assert stage_of(pair, run_id)['status'] == 'done'


def test_a_cut_off_row_with_no_known_old_count_says_nothing_of_it(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake)
    run_id = planned(client, csrf)
    queued(pair, run_id)
    forget_before(pair, run_id)
    fake.crash = ('POST', 'after')
    crash(pair)
    assert rows_of(pair, run_id)[KEY]['tried'] == dict(part_no='3001', set_no=SET, before=None)
    assert fake.listed() == [(1, 3)]
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', True)
    drain(pair)
    reason = stage_of(pair, run_id)['failed'][0]['reason']
    assert '3001' in reason and SET in reason and 'the send was cut off' in reason
    assert not any(word in reason for word in ('Rebrickable had', 'None'))


@pytest.mark.parametrize('before,ending', [
    (None, 'Check it on Rebrickable.'),
    (0, 'Rebrickable had 0. Check it there.'),
    (1, 'Rebrickable had 1. Check it there.'),
])
def test_the_cut_off_text(before, ending):
    row = dict(part_no='3001', set_no=SET, before=before)
    assert lost_parts_send.cut_off_text(row) == f'Part 3001 of set {SET}: the send was cut off. {ending}'


def test_no_call_goes_out_when_the_mark_cannot_be_saved(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    queued(pair, run_id)
    real = sync._store_plan

    def refuses_a_mark(db, plan, **kwargs):
        if any(r.get('tried') for r in (plan.get('lost_out') or {}).get('rows', ())):
            raise OSError('disk full')
        return real(db, plan, **kwargs)

    monkeypatch.setattr(sync, '_store_plan', refuses_a_mark)
    drain(pair)
    assert fake.posts == [] and fake.deletes == [] and fake.listed() == [(1, 1)]
    assert stage_of(pair, run_id)['failed'][0]['reason'] == lost_parts_send.NOT_MARKED


def test_the_mark_and_the_result_of_a_row_are_written_durably(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake)
    run_id = planned(client, csrf)
    queued(pair, run_id)
    real = sync._write_atomic
    writes = []      # (the run's row as written, durable)

    def record(root, name, text, durable=False, prefix=None):
        if name == run_id + '.json':
            writes.append((next(r for r in json.loads(text)['lost_out']['rows'] if r['key'] == KEY), durable))
        return real(root, name, text, durable=durable, prefix=prefix)

    monkeypatch.setattr(sync, '_write_atomic', record)
    drain(pair)
    assert next(durable for row, durable in writes if row.get('tried')) is True
    assert next(durable for row, durable in writes if row.get('outcome') == 'sent') is True
    assert writes[-1][1] is False      # the stage's own write is an ordinary one


@pytest.mark.parametrize('how', ['job', 'one call'])
@pytest.mark.parametrize('refused,status', [({1, 2}, 'failed'), ({1}, 'partial')])
def test_refused_rows(client, csrf, fake, pair, how, refused, status):  # noqa: F811
    keys = two_owing(pair, fake)
    run_id = planned(client, csrf)
    fake.refuse = refused
    if how == 'job':
        queued(pair, run_id, keys)
        drain(pair)
    else:
        with db_of(pair) as db:
            sync_run.apply(db, run_id, MultiDict([('lostsend', k) for k in keys]))
    stage = stage_of(pair, run_id)
    assert stage['status'] == status and fake.listed() == ([] if len(refused) == 2 else [(2, 1)])
    assert status != 'failed' or stage['message']


@pytest.mark.parametrize('stop', [False, True])
def test_a_queued_job_the_lock_came_in_front_of_says_so(client, csrf, fake, pair, monkeypatch, stop):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    job_id = queued(pair, run_id)
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', True)
    if stop:
        with db_of(pair) as db:
            run_job.request_stop(db, run_id)
    drain(pair)
    job, step = job_of(pair, job_id)
    stage = stage_of(pair, run_id)
    assert job['state'] == 'done' and 'not sent' in job['error'] and ('Stopped at your request' in job['error']) is stop
    assert (step['state'], step['count']) == ('done', 0) and step['error']
    assert stage['status'] == 'stopped' and stage['counts'] == dict(sent=0, failed=1, waiting=0) and fake.listed() == [(1, 1)]


def test_a_paused_job_counts_what_went_and_keeps_what_may_be_gone(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    keys = two_owing(pair, fake)
    run_id = planned(client, csrf)
    job_id = queued(pair, run_id, keys)
    with db_of(pair) as db:
        run = sync_run.load(db, run_id)[0]
        by_key = {r['key']: r for r in run['lost_out']['rows']}
        by_key[keys[0]]['outcome'] = 'sent'
        by_key[keys[1]].update(outcome='waiting', gone='It may be gone.')
        run['stages'] = {'lost_out': dict(status='waiting', counts=dict(sent=1, failed=0, waiting=1), message='Rebrickable is paused: 1 Lost Part waits.')}
        sync._store_plan(db, run)
        db.execute("UPDATE job SET state='waiting_for_budget', retry_at=? WHERE id=?", (PAST, job_id))
        db.execute("UPDATE job_step SET state='waiting_for_budget' WHERE job_id=?", (job_id,))
        db.commit()
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', True)
    drain(pair)
    job, step = job_of(pair, job_id)
    stage = stage_of(pair, run_id)
    assert stage['counts'] == dict(sent=1, failed=1, waiting=0) and (step['state'], step['count']) == ('done', 1)
    assert 'It may be gone.' in stage['message'] and 'paused' not in stage['message'] and 'waits' not in stage['message']
    assert 'not sent' in job['error'] and fake.posts == []


def test_a_crash_before_the_step_is_written_leaves_no_open_step(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake)
    run_id = planned(client, csrf)
    job_id = queued(pair, run_id)
    real = run_job._set_step
    died = []

    def dies_once(db, job, name, state, **kwargs):
        if state == 'done' and not died:
            died.append(name)
            raise Crash()
        return real(db, job, name, state, **kwargs)

    monkeypatch.setattr(run_job, '_set_step', dies_once)
    crash(pair)
    drain(pair)
    job, step = job_of(pair, job_id)
    assert job['state'] == 'done' and (step['state'], step['count']) == ('done', 1) and fake.listed() == [(1, 3)]


def test_a_takeover_of_a_settled_run_closes_its_step_and_keeps_the_note(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    job_id = queued(pair, run_id)
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', True)
    real = sync_run.audit_run

    def dies(db, run, events, via, actor):
        raise Crash()

    monkeypatch.setattr(sync_run, 'audit_run', dies)
    crash(pair)
    monkeypatch.setattr(sync_run, 'audit_run', real)
    with db_of(pair) as db:
        db.execute("UPDATE job_step SET state='running' WHERE job_id=?", (job_id,))
        db.commit()
    drain(pair)
    job, step = job_of(pair, job_id)
    assert job['state'] == 'done' and 'not sent' in job['error'] and (step['state'], step['count']) == ('done', 0)
    assert fake.listed() == [(1, 1)] and fake.posts == [] and fake.deletes == []


@pytest.mark.parametrize('listed,call', [(1, '_remove'), (None, '_add')])
@pytest.mark.parametrize('reply', [{'detail': 'Something went wrong.'}, 'not json'])
def test_an_error_after_a_write_keeps_the_mark_and_the_next_pass_settles_the_row(client, csrf, fake, pair, monkeypatch, listed, call, reply):  # noqa: F811
    owing(pair, fake, listed=listed)
    run_id = planned(client, csrf)
    job_id = queued(pair, run_id)
    real, had = getattr(fake, call), listed or 0

    def applied_then_error(arg):
        real(arg)
        monkeypatch.setattr(fake, call, real)
        return reply

    monkeypatch.setattr(fake, call, applied_then_error)
    drain(pair)
    row, stage = rows_of(pair, run_id)[KEY], stage_of(pair, run_id)
    assert row['outcome'] == 'failed' and row['tried']['before'] == had and named(stage, f'had {had}.')
    assert fake.listed() == ([] if listed else [(1, 3)])
    with db_of(pair) as db:      # the stage is entered again
        run = sync_run.load(db, run_id)[0]
        run.pop('applied')
        run['stages'] = {'lost_out': dict(status='started')}
        sync._store_plan(db, run)
        db.execute("UPDATE job SET state='queued' WHERE id=?", (job_id,))
        db.commit()
    drain(pair)
    row = rows_of(pair, run_id)[KEY]
    assert row['outcome'] == 'sent' and not row.get('tried') and fake.listed() == [(1, 3)] and len(fake.posts) == 1


def test_a_pause_with_only_failed_rows_says_so(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake)
    run_id = planned(client, csrf)
    job_id = queued(pair, run_id)
    with db_of(pair) as db:
        run = sync_run.load(db, run_id)[0]
        run['lost_out']['rows'][0].update(outcome='failed', reason='Refused earlier.', tried=dict(part_no='3001', set_no=SET, before=0))
        run['stages'] = {'lost_out': dict(status='started')}
        sync._store_plan(db, run)

    def no_read(self):
        raise adapters.WaitingForBudget()

    monkeypatch.setattr(adapters.RebrickableUser, 'lost_parts', no_read)
    drain(pair)
    stage = stage_of(pair, run_id)
    assert stage['status'] == 'waiting' and stage['counts'] == dict(sent=0, failed=1, waiting=0)
    assert stage['message'] == 'Rebrickable is paused: the daily budget is used up. What is not known of the failed Lost Parts is checked when it goes on.'
    assert job_of(pair, job_id)[0] == dict(state='waiting_for_budget', error=stage['message'])


@pytest.mark.parametrize('marked', [True, False])
def test_a_cut_off_stage_with_a_sent_row_reads_partial(client, csrf, fake, pair, monkeypatch, marked):  # noqa: F811
    keys = two_owing(pair, fake)
    run_id = planned(client, csrf)
    job_id = queued(pair, run_id, keys)
    with db_of(pair) as db:
        run = sync_run.load(db, run_id)[0]
        by_key = {r['key']: r for r in run['lost_out']['rows']}
        by_key[KEY]['outcome'] = 'sent'
        if marked:
            by_key[OTHER]['tried'] = dict(part_no='3023', set_no=SET, before=0)
        run['stages'] = {'lost_out': dict(status='started')}
        sync._store_plan(db, run)
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', True)
    drain(pair)
    stage, (job, step) = stage_of(pair, run_id), job_of(pair, job_id)
    assert (stage['status'], stage['message']) == ('partial', sync_run.INTERRUPTED_MESSAGE)
    assert stage['counts'] == dict(sent=1, failed=1, waiting=0) and [f['key'] for f in stage['failed']] == [OTHER]
    assert step['count'] == 1 and 'Lost Parts were not sent' not in job['error']
    page = client.get(f'/workbench/sync/rebrickable/run/{run_id}/progress')
    assert page.status_code == 200 and 'Interrupted' in soup(page).get_text()


def test_a_stopped_send_says_that_some_were_not_sent():
    row = dict(key=KEY, outcome='sent')
    run = dict(job_form=dict(lostsend=[KEY, OTHER]), stages=dict(lost_out=dict(status='stopped')), lost_out=dict(rows=[row, dict(key=OTHER, outcome='failed')]))
    assert lost_parts_send.SEND_LOCKED and run_job._lost_note(run) == 'Some Lost Parts were not sent; see the result'
    row['outcome'] = 'failed'
    assert run_job._lost_note(run) == 'Lost Parts were not sent; see the result'


@pytest.mark.parametrize('place', ['taken up', 'after a pause'])
def test_a_marked_row_that_is_not_valid_keeps_its_mark(place):
    mark = dict(part_no='3023', set_no=SET, before=2)
    good = dict(key=KEY, set_no=SET, part_no='3001', state='add', inv_part_id=1, after=1, before=0)
    bad = dict(key=OTHER, set_no=SET, part_no='3023', state='add', inv_part_id=None, after=1, before=2, tried=mark)

    class Paused:
        def lost_part_add(self, *args):
            raise adapters.WaitingForBudget()

    rows = [bad] if place == 'taken up' else [good, bad]
    failed = lost_parts_send.apply(None, Paused(), dict(rule='per_part', rows=rows), [KEY, OTHER])['failed']
    assert [f['tried'] for f in failed] == [mark]
    assert failed[0]['reason'] == f'{lost_parts_send.UNKNOWN_ID}. Part 3023 of set {SET}: the send was cut off. Rebrickable had 2. Check it there.'


@pytest.mark.parametrize('error,said', [
    (adapters.SourceError('Refused.'), f'Refused. Part 3001 of set {SET} may have changed on Rebrickable all the same. Check it on Rebrickable.'),
    (base.SourceNotConfigured('No token.'), 'No token.'), (base.SourceDisabled('Switched off.'), 'Switched off.')])
def test_only_a_call_that_may_have_gone_out_keeps_a_mark(error, said):
    class Client:
        def lost_part_add(self, *args):
            raise error

    row = dict(key=KEY, set_no=SET, part_no='3001', state='add', inv_part_id=1, after=1)
    failed = lost_parts_send.apply(None, Client(), dict(rule='per_part', rows=[row]), [KEY])['failed'][0]
    assert failed['reason'] == said and bool(failed.get('tried')) is (type(error) is adapters.SourceError)


def test_a_reason_names_the_cut_off_once():
    row = dict(key=KEY, set_no=SET, part_no='3001', state='add', inv_part_id=None, after=1, tried=dict(part_no='3001', set_no=SET, before=1))
    for _ in range(2):
        row = lost_parts_send.apply(None, object(), dict(rule='per_part', rows=[row]), [KEY])['failed'][0]
    assert row['reason'].count('the send was cut off') == 1


@pytest.mark.parametrize('message,state', [(sync_run.INTERRUPTED_MESSAGE, 'failed'), (None, 'done')])
def test_an_open_step_of_a_partial_stage_closes_as_the_stage_reads(client, csrf, fake, pair, message, state):  # noqa: F811
    keys = two_owing(pair, fake)
    job_id = queued(pair, planned(client, csrf), keys)
    run = dict(job_form=dict(lostsend=keys), stages=dict(lost_out=dict(status='partial', message=message)), lost_out=dict(rows=[dict(key=KEY, outcome='sent')]))
    with db_of(pair) as db:
        run_job._close_open_steps(db, job_id, run)
        db.commit()
    assert job_of(pair, job_id)[1] == dict(state=state, count=1, error=message)
