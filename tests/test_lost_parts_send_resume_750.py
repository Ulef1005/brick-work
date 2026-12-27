"""The Lost Parts send with its lock off (#1960 part A): the id lookup while planning, a cut-off send that settles, and the end of a job the
lock came in front of. Every end state is read from the fake's own list."""
from urllib.parse import parse_qs

import pytest
from werkzeug.datastructures import MultiDict

from brickwork.core import sync
from brickwork.core.sync import adapters, lost_parts_send, run as sync_run, run_job
from tests.app4 import app4, client  # noqa: F401
from tests.test_bw_sync_lost_parts import copy_of, raw
from tests.test_sync_rebrickable_page import connected, db_of, pair, remote, soup, start  # noqa: F401

SET = '1000-1'
KEY = lost_parts_send.row_key(SET, '3001', 4, False)
OTHER = lost_parts_send.row_key(SET, '3023', 15, False)
PAST = '2026-01-01T00:00:00.000Z'


class Crash(BaseException):
    """The process dies: nothing may catch this."""


class Stateful:
    """The fake Rebrickable with a Lost Parts list that changes, and the set part lists."""

    def __init__(self, remote):  # noqa: F811
        self.remote = remote
        self.catalogue = {1: (SET, '3001', 4, False)}      # inventory part id -> the part it stands for
        self.next_id = 500
        self.lookups = self.reads = 0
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
            return dict(next=None, results=[dict(inv_part_id=n, part=dict(part_num=p), color=dict(id=c), is_spare=s)
                                            for n, (found, p, c, s) in self.catalogue.items() if found == set_no])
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
    queued(pair, run_id, keys)
    drain(pair)
    assert fake.listed() == [(1, 2), (2, 1)] and fake.lookups == 1
    with db_of(pair) as db:
        assert db.execute("SELECT count(*) FROM source_record WHERE source='rebrickable' AND kind='set_parts'").fetchone()[0] == 0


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
    assert stage['status'] == 'failed' and stage['message'] and named(stage, 'lists 2')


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

    def refuses_a_mark(db, plan):
        if any(r.get('tried') for r in (plan.get('lost_out') or {}).get('rows', ())):
            raise OSError('disk full')
        return real(db, plan)

    monkeypatch.setattr(sync, '_store_plan', refuses_a_mark)
    drain(pair)
    assert fake.posts == [] and fake.deletes == [] and fake.listed() == [(1, 1)]
    assert stage_of(pair, run_id)['failed'][0]['reason'] == lost_parts_send.NOT_MARKED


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
