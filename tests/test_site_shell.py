"""The one shell of the website (scripts/site/shell.css, build_site.page, home_site.header). The tests on the built site are in
test_site_pages.py, which builds it once."""
import re

import pytest

from scripts import build_site, home_site, site_nav, story_site, videos_site

CSS = (build_site.SITE / home_site.SHELL_STYLESHEET).read_text(encoding='utf-8')


def luminance(colour):
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(one, other):
    low, high = sorted((luminance(one), luminance(other)))
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize('area', list(build_site.AREAS))
def test_the_text_of_every_area_can_be_read_on_its_colour(area):
    found = re.search(rf'^main\[data-area="{area}"\] \{{ --area: (#[0-9A-F]{{6}}); --area-ink: (#[0-9A-F]{{6}}); \}}$', CSS, re.M)
    assert found, area
    assert found[1] == build_site.AREAS[area]
    assert contrast(found[1], found[2]) >= 4.5


def test_the_stylesheet_needs_no_has_and_no_important():
    assert ':has(' not in CSS and '!important' not in CSS
    assert CSS.count('{') == CSS.count('}')
    assert 'box-shadow: inset 0 -3px #1A1E1E' in CSS


def test_an_unknown_area_fails():
    with pytest.raises(ValueError, match="unknown area 'nowhere'"):
        build_site.page('T', '<p>B</p>', 1, current=None, area='nowhere')


def test_a_page_with_an_area_is_always_light_and_has_the_shell():
    dark = '<picture><source media="(prefers-color-scheme: dark)" srcset="a-dark.png"><img src="a-light.png"></picture>'
    text = build_site.page('T', dark, 1, current=None, area='features')
    assert '<html lang="en" class="tw-light" data-theme-fixed>' in text
    assert re.findall(r'<meta name="theme-color"[^>]*>', text) == ['<meta name="theme-color" content="#FFC629">']
    assert '<main id="main" class="doc" data-area="features"><picture><img src="a-light.png"></picture></main>' in text
    assert text.index('assets/marketing.css') < text.index('assets/shell.css')
    assert text.count('<header class="hm-top">') == 1 and '<header class="top">' not in text and 'data-theme-toggle' not in text
    assert 'prefers-color-scheme: dark' not in text


def test_a_page_without_area_or_shell_keeps_the_old_bar():
    text = build_site.page('T', '<p>B</p>', 1, current=None)
    assert '<header class="top">' in text and 'hm-top' not in text and 'shell.css' not in text and 'data-area' not in text
    assert 'data-theme-toggle' in text


def test_every_shell_page_has_the_footer_hook_and_default_pages_do_not():
    shell_pages = (
        build_site.home_page(),
        videos_site.render(videos_site.load()),
        story_site.render(story_site.load(story_site.FOLDER)),
    )
    for text in shell_pages:
        assert '<div class="site sh-foot">' in text
        assert 'sh-page' not in text and 'data-area' not in text
    area = build_site.page('T', '<p>B</p>', 1, current=None, area='features')
    assert '<div class="site sh-foot">' in area and 'class="sh-page"' in area
    assert 'sh-foot' not in build_site.page('T', '<p>B</p>', 1, current=None)
    assert 'main + .site.sh-foot .foot { background: #EDEEEB;' in CSS
    assert 'main + .site.sh-foot .foot .inner { max-width: 1240px; }' in CSS


def test_the_header_is_built_from_the_menu():
    header = home_site.header('../', current='Docs')
    menu = re.search(r'<nav aria-label="Menu">(.*?)</nav>', header, re.S)[1]
    assert re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)</a>', menu) == [(f'../{path}', label) for label, path in site_nav.MENU]
    assert re.findall(r'aria-current="page">([^<]+)<', header) == ['Docs', 'Docs']
    assert re.findall(r'aria-current="page">([^<]+)<', home_site.header('', current='Install')) == ['Install', 'Install']
    assert '<a href="#parts">Part encyclopedia</a>' in home_site.header('')


@pytest.mark.parametrize('current', ['Docs', 'Demo'])
def test_the_docs_and_demo_bar_has_the_headers_menu_and_marks_its_own_item(current):
    header = home_site.header('/b/')
    wide = re.findall(r'>([^<]+)</a>', re.search(r'<nav aria-label="Main">.*</header>', header, re.S)[0])
    phone = re.findall(r'>([^<]+)</a>', re.search(r'<nav aria-label="Menu">(.*?)</nav>', header, re.S)[1])
    out = site_nav.inject('<html><head></head><body></body></html>', '/b/', current=current)
    bar = out[out.index('<header class="bw-topbar"'):out.index('</header>')]
    wide_bar, phone_bar = bar.split('<details class="bw-menu">')
    assert re.findall(r'>([^<]+)</a>', wide_bar) == wide == [label for label, _ in site_nav.MENU]
    assert re.findall(r'>([^<]+)</a>', phone_bar) == phone == wide
    assert re.findall(r'aria-current="page">([^<]+)<', bar) == [current, current]


def test_pictures_of_a_light_page_name_no_dark_capture():
    token = '{pic:sync-preview-desktop-1440|alt}'
    assert 'prefers-color-scheme: dark' in build_site.fill(token, '')
    light = build_site.fill(token, '', light=True)
    assert 'prefers-color-scheme' not in light and '-dark.' not in light and 'sync-preview-desktop-1440-light.png' in light
