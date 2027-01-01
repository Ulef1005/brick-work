"""Browser authentication: one admin user, switched off when the password is empty."""
from dataclasses import dataclass
import logging
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit
import hashlib
import hmac

from flask import abort, Blueprint, current_app, Flask, make_response, redirect, render_template, request, session, url_for
from flask_login import current_user, login_manager, login_user, logout_user, UserMixin


class LoginManager(object):
    class User(UserMixin):
        def __init__(self, name: str, password: str, /):
            self.id = name
            self.password = password

    def __init__(self, app: Flask, /):
        app.secret_key = app.config['AUTHENTICATION_KEY'] or session_key()

        manager = login_manager.LoginManager()
        manager.login_view = 'login.login'  # type: ignore
        manager.init_app(app)

        @manager.user_loader
        def user_loader(*arg):
            # A session belongs to the password it was opened with: changing the password ends it (#66).
            # It also ends by time and by a new epoch (#2036).
            from ..core import signin
            password = app.config['AUTHENTICATION_PASSWORD']
            if not app.config.get('LOGIN_DISABLED'):
                if session.get(SESSION_PASSWORD) != password_mark(password):
                    return None
                if not signin.session_ok(session.get(SESSION_EPOCH), session.get(SESSION_SIGNED_IN)):
                    return None
            return self.User('admin', password)

        # An empty password switches login off for every route.
        app.config['LOGIN_DISABLED'] = app.config['AUTHENTICATION_PASSWORD'] == ''
        if not app.config['LOGIN_DISABLED']:
            # The 30 days for sessions from before count from the first start, not from the first visit.
            sign_in_state()

    # True when login is switched off or the user is logged in.
    @staticmethod
    def is_authenticated() -> bool:
        return current_app.config['LOGIN_DISABLED'] or current_user.is_authenticated

    @staticmethod
    def is_enabled() -> bool:
        return not current_app.config['LOGIN_DISABLED']


SESSION_PASSWORD = 'bw_password'
SESSION_EPOCH = 'bw_epoch'
SESSION_SIGNED_IN = 'bw_signed_in'
SESSION_ID = 'bw_session'
SESSION_HALF = 'bw_half'
SESSION_CONFIRMED = 'bw_confirmed'
SESSION_TOKEN = 'bw_add_csrf'    # made by `bw_add_token` of views.py
SESSION_TOKEN_FORM = 'bw_token_form'    # what was typed into the token form, kept in the session while the person confirms
SIGN_IN_KEYS = (SESSION_PASSWORD, SESSION_EPOCH, SESSION_SIGNED_IN, SESSION_ID, SESSION_HALF, SESSION_CONFIRMED, SESSION_TOKEN,
                SESSION_TOKEN_FORM)
HALF_SECONDS = 300
CONFIRM_SECONDS = 600


def sign_in_state():
    """The sign-in state, or None when its file cannot be used (that is logged where it is found)."""
    from ..core import signin
    try:
        return signin.state()
    except signin.SignInFileError:
        return None


def password_mark(password):
    """What the session keeps of the password: a keyed digest, never the password itself."""
    return hmac.new(current_app.secret_key.encode(), b'bw-session:' + password.encode(), hashlib.sha256).hexdigest()


def session_key():
    """The signing key for browser sessions when BW_AUTHENTICATION_KEY is not set (#60).

    Generated once and kept beside the database (mode 600), so sessions survive a restart. Without a
    writable database folder the key lives in memory only: sessions then end at every restart, but the
    app never runs with an empty key.
    """
    folder = Path(os.environ.get('BW_DB_PATH') or 'data/brickwork.db').parent
    path = folder / 'session.key'

    def stored():
        value = path.read_bytes().decode('ascii', 'replace').strip()
        if len(value) < 32:
            return None
        if path.stat().st_mode & 0o077:
            try:
                path.chmod(0o600)
            except OSError:
                logging.warning('The session key %s is readable by others; make it mode 600', path)
        return value

    def publish(replace):
        # Written to a private temp file first, so no worker ever reads a half-written key.
        value = secrets.token_urlsafe(48)
        temporary = folder / f'.session.key.{os.getpid()}.{secrets.token_hex(4)}'
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'w') as stream:
            stream.write(value + '\n')
        try:
            if replace:
                os.replace(temporary, path)
            else:
                os.link(temporary, path)  # fails if another worker published first
        except FileExistsError:
            return stored()
        finally:
            temporary.unlink(missing_ok=True)
        logging.info('Created a browser session key in %s', path)
        return value
    try:
        if path.is_file():
            value = stored()
            if value:
                return value
            logging.warning('The session key %s was damaged; it is replaced and open sessions end', path)
            return publish(replace=True)
        if folder.is_dir():
            return publish(replace=False)
    except (OSError, ValueError) as exc:
        logging.warning('Could not use a session key in %s (%s); set BW_AUTHENTICATION_KEY, or sessions end at restart',
                        folder, getattr(exc, 'strerror', None) or exc)
    return secrets.token_urlsafe(48)


login_page = Blueprint('login', __name__)


def login_form(wait=0, unusable=False):
    return render_template('web/toni/login.html', next=request.args.get('next'), wrong_password=request.args.get('wrong_password'),
                           wait=wait, unusable=unusable), 429 if wait else 503 if unusable else 200


@login_page.get('/login')
def login():
    from ..core.throttle import LOGIN
    wait = LOGIN.wait(request.remote_addr)
    return login_form(wait, not wait and LoginManager.is_enabled() and sign_in_state() is None)


def cross_site():
    """True for a request that the browser marks as coming from another site."""
    return request.headers.get('Sec-Fetch-Site') not in (None, 'same-origin', 'none')


def sign_in_session(state):
    """The only place that signs a browser in; `state` is None when login is switched off."""
    from ..core import signin
    password = current_app.config['AUTHENTICATION_PASSWORD']
    login_user(LoginManager.User('admin', password))
    session[SESSION_PASSWORD] = password_mark(password)
    if state:
        session[SESSION_EPOCH] = state['epoch']
        session[SESSION_SIGNED_IN] = int(signin.now())
    for key in (SESSION_HALF, SESSION_CONFIRMED, SESSION_TOKEN, SESSION_TOKEN_FORM):
        session.pop(key, None)
    session[SESSION_ID] = secrets.token_hex(16)


def drop_sign_in():
    """Sign this browser out and forget everything that belongs to a sign-in."""
    logout_user()
    for key in SIGN_IN_KEYS:
        session.pop(key, None)


def local_target(target, default='/'):
    """`target` when it is a path on this site, else `default`."""
    if not isinstance(target, str) or not target.startswith('/') or target.startswith('//') or '\\' in target:
        return default
    if any(ord(char) < 32 or ord(char) == 127 for char in target):
        return default
    try:
        parsed = urlsplit(target)
    except ValueError:
        return default
    return default if parsed.scheme or parsed.netloc else target


def password_right(password):
    """Compared in constant time; an empty password is wrong."""
    expected = str(current_app.config['AUTHENTICATION_PASSWORD'])
    return bool(password) and hmac.compare_digest(password.encode(), expected.encode())


@dataclass(frozen=True)
class Tried:
    """The result of a try, never saying which part was wrong; `recovery`: a recovery code works although app codes are blocked."""
    ok: bool
    wait: int = 0
    recovery: bool = False


def password_and_code(password, code, client):
    """A `Tried`. Raises what `signin.check_code` raises, and SignInFileError."""
    from ..core import signin
    from ..core.throttle import LOGIN
    # Read before the try: a wrong password and a wrong code must get the same answer.
    is_app = signin.is_app_code(code)
    app = signin.confirm_wait() if is_app else 0
    # Only the block of this address stops the try: a recovery code works while app codes are blocked.
    wait = LOGIN.wait(client)
    if wait:
        return Tried(False, max(wait, app))
    waits = {}
    if app:
        LOGIN.fail(client)    # `check_code` counts nothing during a block
    elif signin.check_code(code, client, allowed=password_right(password), signed_in=True, waits=waits):
        return Tried(True)
    # Read again after the try: this answer names the wait that the try started.
    own = max(waits.get('address', 0), LOGIN.wait(client))
    # Read for every kind of code: `check_code` hides a damaged file, this read raises SignInFileError for it.
    after = signin.confirm_wait()
    app = max(app, waits.get('codes', 0), after if is_app else 0)
    return Tried(False, max(own, app), bool(app) and not own and signin.recovery_codes_left() > 0)


def _half_holds(held):
    from ..core import signin
    if not LoginManager.is_enabled() or not isinstance(held, dict):
        return False
    mark, epoch, at = held.get('password'), held.get('epoch'), held.get('at')
    if not isinstance(mark, str) or not isinstance(epoch, str) or type(at) is not int:
        return False
    try:
        state, factor = signin.state(), signin.second_factor_on()
    except signin.SignInFileError:
        return False
    moment = signin.now()
    expected = password_mark(current_app.config['AUTHENTICATION_PASSWORD'])
    # Compared this way round, a huge number cannot overflow.
    return (factor and moment - HALF_SECONDS <= at <= moment
            and hmac.compare_digest(mark.encode('utf-8', 'surrogatepass'), expected.encode())
            and hmac.compare_digest(epoch.encode('utf-8', 'surrogatepass'), state['epoch'].encode()))


def half_signed_in():
    """True while the password step of this browser still counts; anything else is dropped."""
    if _half_holds(session.get(SESSION_HALF)):
        return True
    session.pop(SESSION_HALF, None)
    return False


def confirm():
    """Remember that this session has just proven who it is."""
    from ..core import signin
    if not isinstance(session.get(SESSION_ID), str):    # a session from before this version
        session[SESSION_ID] = secrets.token_hex(16)
    session[SESSION_CONFIRMED] = {'session': session[SESSION_ID], 'epoch': session.get(SESSION_EPOCH), 'at': int(signin.now())}


def confirmed():
    """Whether this session was confirmed in the last ten minutes; always true without a password."""
    from ..core import signin
    if not LoginManager.is_enabled():
        return True
    held, identifier = session.get(SESSION_CONFIRMED), session.get(SESSION_ID)
    if not current_user.is_authenticated or not isinstance(held, dict) or not isinstance(identifier, str):
        return False
    at = held.get('at')
    if type(at) is not int or held.get('session') != identifier or held.get('epoch') != session.get(SESSION_EPOCH):
        return False
    moment = signin.now()
    return moment - CONFIRM_SECONDS <= at <= moment


def confirmation_missing():
    """Whether a risky step of this browser must be confirmed first (#2040); a sign-in file that cannot be used refuses."""
    from ..core import signin
    if not LoginManager.is_enabled():
        return False
    try:
        return signin.second_factor_on() and not confirmed()
    except signin.SignInFileError:
        return True


def drop_confirmation():
    session.pop(SESSION_CONFIRMED, None)


def keep_token_form(name, scopes):
    """Keep what was typed into the token form while the person confirms. Nothing is cut: it gets only checked values."""
    from ..core import signin, tokens
    session[SESSION_TOKEN_FORM] = {'name': name, 'scopes': [scope for scope in tokens.SCOPES if scope in scopes],
                                   'at': int(signin.now())}


def kept_token_form(use):
    """The kept form as arguments of the token page; {} when there is none that still counts.

    It leaves the session when `use` is true, and at any look when it is damaged, invalid or too old.
    """
    form = _form_that_counts(session.get(SESSION_TOKEN_FORM))
    if use or not form:
        session.pop(SESSION_TOKEN_FORM, None)
    return form


def _form_that_counts(held):
    from ..core import errors, signin, tokens
    if not isinstance(held, dict):
        return {}
    name, scopes, at = held.get('name'), held.get('scopes'), held.get('at')
    if not isinstance(name, str) or not isinstance(scopes, list) or not all(isinstance(scope, str) for scope in scopes) or type(at) is not int:
        return {}
    moment = signin.now()
    if not moment - CONFIRM_SECONDS <= at <= moment:
        return {}
    try:
        tokens.check_new(name, scopes)
    except errors.ValidationFailed:
        return {}
    return {'form_name': name, 'form_scopes': [scope for scope in tokens.SCOPES if scope in scopes]}


def ask_to_confirm(reason, next_url=None):
    """A redirect to "Confirm it is you" that leads back to `next_url`, or to this page for a GET."""
    if next_url is None and request.method == 'GET':
        next_url = request.full_path.removesuffix('?')
    return redirect(url_for('web.bw_confirm', reason=reason, next=next_url))


@login_page.post('/login')
def do_login():
    from ..core import signin
    from ..core.throttle import LOGIN
    # No CSRF token on this one form: scripts and existing tests post without one. A request from another site is still refused.
    if cross_site():
        abort(403)
    client = request.remote_addr
    if LOGIN.wait(client):
        return login()
    state = None
    if LoginManager.is_enabled():
        state = sign_in_state()
        if state is None:
            return login_form(unusable=True)
    password = request.form.get('password', '')
    if not password_right(password):
        LOGIN.fail(client)
        return redirect(url_for('login.login', wrong_password=True, next=request.args.get('next')))
    factor = False
    if state:
        try:
            factor = signin.second_factor_on()
        except signin.SignInFileError:
            return login_form(unusable=True)
    if factor:
        # No `LOGIN.succeed`: the count goes on until the code is right too.
        drop_sign_in()
        session[SESSION_HALF] = {'password': password_mark(password), 'epoch': state['epoch'], 'at': int(signin.now())}
        return redirect(url_for('login.code', next=request.args.get('next')))
    LOGIN.succeed(client)
    sign_in_session(state)
    return redirect(local_target(request.args.get('next', '/')))


def code_form(wait=0, wrong=False, error='', status=200):
    """The second step; the code field is always empty."""
    from .views import bw_add_token
    page = render_template('web/toni/login_code.html', next=request.args.get('next'), recovery=request.args.get('recovery') == '1',
                           wait=wait, wrong=wrong, error=error, csrf_token=bw_add_token())
    return make_response(page, 429 if wait else status)


@login_page.after_request
def code_step_is_not_stored(response):
    if request.endpoint in ('login.code', 'login.check_code'):
        response.headers['Cache-Control'] = 'no-store'
    return response


@login_page.get('/login/code')
def code():
    if not half_signed_in():
        return redirect(url_for('login.login', next=request.args.get('next')))
    return code_form()


@login_page.post('/login/code')
def check_code():
    from ..core import signin
    from ..core.throttle import LOGIN
    from .views import bw_add_csrf
    if cross_site():
        abort(403)
    if not half_signed_in():
        return redirect(url_for('login.login', next=request.args.get('next')))
    bw_add_csrf(request.form)
    client = request.remote_addr
    typed = request.form.get('code', '')
    blocked = LOGIN.wait(client)
    waits = {}
    # A block of app codes does not stop the try: a recovery code works while app codes are blocked.
    try:
        if not blocked:
            state = signin.state()    # read before the check: a sign-out everywhere in between ends this sign-in too
            if signin.check_code(typed, client, waits=waits):
                sign_in_session(state)
                return redirect(local_target(request.args.get('next', '/')))
        wait = max(blocked, waits.get('address', 0), LOGIN.wait(client))
        # Read for every kind of code: `check_code` hides a damaged file, this read raises SignInFileError for it.
        after = signin.code_wait()
        if signin.is_app_code(typed):
            wait = max(wait, waits.get('codes', 0), after)
    except signin.SecondFactorError as exc:
        return code_form(error=str(exc), status=503)
    except signin.SignInFileError:
        return login_form(unusable=True)
    except OSError:
        return code_form(error=signin.NOT_SAVED, status=503)
    return code_form(wait, wrong=not blocked)


@login_page.route('/logout', methods=['GET', 'POST'])
def logout():
    # A link from another site cannot log you out (#66): browsers mark such requests cross-site.
    if cross_site():
        return redirect(url_for('index.index'))
    drop_sign_in()
    return redirect(url_for('index.index'))
