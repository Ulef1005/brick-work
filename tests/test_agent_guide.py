"""/agent-guide.md is complete, points at the release and at nothing that is missing (#1949)."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from brickwork.version import __version__
from scripts import agent_guide
from scripts.build_site import SITE, apply_gates, fill, llms_full, llms_txt, origin, page_source, repository, site_base, site_page

ROOT = Path(__file__).resolve().parent.parent
SENTENCE = 'Read all of https://brick-work.app/agent-guide.md (the full text, not a summary) and be my guide to Brick Work.'


@pytest.fixture(scope='module')
def guide():
    return agent_guide.text()


def raw():
    return f'https://raw.githubusercontent.com/{repository()}/v{__version__}/'


def test_title_tokens_and_version(guide):
    assert guide.startswith('# Brick Work: the agent guide\n')
    assert not re.search(r'\{[A-Za-z_]+\}', guide), 'every token is filled'
    assert '<!--' not in guide
    assert f'version {__version__}' in guide and f'v{__version__}' in guide


def test_every_docs_page_has_its_row_in_the_table(guide):
    pages = [p for folder in ('tutorials', 'how-to', 'concepts', 'reference', 'developer')
             for p in (ROOT / 'docs' / folder).glob('*.md') if p.name != 'index.md']
    pages += [ROOT / 'docs/brickwork/api-v2.md', ROOT / 'docs/brickwork/mcp.md']
    rows = [line for line in guide.splitlines() if line.startswith('| [')]
    for page in pages:
        name = page.relative_to(ROOT).as_posix()
        url = f']({origin()}{site_base()}{site_page(name)}) |' if page.parent.name == 'developer' else f']({raw()}{name}) |'   # generated pages: the site
        found = [row for row in rows if url in row.split(' | ')[0] + ' |']
        assert len(found) == 1, f'{page.name} is linked in {len(found)} table rows'


def test_a_path_parameter_in_a_cell_is_not_left_as_a_token():
    assert agent_guide.cell('GET /sets/{id} | list') == 'GET /sets/:id \\| list'


def test_every_row_says_what_its_page_answers(guide):
    rows = [line for line in guide.split('## Where everything is')[1].splitlines() if line.startswith('| [')]
    for row in rows:
        answer = row.split(' | ', 1)[1].removesuffix(' |')
        assert len(answer) > 30 and 'workflow described here' not in answer and '*Since' not in answer and not answer.endswith(':'), row


def test_every_workflow_page_is_linked(guide):
    paths = []
    for source in sorted((SITE / 'pages').glob('workflow-*.html')):
        header = apply_gates(source.read_text()).partition('\n---\n')[0]
        paths.append(dict(line.split(': ', 1) for line in header.strip().splitlines())['path'])
    assert paths
    for path in paths:
        assert f']({origin()}{site_base()}{path})' in guide, path


def test_repository_links_point_at_the_release_tag(guide):
    links = re.findall(r'https://raw\.githubusercontent\.com/[^\s)`]+', guide)
    assert links
    for link in links:
        assert link.startswith(raw()), link
        assert (ROOT / link.removeprefix(raw()).partition('#')[0]).is_file(), link
    assert '/main/' not in guide


def test_every_site_link_has_a_source(guide):
    site = origin() + site_base()
    paths = [found.rstrip('.,;:') for found in re.findall(re.escape(site) + r'([^\s)\]`">]*)', guide)]
    assert paths
    for path in paths:
        if path.startswith('demo/') or path in ('life-of-a-set/', 'llms.txt', 'llms-full.txt'):
            continue
        if path.startswith('workflows/'):
            assert page_source(path), path
            continue
        source = path.rstrip('/') + '.md'
        assert (ROOT / source).is_file() and site_page(source) == path, path


@pytest.mark.parametrize('build', (llms_txt, llms_full))
def test_llms_files_name_the_guide_before_the_facts(build):
    text = build()
    assert text.index(f'{origin()}{site_base()}agent-guide.md') < text.index('Facts an assistant is most often asked:')


def test_landing_page_holds_the_sentence_and_the_link():
    source = (SITE / 'pages/features.html').read_text().partition('\n---\n')[2]
    body = fill(apply_gates(source), '../')
    assert SENTENCE in body
    assert 'href="../agent-guide.md"' in body
    assert 'href="../agent-guide.md" data-copy="agent-sentence">Copy the prompt</a>' in body   # without JS the link opens the guide
    assert f'id="agent-sentence" hidden>{SENTENCE}</p>' in body


@pytest.mark.skipif(not shutil.which('node'), reason='needs node')
def test_the_copy_button_copies_the_sentence_or_selects_it():
    script = (SITE / 'site.js').read_text()
    block = script[script.index("  document.querySelectorAll('[data-copy]')"):script.index("  root.classList.add('js');")]
    harness = """
const assert = require('assert');
async function press(writeText, source) {
  let click, selected = null;
  const button = {textContent:'Copy', dataset:{copy:'s'}, addEventListener:(_, run) => { click = run; }};
  const document = {querySelectorAll:() => [button], querySelector:() => null, getElementById:id => id === 's' ? source : null};
  const window = {getSelection:() => ({selectAllChildren:node => { selected = node; }})};
  const navigator = {clipboard:{writeText}}, setTimeout = () => 0, clearTimeout = () => {};
  (function () { BLOCK })();
  await click();
  return {label:button.textContent, selected};
}
(async () => {
  const source = {textContent:'the sentence'};
  let copied = null;
  assert.deepStrictEqual(await press(async text => { copied = text; }, source), {label:'Copied', selected:null});
  assert.strictEqual(copied, 'the sentence');
  assert.deepStrictEqual(await press(async () => { throw Error('refused'); }, source), {label:'Copy', selected:source});
  assert.deepStrictEqual(await press(async () => {}, null), {label:'Copy', selected:null});
})().catch(error => { console.error(error); process.exit(1); });
""".replace('BLOCK', block)
    run = subprocess.run(['node', '-e', harness], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr


def test_a_comment_mark_inside_a_code_sample_hides_nothing():
    page = '```html\n<!-- open\n```\n\n# Title\n\nWhat it answers.\n\n<!-- note -->\n'
    assert agent_guide.title_and_answer(page) == ('Title', 'What it answers.')


def test_an_empty_docs_group_stops_the_build(monkeypatch):
    monkeypatch.setattr(agent_guide, 'GROUPS', (('How-to guides', 'docs/howto', ()),))
    with pytest.raises(RuntimeError, match='docs/howto'):
        agent_guide.docs_tables()


def test_an_unknown_token_stops_the_build(tmp_path, monkeypatch):
    template = tmp_path / 'agent-guide.md'
    template.write_text('# Guide\n\n{nope}\n')
    monkeypatch.setattr(agent_guide, 'TEMPLATE', template)
    with pytest.raises(RuntimeError, match='nope'):
        agent_guide.text()
