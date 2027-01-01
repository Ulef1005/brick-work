# 0069. Translations with gettext

- **Status:** accepted
- **Date:** 2027-01-01
- **Decided by:** brick-work session, in [#2060](https://github.com/Ulef1005/brick-work/issues/2060)

## Context

#321 wants the interface in more languages. English must stay byte for byte the same, and the app runs offline with few dependencies.

## Decision

- **The English sentence is the key.** English pages read no catalogue, so English cannot break through a catalogue.
- **Python and templates use one function pair,** `_()` and `ngettext()` in `brickwork/core/language.py`, on the standard library's `gettext`. Tables built at import use `N_()`.
- **Templates use Jinja's i18n extension in the old style,** `{{ _('…') }}` and `{{ ngettext('…', '…', n) }}`. The new style and `{% trans %}` are not used, because both mark the translated text as safe HTML. A translation is data and is escaped like any other value.
- **Scripts:** `formatting.js` will get `msg()`, `msgn()` and a number function. `scripts/translations.py` will generate `static/web/toni/messages-<language>.js` from the same catalogue, loaded only on a page that is not English. This is built with #323, not now.
- **The language belongs to one page request** (a context variable, set at the start, back to English at the end). The API, the MCP server, the command line, background jobs, logs, exports and stored text stay English. A streamed answer without the request context runs after the end of the request and is therefore English.
- **Babel extracts, updates, compiles and checks the message catalogues** on a developer's machine and in the tests. It is in `requirements-dev.txt` only. `.po` and `.mo` files are committed, because the image has no Babel; the check says when a `.mo` is older than its `.po`.
- **`scripts/translation-slices.toml` gives every template, script and Python module to one slice** or says why its text stays English. `LANGUAGES` stays `('en',)` until a catalogue is finished.

## Why not Flask-Babel

It makes Babel a run-time dependency of the app. It installs the new-style functions, which mark translations as safe. Its language choice and its formatting of dates and numbers bring nothing, because Brick Work has its own formatting and one rule for the API.

## Consequences

- Jinja keeps a `{% set x = _('…') %}` at the top level of a template that is imported without context with the language of its first use, so such text belongs inside a macro.
- A sentence with a value uses a named placeholder. A percent sign is doubled only in a sentence that is filled.
- Each slice marks itself done in the file list, and its pages are then checked.

## Links

- Issues: [#2060](https://github.com/Ulef1005/brick-work/issues/2060), [#321](https://github.com/Ulef1005/brick-work/issues/321), [#322](https://github.com/Ulef1005/brick-work/issues/322), [#323](https://github.com/Ulef1005/brick-work/issues/323)
- Code: `brickwork/core/language.py`, `brickwork/web/ui.py`, `scripts/translation-slices.toml`
