"""Left-out builders, set numbers, the time limit and the 10 % rule of scripts/site_builds.py (#1975); invented data, no network."""
import html
import io
import json
import subprocess
import sys
import time

import pytest

from brickwork.core.site_builds import _is_set_number as app_is_set_number, parse_list
from tests.test_site_builds_script import (
    NOW,
    SCRIPT_PATH,
    SITE,
    FakeSite,
    _build_html,
    _default_routes,
    _entry,
    _reply,
    _set_html,
    _write_list,
    sb,
)


# --- 4. names of a page -------------------------------------------------------------------------------


def test_submitted_by_is_used_when_the_footnotes_name_nobody():
    page = sb.read_page(_build_html(
        submitted='Testb',
        footnotes=[
            'Photo added on May 1, 2026.',
            'Name submitted on May 2, 2026 by: TBD.',
        ],
    ))
    assert page['builder'] == 'Testb'
    assert page['names'] == ['Testb']


def test_every_name_of_the_page_is_known():
    page = sb.read_page(_build_html(
        submitted='Testb',
        footnotes=[
            f'Name and .io file submitted on May 1, 2026 by: <a href="{SITE}/?s=Testa">Testa</a>.',
            f'PDF submitted on May 2, 2026 by: <a href="{SITE}/?s=Testa">Testa</a>.',
            'Correction submitted on May 3, 2026 by: TBD.',
        ],
    ))
    assert page['builder'] == 'Testa'
    assert set(page['names']) == {'Testa', 'Testb'}
    assert len(page['names']) == 2


@pytest.mark.parametrize('html_body, expected_kind, expected_sets', [
    (
        '<div class="entry-content"><p>Name: Invented Tower Submitted by: Testb</p></div>',
        'not_a_build',
        [],
    ),
    (
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a> '
        'Name: Invented Tower Submitted by: Testb</p></div>',
        'build',
        ['/set-9001/'],
    ),
    (
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a><br>'
        'Submitted by: Testb Name: Invented Tower</p></div>',
        'build',
        ['/set-9001/'],
    ),
])
def test_labels_on_one_line(html_body, expected_kind, expected_sets):
    page = sb.read_page(html_body.encode('utf-8'))
    assert page['kind'] == expected_kind
    assert page['set_paths'] == expected_sets
    assert page['name'] == 'Invented Tower'
    assert page['builder'] == 'Testb'
    assert page['names'] == ['Testb']


def test_a_name_not_shown_is_left_out_too(tmp_path):
    pages = [(f'{SITE}/b1/', '2026-05-01'), (f'{SITE}/set-9001/', '2026-05-01')]
    routes = _default_routes(pages, {
        f'{SITE}/b1/': _build_html(
            name='Invented Tower',
            submitted='Testb',
            footnotes=[f'Name and .io file submitted on May 1, 2026 by: <a href="{SITE}/?s=Testa">Testa</a>.'],
        ),
        f'{SITE}/set-9001/': _set_html(),
    })
    out = tmp_path / 'out.json'
    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        out,
        site=fake.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'}),
        now=NOW,
        stdout=log,
    )
    raw = out.read_text(encoding='utf-8')
    output = log.getvalue()
    assert data['builds'] == []
    assert '/b1/' not in data['read']['left_out']
    assert '/b1/' not in data['read']['open']
    assert f'{SITE}/set-9001/' not in fake.urls
    assert 'Testb' not in raw and 'Testa' not in raw and '/b1/' not in raw
    assert 'Testb' not in output and '/b1/' not in output
    assert 'Left out, excluded: 1' in output


_CREDITS_WITH_TESTB = (
    'Testa and Testb',
    'Testa, Testb',
    'Testa & Testb',
    'Testa / Testb',
    'Testa/Testb',
    'Testa, and @Testb',
    'Testa AND TESTB.',
    'Testb, Testa',
)


@pytest.mark.parametrize('credit', _CREDITS_WITH_TESTB)
@pytest.mark.parametrize('place', ['footnote', 'submitted'])
def test_credit_forms_are_left_out_when_one_part_is_excluded(tmp_path, credit, place):
    escaped = html.escape(credit)
    if place == 'footnote':
        page_html = _build_html(
            name='Invented Tower',
            footnotes=[f'Name and .io file submitted on May 1, 2026 by: {escaped}.'],
        )
    else:
        page_html = _build_html(name='Invented Tower', submitted=escaped)
    pages = [(f'{SITE}/b1/', '2026-05-01'), (f'{SITE}/set-9001/', '2026-05-01')]
    routes = _default_routes(pages, {f'{SITE}/b1/': page_html, f'{SITE}/set-9001/': _set_html()})
    out = tmp_path / 'out.json'
    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        out,
        site=fake.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'}),
        now=NOW,
        stdout=log,
    )
    raw = out.read_text(encoding='utf-8')
    output = log.getvalue()
    assert data['builds'] == []
    assert '/b1/' not in data['read']['left_out']
    assert '/b1/' not in data['read']['open']
    assert f'{SITE}/set-9001/' not in fake.urls
    assert 'testb' not in raw.lower() and 'testa' not in raw.lower() and '/b1/' not in raw
    assert 'testb' not in output.lower() and 'testa' not in output.lower() and '/b1/' not in output
    assert 'Left out, excluded: 1' in output


@pytest.mark.parametrize('case', ['mixed_footnote', 'long_footnote', 'long_submitted'])
def test_mixed_and_long_credits_are_left_out(tmp_path, case):
    long_credit = ', '.join(['Testa'] * 45) + ', Testb'
    assert len(long_credit) > 300
    if case == 'mixed_footnote':
        page_html = _build_html(
            name='Invented Tower',
            footnotes=[f'Name and .io file submitted on May 1, 2026 by: <a href="{SITE}/?s=Testa">Testa</a> and Testb.'],
        )
    elif case == 'long_footnote':
        page_html = _build_html(
            name='Invented Tower',
            footnotes=[f'Name and .io file submitted on May 1, 2026 by: {long_credit}.'],
        )
    else:
        page_html = _build_html(name='Invented Tower', submitted=long_credit)
    pages = [(f'{SITE}/b1/', '2026-05-01'), (f'{SITE}/set-9001/', '2026-05-01')]
    routes = _default_routes(pages, {f'{SITE}/b1/': page_html, f'{SITE}/set-9001/': _set_html()})
    out = tmp_path / 'out.json'
    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        out,
        site=fake.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'}),
        now=NOW,
        stdout=log,
    )
    raw = out.read_text(encoding='utf-8')
    output = log.getvalue()
    assert data['builds'] == []
    assert '/b1/' not in data['read']['left_out']
    assert '/b1/' not in data['read']['open']
    assert f'{SITE}/set-9001/' not in fake.urls
    assert 'testb' not in raw.lower() and 'testa' not in raw.lower() and '/b1/' not in raw
    assert 'testb' not in output.lower() and 'testa' not in output.lower() and '/b1/' not in output
    assert 'Left out, excluded: 1' in output


def test_shown_builder_does_not_change_for_multi_name_credits():
    plain = sb.read_page(_build_html(
        footnotes=['Name and .io file submitted on May 1, 2026 by: Testa and Testb.'],
    ))
    assert plain['builder'] == 'Testa and Testb'
    mixed = sb.read_page(_build_html(
        footnotes=[f'Name and .io file submitted on May 1, 2026 by: <a href="{SITE}/?s=Testa">Testa</a> and Testb.'],
    ))
    assert mixed['builder'] == 'Testa'


@pytest.mark.parametrize('html_body, expected_name', [
    ('<div class="entry-content"><p><a href="/set-9001">From: 9001</a></p></div>', None),
    ('<div class="entry-content"><p><a href="/set-9001"> From:</a> 9001</p></div>', None),
    ('<div class="entry-content"><p>Name: Box <a href="/set-9001">From: 9001</a></p></div>', 'Box'),
])
def test_from_link_starting_at_or_before_label(html_body, expected_name):
    page = sb.read_page(html_body.encode('utf-8'))
    assert page['kind'] == 'build'
    assert page['set_paths'] == ['/set-9001/']
    if expected_name is not None:
        assert page['name'] == expected_name


@pytest.mark.parametrize('html_body, expected_name, expected_kind, expected_sets', [
    (
        f'<div class="entry-content"><p>Name: Greetings From: Paris<br>From: <a href="{SITE}/set-9001">9001</a></p></div>',
        'Greetings From: Paris',
        'build',
        ['/set-9001/'],
    ),
    (
        f'<div class="entry-content"><p>Name: Greetings From: Paris From: <a href="{SITE}/set-9001">9001</a></p></div>',
        'Greetings From: Paris',
        'build',
        ['/set-9001/'],
    ),
    (
        '<div class="entry-content"><p>Name: Box From: 9001</p></div>',
        'Box',
        'idea_book',
        [],
    ),
    (
        f'<div class="entry-content"><p>Name: Box From: <a href="{SITE}/set-9001">9001</a></p></div>',
        'Box',
        'build',
        ['/set-9001/'],
    ),
])
def test_inline_from_is_a_label_only_with_set_link_or_number(html_body, expected_name, expected_kind, expected_sets):
    page = sb.read_page(html_body.encode('utf-8'))
    assert page['name'] == expected_name
    assert page['kind'] == expected_kind
    assert page['set_paths'] == expected_sets


def test_inline_from_with_a_set_link_and_no_number_is_a_label():
    page = sb.read_page(f'<div class="entry-content"><p>Name: Box From: <a href="{SITE}/set-9001">Castle</a></p></div>'.encode())
    assert page['name'] == 'Box' and page['set_paths'] == ['/set-9001/']


@pytest.mark.parametrize('after', ['From: Germany', 'From: Invented Idea Book 1', 'Year Released: 2020', ''])
def test_a_label_after_submitted_by_ends_the_credit(after):
    html = f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a></p><p>Name: Box Submitted by: Testb {after}</p></div>'
    page = sb.read_page(html.encode())
    assert page['builder'] == 'Testb' and page['names'] == ['Testb']


@pytest.mark.parametrize('credit', ['\u201cTestb\u201d', '"Testb"', "'Testb'", 'Testb!', 'Testb:', '\u00abTestb\u00bb.', 'Testa, \u201cTestb\u201d',
                                    '\u201cTestb\u201d and Testa', '@"Testb"'])
def test_quotes_and_marks_around_a_name_do_not_keep_it(credit):
    assert sb._is_excluded(credit, frozenset({'testb'}))
    if 'Testa' not in credit:
        assert sb.load_excluded({'SITE_BUILDS_EXCLUDE': credit}) == {'testb'}


@pytest.mark.parametrize('credit', ['Testa and\u201cTestb\u201d', '\u201cTestb\u201dand Testa', 'Testa, ' + '\u2018' * 9 + 'Testb', 'Testa, @ @ @ @ @ Testb',
                                    'Testb. . . . . , Testa', 'Testa, (Testb)', 'Testa - Testb', 'Testb \u2013 Testa', 'Testa: Testb', 'By: Testb'])
def test_a_name_is_found_among_others_whatever_stands_between(credit):
    assert sb._is_excluded(credit, frozenset({'testb'}))


@pytest.mark.parametrize('between', ['.', '(', '-', '!', '\u200b', ' '])
def test_a_from_right_behind_the_name_ends_the_credit(between):
    html = (f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a></p>'
            f'<p>Name: Box Submitted by: Testb{between}From: Germany</p></div>')
    assert any(sb._is_excluded(name, frozenset({'testb'})) for name in sb.read_page(html.encode())['names'])


@pytest.mark.parametrize('credit', ['Testbo', 'My Testb', 'Testb Two', '\u201cTestbo\u201d', 'Testb-Two', "Testb's friend"])
def test_marks_do_not_make_another_name_match(credit):
    assert not sb._is_excluded(credit, frozenset({'testb'}))


@pytest.mark.parametrize('filler', ['"', ', ', '" ', '!,', ' ', ':', ' -', ' - ', ' and ', ' and"'])
def test_marks_are_matched_in_linear_time(filler):
    start = time.monotonic()
    assert not sb._is_excluded('Testa Two' + filler * 200_000 + 'Testbo', frozenset({'testb', 'testa'}))
    assert time.monotonic() - start < 5


# --- 5. comparing names -------------------------------------------------------------------------------


@pytest.mark.parametrize('secret, page_name', [
    ('Ren\u00e9e', 'Rene\u0301e'),
    ('Rene\u0301e', 'Ren\u00e9e'),
    ('Hidden Maker', 'Hid\u200bden Maker'),
    ('Ren\u00e9e', 'Rene\u200d\u0301e'),
    ('Hidden Maker', '\ufeffHidden Maker'),
    ('Testa', '\uff34\uff45\uff53\uff54\uff41'),
    ('Testa', '\uff20Testa'),
    ('HIDDEN MAKER', 'hidden maker'),
    ('Hidden  Maker', 'Hidden\u00a0Maker'),
    ('@Testa', 'Testa'),
])
def test_names_are_compared_without_their_spelling_details(secret, page_name):
    assert sb._normalise_builder_key(secret) == sb._normalise_builder_key(page_name)
    assert sb._is_excluded(page_name, sb.load_excluded({'SITE_BUILDS_EXCLUDE': secret})) is True
    assert sb._normalise_builder_key('Testa') != sb._normalise_builder_key('Testb')


@pytest.mark.parametrize('secret, text', [
    ('Testb', 'Testb.'),
    ('Testb.', 'Testb'),
    ('Testa Jr.', 'Testa Jr'),
])
def test_trailing_full_stops_are_ignored_in_both_directions(secret, text):
    assert sb._normalise_builder_key(secret) == sb._normalise_builder_key(text)
    assert sb._is_excluded(text, sb.load_excluded({'SITE_BUILDS_EXCLUDE': secret})) is True


def test_trailing_full_stop_in_secret_matches_footnote(tmp_path):
    pages = [(f'{SITE}/b1/', '2026-05-01'), (f'{SITE}/set-9001/', '2026-05-01')]
    routes = _default_routes(pages, {
        f'{SITE}/b1/': _build_html(
            name='Invented Tower',
            footnotes=['Name and .io file submitted on May 1, 2026 by: Testa Jr..'],
        ),
        f'{SITE}/set-9001/': _set_html(),
    })
    out = tmp_path / 'out.json'
    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        out,
        site=fake.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testa Jr.'}),
        now=NOW,
        stdout=log,
    )
    raw = out.read_text(encoding='utf-8')
    output = log.getvalue()
    assert data['builds'] == []
    assert 'Testa Jr' not in raw and '/b1/' not in raw
    assert 'Testa Jr' not in output and '/b1/' not in output
    assert 'Left out, excluded: 1' in output


def test_whole_names_with_separators_and_no_partial_matches():
    sons = sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testa and Sons'})
    assert sb._is_excluded('Testa and Sons', sons) is True
    assert sb._is_excluded('Testc, Testa and Sons', sons) is True

    inc = sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testa, Inc.'})
    assert sb._is_excluded('Testa, Inc.', inc) is True

    testb = sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'})
    assert sb._is_excluded('Testbert', testb) is False
    assert sb._is_excluded('Sandtestb', testb) is False
    assert sb._is_excluded('Testb Smith', testb) is False


@pytest.mark.parametrize('builder', ['Testa and Testb', 'Testa, Testb', 'Testb.'])
def test_check_file_refuses_credit_with_excluded_part(tmp_path, builder):
    list_file = _write_list(tmp_path / 'list.json', [_entry(1, builder=builder)])
    with pytest.raises(sb.SiteBuildsError, match='excluded') as exc_info:
        sb.check_file(list_file, excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'}), stdout=io.StringIO())
    message = str(exc_info.value)
    assert 'Testb' not in message and 'Testa' not in message


def test_stored_build_with_excluded_part_is_not_carried_over(tmp_path):
    prev = _write_list(tmp_path / 'prev.json', [_entry(1, builder='Testa & Testb')])
    routes = _default_routes([(f'{SITE}/b1/', '2026-05-01')])
    out = tmp_path / 'out.json'
    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        out,
        previous_path=prev,
        site=fake.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'}),
        now=NOW,
        stdout=log,
    )
    raw = out.read_text(encoding='utf-8')
    output = log.getvalue()
    assert data['builds'] == []
    assert f'{SITE}/b1/' not in fake.urls
    assert 'Testb' not in raw and 'Testa' not in raw and '/b1/' not in raw
    assert 'Testb' not in output and 'Testa' not in output and '/b1/' not in output
    assert 'Left out, excluded: 1' in output


# --- 6. pages of a left-out builder -------------------------------------------------------------------


_HIDDEN_PAGES = {
    'not_a_build': (
        b'<div class="entry-content"><p>Just news.<br>Submitted by: Hidden Maker</p></div>',
        'left_out',
    ),
    'idea_book': (
        b'<div class="entry-content"><p>From: Invented Idea Book 1<br>Name: Box<br>Submitted by: Hidden Maker</p></div>',
        'left_out',
    ),
    'unknown_set': (
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-invented">P</a><br>'
        'Name: Box<br>Submitted by: Hidden Maker</p></div>'.encode('utf-8'),
        'left_out',
    ),
    'no_name': (
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a><br>'
        'Name: TBD<br>Submitted by: Hidden Maker</p></div>'.encode('utf-8'),
        'left_out',
    ),
    'build': (
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a> '
        f'<a href="{SITE}/set-invented">P</a><br>Name: Invented Tower<br>'
        'Submitted by: Hidden Maker</p></div>'.encode('utf-8'),
        'build',
    ),
}


@pytest.mark.parametrize('page_kind', ['not_a_build', 'idea_book', 'unknown_set', 'no_name', 'build'])
@pytest.mark.parametrize('has_previous', [False, True])
def test_no_trace_of_a_left_out_builder(tmp_path, page_kind, has_previous):
    body, expected_place = _HIDDEN_PAGES[page_kind]
    pages = [
        (f'{SITE}/hidden-page/', '2026-05-01'),
        (f'{SITE}/set-9001/', '2026-05-01'),
        (f'{SITE}/set-invented/', '2026-05-01'),
    ]
    routes = _default_routes(pages, {
        f'{SITE}/hidden-page/': body,
        f'{SITE}/set-9001/': _set_html(),
        f'{SITE}/set-invented/': _set_html(''),
    })
    prev = None
    if has_previous:
        prev = tmp_path / 'prev.json'
        prev_data = sb.read_site(
            prev,
            site=FakeSite(routes).make_site(),
            excluded=frozenset(),
            now=NOW,
            stdout=io.StringIO(),
        )
        if expected_place == 'build':
            assert f'{SITE}/hidden-page/' in [b['page'] for b in prev_data['builds']]
            assert '/hidden-page/' in prev_data['read']['open']
        else:
            assert '/hidden-page/' in prev_data['read']['left_out']

    out = tmp_path / 'out.json'
    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        out,
        previous_path=prev,
        site=fake.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Hidden Maker'}),
        now=NOW,
        stdout=log,
    )
    raw = out.read_text(encoding='utf-8')
    output = log.getvalue()
    if not has_previous:
        assert f'{SITE}/set-9001/' not in fake.urls
        assert f'{SITE}/set-invented/' not in fake.urls
    assert data['builds'] == []
    assert '/hidden-page/' not in data['read']['left_out']
    assert '/hidden-page/' not in data['read']['open']
    assert 'Hidden Maker' not in raw and 'hidden-page' not in raw
    assert 'Hidden Maker' not in output and 'hidden-page' not in output
    assert 'Left out, excluded: 1' in output


def test_notes_of_others_stay(tmp_path):
    pages = [(f'{SITE}/other-idea/', '2026-05-01')]
    routes = _default_routes(pages, {
        f'{SITE}/other-idea/': b'<div class="entry-content"><p>From: Invented Idea Book 1<br>Submitted by: Testa</p></div>',
    })
    prev = tmp_path / 'prev.json'
    prev_data = sb.read_site(prev, site=FakeSite(routes).make_site(), excluded=frozenset(), now=NOW, stdout=io.StringIO())
    assert prev_data['read']['left_out']['/other-idea/'] == ['2026-05-01', 'from an idea book']

    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        tmp_path / 'out.json',
        previous_path=prev,
        site=fake.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Hidden Maker'}),
        now=NOW,
        stdout=log,
    )
    assert f'{SITE}/other-idea/' in fake.urls
    assert data['read']['left_out']['/other-idea/'] == ['2026-05-01', 'from an idea book']
    assert 'Left out, from an idea book: 1' in log.getvalue()


def test_a_note_is_dropped_when_the_page_cannot_be_read_again(tmp_path):
    prev = _write_list(
        tmp_path / 'prev.json',
        [],
        read={'sets': {}, 'left_out': {'/noted/': ['2026-05-01', 'from an idea book']}, 'open': []},
    )
    routes = _default_routes([(f'{SITE}/noted/', '2026-05-01')], {f'{SITE}/noted/': _reply(status=500)})
    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        tmp_path / 'out.json',
        previous_path=prev,
        site=fake.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Hidden Maker'}),
        now=NOW,
        stdout=log,
    )
    assert f'{SITE}/noted/' in fake.urls
    assert '/noted/' not in data['read']['left_out']
    assert 'Left out, not read: 1' in log.getvalue()
    assert 'Left out, from an idea book' not in log.getvalue()


def test_without_left_out_names_notes_are_not_read_again(tmp_path):
    prev = _write_list(
        tmp_path / 'prev.json',
        [],
        read={'sets': {}, 'left_out': {'/noted/': ['2026-05-01', 'from an idea book']}, 'open': []},
    )
    routes = _default_routes([(f'{SITE}/noted/', '2026-05-01')])
    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        tmp_path / 'out.json',
        previous_path=prev,
        site=fake.make_site(),
        excluded=frozenset(),
        now=NOW,
        stdout=log,
    )
    assert f'{SITE}/noted/' not in fake.urls
    assert data['read']['left_out']['/noted/'] == ['2026-05-01', 'from an idea book']
    assert 'Left out, from an idea book: 1' in log.getvalue()


# --- 7. the 10 % rule ---------------------------------------------------------------------------------


def test_leaving_out_a_builder_does_not_block_the_list(tmp_path):
    old_builds = [_entry(i, builder='Testa') for i in range(80)] + [_entry(i, builder='Testb') for i in range(80, 100)]
    old = _write_list(tmp_path / 'old.json', old_builds)
    new_80 = _write_list(tmp_path / 'new_80.json', [_entry(i, builder='Testa') for i in range(80)])
    new_72 = _write_list(tmp_path / 'new_72.json', [_entry(i, builder='Testa') for i in range(72)])
    new_71 = _write_list(tmp_path / 'new_71.json', [_entry(i, builder='Testa') for i in range(71)])
    excl = sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'})

    assert sb.check_file(new_80, previous_path=old, excluded=excl, stdout=io.StringIO()) == 'changed'
    with pytest.raises(sb.SiteBuildsError, match='10%'):
        sb.check_file(new_80, previous_path=old, excluded=frozenset(), stdout=io.StringIO())
    assert sb.check_file(new_72, previous_path=old, excluded=excl, stdout=io.StringIO()) == 'changed'
    with pytest.raises(sb.SiteBuildsError, match='10%'):
        sb.check_file(new_71, previous_path=old, excluded=excl, stdout=io.StringIO())


def test_the_floor_when_nobody_remains(tmp_path):
    old = _write_list(tmp_path / 'old.json', [_entry(i, builder='Testb') for i in range(10)])
    new = _write_list(tmp_path / 'new.json', [_entry(0, builder='Testa')])
    excl = sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'})
    assert sb.check_file(new, previous_path=old, excluded=excl, stdout=io.StringIO()) == 'changed'


def test_dropped_count_file_and_ten_percent_rule(tmp_path, monkeypatch, capsys):
    excl = sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'})
    set_url = f'{SITE}/set-9001/'

    def build_routes(count, extra_submitted_indices):
        pages = [(f'{SITE}/b{i}/', '2026-06-01') for i in range(count)] + [(set_url, '2026-05-01')]
        replies = {set_url: _set_html()}
        for i in range(count):
            if i in extra_submitted_indices:
                replies[f'{SITE}/b{i}/'] = _build_html(
                    name=f'Build {i}',
                    submitted='Testb',
                    footnotes=[f'Name and .io file submitted on May 1, 2026 by: <a href="{SITE}/?s=Testa">Testa</a>.'],
                )
            elif i >= 20:
                replies[f'{SITE}/b{i}/'] = _build_html(name=f'Build {i}', submitted='Testb')
            else:
                replies[f'{SITE}/b{i}/'] = _build_html(
                    name=f'Build {i}',
                    footnotes=[f'Name and .io file submitted on May 1, 2026 by: <a href="{SITE}/?s=Testa">Testa</a>.'],
                )
        return _default_routes(pages, replies)

    prev_20 = _write_list(tmp_path / 'prev_20.json', [_entry(i, builder='Testa') for i in range(20)])
    dropped_5 = tmp_path / 'dropped_5.txt'
    out_15 = tmp_path / 'out_15.json'
    sb.read_site(
        out_15,
        previous_path=prev_20,
        dropped_path=dropped_5,
        site=FakeSite(build_routes(20, set(range(5)))).make_site(),
        excluded=excl,
        now=NOW,
        stdout=io.StringIO(),
    )
    assert dropped_5.read_text(encoding='utf-8') == '5\n'

    prev_22 = _write_list(
        tmp_path / 'prev_22.json',
        [_entry(i, builder='Testa') for i in range(20)] + [_entry(i, builder='Testb') for i in range(20, 22)],
    )
    dropped_7 = tmp_path / 'dropped_7.txt'
    out_22 = tmp_path / 'out_22.json'
    data_22 = sb.read_site(
        out_22,
        previous_path=prev_22,
        dropped_path=dropped_7,
        site=FakeSite(build_routes(22, set(range(5)))).make_site(),
        excluded=excl,
        now=NOW,
        stdout=io.StringIO(),
    )
    assert len(data_22['builds']) == 15
    assert dropped_7.read_text(encoding='utf-8') == '7\n'

    assert sb.check_file(out_22, previous_path=prev_22, excluded=excl, dropped=7, stdout=io.StringIO()) == 'changed'
    with pytest.raises(sb.SiteBuildsError, match='10%'):
        sb.check_file(out_22, previous_path=prev_22, excluded=excl, stdout=io.StringIO())

    too_short = _write_list(tmp_path / 'short.json', [_entry(i, builder='Testa') for i in range(13)])
    with pytest.raises(sb.SiteBuildsError, match='10%'):
        sb.check_file(too_short, previous_path=prev_22, excluded=excl, dropped=7, stdout=io.StringIO())

    for bad_dropped in (-1, 23):
        with pytest.raises(sb.SiteBuildsError, match='dropped'):
            sb.check_file(out_22, previous_path=prev_22, excluded=excl, dropped=bad_dropped, stdout=io.StringIO())

    dropped_0 = tmp_path / 'dropped_0.txt'
    sb.read_site(
        tmp_path / 'out_no_prev.json',
        dropped_path=dropped_0,
        site=FakeSite(_default_routes([(f'{SITE}/b0/', '2026-05-01')], {f'{SITE}/b0/': _reply(status=404)})).make_site(),
        excluded=excl,
        now=NOW,
        stdout=io.StringIO(),
    )
    assert dropped_0.read_text(encoding='utf-8') == '0\n'

    monkeypatch.setenv('SITE_BUILDS_EXCLUDE', 'Testb')
    assert sb.main(['check', str(out_22), '--previous', str(prev_22), '--dropped', '7']) == 0
    assert capsys.readouterr().out.strip().splitlines()[-1] == 'changed'


def test_credit_lines_leave_out_excluded_builders(tmp_path):
    set_url = f'{SITE}/set-9001/'
    excl = sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Builder Two'})

    for idx, body in enumerate((
        _build_html(name='Invented Tower', submitted='Builder One<br>Builder Two'),
        _build_html(name='Invented Tower', submitted='Builder One<br>and Builder Two (photos)'),
        _build_html(name='Invented Tower', submitted='<br>Builder Two'),
        _build_html(name='Invented Tower', submitted='Builder One<br>Build\u200ber Two'),
    )):
        routes = _default_routes(
            [(f'{SITE}/b1/', '2026-05-01'), (set_url, '2026-05-01')],
            {f'{SITE}/b1/': body, set_url: _set_html()},
        )
        out = tmp_path / f'excl_{idx}.json'
        log = io.StringIO()
        fake = FakeSite(routes)
        data = sb.read_site(out, site=fake.make_site(), excluded=excl, now=NOW, stdout=log)
        raw = out.read_text(encoding='utf-8')
        output = log.getvalue()
        assert data['builds'] == []
        assert set_url not in fake.urls
        assert 'builder two' not in raw.lower() and 'builder one' not in raw.lower() and '/b1/' not in raw
        assert 'builder two' not in output.lower() and 'builder one' not in output.lower() and '/b1/' not in output
        assert 'Left out, excluded: 1' in output

    for idx, (body, used_excl) in enumerate((
        (_build_html(name='Invented Tower', submitted='Builder One<br>Builder Two'), frozenset()),
        (_build_html(name='Invented Tower', submitted='Builder One<br>Ordinary text line'), excl),
        (
            f'<div class="entry-content"><p>From: <a href="{set_url}">9001</a><br>'
            'Name: Invented Tower<br>'
            'Submitted by: Builder One<br>Year Released: 2020<br>Builder Two</p></div>'.encode('utf-8'),
            excl,
        ),
        (
            f'<div class="entry-content"><p>From: <a href="{set_url}">9001</a><br>'
            'Name: Invented Tower<br>'
            'Submitted by: Builder One<br>Instructions: PDF<br>Builder Two</p></div>'.encode('utf-8'),
            excl,
        ),
        (_build_html(name='Invented Tower', submitted='Builder One<br>xBuilder Two'), excl),
        (_build_html(name='Invented Tower', submitted='Builder One<br>Builder Twox'), excl),
        (_build_html(name='Invented Tower', submitted='Builder One<br>Builder Twos'), excl),
    )):
        routes = _default_routes(
            [(f'{SITE}/b1/', '2026-05-01'), (set_url, '2026-05-01')],
            {f'{SITE}/b1/': body, set_url: _set_html()},
        )
        out = tmp_path / f'kept_{idx}.json'
        data = sb.read_site(out, site=FakeSite(routes).make_site(), excluded=used_excl, now=NOW, stdout=io.StringIO())
        assert [b['builder'] for b in data['builds']] == ['Builder One']


def test_check_file_refuses_dropped_without_excluded_names(tmp_path, monkeypatch, capsys):
    old = _write_list(tmp_path / 'old.json', [_entry(i, builder='Testa') for i in range(10)])
    new = _write_list(tmp_path / 'new.json', [_entry(i, builder='Testa') for i in range(9)])

    with pytest.raises(sb.SiteBuildsError) as exc_with_prev:
        sb.check_file(new, previous_path=old, excluded=frozenset(), dropped=1, stdout=io.StringIO())
    assert str(exc_with_prev.value) == 'The number of dropped builds is not valid.'

    with pytest.raises(sb.SiteBuildsError) as exc_no_prev:
        sb.check_file(new, excluded=frozenset(), dropped=1, stdout=io.StringIO())
    assert str(exc_no_prev.value) == 'The number of dropped builds is not valid.'

    assert sb.check_file(new, previous_path=old, excluded=frozenset(), dropped=0, stdout=io.StringIO()) == 'changed'

    monkeypatch.delenv('SITE_BUILDS_EXCLUDE', raising=False)
    assert sb.main(['check', str(new), '--previous', str(old), '--dropped', '1']) == 1
    assert capsys.readouterr().err == 'The number of dropped builds is not valid.\n'


# --- 8. set numbers -----------------------------------------------------------------------------------


@pytest.mark.parametrize('value, expected', [
    ('9001-1', True),
    ('abc-12', True),
    ('a-b-3', True),
    ('bl.12-1', False),
    ('9001', False),
    ('-1', False),
    ('9001-', False),
    ('9001-x', False),
    ('9001-1\n', False),
    ('9001-\u0661', False),
    ('a' * 62 + '-1', True),
    ('a' * 63 + '-1', False),
    ('', False),
    (None, False),
])
def test_set_numbers_match_the_app(value, expected):
    assert sb._is_valid_set_number(value) is expected
    assert app_is_set_number(value) is expected


def test_an_odd_set_number_is_not_known(tmp_path):
    odd_bl = _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=bl.12-1')
    assert sb.set_number('/set-invented-crane/', odd_bl) is None
    two_links = (
        '<div class="entry-content"><p>'
        '<a href="https://www.bricklink.com/v2/catalog/catalogitem.page?S=bl.12-1">Bad</a>'
        '<a href="https://www.bricklink.com/v2/catalog/catalogitem.page?S=9002-1">Good</a>'
        '</p></div>'
    ).encode('utf-8')
    assert sb.set_number('/set-invented-crane/', two_links) == '9002-1'
    assert sb.set_number('/set-9001/', odd_bl) == '9001-1'

    pages = [(f'{SITE}/b1/', '2026-05-01'), (f'{SITE}/set-invented-crane/', '2026-05-01')]
    routes = _default_routes(pages, {
        f'{SITE}/b1/': _build_html(name='Odd Build', set_url=f'{SITE}/set-invented-crane', set_label='Invented Crane'),
        f'{SITE}/set-invented-crane/': odd_bl,
    })
    out1 = tmp_path / 'first.json'
    data1 = sb.read_site(out1, site=FakeSite(routes).make_site(), now=NOW, stdout=io.StringIO())
    assert data1['builds'] == []
    assert data1['read']['sets']['/set-invented-crane/'] == [None, '2026-05-01']
    assert data1['read']['left_out']['/b1/'] == ['2026-05-01', 'set number not known']
    assert parse_list(out1.read_bytes())['left_out'] == 0

    prev = tmp_path / 'prev.json'
    prev.write_text(json.dumps({
        'format': 1,
        'published': '2026-12-01T00:00:00Z',
        'builds': [{
            'page': f'{SITE}/b1/', 'lastmod': '2026-05-01', 'sets': ['bl.12-1'], 'name': 'Odd Build',
            'builder': None, 'io_url': None, 'pdf': False,
        }],
        'read': {'sets': {'/set-invented-crane/': ['bl.12-1', '2026-05-01']}, 'left_out': {}, 'open': []},
    }), encoding='utf-8')
    out2 = tmp_path / 'second.json'
    fake2 = FakeSite(routes)
    data2 = sb.read_site(out2, previous_path=prev, site=fake2.make_site(), now=NOW, stdout=io.StringIO())
    assert f'{SITE}/set-invented-crane/' in fake2.urls
    assert f'{SITE}/b1/' in fake2.urls
    assert data2['builds'] == []
    assert data2['read']['sets']['/set-invented-crane/'] == [None, '2026-05-01']
    assert data2['read']['left_out']['/b1/'] == ['2026-05-01', 'set number not known']
    assert parse_list(out2.read_bytes())['left_out'] == 0


# --- 9. time limit ------------------------------------------------------------------------------------


def test_too_many_pages_for_the_pause_stop_before_the_first(tmp_path):
    assert sb.MAX_READ_MINUTES == 280
    client = FakeSite({}).make_site()
    assert client.pause == sb.PAUSE
    client.set_crawl_delay(600)
    assert client.pause == 600.0
    with pytest.raises(AttributeError):
        client.pause = 1.0

    robots = b'User-agent: *\nCrawl-delay: 600\n'
    sitemap_only = [sb.ROBOTS_URL, sb.SITEMAP_INDEX_URL, f'{SITE}/post-sitemap.xml']

    pages_28 = [(f'{SITE}/p{i}/', '2026-05-01') for i in range(28)]
    fake_28 = FakeSite(_default_routes(pages_28, {sb.ROBOTS_URL: _reply(robots)}))
    out_28 = tmp_path / 'out_28.json'
    with pytest.raises(sb.SiteBuildsError) as exc_28:
        sb.read_site(out_28, site=fake_28.make_site(), now=NOW, stdout=io.StringIO())
    msg_28 = str(exc_28.value)
    assert 'minutes' in msg_28 and '28' in msg_28 and '281' in msg_28
    assert len(msg_28.strip().splitlines()) == 1
    assert sb.SITE_HOST not in msg_28 and 'http' not in msg_28
    assert fake_28.urls == sitemap_only
    assert not out_28.exists()

    pages_27 = [(f'{SITE}/p{i}/', '2026-05-01') for i in range(27)]
    routes_27 = _default_routes(pages_27, {sb.ROBOTS_URL: _reply(robots), **{p: _reply(status=404) for p, _ in pages_27}})
    fake_27 = FakeSite(routes_27)
    out_27 = tmp_path / 'out_27.json'
    sb.read_site(out_27, site=fake_27.make_site(), now=NOW, stdout=io.StringIO())
    assert out_27.exists()
    assert len(fake_27.urls) == len(sitemap_only) + 27

    pages_and_sets = (
        [(f'{SITE}/p{i}/', '2026-05-01') for i in range(20)]
        + [(f'{SITE}/set-{9000 + i}/', '2026-05-01') for i in range(8)]
    )
    fake_sets = FakeSite(_default_routes(pages_and_sets, {sb.ROBOTS_URL: _reply(robots)}))
    out_sets = tmp_path / 'out_sets.json'
    with pytest.raises(sb.SiteBuildsError) as exc_sets:
        sb.read_site(out_sets, site=fake_sets.make_site(), now=NOW, stdout=io.StringIO())
    msg_sets = str(exc_sets.value)
    assert 'minutes' in msg_sets and '28' in msg_sets and '281' in msg_sets
    assert sb.SITE_HOST not in msg_sets and 'http' not in msg_sets
    assert fake_sets.urls == sitemap_only
    assert not out_sets.exists()

    known_pages = [(f'{SITE}/b{i}/', '2026-05-01') for i in range(28)]
    prev = _write_list(tmp_path / 'prev.json', [_entry(i) for i in range(28)])
    fake_prev = FakeSite(_default_routes(known_pages, {sb.ROBOTS_URL: _reply(robots)}))
    out_prev = tmp_path / 'out_prev.json'
    data_prev = sb.read_site(out_prev, previous_path=prev, site=fake_prev.make_site(), now=NOW, stdout=io.StringIO())
    assert out_prev.exists() and len(data_prev['builds']) == 28
    assert fake_prev.urls == sitemap_only

    routes_lim = _default_routes(pages_28, {sb.ROBOTS_URL: _reply(robots), **{p: _reply(status=404) for p, _ in pages_28}})
    fake_lim = FakeSite(routes_lim)
    out_lim = tmp_path / 'out_lim.json'
    data_lim = sb.read_site(out_lim, limit=5, site=fake_lim.make_site(), now=NOW, stdout=io.StringIO())
    assert out_lim.exists() and data_lim['partial'] is True
    assert len(fake_lim.urls) == len(sitemap_only) + 5


def test_time_guard_rechecks_after_changed_set_number(tmp_path):
    robots = b'User-agent: *\nCrawl-delay: 600\n'
    sitemap_only = [sb.ROBOTS_URL, sb.SITEMAP_INDEX_URL, f'{SITE}/post-sitemap.xml']
    prev = _write_list(
        tmp_path / 'prev.json',
        [_entry(i) for i in range(28)],
        read={'sets': {'/set-9001/': ['9001-1', '2026-05-01']}, 'left_out': {}, 'open': []},
    )
    pages = [(f'{SITE}/b{i}/', '2026-05-01') for i in range(28)] + [(f'{SITE}/set-9001/', '2026-06-01')]

    fake_changed = FakeSite(_default_routes(pages, {
        sb.ROBOTS_URL: _reply(robots),
        f'{SITE}/set-9001/': _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=9002-1'),
    }))
    out_changed = tmp_path / 'changed.json'
    with pytest.raises(sb.SiteBuildsError) as exc:
        sb.read_site(out_changed, previous_path=prev, site=fake_changed.make_site(), now=NOW, stdout=io.StringIO())
    assert '29' in str(exc.value) and '291' in str(exc.value)
    assert fake_changed.urls == sitemap_only + [f'{SITE}/set-9001/']
    assert not out_changed.exists()

    fake_same = FakeSite(_default_routes(pages, {
        sb.ROBOTS_URL: _reply(robots),
        f'{SITE}/set-9001/': _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=9001-1'),
    }))
    out_same = tmp_path / 'same.json'
    data_same = sb.read_site(out_same, previous_path=prev, site=fake_same.make_site(), now=NOW, stdout=io.StringIO())
    assert out_same.exists() and len(data_same['builds']) == 28
    assert fake_same.urls == sitemap_only + [f'{SITE}/set-9001/']


def test_time_guard_rechecks_after_found_set_number(tmp_path):
    robots = b'User-agent: *\nCrawl-delay: 600\n'
    sitemap_only = [sb.ROBOTS_URL, sb.SITEMAP_INDEX_URL, f'{SITE}/post-sitemap.xml']
    prev = _write_list(
        tmp_path / 'prev.json',
        [],
        read={
            'sets': {'/set-invented/': [None, '2026-05-01']},
            'left_out': {f'/p{i}/': ['2026-05-01', 'set number not known'] for i in range(28)},
            'open': [],
        },
    )
    pages = [(f'{SITE}/p{i}/', '2026-05-01') for i in range(28)] + [(f'{SITE}/set-invented/', '2026-06-01')]
    fake = FakeSite(_default_routes(pages, {
        sb.ROBOTS_URL: _reply(robots),
        f'{SITE}/set-invented/': _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=9005-1'),
    }))
    out = tmp_path / 'out.json'
    with pytest.raises(sb.SiteBuildsError) as exc:
        sb.read_site(out, previous_path=prev, site=fake.make_site(), now=NOW, stdout=io.StringIO())
    assert '29' in str(exc.value) and '291' in str(exc.value)
    assert fake.urls == sitemap_only + [f'{SITE}/set-invented/']
    assert not out.exists()


def test_time_guard_caps_unnoted_sets_by_new_pages(tmp_path):
    robots = b'User-agent: *\nCrawl-delay: 600\n'
    unnoted_sets = [(f'{SITE}/set-{9000 + i}/', '2026-05-01') for i in range(60)]

    pages_one = [(f'{SITE}/p0/', '2026-05-01')] + unnoted_sets
    out_one = tmp_path / 'one.json'
    sb.read_site(
        out_one,
        site=FakeSite(_default_routes(pages_one, {
            sb.ROBOTS_URL: _reply(robots),
            f'{SITE}/p0/': _reply(status=404),
        })).make_site(),
        now=NOW,
        stdout=io.StringIO(),
    )
    assert out_one.exists()

    prev = _write_list(
        tmp_path / 'prev.json',
        [],
        read={
            'sets': {},
            'left_out': {f'/p{i}/': ['2026-05-01', 'from an idea book'] for i in range(20)},
            'open': [],
        },
    )
    pages_ideas = [(f'{SITE}/p{i}/', '2026-05-01') for i in range(20)] + unnoted_sets
    out_ideas = tmp_path / 'ideas.json'
    sb.read_site(
        out_ideas,
        previous_path=prev,
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Hidden Maker'}),
        site=FakeSite(_default_routes(pages_ideas, {
            sb.ROBOTS_URL: _reply(robots),
            **{f'{SITE}/p{i}/': _reply(status=404) for i in range(20)},
        })).make_site(),
        now=NOW,
        stdout=io.StringIO(),
    )
    assert out_ideas.exists()


def test_time_guard_skips_forbidden_set_pages(tmp_path):
    robots = b'User-agent: *\nCrawl-delay: 600\nDisallow: /set-\n'
    pages = (
        [(f'{SITE}/p{i}/', '2026-05-01') for i in range(20)]
        + [(f'{SITE}/set-{9000 + i}/', '2026-05-01') for i in range(40)]
    )
    fake = FakeSite(_default_routes(pages, {
        sb.ROBOTS_URL: _reply(robots),
        **{f'{SITE}/p{i}/': _reply(status=404) for i in range(20)},
    }))
    out = tmp_path / 'out.json'
    sb.read_site(out, site=fake.make_site(), now=NOW, stdout=io.StringIO())
    assert out.exists()
    assert not any('/set-' in url for url in fake.urls)


def test_time_guard_includes_answer_allowance(tmp_path):
    assert sb.ANSWER_ALLOWANCE == 1.0
    robots = b'User-agent: *\nCrawl-delay: 4\n'
    sitemap_only = [sb.ROBOTS_URL, sb.SITEMAP_INDEX_URL, f'{SITE}/post-sitemap.xml']
    pages = [(f'{SITE}/p{i}/', '2026-05-01') for i in range(3400)]
    fake = FakeSite(_default_routes(pages, {sb.ROBOTS_URL: _reply(robots)}))
    out = tmp_path / 'out.json'
    with pytest.raises(sb.SiteBuildsError) as exc:
        sb.read_site(out, site=fake.make_site(), now=NOW, stdout=io.StringIO())
    assert '3400' in str(exc.value) and '284' in str(exc.value)
    assert fake.urls == sitemap_only
    assert not out.exists()


# --- 10. how many names -------------------------------------------------------------------------------


def test_the_number_of_left_out_names_is_printed(tmp_path, monkeypatch):
    good = _write_list(tmp_path / 'good.json', [_entry(1, builder='Testc')])
    routes = _default_routes([(f'{SITE}/b1/', '2026-05-01')], {f'{SITE}/b1/': _reply(status=404)})
    two = sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testa\nTestb\n'})

    for excl, count in ((frozenset(), 0), (two, 2)):
        read_log = io.StringIO()
        sb.read_site(tmp_path / f'r{count}.json', site=FakeSite(routes).make_site(), excluded=excl, now=NOW, stdout=read_log)
        read_out = read_log.getvalue()
        assert read_out.splitlines()[0] == f'Left out by name: {count}'
        assert 'Testa' not in read_out and 'Testb' not in read_out

        check_log = io.StringIO()
        assert sb.check_file(good, excluded=excl, stdout=check_log) == 'changed'
        check_out = check_log.getvalue()
        assert check_out.splitlines()[0] == f'Left out by name: {count}'
        assert check_out.splitlines()[-1] == 'changed'
        assert 'Testa' not in check_out and 'Testb' not in check_out

    fail_log = io.StringIO()
    with pytest.raises(sb.SiteBuildsError):
        sb.check_file(tmp_path / 'missing.json', excluded=two, stdout=fail_log)
    assert fail_log.getvalue().splitlines()[0] == 'Left out by name: 2'
    assert 'Testa' not in fail_log.getvalue() and 'Testb' not in fail_log.getvalue()

    for missing in (True, False):
        if missing:
            monkeypatch.delenv('SITE_BUILDS_EXCLUDE', raising=False)
        else:
            monkeypatch.setenv('SITE_BUILDS_EXCLUDE', '')
        read_log = io.StringIO()
        sb.read_site(tmp_path / f'env_{missing}.json', site=FakeSite(routes).make_site(), now=NOW, stdout=read_log)
        assert read_log.getvalue().splitlines()[0] == 'Left out by name: 0'

        check_log = io.StringIO()
        assert sb.check_file(good, stdout=check_log) == 'changed'
        assert check_log.getvalue().splitlines()[0] == 'Left out by name: 0'
        assert check_log.getvalue().splitlines()[-1] == 'changed'


# --- 11. linear time on large pages -------------------------------------------------------------------


_LINEAR_TIME_RUNNER = """
import importlib.util
import sys
import time

script_path, case = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location('site_builds_script', script_path)
sb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sb)

size = 2 * 1024 * 1024
if case == 'from_x':
    unit = 'From: x '
    html = f'<div class="entry-content"><p>{unit * (size // len(unit))}</p></div>'
elif case == 'from_empty':
    unit = 'From: '
    html = f'<div class="entry-content"><p>{unit * (size // len(unit))}</p></div>'
elif case == 'name_x':
    unit = 'Name: x '
    html = f'<div class="entry-content"><p>{unit * (size // len(unit))}</p></div>'
elif case == 'at_spaces':
    html = f'<div class="entry-content"><p>Submitted by:{" @" * (size // 2)}</p></div>'
elif case == 'at_solid':
    html = f'<div class="entry-content"><p>Submitted by:{"@" * size}</p></div>'
elif case == 'footnote_submitted':
    unit = 'submitted on '
    html = f'<div class="entry-content"><ol class="easy-footnotes-wrapper"><li>{unit * (size // len(unit))}</li></ol></div>'
elif case == 'footnote_links':
    unit = '<a href="/x">y</a> '
    html = f'<div class="entry-content"><ol class="easy-footnotes-wrapper"><li>{unit * (size // len(unit))}</li></ol></div>'
else:
    raise SystemExit(f'unknown case: {case}')

body = html.encode('utf-8')
excl = sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'})
start = time.monotonic()
page = sb.read_page(body)
if case in ('at_spaces', 'at_solid'):
    for name in page['names']:
        sb._is_excluded(name, excl)
elapsed = time.monotonic() - start
print(f'{elapsed:.6f}')
"""


@pytest.mark.parametrize('case', [
    'from_x',
    'from_empty',
    'name_x',
    'at_spaces',
    'at_solid',
    'footnote_submitted',
    'footnote_links',
])
def test_read_page_stays_linear_on_large_lines(case):
    try:
        result = subprocess.run(
            [sys.executable, '-c', _LINEAR_TIME_RUNNER, str(SCRIPT_PATH), case],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f'read_page timed out after 20s on case {case}')
    assert result.returncode == 0, result.stderr
    elapsed = float(result.stdout.strip())
    assert elapsed < 5.0, f'read_page took {elapsed:.2f}s on case {case}'
