"""Tests for the Brickset frame b25 (/workbench/sync/brickset).

Verifies that the page renders connected from the store with no Brickset calls at rest, and that the seams put everything back.
"""

import os

from bs4 import BeautifulSoup
import pytest

from brickwork.core import keys
from brickwork.core.admin import database
from brickwork.core.sources import base
from brickwork.core.sync import adapters
from brickwork.demo import clock, frames_brickset
from brickwork.demo.export import make_app


APP_ENV = ('BW_DB_PATH', 'BW_EMBEDDED_WORKER', 'BW_ALLOW_NO_LOGIN', 'BW_AUTHENTICATION_PASSWORD')


@pytest.fixture(autouse=True)
def _restore_app_env():
    """make_app() writes these into os.environ; keep them out of the rest of the test session."""
    saved = {key: os.environ.get(key) for key in APP_ENV}
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@pytest.fixture(scope='module')
def world(tmp_path_factory):
    store = tmp_path_factory.mktemp('bsworld') / 'brickwork.db'
    from scripts import screen_gate as gate
    gate.build_store('frames-brickset', store)
    methods = {method for method, _ in frames_brickset.FAKE.calls}
    assert methods, 'the staged run sent nothing to the invented Brickset'
    assert 'setCollection' not in methods, 'staging wrote to Brickset'
    frames_brickset.FAKE.calls.clear()
    yield store


def test_brickset_page_renders_connected_from_store_without_calls(world):
    patched = clock.freeze_clock()
    try:
        with frames_brickset.seams():
            assert not any(k.startswith('BW_BRICKSET_') for k in os.environ)
            with database(world) as db:
                assert keys.state(db, 'brickset')['origin'] == 'stored'
                assert keys.state(db, 'brickset_user', keys.USER_ENV['brickset_user'])['origin'] == 'stored'
            resp = make_app(world).test_client().get('/workbench/sync/brickset')
            assert resp.status_code == 200
            page = BeautifulSoup(resp.get_data(as_text=True), 'html.parser')
            account = page.select_one('[data-rb-account]')
            assert account.select_one('.sr-tag').get_text(strip=True) == 'Connected'
            assert 'Set in the environment' not in account.get_text()
            assert page.select_one('[data-rb-what]') is not None
            assert page.select_one('[data-rb-runs] .sr-run b').get_text().startswith('Run · ')
            assert frames_brickset.FAKE.calls == []
    finally:
        clock.thaw_clock(patched)


def test_the_seams_put_everything_back():
    prev_env = os.environ.copy()
    prev_base_transport = base.transport
    prev_adapters_transport = adapters.transport

    with frames_brickset.seams():
        assert os.environ.get('BW_SECRET_KEY') == frames_brickset.FERNET_KEY
        assert not any(k.startswith('BW_BRICKSET_') for k in os.environ)
        assert base.transport is frames_brickset.FAKE
        assert adapters.transport is frames_brickset.FAKE

    assert os.environ == prev_env
    assert base.transport is prev_base_transport
    assert adapters.transport is prev_adapters_transport
