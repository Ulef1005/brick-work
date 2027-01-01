"""A test language `xx` that marks every translated message, so a test sees which text went through the catalogue (ADR 0069)."""
import gettext

from brickwork.core import language


class Marked(gettext.NullTranslations):
    """Every message between ⟦ and ⟧, singular and plural."""

    def gettext(self, message):
        return f'⟦{message}⟧'

    def ngettext(self, singular, plural, n):
        return f'⟦{singular if n == 1 else plural}⟧'


def offer_marked(monkeypatch, app=None):
    """Put the catalogue of `xx` in place for one test; with `app`, offer `xx` on its pages."""
    monkeypatch.setitem(language._catalogues, 'xx', Marked())
    if app is not None:
        monkeypatch.setitem(app.config, 'LANGUAGES', ('en', 'xx'))
