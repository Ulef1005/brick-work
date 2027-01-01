"""Shared test setup: failed-login counters are per process, so each test starts clean."""
import os
from pathlib import Path
import re

import pytest

from tests import rendered
from tests.quarantine import QUARANTINE
from tests.xdist_groups import pytest_addoption, pytest_collection_modifyitems  # noqa: F401  (hooks: the xdist groups and --shard, tests/xdist_groups.py)

ROOT = Path(__file__).resolve().parents[1]
# Tests that wait for their module's port to the 4.0 store are not collected (tests/quarantine.py; M.8a, issue #110).
collect_ignore = [str(ROOT / name) for name in QUARANTINE]


@pytest.fixture(autouse=True)
def _fresh_login_throttle():
    from brickwork.core import throttle
    throttle.LOGIN.clients.clear()
    throttle.API.clients.clear()
    yield


@pytest.fixture(autouse=True)
def _dates_are_read_in_2026(monkeypatch):
    """A page names the year of a date of another year (#1806): the tests' data is of 2026, whatever year the tests run in."""
    from datetime import datetime, timezone
    from brickwork.web import formatting
    clock = formatting.datetime   # a demo world that freezes the clock (screen_gate.world) replaces it; its day counts then
    monkeypatch.setattr(formatting, '_now', lambda: datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc) if formatting.datetime is clock
                        else formatting.datetime.now(timezone.utc))


@pytest.fixture(autouse=True)
def _pipeline_handlers_restored():
    """Starting a drainer registers the source handlers process-wide (`core.source_ops.register_handlers`); a test must not leave them
    for the next one, whose pipeline would then call real sources."""
    from brickwork.core import pipeline
    saved = dict(pipeline.HANDLERS)
    yield
    pipeline.HANDLERS.clear()
    pipeline.HANDLERS.update(saved)


@pytest.fixture(autouse=True)
def _no_ldraw_download(monkeypatch):
    """The catalogue jobs' LDraw library step (`catalogue_jobs.LDRAW_TEXT`, `LDRAW_FILE`) fails at once with OSError unless a test sets its
    own fetchers: no test downloads the library. The library's own fetchers stay real for tests/test_ldraw_library.py."""
    from brickwork.web import catalogue_jobs

    def refuse(*args, **kwargs):
        raise OSError('tests do not download the LDraw parts library; set catalogue_jobs.LDRAW_TEXT and LDRAW_FILE')

    monkeypatch.setattr(catalogue_jobs, 'LDRAW_TEXT', refuse)
    monkeypatch.setattr(catalogue_jobs, 'LDRAW_FILE', refuse)
    yield


@pytest.fixture(autouse=True)
def _no_omr_fetch(monkeypatch):
    """Keep `BW_OMR_FETCH` unset for each test and clear any test OMR adapter afterward."""
    from brickwork.core import omr_source
    monkeypatch.delenv('BW_OMR_FETCH', raising=False)
    yield
    omr_source.ADAPTER = None


@pytest.fixture(autouse=True)
def _use_locks_released():
    """The in-use lock of a database (#2044) is held until the process ends; a test must not keep it for the next one."""
    from brickwork.store4 import use_lock
    yield
    use_lock.release()


@pytest.fixture(autouse=True)
def _current_item(request):
    """Tell tests/rendered.py which test runs, so that rendered.chrome() can insist on the xdist group (tests/rendered.py)."""
    rendered.CURRENT = request.node
    yield
    rendered.CURRENT = None


def pytest_runtest_logreport(report):
    """Record the rendered tests skipped under BW_SKIP_RENDERED=1 (tests/rendered.py) in the file named by BW_RENDERED_SKIPS, one per line,
    so that scripts/check.sh can name every one of them in its summary. Under pytest-xdist the hook runs in each worker and again in the
    controller, which receives every worker's reports: only the controller writes, and an xdist group suffix (`@rendered`) is cut off the name."""
    target = os.environ.get('BW_RENDERED_SKIPS')
    if os.environ.get('PYTEST_XDIST_WORKER'):
        return
    if target and report.skipped and report.when in ("setup", "call") and rendered.MARK in str(report.longrepr):
        with open(target, 'a', encoding='utf-8') as out:
            out.write(re.sub(r'@[\w-]+$', '', report.nodeid) + '\n')
