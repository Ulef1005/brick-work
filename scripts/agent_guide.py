"""/agent-guide.md, the one link a person hands their own AI agent (#1949). It is filled from the same sources as /llms.txt, so the facts and the
workflows cannot drift apart, and its table of docs is read from the docs folder, so a new page is in it without anyone remembering. Repository
links point at the release tag, never at `main`: `main` already describes functions that are not released."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / 'scripts/site/agent-guide.md'
# (heading, folder, pages from elsewhere)
GROUPS = (('Tutorials', 'docs/tutorials', ()), ('How-to guides', 'docs/how-to', ()), ('Concepts', 'docs/concepts', ()),
          ('Reference', 'docs/reference', ()), ('API and MCP', 'docs/developer', ('docs/brickwork/api-v2.md', 'docs/brickwork/mcp.md')))
# Pages whose first paragraph does not say what the page answers.
ANSWERS = {'docs/how-to/back-up-and-restore.md': 'What the export holds and what it leaves out, how to copy the rest, and how to restore by hand.',
           'docs/brickwork/api-v2.md': 'How the REST API works: addresses, items, errors, versions, writes and undo.',
           'docs/reference/metrics.md': 'How the completeness of a copy is defined and worked out, with the place in the code.'}
TOKEN = re.compile(r'\{([A-Za-z_]+)\}')
LIMIT = 200
EMPTY_SENTENCE = re.compile(r'[^.]*\bis (?:a|the) Workbench workflow(?: described here)?\.\s*')   # says where the tool is, not what the page answers


def fill(text, values):
    """One pass over the text, so a filled value is never scanned again; a token nobody knows stops the build instead of reaching a reader."""
    def token(match):
        if match[1] not in values:
            raise RuntimeError(f'agent guide: unknown token {match[0]}')
        return values[match[1]]
    return TOKEN.sub(token, text)


def between(text, start, end):
    """The lines of llms.md between two marks; a mark that moved stops the build, so the guide never ships an empty block."""
    _, found, rest = text.partition(start)
    body, closed, _ = rest.partition(end)
    if not found or not closed or not body.strip():
        raise RuntimeError(f'agent guide: llms.md has no block between {start!r} and {end!r}')
    return body.strip()


def title_and_answer(text):
    """A page's `# ` title and its first plain paragraph, cut to one or two sentences: what an agent needs to choose the page."""
    text = re.sub(r'\A---\n.*?\n---\n', '', text, flags=re.S)
    text = re.sub(r'^[ \t]*(```|~~~).*?^[ \t]*\1[ \t]*$', '', text, flags=re.M | re.S)
    text = re.sub(r'<!--.*?-->', '', text, flags=re.S)
    title = re.search(r'^# (.+)$', text, flags=re.M)
    if not title:
        raise RuntimeError('agent guide: a docs page has no `# ` title')
    body = re.sub(r'^(#{1,6} .*|\*Since [^\n]*\*[ \t]*)$', '', text[title.end():], flags=re.M)
    for block in re.split(r'\n[ \t]*\n', body):
        block = block.strip('\n')
        if not block or re.match(r'[ \t]|[!<|>]|[-*+] |\d+\. |```|~~~|\*\*Try it first', block):
            continue
        block = re.split(r'\n(?=[ \t]*(?:[-*+] |\d+\. |\||<|!\[))', block)[0]
        plain = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', block)
        plain = re.sub(r'\[([^\]]+)\](?:\([^)]*\)|\[[^\]]*\])', r'\1', plain).replace('**', '').replace('__', '')
        plain = EMPTY_SENTENCE.sub('', ' '.join(re.sub(r'\*Since [^*]*\*', '', plain).split()))
        plain = plain.removeprefix('What it means. ')
        if plain:
            return title[1].strip(), shorten(plain)
    return title[1].strip(), ''


def shorten(plain):
    """The first two sentences, else the first, else as many whole words as fit in LIMIT characters."""
    sentences = re.split(r'(?<=[.!?])\s+(?=[A-Z0-9`"(*])', plain)
    if sentences[-1].endswith(':'):   # it only announces a list, and the list is not carried over
        sentences = sentences[:-1] or [sentences[0][:-1] + '.']
    short = ' '.join(sentences[:2])
    if len(short) > LIMIT:
        short = sentences[0]
    if len(short) > LIMIT:
        short = short[:LIMIT - 1].rsplit(' ', 1)[0].rstrip(' ,;:(') + '…'
    return short


def cell(value):
    """Text for a table cell. A path parameter such as `{id}` in a page's text is written `:id`, so it is not taken for an unfilled token."""
    return TOKEN.sub(r':\1', value).replace('|', '\\|')


def docs_tables():
    """One table per group of the docs, a row per page, sorted by file name; index pages only list the others. The developer pages are generated
    when the site is built (their files in the repository are nearly empty), so their rows link the site."""
    from scripts.build_site import site_page
    out = []
    for heading, folder, extra in GROUPS:
        paths = [p for p in (ROOT / folder).glob('*.md') if p.name != 'index.md'] + [ROOT / p for p in extra]
        if len(paths) == len(extra):
            raise RuntimeError(f'agent guide: no docs pages in {folder}')
        rows = []
        for path in sorted(paths, key=lambda p: (p.name, p.as_posix())):
            name = path.relative_to(ROOT).as_posix()
            title, answer = title_and_answer(path.read_text(encoding='utf-8'))
            answer = ANSWERS.get(name, answer)
            link = '{site}' + site_page(name) if name.startswith('docs/developer/') else name
            rows.append(f'| [{cell(title)}]({link}) | {cell(answer)} |')
        out.append('\n'.join((f'### {heading}', '', '| Page | What it answers |', '|---|---|', *rows)))
    return '\n\n'.join(out)


def release_links(text, raw):
    """Every repository link becomes the raw file at the release tag; a link to a file that is not there stops the build."""
    def link(match):
        if not (ROOT / match[1].partition('#')[0]).is_file():
            raise RuntimeError(f'agent guide: linked file {match[1]} does not exist')
        return f']({raw}{match[1]})'
    return re.sub(r'\]\((?!https?://|#|mailto:)([^)\s]+)\)', link, text)


def text():
    """The finished Markdown of /agent-guide.md."""
    from brickwork.version import __version__
    from scripts import build_site
    values = {'version': __version__, 'repository': build_site.repository(), 'site': build_site.origin() + build_site.site_base(),
              'tour_url': build_site.TOUR_URL, 'tour_length': build_site.TOUR_LENGTH}
    llms = build_site.apply_gates((build_site.SITE / 'llms.md').read_text(encoding='utf-8'))
    blocks = {'facts': fill(between(llms, 'Facts an assistant is most often asked:', '\n## Try it'), values),
              'workflows': fill(between(llms, '\n## Workflows\n', '\n## '), values), 'docs': fill(docs_tables(), values)}
    filled = fill(build_site.apply_gates(TEMPLATE.read_text(encoding='utf-8')), {**values, **blocks})
    return release_links(filled, f'https://raw.githubusercontent.com/{values["repository"]}/v{__version__}/')
