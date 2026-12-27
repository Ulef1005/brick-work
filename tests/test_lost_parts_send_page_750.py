"""The pages of a cut-off Lost Parts send and of the locked send (#1960 part B)."""
import re

import pytest

from brickwork.core.sync import lost_parts_send
from tests.app4 import app4, client  # noqa: F401
from tests.test_lost_parts_send_resume_750 import (KEY, SET, crash, csrf, drain, fake, forget_before, owing, planned,  # noqa: F401
                                                   queued, stage_of)
from tests.test_sync_rebrickable_page import pair, remote, soup  # noqa: F401


def page_of(client, run_id, step):  # noqa: F811
    page = client.get(f'/workbench/sync/rebrickable/run/{run_id}/{step}')
    assert page.status_code == 200
    return soup(page)


def lost_rows(client, run_id, step):  # noqa: F811
    """The text of each row of the page that names a Lost Part."""
    texts = (row.get_text(' ', strip=True) for row in page_of(client, run_id, step).select('.sr-prow'))
    return [text for text in texts if 'Lost Part 3001' in text]


@pytest.mark.parametrize('step', ['progress', 'result'])
def test_an_unexpected_error_after_the_remove_shows_the_row(client, csrf, fake, pair, monkeypatch, step):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    queued(pair, run_id)

    def removes_then_fails(db, sender, plan, ticked=None, **kwargs):
        row = next(r for r in plan['rows'] if r['key'] == KEY)
        sender.mark(row)
        sender.lost_part_remove(row['ids'][0])
        raise RuntimeError('boom')

    monkeypatch.setattr(lost_parts_send, 'apply', removes_then_fails)
    drain(pair)
    assert fake.listed() == [] and stage_of(pair, run_id)['failed']
    rows = lost_rows(client, run_id, step)
    assert len(rows) == 1 and SET in rows[0] and 'Rebrickable had 1.' in rows[0]


@pytest.mark.parametrize('step', ['progress', 'result'])
def test_the_lock_back_on_after_a_crash_shows_the_row(client, csrf, fake, pair, monkeypatch, step):  # noqa: F811
    owing(pair, fake, listed=1)
    run_id = planned(client, csrf)
    queued(pair, run_id)
    fake.crash = ('DELETE', 'after')
    crash(pair)
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', True)
    drain(pair)
    rows = lost_rows(client, run_id, step)
    assert len(rows) == 1 and SET in rows[0] and 'Rebrickable had 1.' in rows[0]


@pytest.mark.parametrize('step', ['progress', 'result'])
def test_a_row_with_no_known_old_count_shows_none(client, csrf, fake, pair, monkeypatch, step):  # noqa: F811
    owing(pair, fake)
    run_id = planned(client, csrf)
    queued(pair, run_id)
    forget_before(pair, run_id)
    fake.crash = ('POST', 'after')
    crash(pair)
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', True)
    drain(pair)
    rows = lost_rows(client, run_id, step)
    assert len(rows) == 1 and SET in rows[0] and 'Check it on Rebrickable.' in rows[0]
    assert 'Rebrickable had' not in page_of(client, run_id, step).get_text()


def test_a_send_resumed_after_the_remove_reads_as_sent(client, csrf, fake, pair):  # noqa: F811
    owing(pair, fake, listed=1)
    listed = list(fake.remote.lost)

    def result_of(how):
        fake.remote.lost = list(listed)
        fake.refuse = {1} if how == 'refused' else set()
        run_id = planned(client, csrf)
        queued(pair, run_id)
        if how == 'cut':
            fake.crash = ('DELETE', 'after')
            crash(pair)
        drain(pair)
        sent = int(how != 'refused')
        assert stage_of(pair, run_id)['counts'] == dict(sent=sent, failed=1 - sent, waiting=0)
        page = page_of(client, run_id, 'result')
        said = [text for text in page.stripped_strings if re.search('lost|sent', text, re.IGNORECASE)]
        return said, lost_rows(client, run_id, 'result'), page.get_text()

    clean, resumed, refused = result_of('clean'), result_of('cut'), result_of('refused')
    assert resumed[0] == clean[0] != refused[0]      # as a send that was never cut off, and not as one that failed
    assert refused[1] and not resumed[1]      # no row of the resumed run is listed as not sent
    assert not any(word in resumed[2] for word in ('cut off', 'may be gone', 'Rebrickable had'))


def test_the_locked_preview_offers_no_lost_parts_to_tick(client, csrf, fake, pair, monkeypatch):  # noqa: F811
    owing(pair, fake)
    run_id = planned(client, csrf)
    assert page_of(client, run_id, 'preview').select('input[name="lostsend"]')
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', True)
    assert not page_of(client, run_id, 'preview').select('input[name="lostsend"]')
