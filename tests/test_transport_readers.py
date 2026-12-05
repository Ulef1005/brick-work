"""transport.db_path / read_only against the core readers (#984, P084): same answers in and out of an app context."""
from pathlib import Path

from flask import Flask
import pytest

from brickwork.api import transport
from brickwork.core import pipeline


def _app(**config):
    app = Flask(__name__)
    app.config.update(config)
    return app


@pytest.mark.parametrize('env, config, expected', [
    ('/env.db', '/cfg.db', '/env.db'),
    ('', '/cfg.db', '/cfg.db'),
    (None, '/cfg.db', '/cfg.db'),
    ('', None, 'data/brickwork.db'),
    (None, None, 'data/brickwork.db'),
])
def test_db_path_matches_database_path_inside_an_app_context(monkeypatch, env, config, expected):
    monkeypatch.delenv('BW_DB_PATH', raising=False)
    if env is not None:
        monkeypatch.setenv('BW_DB_PATH', env)
    app = _app(**({'BRICKWORK_DB_PATH': config} if config is not None else {}))
    with app.app_context():
        assert transport.db_path() == pipeline.database_path() == Path(expected)


def test_outside_an_app_context_only_the_transport_function_raises(monkeypatch):
    monkeypatch.setenv('BW_DB_PATH', '/env.db')
    assert pipeline.database_path() == Path('/env.db')
    monkeypatch.delenv('BW_DB_PATH')
    assert pipeline.database_path() == Path('data/brickwork.db')
    with pytest.raises(RuntimeError):
        transport.db_path()


@pytest.mark.parametrize('value, expected', [
    ('1', True), ('true', True), ('TRUE', True), ('yes', True), ('on', True), ('0', False), ('', False), ('no', False)])
def test_read_only_env_spellings_inside_an_app_context(monkeypatch, value, expected):
    monkeypatch.setenv('BW_READ_ONLY', value)
    with _app().app_context():
        assert bool(transport.read_only()) is expected


def test_read_only_config_inside_an_app_context(monkeypatch):
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    with _app().app_context():
        assert not transport.read_only()
    with _app(BW_READ_ONLY=True).app_context():
        assert transport.read_only()



@pytest.mark.parametrize('value, expected', [('1', True), ('true', True), ('on', True), ('0', False), ('', False), (None, False)])
def test_read_only_outside_an_app_context_reads_the_environment(monkeypatch, value, expected):
    """#1092: no app context (the CLI) is an answer from BW_READ_ONLY, not an exception."""
    if value is None:
        monkeypatch.delenv('BW_READ_ONLY', raising=False)
    else:
        monkeypatch.setenv('BW_READ_ONLY', value)
    assert bool(transport.read_only()) is expected


@pytest.mark.parametrize('flag, expected', [('1', True), (None, False)])
def test_tools_export_asks_read_only_with_and_without_an_app_context(monkeypatch, flag, expected):
    """#1092: tools_export calls read_only() unconditionally; the answer it opens the collection with is the same in and out of an app."""
    from brickwork.web import admin_ops
    if flag is None:
        monkeypatch.delenv('BW_READ_ONLY', raising=False)
    else:
        monkeypatch.setenv('BW_READ_ONLY', flag)
    opened = []

    class Stop(Exception):
        pass

    def fake_open(read_only=False, require_catalogue=True):
        opened.append(read_only)
        raise Stop

    monkeypatch.setattr(admin_ops, 'open_collection', fake_open)
    with pytest.raises(Stop):
        admin_ops.tools_export()                                          # no app context
    with _app().app_context(), pytest.raises(Stop):
        admin_ops.tools_export()                                          # inside one
    assert [bool(v) for v in opened] == [expected, expected]
