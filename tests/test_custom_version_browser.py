"""#1877: real-Chrome tests of the New version page of a custom set, and its way in on the set's page. All data invented."""
from tests import rendered
from tests.api2 import app4, call, coll, pair, v2, world  # noqa: F401
from tests.test_custom_set_add_page import CSV, _state, env  # noqa: F401
from tests.test_custom_set_browser import LONG_CSV, _b64, _draw, _job, _script, _serve
from tests.test_custom_version_screen import (LIST_B, OLDER, ONE, THREE, _archive, _copies, _csv, _import, _lines,
                                              _older_second_copy, _second_copy, _set, _url, _versions)
from tests.test_own_model_view import web  # noqa: F401

pytestmark = rendered.group

OLD_LINES = [(2, 0), (4, 0)]
NEW_LINES = [(1, 0), (5, 1)]
REPLACED = 'The parts list of Dock was replaced.'
ALL_DIFFERENT = _csv('3001,,4,5,False', '3023,,4,5,False', '3001,,4,5,True')   # against THREE: three different lines
LONG_NAME = 'H' * 120

# A page that navigates ends the job's script, so the navigation is cancelled and only recorded.
HOLD_JS = r"""
const heldUrls = [];
navigation.addEventListener('navigate', event => {
  heldUrls.push(event.destination.url);
  event.preventDefault();
});
"""

COMPARE_JS = r"""
chooseFile('cs-parts-file', D.file, D.fileName, 'text/csv');
await waitFor(() => !$('cs-result').hidden, 'the comparison (#cs-result)');
"""

# The link is in the set page's "Part list" section, which is folded when the page opens.
WAY_IN_JS = r"""
await waitFor(() => document.querySelector('.bc-custom-version a.button'), 'the link .bc-custom-version a.button');
const link = document.querySelector('.bc-custom-version a.button');
const fold = link.closest('.bw-fold-body');
if (fold && fold.hidden) {
  const toggle = document.querySelector(`[aria-controls~="${fold.id}"]`) || fold.closest('.bw-fold').querySelector('[aria-expanded]');
  must(toggle, `Missing the button that opens #${fold.id}`);
  toggle.click();
}
await waitFor(() => isVisible(link), 'the link to be visible after opening its section');
must(link.textContent.trim() === 'Import a new version', `Unexpected link text "${link.textContent.trim()}"`);
must(link.getAttribute('href') === D.page, `Expected href ${D.page}, got ${link.getAttribute('href')}`);
"""

SHOWN_JS = COMPARE_JS + r"""
for (const [id, want] of [['cs-new', 'New · 1 line'], ['cs-different', 'Different quantity · 1 line'],
                          ['cs-removed', 'No longer in it · 1 line']]) {
  must(isVisible($(id)), `Expected #${id} to be visible`);
  must(textOf(`${id}-title`) === want, `Expected #${id}-title "${want}", got "${textOf(`${id}-title`)}"`);
}
checkFocus('cs-info');
"""

IMPORT_JS = HOLD_JS + COMPARE_JS + r"""
$('cs-import').click();
await waitFor(() => heldUrls.length, 'the way back to the set after the import');
must(new URL(heldUrls[0]).pathname === D.set, `Expected to go to ${D.set}, got ${heldUrls[0]}`);
"""

UNDO_JS = HOLD_JS + r"""
const undoButton = () => [...document.querySelectorAll('button')].find(b => b.textContent.trim() === 'Undo' && isVisible(b));
await waitFor(() => undoButton() && document.body.innerText.includes(D.message), 'the receipt with Undo');
undoButton().click();
await waitFor(() => performance.getEntriesByType('resource').some(entry => entry.name.endsWith('/undo')), 'the answer to Undo');
await pause(500);
"""


def _config(item_id, content=LIST_B, name='b.csv', **more):
    return dict(page=_url(item_id), set=f'/collection/item/{item_id}', file=_b64(content), fileName=name, message=REPLACED, **more)


def _two_copies(env):
    item_id = _set(env)
    _second_copy(env, item_id)
    return item_id


def _compare_and_import(env, tmp_path, base, item_id):
    """From the set's page to a comparison that stores nothing; returns the job of the import, for the caller's tab."""
    config = _config(item_id)
    before = _state(env)
    _draw(tmp_path, [
        _job(base, tmp_path, 0, path=config['set'], wait='.bc-custom-version', script=_script(config, WAY_IN_JS)),
        _job(base, tmp_path, 1, path=config['page'], script=_script(config, SHOWN_JS)),
    ])
    assert _state(env) == before
    return [_job(base, tmp_path, 2, path=config['page'], script=_script(config, IMPORT_JS))]


def test_the_import_replaces_the_list_of_both_copies(env, tmp_path):  # noqa: F811
    item_id = _two_copies(env)
    with _serve(env['client']) as (base, _):
        _draw(tmp_path, _compare_and_import(env, tmp_path, base, item_id))
    copies = _copies(env, item_id)
    assert len(copies) == 2
    assert [_lines(env, copy_id) for copy_id in copies] == [NEW_LINES, NEW_LINES]


def test_replace_and_undo_from_the_set_page(env, tmp_path):  # noqa: F811
    item_id = _two_copies(env)
    config = _config(item_id)
    with _serve(env['client']) as (base, seen):
        jobs = _compare_and_import(env, tmp_path, base, item_id)
        # The same tab, so the receipt in sessionStorage is there on the set's page.
        jobs.append(_job(base, tmp_path, 3, path=config['set'], wait='.bc-custom-version', script=_script(config, UNDO_JS)))
        _draw(tmp_path, jobs)
    assert ('POST', _url(item_id) + '/import') in seen, seen
    copies = _copies(env, item_id)
    assert len(copies) == 2
    assert [_lines(env, copy_id) for copy_id in copies] == [OLD_LINES, OLD_LINES]
    assert [(v['seq'], v['is_latest']) for v in _versions(env, item_id)] == [(1, 1), (2, 0)]


LAYOUT_JS = r"""
checkLayout('empty page', D.width);
""" + COMPARE_JS + r"""
for (const id of D.cards) must(isVisible($(id)), `Expected #${id} to be visible`);
checkLayout('comparison', D.width);
const more = [...document.querySelectorAll('#cs-result button[id$="-more"]')].filter(isVisible);
must(more.length >= D.more, `Expected at least ${D.more} "more" buttons, got ${more.length}`);
for (const button of more) {
  const rows = $(button.id.replace(/-more$/, '-rows'));
  button.click();
  must(button.hidden && [...rows.children].every(isVisible), `Expected #${button.id} to show every line`);
}
checkLayout('all lines', D.width);
"""


def test_the_new_version_page_at_narrow_widths(env, tmp_path):  # noqa: F811
    open_lines = _set(env, ONE, name=LONG_NAME)
    changed = _set(env, THREE, name=LONG_NAME, request='t' * 24, number='MOC-202')
    cases = [(open_lines, CSV, ['cs-check', 'cs-unmatched'], 0), (changed, ALL_DIFFERENT, ['cs-different'], 1)]
    with _serve(env['client']) as (base, _):
        jobs = []
        for width in (390, 320):
            for item_id, content, cards, more in cases:
                config = _config(item_id, content, LONG_CSV, width=width, cards=cards, more=more)
                jobs.append(_job(base, tmp_path, len(jobs), path=config['page'], width=width, script=_script(config, LAYOUT_JS)))
        _draw(tmp_path, jobs)


SET_PAGE_JS = WAY_IN_JS + r"""
must(matchMedia(`(width: ${D.width}px)`).matches, `Expected viewport width ${D.width}px, got innerWidth=${innerWidth}`);
const doc = document.documentElement;
must(doc.scrollWidth <= doc.clientWidth, `Sideways scroll at ${D.width}px: ${doc.scrollWidth} > ${doc.clientWidth}`);
const height = link.getBoundingClientRect().height;
must(height >= 44 - 0.01, `The link is ${height.toFixed(1)}px high at ${D.width}px`);
const said = /\bolder\b/i.test(document.body.innerText);
const section = (link.closest('.bw-fold') || link.parentElement).innerText;
must(said === D.older, `Expected the line for an older copy: ${D.older}, got ${said}; the section says: ${section.slice(0, 600)}`);
"""


def _set_page_jobs(base, tmp_path, item_id, older, first):
    jobs = []
    for index, width in enumerate((390, 320), first):
        config = _config(item_id, width=width, older=older)
        jobs.append(_job(base, tmp_path, index, path=config['set'], width=width, wait='.bc-custom-version',
                         script=_script(config, SET_PAGE_JS)))
    return jobs


def test_the_set_page_at_narrow_widths(env, tmp_path):  # noqa: F811
    item_id = _set(env)
    second = _second_copy(env, item_id)
    with _serve(env['client']) as (base, _):
        _draw(tmp_path, _set_page_jobs(base, tmp_path, item_id, False, 0))
        _archive(env, second, '2026-12-01T00:00:00Z')
        assert _import(env, item_id, LIST_B).status_code == 200
        _archive(env, second, None)
        _draw(tmp_path, _set_page_jobs(base, tmp_path, item_id, True, 2))


SAME_FILE_JS = COMPARE_JS + r"""
must(isVisible($('cs-result')), 'Expected #cs-result to be visible');
for (const id of ['cs-new', 'cs-different', 'cs-removed']) must(!isVisible($(id)), `Expected #${id} to be hidden`);
const said = [...$('cs-copies-text').querySelectorAll('p')].map(p => p.textContent.trim());
must(said[0] === D.older, `Expected first "${D.older}", got "${said[0]}"`);
must(said.slice(1).some(text => text.includes('Copy 2') && text.includes('need a check again')),
     `Expected a later sentence for Copy 2, got ${JSON.stringify(said)}`);
must(!$('cs-import').disabled, 'Expected #cs-import to be enabled');
checkLayout('an older copy and the same file', D.width);
"""


def test_the_same_file_with_an_older_copy(env, tmp_path):  # noqa: F811
    item_id = _older_second_copy(env, LIST_B)
    config = _config(item_id, width=390, older=OLDER)
    with _serve(env['client']) as (base, _):
        _draw(tmp_path, [_job(base, tmp_path, 0, path=config['page'], width=390, script=_script(config, SAME_FILE_JS))])
