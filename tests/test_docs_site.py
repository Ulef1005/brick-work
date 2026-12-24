"""The user-docs site renders what the docs are written in and loads nothing from outside (App Standard, Maintenance § Rules, User docs)."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FENCE = '# Fence\n\n```json\n{\n  "a": 1\n}\n```\n'


def build(tmp_path):
    """Build a copy of mkdocs.yml and docs/ with one extra page holding a fenced block."""
    shutil.copytree(ROOT / 'docs', tmp_path / 'docs')
    (tmp_path / 'docs/reference/fence.md').write_text(FENCE)
    config = yaml.safe_load((ROOT / 'mkdocs.yml').read_text())
    config['site_dir'] = str(tmp_path / 'site')
    (tmp_path / 'mkdocs.yml').write_text(yaml.safe_dump(config, sort_keys=False))
    zensical = Path(sys.executable).with_name('zensical')
    # The generated reference pages import scripts and brickwork (ADR 0030), as in scripts/build_site.py.
    pythonpath = os.pathsep.join(p for p in (str(ROOT), os.environ.get('PYTHONPATH')) if p)
    subprocess.run((str(zensical) if zensical.exists() else 'zensical', 'build', '--strict', '--clean',
                    '--config-file', str(tmp_path / 'mkdocs.yml')), check=True, cwd=tmp_path, capture_output=True,
                   env={**os.environ, 'PYTHONPATH': pythonpath})
    return tmp_path / 'site'


def test_fenced_code_renders_as_a_block(tmp_path):
    html = (build(tmp_path) / 'reference/fence/index.html').read_text()
    assert '<pre' in html, 'fenced code rendered inline: mkdocs.yml needs pymdownx.superfences'


def test_site_loads_no_external_fonts(tmp_path):
    site = build(tmp_path)
    for page in site.rglob('*.html'):
        text = page.read_text()
        assert 'fonts.googleapis.com' not in text and 'fonts.gstatic.com' not in text, page
        # A markdown-exec block that fails prints its traceback into the page and the strict build still passes.
        assert 'Traceback (most recent call last)' not in text, page


def test_every_page_links_to_the_life_of_a_set_in_its_footer(tmp_path):
    pages = list(build(tmp_path).rglob('*.html'))
    assert len(pages) > 50
    for page in pages:
        text = page.read_text()
        footer = text[text.index('<footer class="md-footer">'):text.index('</footer>', text.index('<footer class="md-footer">'))]
        assert footer.count('<a href="https://brick-work.app/life-of-a-set/">The life of a set</a>') == 1, page


def test_a_front_matter_description_is_kept_and_gets_the_social_tags(tmp_path):
    from scripts import build_site
    page = tmp_path / 'docs' / 'how-to' / 'thing'
    page.mkdir(parents=True)
    given = '<html><head><title>Thing</title><meta name="description" content="Use the thing &amp; more."></head><body><h1>Thing</h1><p>Since 1.1.0. A lead-in that is long enough to be a paragraph.</p></body></html>'
    (page / 'index.html').write_text(given)
    other = tmp_path / 'docs' / 'other'
    other.mkdir(parents=True)
    (other / 'index.html').write_text('<html><head><title>Other</title></head><body><h1>Other</h1><p>The first paragraph is the description of this page.</p></body></html>')
    build_site.add_docs_seo(tmp_path)
    text = (page / 'index.html').read_text()
    assert text.count('name="description"') == 1
    assert 'property="og:description" content="Use the thing &amp; more."' in text and '"description": "Use the thing & more."' in text
    text = (other / 'index.html').read_text()
    assert '<meta name="description" content="The first paragraph is the description of this page.">' in text and 'og:description' in text
    build_site.add_docs_seo(tmp_path)
    assert (other / 'index.html').read_text().count('name="description"') == 1      # a second pass adds nothing
