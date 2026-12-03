"""Add with "find instructions": the receipt of a set row, and the `fetched` event of a set that was fetched first, record the instruction
jobs they queued under `instruction_jobs`; without the flag the key is absent (P051 #1020)."""
import json

from brickwork.core import drainer
from brickwork.store4 import jobs
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401 (fixtures)
from tests.test_add_fetch_followup import Rebrickable, fetch_row, key  # noqa: F401 (key is an autouse fixture)
from tests.test_bw_add import csrf, review  # noqa: F401 (csrf is a fixture)


def event_value(db, field):
    return json.loads(db.execute("SELECT new_value FROM event WHERE entity_kind='add' AND field=? ORDER BY id DESC LIMIT 1", (field,)).fetchone()[0])


def searches(db):
    return sorted(r[0] for r in db.execute('SELECT job_id FROM instruction_search'))


def confirm_set(client, csrf, **flags):
    proposal = review(client, csrf, '1000-1').json
    items = json.loads(json.dumps(proposal['items']))
    for item in items:
        item.update(decision='another')
    return client.post('/manage/add/confirm', json=dict(csrf_token=csrf, token=proposal['token'], items=items, **flags))


def test_a_set_row_with_find_instructions_records_the_queued_jobs_on_its_receipt(world, client, csrf, read):
    receipt = confirm_set(client, csrf, find_instructions=True).json['receipts'][0]
    with read() as db:
        saved = event_value(db, 'receipt')
        found = searches(db)
    assert saved['find_instructions'] is True and len(found) == 1 and saved['instruction_jobs'] == found
    assert receipt['instruction_jobs'] == found and receipt['find_instructions'] is True


def test_a_set_row_without_the_flag_has_no_instruction_jobs(world, client, csrf, read):
    receipt = confirm_set(client, csrf).json['receipts'][0]
    with read() as db:
        saved = event_value(db, 'receipt')
        assert searches(db) == []
    assert 'instruction_jobs' not in saved and 'find_instructions' not in saved
    assert not receipt.get('instruction_jobs')


def test_a_fetched_set_whose_receipt_asked_for_instructions_records_the_jobs_on_the_fetched_event(world, client, csrf, read, pair, monkeypatch):
    monkeypatch.setitem(jobs._DEFAULT_HTTP, 'rebrickable', Rebrickable())
    proposal = review(client, csrf, '99999-9').json
    items = json.loads(json.dumps(proposal['items']))
    for item in items:
        item.update(decision='fetch', quantity=1)
    sent = client.post('/manage/add/confirm', json=dict(csrf_token=csrf, token=proposal['token'], items=items, find_instructions=True))
    assert sent.status_code == 200 and sent.json['receipts'][0]['fetch_job']
    with read() as db:
        assert event_value(db, 'receipt')['find_instructions'] is True and searches(db) == []
    drainer.drain_once(pair)
    with read() as db:
        made = event_value(db, 'fetched')
        found = searches(db)
    assert len(found) == 1 and made['instruction_jobs'] == found


def test_a_fetched_set_whose_receipt_did_not_ask_has_no_instruction_jobs(world, client, csrf, read, pair, monkeypatch):
    monkeypatch.setitem(jobs._DEFAULT_HTTP, 'rebrickable', Rebrickable())
    fetch_row(client, csrf, quantity=1)
    drainer.drain_once(pair)
    with read() as db:
        made = event_value(db, 'fetched')
        assert searches(db) == []
    assert 'instruction_jobs' not in made
