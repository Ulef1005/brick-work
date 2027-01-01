"""#2039: "Sign-in and devices", the set-up of the second factor and "Confirm it is you"."""
from functools import wraps
from urllib.parse import urlsplit

from flask import abort, flash, get_flashed_messages, jsonify, redirect, request, session, url_for
from flask_login import login_required

from ..core import errors, labels, signin
from ..core.language import _, N_
from ..core.read_only import read_only
from ..core.throttle import LOGIN
from .auth import (confirm, confirmation_missing, drop_confirmation, drop_sign_in, local_target, LoginManager, password_and_code,
                   password_right, SESSION_EPOCH, SESSION_SIGNED_IN, Tried)
from .sync_common import _same_origin
from .views import bw_add_csrf, bw_add_token, render_no_store, web_page

READ_ONLY = N_('This Brick Work is read-only: the second factor cannot be changed.')
REASONS = {'token': N_('Creating an API token needs your password and a code.'),
           'token-undo': N_('Restoring a revoked API token needs your password and a code.')}
OTHER_REASON = N_('This step needs your password and a code.')
PASSWORD_REASONS = {'token': N_('Creating an API token needs your password.'),
                    'token-undo': N_('Restoring a revoked API token needs your password.')}
OTHER_PASSWORD_REASON = N_('This step needs your password.')
ENDPOINTS = frozenset(f'web.{name}' for name in (
    'bw_sign_in', 'bw_sign_in_change', 'bw_second_factor_start', 'bw_second_factor_set_up', 'bw_second_factor_turn_on',
    'bw_sign_out_everywhere', 'bw_confirm', 'bw_confirm_check'))


@web_page.after_request
def _sign_in_pages_are_not_stored(response):
    # Also for redirects and refusals, which `render_no_store` does not see.
    if request.endpoint in ENDPOINTS:
        response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.before_app_request
def _check_confirmations_of_browsers():
    # The API signs in by bearer token only, never by cookie, so a browser session cannot use that path to avoid the check.
    api = request.path == '/api' or request.path.startswith('/api/')
    signin.set_confirmation_check(None if api else confirmation_missing)


@web_page.teardown_app_request
def _end_the_confirmation_check(error=None):
    signin.set_confirmation_check(None)


def _not_stored(response):
    response.headers['Cache-Control'] = 'no-store'
    return response


def _page_before(default):
    """The page of this site that the Referer names, else `default`; never the confirm page or the login one."""
    try:
        came = urlsplit(request.headers.get('Referer', ''))
    except ValueError:
        return default
    # Under a prefix both the Referer's path and `url_for` contain it.
    if came.netloc != request.host or came.path in (url_for('web.bw_confirm'), url_for('login.login')):
        return default
    return local_target(came.path + ('?' + came.query if came.query else ''), default)


@web_page.app_errorhandler(signin.ConfirmationNeeded)
def _ask_for_confirmation(error):
    # Without a usable Referer: the token page of this event, which shows the Undo button for it.
    back = _page_before(url_for('web.bw_tokens', revoked=error.event_id))
    target = url_for('web.bw_confirm', reason=error.reason, next=back)
    accept = request.headers.get('Accept')
    if request.is_json or (accept is not None and 'text/html' not in accept):
        text = _(REASONS.get(error.reason, OTHER_REASON))
        response = jsonify(error=text, message=text, confirm=target)
        response.status_code = 403
        return _not_stored(response)
    return _not_stored(redirect(target))


def _page(template, status=200, **context):
    return render_no_store(template, csrf_token=bw_add_token(), **context), status


def _sign_in(status=200, error='', wait=0, wrong=False, unusable=False, recovery=False):
    enabled = LoginManager.is_enabled()
    on = enabled and not unusable and signin.second_factor_on()
    return _page('web/toni/web/bw_sign_in.html', status, enabled=enabled, on=on, left=signin.recovery_codes_left() if on else 0,
                 read_only=read_only(), switched_off=signin.switched_off(), switched_off_text=signin.SWITCHED_OFF,
                 error=error, wait=wait, wrong=wrong, recovery=recovery, unusable=unusable, messages=get_flashed_messages())


def _usable_file(view):
    """A sign-in file that cannot be used is a notice on a page, never a stack trace."""
    @wraps(view)
    def wrapped():
        try:
            return view()
        except signin.SignInFileError:
            return _sign_in(503, unusable=True)
    return wrapped


def _posted(view):
    @wraps(view)
    def wrapped():
        _same_origin()
        bw_add_csrf(request.form)
        if not LoginManager.is_enabled():
            abort(403)
        return view()
    return wrapped


def _refuse_read_only():
    if read_only():
        abort(403, _(READ_ONLY))


def _refused(result):
    """The page arguments for a `Tried` that is not ok."""
    return {'status': 429, 'wait': result.wait, 'recovery': result.recovery} if result.wait else {'wrong': True}


def _codes(codes, renewed=False):
    return _page('web/toni/web/bw_recovery_codes.html', codes=codes, renewed=renewed)


def _qr(address):
    """The QR code as one SVG path with a quiet zone of 4 modules; None without the library."""
    try:
        matrix = labels.qr_matrix(address)
    except errors.LabelsUnavailable:
        return None
    path = ''.join(f'M{x + 4} {y + 4}h1v1h-1z' for y, row in enumerate(matrix) for x, dark in enumerate(row) if dark)
    return {'path': path, 'size': len(matrix) + 8}


def _started_set_up():
    """(the started set-up, None), or (None, the answer when there is none to finish)."""
    try:
        setup = signin.pending_set_up()
    except signin.SecondFactorError as exc:
        return None, _sign_in(503, error=str(exc))
    if setup is None or signin.second_factor_on():
        return None, redirect(url_for('web.bw_sign_in'))
    return setup, None


def _set_up_page(status=200, wait=0, wrong=False):
    setup, answer = _started_set_up()
    if answer:
        return answer
    key = ' '.join(setup.secret[start:start + 4] for start in range(0, len(setup.secret), 4))
    return _page('web/toni/web/bw_second_factor_set_up.html', status, qr=_qr(setup.address), key=key, wait=wait, wrong=wrong)


def _confirm_page(status=200, wait=0, wrong=False, error='', recovery=False):
    reason, factor = request.args.get('reason'), signin.second_factor_on()
    reasons, other = (REASONS, OTHER_REASON) if factor else (PASSWORD_REASONS, OTHER_PASSWORD_REASON)
    return _page('web/toni/web/bw_confirm.html', status, factor=factor, reason=_(reasons.get(reason, other)),
                 reason_key=reason if reason in reasons else None, next=request.args.get('next'), wait=wait, wrong=wrong, error=error,
                 recovery=recovery)


@web_page.get('/manage/sign-in')
@login_required
@_usable_file
def bw_sign_in():
    return _sign_in()


@web_page.post('/manage/sign-in')
@login_required
@_usable_file
@_posted
def bw_sign_in_change():
    action = request.form.get('action')
    if action not in ('new-codes', 'turn-off'):
        abort(400)
    _refuse_read_only()
    if not signin.second_factor_on():    # turned off in another tab: nothing to try, nothing to count
        flash(_('The second factor is off.'))
        return redirect(url_for('web.bw_sign_in'))
    try:
        result = password_and_code(request.form.get('password', ''), request.form.get('code', ''), request.remote_addr)
        if not result.ok:
            return _sign_in(**_refused(result))
        if action == 'new-codes':
            return _codes(signin.new_recovery_codes(), renewed=True)
        signin.remove_second_factor()
        drop_confirmation()    # a confirmation ends when the factor is turned on or off
    except signin.SecondFactorError as exc:
        return _sign_in(503, error=str(exc))
    except OSError:
        return _sign_in(503, error=signin.NOT_SAVED)
    flash(_('The second factor is off.'))
    return redirect(url_for('web.bw_sign_in'))


@web_page.post('/manage/sign-in/start')
@login_required
@_usable_file
@_posted
def bw_second_factor_start():
    _refuse_read_only()
    try:
        signin.begin_set_up()
    except signin.SecondFactorError as exc:
        return _sign_in(503, error=str(exc))
    except OSError:
        return _sign_in(503, error=signin.NOT_SAVED)
    return redirect(url_for('web.bw_second_factor_set_up'))


@web_page.get('/manage/sign-in/set-up')
@login_required
@_usable_file
def bw_second_factor_set_up():
    if not LoginManager.is_enabled():
        return redirect(url_for('web.bw_sign_in'))
    return _set_up_page()


@web_page.post('/manage/sign-in/set-up')
@login_required
@_usable_file
@_posted
def bw_second_factor_turn_on():
    _refuse_read_only()
    # Before the password and before any count: the answer must not tell whether the password was right.
    answer = _started_set_up()[1]
    if answer:
        return answer
    client = request.remote_addr
    wait = LOGIN.wait(client)
    if wait:
        return _set_up_page(429, wait=max(wait, signin.confirm_wait()))
    waits = {}
    try:
        codes = signin.confirm_set_up(request.form.get('code', ''), allowed=password_right(request.form.get('password', '')), waits=waits)
        if codes is None:
            LOGIN.fail(client)
            wait = max(waits.get('codes', 0), LOGIN.wait(client), signin.confirm_wait())
            return _set_up_page(429 if wait else 200, wait=wait, wrong=True)
    except signin.SecondFactorError as exc:
        if str(exc) == signin.ALREADY_ON:    # a reload of the answer: the codes are never shown again
            return redirect(url_for('web.bw_sign_in'))
        return _sign_in(503, error=str(exc))
    except OSError:
        return _sign_in(503, error=signin.NOT_SAVED)
    LOGIN.succeed(client)
    drop_confirmation()    # a confirmation ends when the factor is turned on or off
    try:
        # This session stays signed in; `confirm_set_up` ended every other one with a new epoch.
        session[SESSION_EPOCH] = signin.state()['epoch']
        session.setdefault(SESSION_SIGNED_IN, int(signin.now()))
    except signin.SignInFileError:
        pass    # the codes must still be shown; this browser then has to sign in again
    return _codes(codes)


@web_page.post('/manage/sign-in/sign-out-everywhere')
@login_required
@_usable_file
@_posted
def bw_sign_out_everywhere():
    try:
        signin.sign_out_everywhere()
    except OSError:
        return _sign_in(503, error=signin.NOT_SAVED)
    drop_sign_in()
    return redirect(url_for('login.login'))


@web_page.get('/manage/confirm')
@login_required
@_usable_file
def bw_confirm():
    if not LoginManager.is_enabled():
        return redirect(url_for('web.bw_sign_in'))
    return _confirm_page()


@web_page.post('/manage/confirm')
@login_required
@_usable_file
@_posted
def bw_confirm_check():
    password, client = request.form.get('password', ''), request.remote_addr
    try:
        if signin.second_factor_on():
            result = password_and_code(password, request.form.get('code', ''), client)
        else:
            # No `LOGIN.succeed`: without a factor the count stays; with one, `check_code` clears it after a right code.
            result = Tried(False, LOGIN.wait(client))
            if not result.wait:
                if password_right(password):
                    result = Tried(True)
                else:
                    LOGIN.fail(client)
                    result = Tried(False, LOGIN.wait(client))
        if not result.ok:
            return _confirm_page(**_refused(result))
    except signin.SecondFactorError as exc:
        return _confirm_page(503, error=str(exc))
    except OSError:
        return _confirm_page(503, error=signin.NOT_SAVED)
    confirm()
    return redirect(local_target(request.args.get('next')))
