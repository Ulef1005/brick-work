"""#2060: scripts/compare_english.py, the proof that the English pages did not change. Planted folders and one run of the extra pages."""
from pathlib import Path

from flask import Response
import pytest

from scripts import compare_english
from tests.test_translated_pages import unmarked

ROOT = Path(__file__).resolve().parents[1]
DAYS = {'2027-01-01'}
PAGE = '<p>Your sets</p>\n<span>v1 · 12ms</span>\n'
FILES = {'demo/collection/sets/index.html': PAGE, 'demo/data/0000.json': '{"a": 1}', 'extras/login.html': '200\n<p>Sign in</p>\n'}


def sides(tmp_path, base=None, head=None):
    for name, changes in (('base', base or {}), ('head', head or {})):
        for path, text in {**FILES, **changes}.items():
            if text is None:
                continue
            target = tmp_path / name / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding='utf-8')
    return tmp_path / 'base', tmp_path / 'head'


def report(tmp_path, base=None, head=None):
    return compare_english.report(*sides(tmp_path, base, head), DAYS, required=('extras/login.html',))


def test_the_same_pages(tmp_path, capsys):
    assert report(tmp_path) == 0
    assert capsys.readouterr().out == '1 pages, 1 saved reads and 1 extra pages are the same\n'


def test_a_changed_word_is_found(tmp_path, capsys):
    assert report(tmp_path, head={'demo/collection/sets/index.html': PAGE.replace('sets', 'kits')}) == 1
    shown = capsys.readouterr().out
    assert 'demo/collection/sets/index.html' in shown and '-<p>Your sets</p>' in shown and '+<p>Your kits</p>' in shown


def test_a_long_line_is_cut_around_the_difference(tmp_path, capsys):
    line = 'x' * 1000
    assert report(tmp_path, base={'extras/login.html': line + 'old' + line}, head={'extras/login.html': line + 'new' + line}) == 1
    shown = capsys.readouterr().out
    assert 'old' in shown and 'new' in shown and max(len(row) for row in shown.splitlines()) < 200


def test_many_files_are_counted(tmp_path, capsys):
    head = {f'demo/p{number:02d}/index.html': 'x' for number in range(25)}
    assert report(tmp_path, head=head) == 1
    assert 'and 5 more files' in capsys.readouterr().out


@pytest.mark.parametrize('base, head', [
    ({}, {'demo/new/index.html': 'x'}),
    ({'demo/old/index.html': 'x'}, {}),
])
def test_a_file_on_one_side_only(tmp_path, capsys, base, head):
    assert report(tmp_path, base, head) == 1
    assert 'only in' in capsys.readouterr().out


@pytest.mark.parametrize('name, one, two', [
    ('demo/a/index.html', '<span>v1 · 12ms</span>', '<span>v1 · 7ms</span>'),
    ('demo/a/index.html', '<link href="a.css?v=0123abc">', '<link href="a.css?v=1760000000000000000">'),
    ('demo/data/0000.json', '"2027-01-01T08:00:01.123Z"', '"2027-01-01T08:01:59+00:00"'),
    ('extras/login.html', '/var/folders/ab/T/bw-compare-a1_b2/filled/brickwork.db', '/tmp/bw-compare-zz9/filled/brickwork.db'),
])
def test_what_is_evened_out(tmp_path, name, one, two):
    assert report(tmp_path, {name: one}, {name: two}) == 0


@pytest.mark.parametrize('name, one, two', [
    ('demo/a/index.html', '2026-10-12T08:00:00Z', '2026-10-12T09:00:00Z'),
    ('demo/a/index.html', '/tmp/bw-compare-a1/x', '/tmp/bw-compare-b2/x'),
    ('demo/a/index.html', '12 ms', '13 ms'),
])
def test_what_still_counts(tmp_path, name, one, two):
    assert report(tmp_path, {name: one}, {name: two}) == 1


def test_no_pages_or_missing_extras_are_an_error(tmp_path, capsys):
    nothing = {'demo/collection/sets/index.html': None}
    assert report(tmp_path / 'one', nothing, nothing) == 1
    assert 'rendered no pages' in capsys.readouterr().out
    gone = {'extras/login.html': None}
    assert report(tmp_path / 'two', gone, gone) == 1
    assert 'lacks the extra pages' in capsys.readouterr().out


def test_script_files_are_left_out(tmp_path):
    changed = {'demo/demo-shim.js': 'a', 'demo/static/x.json': '1', 'extras/x.js': 'a'}
    assert report(tmp_path, changed, {name: 'b' for name in changed}) == 0


def test_the_extra_pages_of_this_checkout(tmp_path):
    compare_english.run_worker(ROOT, tmp_path, True)
    extras = tmp_path / 'extras'
    assert {path.name for path in extras.iterdir()} == set(compare_english.EXTRAS)
    for name, (status, _) in compare_english.EXTRAS.items():
        assert int((extras / name).read_text(encoding='utf-8').split('\n', 1)[0]) == status, name
    plain, refused = ((extras / name).read_text(encoding='utf-8').split('\n', 1)[1] for name in ('login.html', 'login-refused.html'))
    message = set(unmarked(refused, (), ())) - set(unmarked(plain, (), ()))
    assert any('password' in text.lower() for text in message), message


@pytest.mark.parametrize('body, status, complaint', [
    ('Wrong password', 500, 'answered 500, not 200'),
    ('Sign in', 200, 'does not say'),
])
def test_an_extra_page_that_is_not_the_meant_answer_is_refused(tmp_path, body, status, complaint):
    with pytest.raises(compare_english.CompareError, match=complaint):
        compare_english._write(tmp_path, 'login-refused.html', Response(body, status))
    assert not list(tmp_path.iterdir())
