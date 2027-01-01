"""The setting `language` (#2061): read and written through the core, API v2, the command line and Undo; no page renders differently."""
import json

from bs4 import BeautifulSoup
import pytest

from brickwork.core import admin, errors, language, undo
from brickwork.web import cli
from tests.app4 import app4, client, coll, pair, world  # noqa: F401
from tests.api2 import CONTRACT, v2, call, write, validate  # noqa: F401

SENTENCE = 'Choose auto, en or de for language'
BAD = ['fr', 'EN', '', None, 1, True, [], {}]


def stored(db):
    """The stored value, or None when there is no row."""
    row = db.execute("SELECT value FROM main.setting WHERE key='language'").fetchone()
    return None if row is None else row[0]


def events(db):
    return db.execute('SELECT count(*) FROM main.event').fetchone()[0]


def last_save(db):
    return db.execute("SELECT * FROM main.event WHERE entity_kind='settings' AND field='save' ORDER BY id DESC LIMIT 1").fetchone()


def test_nothing_stored_reads_auto(v2, coll):
    assert stored(coll.db) is None
    assert admin.settings(coll.db)['language'] == 'auto'
    assert call(v2, '/settings').json['data']['language'] == 'auto'


@pytest.mark.parametrize('unknown', ['fr', ''])
def test_an_unknown_stored_value_reads_auto(v2, coll, unknown):
    coll.setting('language', unknown)
    assert admin.settings(coll.db)['language'] == 'auto'
    assert call(v2, '/settings').json['data']['language'] == 'auto'


@pytest.mark.parametrize('value', ['en', 'de'])
def test_core_set_and_undo_back_to_no_row(coll, value):
    assert admin.patch_settings(coll.db, {'language': value})['language'] == value
    assert admin.settings(coll.db)['language'] == value
    assert stored(coll.db) == value
    undo.undo_event(coll.db, last_save(coll.db)['id'])
    assert stored(coll.db) is None
    assert admin.settings(coll.db)['language'] == 'auto'


@pytest.mark.parametrize('before,after', [('en', 'auto'), ('en', 'de'), ('de', 'en')])
def test_core_undo_restores_the_value_stored_before(coll, before, after):
    admin.patch_settings(coll.db, {'language': before})
    admin.patch_settings(coll.db, {'language': after})
    assert admin.settings(coll.db)['language'] == after
    assert stored(coll.db) == after
    undo.undo_event(coll.db, last_save(coll.db)['id'])
    assert stored(coll.db) == before
    assert admin.settings(coll.db)['language'] == before


@pytest.mark.parametrize('bad', BAD, ids=repr)
def test_core_refuses_and_writes_nothing(coll, bad):
    before = events(coll.db)
    with pytest.raises(errors.ValidationFailed) as caught:
        admin.patch_settings(coll.db, {'language': bad})
    assert str(caught.value) == SENTENCE
    assert stored(coll.db) is None
    assert events(coll.db) == before


def test_save_settings_refuses_too(coll):
    with pytest.raises(ValueError, match=SENTENCE):
        admin.save_settings(coll.db, 'DE', None, [], language='fr')
    assert stored(coll.db) is None


def test_saving_the_default_when_nothing_is_stored_writes_nothing(coll):
    before = events(coll.db)
    admin.patch_settings(coll.db, {'language': 'auto'})
    assert stored(coll.db) is None
    assert events(coll.db) == before


@pytest.mark.parametrize('unknown', ['fr', ''])
def test_saving_the_default_replaces_an_unknown_value(coll, unknown):
    coll.setting('language', unknown)
    admin.patch_settings(coll.db, {'language': 'auto'})
    assert stored(coll.db) == 'auto'                        # else the page would turn French on the day French is offered
    undo.undo_event(coll.db, last_save(coll.db)['id'])
    assert stored(coll.db) == unknown


def test_api_sets_auto_over_another_value(v2, coll):
    write(v2, '/settings', 'patch', {'language': 'en'})
    assert write(v2, '/settings', 'patch', {'language': 'auto'}).json['data']['language'] == 'auto'
    assert stored(coll.db) == 'auto'


@pytest.mark.parametrize('value', language.SETTING_VALUES)
def test_api_round_trip_and_undo(v2, coll, value):
    response = write(v2, '/settings', 'patch', {'language': value})
    validate(response, 'patch_settings')
    assert response.json['data']['language'] == value
    assert call(v2, '/settings').json['data']['language'] == value
    if value != 'auto':
        assert write(v2, f"/events/{response.json['event_id']}/undo").status_code == 200
        assert call(v2, '/settings').json['data']['language'] == 'auto'
        assert stored(coll.db) is None


def test_api_refuses_an_unknown_value(v2, coll):
    before = events(coll.db)
    assert write(v2, '/settings', 'patch', {'language': 'fr'}).status_code == 422
    assert stored(coll.db) is None
    assert events(coll.db) == before


def test_cli_set_show_and_undo(coll, pair, monkeypatch, capsys):
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    assert cli.main(['settings', 'set', 'language', 'de']) == 0
    capsys.readouterr()
    assert cli.main(['--json', 'settings', 'show']) == 0
    assert json.loads(capsys.readouterr().out)['language'] == 'de'
    event = last_save(coll.db)
    assert event['via'] == 'cli'
    undo.undo_event(coll.db, event['id'])
    assert stored(coll.db) is None


def test_cli_refuses_a_bad_value(coll, pair, monkeypatch, capsys):
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    before = events(coll.db)
    assert cli.main(['settings', 'set', 'language', 'fr']) == 1
    assert SENTENCE in capsys.readouterr().err
    assert stored(coll.db) is None
    assert events(coll.db) == before


def test_the_web_form_leaves_a_stored_language_alone(coll, client):
    admin.patch_settings(coll.db, {'language': 'de'})
    current = admin.settings(coll.db)
    form = {'retail_country': current['retail_country'], 'part_list_grouping': 'none'}
    form.update({'priority:' + step + ':' + kind: ','.join(sources) for step, kinds in current['priority'].items() for kind, sources in kinds.items()})
    page = BeautifulSoup(client.get('/manage/settings').data, 'html.parser')
    form['csrf_token'] = page.select_one('input[name=csrf_token]')['value']
    response = client.post('/manage/settings', data=form)
    assert response.status_code == 302
    saved = BeautifulSoup(client.get(response.location).data, 'html.parser')
    event = saved.select_one('input[name=event]')['value']
    assert admin.settings(coll.db)['part_list_grouping'] == 'none'
    assert stored(coll.db) == 'de'
    assert client.post('/manage/settings', data={'action': 'undo', 'event': event, 'csrf_token': form['csrf_token']}).status_code == 302
    assert admin.settings(coll.db)['part_list_grouping'] == 'grouped'
    assert stored(coll.db) == 'de'


@pytest.mark.parametrize('schema', ['Settings', 'SettingsPatch'])
def test_the_contract_names_the_same_values(schema):
    found = CONTRACT['components']['schemas'][schema]['properties']['language']
    assert tuple(found['enum']) == language.SETTING_VALUES
    assert found['default'] == language.SETTING_DEFAULT


def test_the_cli_accepts_the_key():
    args = cli.build_parser().parse_args(['settings', 'set', language.SETTING_KEY, 'en'])
    assert args.key == 'language' and args.value == 'en'


def test_german_is_not_offered():
    assert 'de' not in language.LANGUAGES
    assert language.resolve('de', None, language.LANGUAGES) == 'en'
