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



def test_read_only_outside_an_app_context_raises(monkeypatch):
    monkeypatch.setenv('BW_READ_ONLY', '1')
    with pytest.raises(RuntimeError):
        transport.read_only()
