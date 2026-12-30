"""The docs site's theme is generated from the served tokens and is current (doc-standard-v1 B2, scripts/docs_theme.py)."""
import re

from scripts import docs_theme


def test_the_docs_css_and_fonts_match_the_tokens():
    assert docs_theme.check() == []


def test_the_docs_css_writes_no_colour_of_its_own():
    """Every colour comes from a token: the mapping and the rules after the tokens use var(--tw-*) only."""
    own = docs_theme.MAPPING + docs_theme.admonitions()
    assert not re.search(r'#[0-9a-fA-F]{3,8}\b|\b(?:oklch|oklab|rgba?|hsla?|hwb|lab|lch|color-mix|color)\(', own)
    named = re.findall(r':\s*(white|black|red|blue|green|gray|grey|orange|yellow|purple|teal|navy|silver)\b', own)
    assert not named, named


def test_the_websites_colours_come_before_the_mapping_that_reads_them():
    css = docs_theme.css()
    assert css.index(docs_theme.SITE_COLOURS) < css.index(docs_theme.MAPPING)
    for name in set(re.findall(r'var\((--bw-site-[a-z]+)\)', docs_theme.MAPPING)):
        assert f'{name}: #' in docs_theme.SITE_COLOURS, name


def test_only_the_light_scheme_gets_the_websites_ground_and_the_open_page_is_yellow():
    mapping = docs_theme.MAPPING
    light = f'{docs_theme.LIGHT}, {docs_theme.LIGHT}[data-md-color-primary] {{\n  --tw-bg'
    assert '--md-default-bg-color: var(--bw-site-ground);' in mapping.split(light, 1)[1].split('}', 1)[0]
    assert mapping.count('var(--bw-site-ground)') == 2   # --tw-bg and Zensical's ground, both in that one block
    assert 'color: var(--bw-site-ink); background-color: var(--bw-site-yellow);' in mapping
    assert '.md-nav--secondary .md-nav__item .md-nav__link--active' in mapping   # the table of contents is not marked yellow
    assert '!important' not in mapping


def test_the_docs_css_loads_nothing_from_outside():
    css = docs_theme.css()
    assert 'http' not in css and '@import' not in css
    for url in re.findall(r"url\('([^']+)'\)", css):
        assert (docs_theme.OUT.parent / url).is_file(), url
