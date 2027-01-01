"""#2040: with a second factor, a browser confirms password and code before it creates an API token or restores a revoked one. Invented data."""
import base64
from contextlib import closing
import logging
import re
import threading
from urllib.parse import parse_qs, urlsplit

from flask import template_rendered
import pytest

from brickwork.core import collection, errors, signin, tokens, undo
from brickwork.core.admin import audit_returning_id
from brickwork.core.connect import connect
from brickwork.core.sync import run as sync_run
from brickwork.core.transaction import transaction
from brickwork.web.auth import confirmation_missing
from brickwork.web.second_factor_views import PASSWORD_REASONS, REASONS
from tests.api2 import call, row, rows, stored_token, v2, write  # noqa: F401 (fixtures)
from tests.app4 import app4, coll, pair, world  # noqa: F401 (fixtures)
from tests.test_second_factor import clock, turn_on  # noqa: F401 (fixtures)
from tests.test_second_factor_web import clean, full, next_code, PASSWORD, plain, post, soup, token, values  # noqa: F401 (fixtures)

NAME = 'zebra-lantern-name'


@pytest.fixture
def key(app4, clock):  # noqa: F811
    """The second factor is on; `app4` first, because it says where the sign-in file lies."""
    return turn_on(clock)[0]


@pytest.fixture
def client(app4, clock, key):  # noqa: F811
    return full(app4, clock, key)


# ---- helpers
def confirm(client, clock, key, reason='token-undo', back='/manage/tokens'):  # noqa: F811
    code = next_code(key, clock)
    clock[0] = int(clock[0])      # so that "600 seconds later" is exact
    response = post(client, '/manage/confirm', query={'reason': reason, 'next': back}, password=PASSWORD, code=code)
    assert response.status_code == 302
    return response


def revocation(pair, name='synthetic-old'):  # noqa: F811
    with closing(connect(pair)) as db:
        identifier = tokens.create(db, name, ['read'])[0]['token']['id']
        event = tokens.revoke(db, identifier)[1]
    return identifier, event


def revoked(pair, identifier):  # noqa: F811
    return row(pair, 'SELECT revoked_at FROM main.api_token WHERE id=?', (identifier,))['revoked_at'] is not None


def count(pair, table):  # noqa: F811
    return row(pair, f'SELECT count(*) AS n FROM main.{table}')['n']


def planning_undo(client, event, headers=None):
    return client.post('/planning/action/undo', json={'csrf_token': token(client), 'event_id': event}, headers=headers)


def asked(response, reason):
    assert response.status_code == 302
    where = urlsplit(response.headers['Location'])
    assert where.path == '/manage/confirm'
    assert parse_qs(where.query)['reason'] == [reason]
    return parse_qs(where.query)['next'][0]


def create(client, name=NAME, scopes=('read', 'admin')):
    return post(client, '/manage/tokens', action='create', name=name, scopes=list(scopes), form_id='')


def typed(response):
    page = soup(response)
    return page.select_one('input[name=name]')['value'], [box['value'] for box in page.select('input[name=scopes][checked]')]


# ---- 1, 2: creating a token
def test_creating_asks_first_keeps_the_form_and_does_not_create_by_itself(client, clock, key, pair, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    response = create(client)
    back = asked(response, 'token')
    assert back == '/manage/tokens?create=1'
    assert NAME not in response.headers['Location']
    assert count(pair, 'api_token') == 0

    wrong = post(client, '/manage/confirm', query={'reason': 'token', 'next': back}, password=PASSWORD, code='abcdefgh')
    assert wrong.status_code == 200
    assert 'bw_confirmed' not in values(client)

    assert confirm(client, clock, key, 'token', back).headers['Location'] == back
    assert typed(client.get(back)) == (NAME, ['read', 'admin'])
    assert count(pair, 'api_token') == 0
    assert typed(client.get(back))[0] == ''

    done = create(client)
    assert done.status_code == 200
    assert soup(done).select_one('[data-token-value]').get_text()
    assert count(pair, 'api_token') == 1
    assert NAME not in caplog.text


def test_a_bad_name_or_scope_is_refused_before_the_confirmation_and_the_kept_form_ends_after_ten_minutes(app4, client, clock, key, pair):  # noqa: F811
    contexts = []

    def note(sender, template, context, **extra):
        contexts.append(context)

    for name, scopes in (('n' * 200, ('read',)), ('bootstrap', ('read',)), ('', ('read',)), (NAME, ()), (NAME, ('admin', 'bogus', 'read'))):
        contexts.clear()
        with template_rendered.connected_to(note, app4):
            response = create(client, name, scopes)
        assert response.status_code == 422 and 'Location' not in response.headers, (name, scopes)
        with closing(connect(pair)) as db, pytest.raises(errors.ValidationFailed) as refused:
            tokens.create(db, name, list(scopes))
        assert contexts[-1]['form_error'] == str(refused.value)
        assert contexts[-1]['show_create']
        assert typed(response) == (name, [scope for scope in tokens.SCOPES if scope in scopes])
        assert 'bw_token_form' not in values(client)
        assert count(pair, 'api_token') == 0

    asked(create(client), 'token')
    clock[0] += 601
    assert typed(client.get('/manage/tokens?create=1'))[0] == ''
    assert 'bw_token_form' not in values(client)

    name = 'n' * 80
    back = asked(create(client, name, ('admin', 'read', 'read')), 'token')
    assert values(client)['bw_token_form'] == {'name': name, 'scopes': ['read', 'admin'], 'at': int(clock[0])}
    confirm(client, clock, key, 'token', back)
    assert typed(client.get(back)) == (name, ['read', 'admin'])
    assert count(pair, 'api_token') == 0


def test_the_kept_form_waits_for_the_page_that_shows_it(client, clock):  # noqa: F811
    asked(create(client), 'token')
    assert client.get('/manage/tokens').status_code == 200
    assert 'bw_token_form' in values(client)
    assert typed(client.get('/manage/tokens?create=1')) == (NAME, ['read', 'admin'])
    assert typed(client.get('/manage/tokens?create=1'))[0] == ''

    asked(create(client), 'token')
    clock[0] += 601
    assert client.get('/manage/tokens').status_code == 200
    assert 'bw_token_form' not in values(client)


@pytest.mark.parametrize('damaged', [
    'text', 5, [], {}, {'name': 1, 'scopes': [], 'at': 0}, {'name': 'x', 'scopes': 'read', 'at': 0},
    {'name': 'x', 'scopes': [], 'at': 'soon'}, {'name': 'x', 'scopes': [], 'at': 10 ** 400}])
def test_a_damaged_kept_form_is_ignored(client, damaged):
    with client.session_transaction() as session:
        session['bw_token_form'] = damaged
    response = client.get('/manage/tokens?create=1')
    assert response.status_code == 200
    assert typed(response) == ('', ['read', 'write'])
    with client.session_transaction() as session:
        session['bw_token_form'] = damaged
    assert client.get('/manage/tokens').status_code == 200
    assert 'bw_token_form' not in values(client)


def test_the_kept_form_goes_with_sign_out(client):
    asked(create(client), 'token')
    assert 'bw_token_form' in values(client)
    client.get('/logout')
    assert 'bw_token_form' not in values(client)


# ---- 3: Undo from every page
FORMS = [
    ('/manage/tokens', 'event', {'action': 'undo'}),
    ('/manage/settings', 'event', {'action': 'undo'}),
    ('/manage/unresolved', 'event', {'action': 'undo'}),
    ('/collection/item/{keep}/identity', 'event', {'action': 'undo'}),
    ('/manage/import-legacy/undo', 'event', {}),
    ('/collection/save/undo', 'event_id', {}),
]
JSONS = ['/workbench/build-scout/undo', '/collection/save/undo', '/planning/action/undo', '/planning/wishlists/undo', '/collection/views/undo']


def nothing_restored(pair, identifier, events):  # noqa: F811
    assert revoked(pair, identifier)
    assert count(pair, 'event_undo') == 0
    assert count(pair, 'event') == events


@pytest.mark.parametrize('path,field,extra', FORMS, ids=[f'{p} ({f})' for p, f, _ in FORMS])
def test_a_form_undo_of_a_revocation_needs_a_confirmation(client, clock, key, pair, world, path, field, extra):  # noqa: F811
    path = path.format(keep=world.keep)
    identifier, event = revocation(pair)
    events = count(pair, 'event')
    asked(post(client, path, **extra, **{field: str(event)}), 'token-undo')
    nothing_restored(pair, identifier, events)
    confirm(client, clock, key)
    post(client, path, **extra, **{field: str(event)})
    assert not revoked(pair, identifier)


@pytest.mark.parametrize('path', JSONS)
def test_a_script_undo_of_a_revocation_needs_a_confirmation(client, clock, key, pair, path):  # noqa: F811
    identifier, event = revocation(pair)
    events = count(pair, 'event')
    response = client.post(path, json={'csrf_token': token(client), 'event_id': event})
    assert response.status_code == 403
    assert response.headers['Cache-Control'] == 'no-store'
    assert urlsplit(response.json['confirm']).path == '/manage/confirm'
    assert parse_qs(urlsplit(response.json['confirm']).query)['reason'] == ['token-undo']
    assert response.json['error'] == response.json['message'] == REASONS['token-undo']
    nothing_restored(pair, identifier, events)
    confirm(client, clock, key)
    assert client.post(path, json={'csrf_token': token(client), 'event_id': event}).status_code == 200
    assert not revoked(pair, identifier)


# ---- 4: no other route restores one either
ENDS_THE_SESSION = ('/logout', '/manage/sign-in/sign-out-everywhere')
PAGES = ('unresolved', 'settings', 'values', 'catalogues', 'instructions', 'jobs', 'hub', 'refresh')
MUST_REACH = {'web.bw_tokens_write', 'web.bw_build_scout_undo', 'web.bw_item_identity', 'web.bw_collection_write',
              'web.bw_planning_write', 'web.bw_wishlists_write', 'web.bw_import_undo', 'web.bw_saved_view_action'}


def paths_of(rule, event):
    """The paths to try for a rule: one for each page name where it has a `page`."""
    for page in PAGES if 'page' in rule.arguments else (None,):
        def value(found):
            if found[1] == 'page':
                return page
            return 'undo' if found[1] in ('action', 'step') else str(event)

        yield re.sub(r'<(?:\w+(?:\([^)]*\))?:)?(\w+)>', value, rule.rule)


def leads_to_the_confirmation(response):
    if response.status_code == 302:
        return urlsplit(response.headers['Location']).path == '/manage/confirm'
    return response.status_code == 403 and response.is_json and urlsplit(response.json.get('confirm', '')).path == '/manage/confirm'


def test_no_route_outside_the_api_restores_a_token_without_a_confirmation(app4, client, pair, monkeypatch):  # noqa: F811
    app4.config['PROPAGATE_EXCEPTIONS'] = False      # a route may fail on these invented values; it must not restore
    identifier, event = revocation(pair)
    seen, reached, real = [], set(), signin.need_confirmation

    def spy(reason, event_id=None):
        seen.append(str(event_id))
        real(reason, event_id)

    monkeypatch.setattr(signin, 'need_confirmation', spy)
    for rule in list(app4.url_map.iter_rules()):
        if 'POST' not in rule.methods or rule.rule == '/api' or rule.rule.startswith('/api/') or rule.rule in ENDS_THE_SESSION:
            continue
        for path in paths_of(rule, event):
            for kind, sent in (('json', str(event)), ('json', event), ('data', str(event))):
                body = {'csrf_token': token(client), 'event': sent, 'event_id': sent, 'id': sent, 'events': [sent],
                        'action': 'undo', 'step': 'undo'}
                seen.clear()
                response = client.post(path, **{kind: body})
                assert revoked(pair, identifier), path
                if str(event) in seen and leads_to_the_confirmation(response):
                    reached.add(rule.endpoint)
    assert MUST_REACH <= reached, MUST_REACH - reached
    assert client.get('/manage/tokens').status_code == 200


# ---- 5, 6: where the confirmation leads back to
def test_revoking_needs_no_confirmation_and_its_undo_returns_to_the_page(client, clock, key, pair):  # noqa: F811
    with closing(connect(pair)) as db:
        identifier = tokens.create(db, 'synthetic-client', ['read'])[0]['token']['id']
    response = post(client, '/manage/tokens', action='revoke', id=identifier)
    assert response.status_code == 302
    page = response.headers['Location']
    assert page.startswith('/manage/tokens?revoked=')
    assert revoked(pair, identifier)
    event = soup(client.get(page)).select_one('input[name=event]')['value']

    back = asked(post(client, '/manage/tokens', headers={'Referer': 'http://localhost' + page}, action='undo', event=event), 'token-undo')
    assert back == page
    assert confirm(client, clock, key, back=back).headers['Location'] == page
    assert revoked(pair, identifier)
    assert post(client, '/manage/tokens', action='undo', event=event).status_code == 302
    assert not revoked(pair, identifier)


@pytest.mark.parametrize('referer,expected', [
    ('http://localhost/collection/sets?view=x', '/collection/sets?view=x'),
    (None, None),
    ('http://other.test/collection/sets', None),
    ('http://[bad/collection/sets', None),
    ('/collection/sets', None),
    ('http://localhost//other.test/x', None),
    ('http://localhost/manage/confirm?reason=token', None),
    ('http://localhost/login', None),
])
def test_the_page_to_return_to_is_always_one_of_this_site(client, pair, referer, expected):  # noqa: F811
    _, event = revocation(pair)
    response = planning_undo(client, event, headers={'Referer': referer} if referer else None)
    assert response.status_code == 403
    back = parse_qs(urlsplit(response.json['confirm']).query)['next'][0]
    assert back == (expected or f'/manage/tokens?revoked={event}')


# ---- 7: several events in one transaction
def changed_note(coll, world):  # noqa: F811
    event = collection.save(coll.db, 'copy', [world.copy_a], dict(note='changed'))
    coll.db.commit()
    return event


def nothing_undone(pair, world, identifier):  # noqa: F811
    assert row(pair, 'SELECT note FROM main.copy WHERE id=?', (world.copy_a,))['note'] == 'changed'
    assert not rows(pair, 'SELECT * FROM main.event_undo')
    assert revoked(pair, identifier)


def test_a_refusal_rolls_back_what_was_undone_before_it(app4, key, coll, pair, world):  # noqa: F811
    identifier, gone = revocation(pair)
    changed = changed_note(coll, world)
    with app4.test_request_context('/'):
        app4.preprocess_request()
        with closing(connect(pair)) as db:
            with pytest.raises(signin.ConfirmationNeeded) as refused:
                with transaction(db):
                    undo.undo_event(db, changed)
                    tokens.undo(db, gone)
    assert (refused.value.reason, refused.value.event_id) == ('token-undo', gone)
    nothing_undone(pair, world, identifier)


def test_a_run_with_a_revocation_in_it_is_refused_as_a_whole(app4, key, coll, pair, world):  # noqa: F811
    identifier, gone = revocation(pair)
    changed = changed_note(coll, world)
    audit_returning_id(coll.db, 'sync', 'run', new=dict(run=1, events=[gone, changed]))
    coll.db.commit()
    with app4.test_request_context('/'):
        app4.preprocess_request()
        with closing(connect(pair)) as db:
            with pytest.raises(signin.ConfirmationNeeded) as refused:
                sync_run.undo_run(db, changed)
    assert (refused.value.reason, refused.value.event_id) == ('token-undo', gone)
    nothing_undone(pair, world, identifier)
    with closing(connect(pair)) as db:
        sync_run.undo_run(db, changed)
    assert row(pair, 'SELECT note FROM main.copy WHERE id=?', (world.copy_a,))['note'] == 'Flea market'
    assert not revoked(pair, identifier)


def test_undoing_a_creation_needs_no_confirmation(app4, key, pair):  # noqa: F811
    with closing(connect(pair)) as db:
        created, event = tokens.create(db, 'synthetic-new', ['read'])
    with app4.test_request_context('/'):
        app4.preprocess_request()
        with closing(connect(pair)) as db:
            tokens.undo(db, event)
    assert revoked(pair, created['token']['id'])


# ---- 8: ten minutes
def test_a_confirmation_holds_for_ten_minutes(client, clock, key, pair):  # noqa: F811
    first, first_event = revocation(pair, 'synthetic-first')
    second, second_event = revocation(pair, 'synthetic-second')
    confirm(client, clock, key)
    at = clock[0]
    clock[0] = at + 600
    assert planning_undo(client, first_event).status_code == 200
    assert not revoked(pair, first)
    clock[0] = at + 601
    assert planning_undo(client, second_event).status_code == 403
    assert revoked(pair, second)


@pytest.mark.parametrize('end', ['sign-out', 'everywhere'])
def test_a_confirmation_ends_with_signing_out(client, clock, key, end):  # noqa: F811
    confirm(client, clock, key)
    assert 'bw_confirmed' in values(client)
    if end == 'sign-out':
        client.get('/logout')
    else:
        post(client, '/manage/sign-in/sign-out-everywhere')
    assert 'bw_confirmed' not in values(client)


def test_a_confirmation_ends_when_the_factor_is_turned_off_and_on(client, clock, key):  # noqa: F811
    confirm(client, clock, key)
    off = post(client, '/manage/sign-in', action='turn-off', password=PASSWORD, code=next_code(key, clock))
    assert off.status_code == 302
    assert 'bw_confirmed' not in values(client)

    confirm_without_factor = post(client, '/manage/confirm', query={'reason': 'token'}, password=PASSWORD)
    assert confirm_without_factor.status_code == 302
    assert 'bw_confirmed' in values(client)
    assert post(client, '/manage/sign-in/start').status_code == 302
    secret = base64.b32decode(signin.pending_set_up().secret)
    on = post(client, '/manage/sign-in/set-up', password=PASSWORD, code=signin._totp(secret, int(clock[0]) // 30))
    assert on.status_code == 200
    assert signin.second_factor_on()
    assert 'bw_confirmed' not in values(client)


# ---- 9: everything else as before
def test_the_api_and_the_command_line_do_not_ask(app4, v2, key, pair):  # noqa: F811
    made = write(v2, '/tokens', body={'name': 'synthetic-api', 'scopes': ['read']})
    assert made.status_code in (200, 201)
    identifier, event = revocation(pair)
    assert write(v2, f'/events/{event}/undo').status_code == 200
    assert not revoked(pair, identifier)

    identifier, event = revocation(pair, 'synthetic-cli')
    with closing(connect(pair)) as db:
        tokens.undo(db, event)
    assert not revoked(pair, identifier)


def test_a_thread_started_in_a_browser_request_does_not_ask(app4, key, pair):  # noqa: F811
    identifier, event = revocation(pair)
    failed = []

    def work():
        try:
            with closing(connect(pair)) as db:
                tokens.undo(db, event)
        except Exception as exc:
            failed.append(exc)

    with app4.test_request_context('/'):
        app4.preprocess_request()
        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
    assert not failed
    assert not revoked(pair, identifier)


def test_the_check_belongs_to_one_request_only(app4, v2, clock, key, pair):  # noqa: F811
    def boom():
        raise RuntimeError('synthetic')

    app4.add_url_rule('/boom', 'boom', boom)
    app4.config['PROPAGATE_EXCEPTIONS'] = False
    browser = full(app4, clock, key)

    browser.get('/manage/tokens')
    assert signin._confirmation.get() is None
    _, event = revocation(pair, 'synthetic-one')
    assert write(v2, f'/events/{event}/undo').status_code == 200          # right after a browser request
    assert signin._confirmation.get() is None
    identifier, event = revocation(pair, 'synthetic-two')
    assert planning_undo(browser, event).status_code == 403               # right after an API request
    assert revoked(pair, identifier)
    assert signin._confirmation.get() is None
    assert browser.get('/boom').status_code == 500
    assert signin._confirmation.get() is None


def test_a_cookie_alone_does_not_sign_in_to_the_api(app4, client, pair):  # noqa: F811
    identifier, event = revocation(pair)
    before = count(pair, 'api_token'), count(pair, 'event')
    made = client.post('/api/v2/tokens', json={'name': 'synthetic', 'scopes': ['read']}, headers={'Idempotency-Key': 'k-synthetic-1'})
    undone = client.post(f'/api/v2/events/{event}/undo', headers={'Idempotency-Key': 'k-synthetic-2'})
    assert made.status_code == undone.status_code == 401
    assert (count(pair, 'api_token'), count(pair, 'event')) == before
    assert revoked(pair, identifier)
    under = [rule for rule in app4.url_map.iter_rules() if rule.rule == '/api' or rule.rule.startswith('/api/')]
    assert under
    assert not [rule.rule for rule in under if rule.endpoint.split('.')[0] in ('web', 'login')]


def test_a_thread_started_in_a_browser_request_reads_the_default(app4, key):  # noqa: F811
    seen = []
    with app4.test_request_context('/'):
        app4.preprocess_request()
        assert signin._confirmation.get() is confirmation_missing
        thread = threading.Thread(target=lambda: seen.append(signin._confirmation.get()))
        thread.start()
        thread.join()
    assert seen == [None]


def test_a_greenlet_has_a_check_of_its_own(app4, key):  # noqa: F811
    gevent = pytest.importorskip('gevent')

    def setting():
        signin.set_confirmation_check(confirmation_missing)
        gevent.sleep(0)
        return signin._confirmation.get()

    def reading():
        gevent.sleep(0)
        return signin._confirmation.get()

    with app4.test_request_context('/'):
        app4.preprocess_request()
        started = gevent.spawn(signin._confirmation.get)
        assert started.get() is None
    first, second = gevent.spawn(setting), gevent.spawn(reading)
    assert first.get() is confirmation_missing
    assert second.get() is None


# ---- 10 to 13
def works_at_once(client, pair):  # noqa: F811
    made = create(client)
    assert made.status_code == 200
    assert soup(made).select_one('[data-token-value]')
    identifier, event = revocation(pair)
    assert planning_undo(client, event).status_code == 200
    assert not revoked(pair, identifier)


def test_without_a_second_factor_nothing_asks(app4, clock, pair):  # noqa: F811
    works_at_once(plain(app4), pair)


def test_without_a_password_nothing_asks(app4, key, pair):  # noqa: F811
    app4.config['LOGIN_DISABLED'] = True
    works_at_once(app4.test_client(), pair)


def test_a_sign_in_file_that_cannot_be_used_refuses(app4, monkeypatch):  # noqa: F811
    def broken():
        raise signin.SignInFileError('synthetic')

    monkeypatch.setattr(signin, 'second_factor_on', broken)
    with app4.test_request_context('/'):
        assert confirmation_missing() is True


def test_the_confirm_page_names_the_reason_with_the_factor(client):
    assert REASONS['token-undo'] in soup(client.get('/manage/confirm?reason=token-undo')).get_text()


def test_the_confirm_page_names_the_reason_without_the_factor(app4, clock):  # noqa: F811
    page = plain(app4).get('/manage/confirm?reason=token-undo')
    assert PASSWORD_REASONS['token-undo'] in soup(page).get_text()


def test_an_undo_already_done_answers_as_before(client, pair):  # noqa: F811
    identifier, event = revocation(pair)
    with closing(connect(pair)) as db:
        tokens.undo(db, event)
    events = count(pair, 'event')
    assert planning_undo(client, event).status_code == 200
    assert count(pair, 'event') == events
    assert not revoked(pair, identifier)


@pytest.mark.parametrize('name,scopes', [
    ('', ['read']),
    ('n' * 81, ['read']),
    ('bootstrap', ['read']),
    (NAME, []),
    (NAME, ['read', 'bogus']),
    (NAME, [['read']]),
])
def test_a_fresh_kept_form_refused_by_the_token_rules_is_ignored(client, clock, name, scopes):  # noqa: F811
    held = {'name': name, 'scopes': scopes, 'at': int(clock[0])}
    with client.session_transaction() as session:
        session['bw_token_form'] = held
    response = client.get('/manage/tokens?create=1')
    assert response.status_code == 200
    assert typed(response) == ('', ['read', 'write'])
    assert 'bw_token_form' not in values(client)
    with client.session_transaction() as session:
        session['bw_token_form'] = held
    assert client.get('/manage/tokens').status_code == 200
    assert 'bw_token_form' not in values(client)


def test_a_fresh_valid_kept_form_is_shown(client, clock):  # noqa: F811
    with client.session_transaction() as session:
        session['bw_token_form'] = {'name': NAME, 'scopes': ['read', 'admin'], 'at': int(clock[0])}
    response = client.get('/manage/tokens?create=1')
    assert response.status_code == 200
    assert typed(response) == (NAME, ['read', 'admin'])
    assert 'bw_token_form' not in values(client)
