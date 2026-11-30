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
    assert 'changed in both places' in p22
    budget = re.search(r'budget today (\d+) / 1,000', ' '.join(re.sub(r'<[^>]+>', ' ', p22).split()))
    assert budget and 140 <= int(budget[1]) <= 144, budget      # 140 staged; the page 20 render before it spends two reads

    p23 = rendered['23-rebrickable-run'].lower()
    assert '0 of 2 sent' in p23

    p24 = rendered['24-rebrickable-result'].lower()
    assert '1 sent, 1 failed' in p24
    assert '10254-1' in p24


def test_the_seams_put_everything_back():
    prev_token = os.environ.get('BW_REBRICKABLE_USER_TOKEN')
    prev_transport = base.transport
    prev_send_locked = lost_parts_send.SEND_LOCKED

    with frames_rebrickable.seams():
        assert os.environ.get('BW_REBRICKABLE_USER_TOKEN')
        assert lost_parts_send.SEND_LOCKED is False

    assert os.environ.get('BW_REBRICKABLE_USER_TOKEN') == prev_token
    assert base.transport is prev_transport
    assert lost_parts_send.SEND_LOCKED == prev_send_locked
