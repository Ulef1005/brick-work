"""The sync data folder's two file helpers as their callers use them: the run claim, the Brick Owl generation bump and the plan write (#987)."""
from contextlib import closing
import os
import threading

import pytest

from brickwork.core import errors, sync
from brickwork.core.connect import connect
from brickwork.core.sync import run as sync_run
from tests.app4 import make_pair

RUN = 'a' * 32
OTHER = 'b' * 32


@pytest.fixture
def db(tmp_path):
    with closing(connect(make_pair(tmp_path))) as connection:
        yield connection


def _hold(claim, entered, release):
    def work():
        with claim:
            entered.set()
            release.wait(5)
    thread = threading.Thread(target=work)
    thread.start()
    return thread


def test_a_run_claim_blocks_the_same_run_not_another_and_is_released_on_error(db):
    entered, release = threading.Event(), threading.Event()
    holder = _hold(sync_run._Claim(db, RUN), entered, release)
    assert entered.wait(5)
    try:
        with sync_run._Claim(db, OTHER):
            pass
        second_in, second_release = threading.Event(), threading.Event()
        second_release.set()
        second = _hold(sync_run._Claim(db, RUN), second_in, second_release)
        assert not second_in.wait(0.3)
    finally:
        release.set()
        holder.join(5)
    assert second_in.wait(5)
    second.join(5)

    with pytest.raises(RuntimeError):
        with sync_run._Claim(db, OTHER):
            raise RuntimeError('boom')
    with sync_run._Claim(db, OTHER):
        pass


def test_a_run_claim_refuses_an_unknown_run_id(db):
    with pytest.raises(errors.ValidationFailed):
        sync_run._Claim(db, 'nope')


def test_the_generation_bump_is_durable_and_the_plan_write_is_not(db, monkeypatch):
    calls = []
    real = os.fsync
    monkeypatch.setattr(os, 'fsync', lambda fd: (calls.append(fd), real(fd))[1])
    token = sync._bo_bump(db)
    root = sync._root(db)
    assert (root / 'brickowl-send.gen').read_text() == token
    assert list(root.glob('*.tmp')) == []
    assert len(calls) == 2

    calls.clear()
    sync._write_plan(root, {'id': RUN, 'x': 1})
    assert (root / (RUN + '.json')).exists()
    assert list(root.glob('*.tmp')) == []
    assert calls == []


def test_a_failed_write_leaves_no_temporary_file(db, monkeypatch):
    root = sync._root(db)
    root.mkdir(parents=True, exist_ok=True)

    def refuse(src, dst):
        raise OSError('no')
    monkeypatch.setattr(os, 'replace', refuse)
    with pytest.raises(OSError):
        sync._bo_bump(db)
    with pytest.raises(OSError):
        sync._write_plan(root, {'id': RUN})
    assert list(root.glob('*.tmp')) == []
