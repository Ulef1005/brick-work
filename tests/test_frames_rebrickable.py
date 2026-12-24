"""Tests for the Rebrickable frames 20 to 24 and 47.

Verifies the rendered pages, that the world only ever reads from the fake Rebrickable, and that the seams put everything back.
"""

import os
import re

import pytest

from brickwork.core.sources import base
from brickwork.core.sync import lost_parts_send
from brickwork.demo import clock, frames_rebrickable
from brickwork.demo.export import make_app


APP_ENV = ('BW_DB_PATH', 'BW_EMBEDDED_WORKER', 'BW_ALLOW_NO_LOGIN', 'BW_AUTHENTICATION_PASSWORD')


@pytest.fixture(autouse=True)
def _restore_app_env(monkeypatch):
    """make_app() writes these into os.environ; keep them out of the rest of the test session."""
    for key in APP_ENV:
        if key in os.environ:
            monkeypatch.setenv(key, os.environ[key])
        else:
            monkeypatch.delenv(key, raising=False)


def only_reads():
    writes = [c[:2] for c in frames_rebrickable.FAKE.calls if c[0] != 'GET']
    assert not writes, writes


@pytest.fixture(scope='module')
def world(tmp_path_factory):
    store = tmp_path_factory.mktemp('rbworld') / 'brickwork.db'
    from scripts import screen_gate as gate
    gate.build_store('frames-rebrickable', store)
    only_reads()
    yield store


def pages(world):
    patched = clock.freeze_clock()
    try:
        with frames_rebrickable.seams():
            client = make_app(world).test_client()
            result = {}
            for name, path in frames_rebrickable.TARGET_PATHS.items():
                resp = client.get(path)
                assert resp.status_code == 200, f'{name} returned {resp.status_code}'
                result[name] = resp.get_data(as_text=True)
                only_reads()
            return result
    finally:
        clock.thaw_clock(patched)


def test_every_target_answers_200(world):
    assert set(frames_rebrickable.TARGET_PATHS) == {
        '20-rebrickable-choose-what',
        '21-rebrickable-pick-sets',
        '22-rebrickable-preview',
        '23-rebrickable-run',
        '24-rebrickable-result',
        '47-rebrickable-preview-sources',
    }
    patched = clock.freeze_clock()
    try:
        with frames_rebrickable.seams():
            client = make_app(world).test_client()
            for name, path in frames_rebrickable.TARGET_PATHS.items():
                resp = client.get(path)
                assert resp.status_code == 200, f'{name} returned {resp.status_code}'
    finally:
        clock.thaw_clock(patched)


def test_key_numbers(world):
    rendered = pages(world)

    p20 = rendered['20-rebrickable-choose-what'].lower()
    assert 'main collection' in p20
    assert '1,830 parts' in p20

    p22 = rendered['22-rebrickable-preview'].lower()
    assert '7213-1' in p22
    assert '7213-1 · 3 parts · 5 pieces · 2 copies here' in p22
    assert re.search(r'7938-1 · \d+ added · \d+ replaced · \d+ cleared there · \d+ not matched', p22)
    assert 'lot · bulk bin' in p22
    assert 'changed in both places' in p22
    # #798, frame 22: the head carries the previous run as "<d Mon>, <HH:MM>", and the lede carries its day.
    assert '7 sets compared · checked 12 oct · 08:00 utc · last run 11 oct, 08:00 utc' in re.sub('<[^>]+>', '', p22)
    assert 'since the last run on 11 oct' in re.sub('<[^>]+>', '', p22)
    assert '<summary>parts</summary>' not in p22
    budget = re.search(r'budget today (\d+) / 1,000', ' '.join(re.sub(r'<[^>]+>', ' ', p22).split()))
    assert budget and 140 <= int(budget[1]) <= 144, budget      # 140 staged; the page 20 render before it spends two reads

    p23 = rendered['23-rebrickable-run'].lower()
    assert '0 of 2 sent' in p23

    p24 = rendered['24-rebrickable-result'].lower()
    assert '1 sent, 1 failed' in p24
    assert '10254-1' in p24

    p47 = rendered['47-rebrickable-preview-sources']
    assert '<span class="sr-tickbox">' in p47
    assert 'data-sy-total' not in p47
    assert 'Next: run' in p47


def test_frame_22_puts_the_copy_picker_beside_the_lost_row_text(world):
    """#798, frame 22: the CHOOSE A COPY tag sits between the row text and the copy column, the mirror is a normal tick, and no Parts line shows."""
    from bs4 import BeautifulSoup
    page = BeautifulSoup(pages(world)['22-rebrickable-preview'], 'html.parser')
    select = page.select_one('[data-rb-lost-in] select[data-sy-pick]')
    row = select.find_parent(class_='sy-lost-row')
    assert row.select_one('.sy-state').get_text(' ', strip=True) == 'Choose a copy'
    assert 'sy-pickcol' in select.find_parent(class_='sy-do')['class']
    assert select.find_parent(class_='sy-do').parent is row
    mirror = row.select_one('input[data-sy-pickmirror]')
    assert mirror and mirror.has_attr('checked') and not mirror.has_attr('disabled') and not mirror.has_attr('name')
    assert not page.select('[data-rb-lost-in] details.sy-lost-more summary')


def test_the_seams_put_everything_back():
    prev_token = os.environ.get('BW_REBRICKABLE_USER_TOKEN')
    prev_transport = base.transport
    prev_send_locked = lost_parts_send.SEND_LOCKED

    with frames_rebrickable.seams():
        assert os.environ.get('BW_REBRICKABLE_USER_TOKEN')
        assert lost_parts_send.SEND_LOCKED == prev_send_locked      # the lock stays as shipped (#525)

    assert os.environ.get('BW_REBRICKABLE_USER_TOKEN') == prev_token
    assert base.transport is prev_transport
    assert lost_parts_send.SEND_LOCKED == prev_send_locked


def test_lost_parts_result_card(world):
    from bs4 import BeautifulSoup
    patched = clock.freeze_clock()
    try:
        with frames_rebrickable.seams():
            client = make_app(world).test_client()
            resp = client.get(frames_rebrickable.LOST_PATH)
            assert resp.status_code == 200
            page = BeautifulSoup(resp.get_data(as_text=True), 'html.parser')
            card = page.select_one('.sy-lost-result')
            assert card is not None
            text = card.get_text(' ', strip=True)
            assert '3 parts marked on 2 sets' in text
            assert 'not matched' in text and '7938-1' in text
            assert 'Rule: Rebrickable wins per part' in text
            assert 'Undo this run' in text
            only_reads()
    finally:
        clock.thaw_clock(patched)


def test_page_at_rest_names_one_day_and_only_into_for_lost_parts(world):
    """b18 (#525): the head's last run and the newest Last runs row name the same day, and Lost Parts read Into Brick Work while their send is
    locked: the page never shows a direction the run ignores."""
    from bs4 import BeautifulSoup
    assert lost_parts_send.SEND_LOCKED is True
    patched = clock.freeze_clock()
    try:
        with frames_rebrickable.seams():
            assert lost_parts_send.SEND_LOCKED is True
            resp = make_app(world).test_client().get('/workbench/sync/rebrickable')
            assert resp.status_code == 200
            text = BeautifulSoup(resp.get_data(as_text=True), 'html.parser').get_text(' ', strip=True)
            assert 'Last run 11 Oct · 08:00' in text and 'Run · 11 Oct · 08:00' in text and '12 Oct' not in text
            assert 'Lost Parts Into Brick Work Rule: Rebrickable wins per part ' in text
            assert 'Both ways Rule' not in text and 'per part out' not in text
    finally:
        clock.thaw_clock(patched)


def test_showcase_reads_bricklink_store_lots(tmp_path):
    """b27 (#525): the showcase world's BrickLink choices read store lots into loose stock, and the row is committed (the build closes its
    connection without a commit of its own)."""
    import sqlite3
    from brickwork.core.sync import bricklink_run
    from brickwork.demo import showcase
    path = tmp_path / 'settings.db'
    with sqlite3.connect(path) as setup:
        setup.execute('CREATE TABLE setting(key TEXT PRIMARY KEY, value TEXT)')
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    showcase.Layer.bricklink_choices(None, db)
    db.close()
    with sqlite3.connect(path) as check:
        check.row_factory = sqlite3.Row
        assert bricklink_run.choices(check)['stock'] == 'into'
