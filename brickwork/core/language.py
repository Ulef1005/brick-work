"""The language of a page request and the translation functions (ADR 0069).

The English sentence is the key. English reads no catalogue, so a broken or missing catalogue cannot change an English page.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import gettext as std_gettext
import logging
from pathlib import Path

from markupsafe import escape

ENGLISH = 'en'
# The languages the app offers. A language joins when its message catalogue is finished; `scripts/translations.py check` then demands a complete one.
LANGUAGES = (ENGLISH,)
# The stored setting. A value may be storable before its language is offered: German has no effect until it joins LANGUAGES.
SETTING_KEY = 'language'
SETTING_VALUES = ('auto', ENGLISH, 'de')
SETTING_DEFAULT = 'auto'
FOLDER = Path(__file__).resolve().parents[1] / 'translations'
_HEADER_LIMIT = 1000    # a browser sends far less; what is longer is not parsed

# A plain context variable is right here: a request runs in one greenlet, and neither threading.Thread, gevent.spawn nor a thread pool takes
# the value over from its creator. So background threads, jobs and the command line read English without doing anything.
_language = ContextVar('brickwork_language', default=ENGLISH)
_catalogues = {}
_log = logging.getLogger(__name__)


def stored_setting(value):
    """The setting as read: a missing or unknown stored value is the default, so an old or hand-edited row never breaks a reader."""
    return value if value in SETTING_VALUES else SETTING_DEFAULT


def valid_setting(value):
    """The one check every writer uses; returns the value or raises with the sentence for the person."""
    if value not in SETTING_VALUES:    # tuple membership compares only, so a list or a dict is refused too
        raise ValueError(f"Choose {', '.join(SETTING_VALUES[:-1])} or {SETTING_VALUES[-1]} for {SETTING_KEY}")
    return value


def current():
    """The language of what runs now. English outside a page request, also in threads and greenlets that a request starts."""
    return _language.get()


def set_current(language):
    """Set the language; the request hooks of the app call this at the start and the end of a request."""
    _language.set(language)


@contextmanager
def using(language):
    """Another language for one block. A page request uses `using(ENGLISH)` around text that is stored or exported."""
    token = _language.set(language)
    try:
        yield
    finally:
        _language.reset(token)


def catalogue(language):
    """The catalogue of a language, read once. `language` only ever comes from the offered languages, never straight from a header."""
    found = _catalogues.get(language)
    if found is None:
        path = FOLDER / language / 'LC_MESSAGES' / 'messages.mo'
        try:
            with open(path, 'rb') as file:
                found = std_gettext.GNUTranslations(file)
        except Exception as error:    # a damaged file raises many kinds of error, and none of them may break a page
            _log.warning('The message catalogue %s cannot be read (%r), so the pages of the language %s are English.', path, error, language)
            found = std_gettext.NullTranslations()
        _catalogues[language] = found
    return found


def _fill(text, values):
    """The text with its values. A translation is data: the result stays a plain str, which a template escapes as before."""
    if not values:
        return text
    if any(hasattr(value, '__html__') for value in values.values()):
        # One value is markup, so the result is markup: the sentence itself and every other value must be escaped here.
        return escape(text) % values
    return text % values


def gettext(message, /, **values):
    """The message in the current language. With values it is filled with `text % values`, without them a percent sign needs no doubling."""
    if not message:
        return ''    # gettext answers the empty message with the header of the catalogue
    language = _language.get()
    return _fill(message if language == ENGLISH else catalogue(language).gettext(message), values)


def ngettext(singular, plural, n, /, **values):
    """The form of a message for `n`. The sentence always gets `n` as `%(num)s`; pass `num` to show a formatted number instead.

    The values are therefore never empty, so a literal percent sign in these sentences is written `%%`.
    """
    if not singular:
        return ''
    language = _language.get()
    if language == ENGLISH:
        text = singular if n == 1 else plural
    else:
        text = catalogue(language).ngettext(singular, plural, n)
    return _fill(text, {'num': n, **values})


_ = gettext


def N_(message):
    """Mark a message of a table built at import for the extraction; `_()` translates it when it is shown."""
    return message


def _quality(value):
    """The q of a header entry, or None when it is not a plain number from 0 to 1. The header is untrusted, float() takes too much."""
    value = value.strip()
    if not value or value.strip('0123456789.'):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if number <= 1 else None


def _accepted(header, offered):
    """The offered language the Accept-Language header likes best, or None. Broken entries are left out."""
    names = {language.lower(): language for language in offered}
    best, best_quality = None, 0.0    # q=0 never beats this, and at equal q the earlier entry stays
    for entry in header[:_HEADER_LIMIT].split(','):
        tag, *parameters = entry.split(';')
        tag = tag.strip().lower()
        if not tag or tag == '*' or not tag.isascii():
            continue
        quality = 1.0
        for parameter in parameters:
            name, _separator, value = parameter.partition('=')
            if name.strip().lower() == 'q':
                quality = _quality(value)
        if quality is None or quality <= best_quality:
            continue
        found = names.get(tag) or names.get(tag.split('-')[0])
        if found:
            best, best_quality = found, quality
    return best


def resolve(setting, accept_language, offered):
    """The language of a page: an offered setting, else the browser's best offered one, else English (or the first offered)."""
    if setting in offered:
        return setting
    found = _accepted(accept_language or '', offered)
    if found:
        return found
    if ENGLISH in offered or not offered:
        return ENGLISH
    return offered[0]
