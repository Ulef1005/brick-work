"""/llms.txt names the current release and links only to files that exist (brick-work-marketing, 2026-11-09)."""

import re
from pathlib import Path

from brickwork.version import __version__
from scripts.build_site import SITE, llms_txt

ROOT = Path(__file__).resolve().parent.parent


def test_every_repository_link_in_the_source_exists():
    source = (SITE / 'llms.md').read_text()
    links = re.findall(r'\]\((?!https?://|#|\{site\}|\{tour_url\})([^)\s]+)\)', source)   # {site} links are the site's own pages and {tour_url} the tour video, both filled at build time
    assert links, 'llms.md links the README and the docs'
    missing = [link for link in links if not (ROOT / link).is_file()]
    assert not missing, f'llms.md links files that do not exist: {missing}'


def test_built_file_has_the_version_and_absolute_links_only():
    text = llms_txt()
    assert text.startswith('# Brick Work\n\n> ')
    assert f'Version {__version__}.' in text and f'brick-work:{__version__}' in text and f'v{__version__}' in text
    assert '{' not in text, 'every placeholder is filled'
    assert not re.findall(r'\]\((?!https://)[^)]*\)', text), 'every link is absolute'
    assert 'https://raw.githubusercontent.com/Ulef1005/brick-work/main/docs/how-to/install-docker-desktop.md' in text


def test_llms_full_inlines_the_linked_pages_and_names_the_long_one():
    from scripts.build_site import LLMS_FULL_LINKED_ONLY, llms_full
    text = llms_full()
    assert text.startswith('# Brick Work\n\n> ')
    assert '<!-- source: https://raw.githubusercontent.com/Ulef1005/brick-work/main/docs/how-to/pick-parts.md -->' in text
    assert not text.count('\n---\naudience:'), 'front matter is dropped'
    assert not re.findall(r'^!\[', text, flags=re.M), 'no picture lines in a text file'
    for long in LLMS_FULL_LINKED_ONLY:
        assert f'<!-- source: https://raw.githubusercontent.com/Ulef1005/brick-work/main/{long} -->' not in text
        assert f'- https://raw.githubusercontent.com/Ulef1005/brick-work/main/{long}\n' in text
    assert not [link for link in re.findall(r'\]\(([^)\s]+)\)', text) if not link.startswith(('https://', 'http://localhost', '#'))], 'links are absolute'
    assert len(text) < 170_000   # was 152_000 until the pages on automatic backups, moving and the second factor (01.01.2027)


def test_build_test_section_only_with_data_and_names_the_best_model(tmp_path):
    from scripts import build_test_site
    fixtures = ROOT / 'tests' / 'fixtures' / 'build_test'
    with_data = llms_txt(fixtures)
    builds, runs = build_test_site.load(fixtures)
    best = build_test_site.rank(build_test_site.standings(builds, runs))[0]
    assert '\n## Can AI build sets?\n' in with_data
    assert best['model'] in with_data.split('## Can AI build sets?')[1]
    assert ' runs of each build, the best run counting, one answer each, scored by ' in with_data
    assert 'Model Failed' not in with_data
    assert '{' not in with_data
    assert '## Can AI build sets?' not in llms_txt(tmp_path)


def test_llms_full_has_the_build_test_section_with_the_facts():
    from scripts import build_test_site
    from scripts.build_site import llms_full
    fixtures = ROOT / 'tests' / 'fixtures' / 'build_test'   # read only
    text = llms_full(fixtures)
    builds, runs = build_test_site.load(fixtures)
    best = build_test_site.rank(build_test_site.standings(builds, runs))[0]
    assert text.count('\n## Can AI build sets?\n') == 1
    section = text.split('\n## Can AI build sets?\n')[1]
    assert best['model'] in section.split('<!-- source:')[0]
    assert text.index('## Can AI build sets?') < text.index('<!-- source:')
    assert '{' not in section.split('<!-- source:')[0]


def test_llms_txt_points_at_the_full_file():
    assert '{site}llms-full.txt' in (SITE / 'llms.md').read_text()
