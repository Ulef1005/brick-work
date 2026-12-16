"""The build test page (#1603, slice 1): ranking and ties, cost kinds, the written page, and the load errors."""
import json
import shutil
from html.parser import HTMLParser
from pathlib import Path

import pytest

from scripts import build_site, build_test_site
from scripts.build_test_site import build_test, load, rank, standings

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'build_test'


def row(mean, low, high):
    return {'model': f'm{mean}', 'mean': mean, 'low': low, 'high': high}


def labels(rows):
    return [r['label'] for r in rank(rows)]


def test_fixture_ranking_is_best_first_with_competition_ranks():
    builds, runs = load(FIXTURES)
    ranked = rank(standings(builds, runs))
    assert ranked
    means = [r['mean'] for r in ranked]
    assert means == sorted(means, reverse=True)
    assert ranked[0]['rank'] == 1
    for position, r in enumerate(ranked, 1):
        assert r['rank'] <= position
        assert r['label'] == (f'={r["rank"]}' if r['tied'] else str(r['rank']))
    one = standings(builds, runs, build_id=builds[0]['build_id'])
    assert {r['model'] for r in one} == {r['model'] for r in ranked}


def test_ties_use_the_smaller_spread_and_competition_ranking():
    rows = [row(0.90, 0.88, 0.91), row(0.86, 0.80, 0.85 + 0.0), row(0.85, 0.80, 0.85), row(0.80, 0.70, 0.90)]
    # spreads: 0.03, 0.05, 0.05, 0.20; 0.90-0.86 = 0.04 is not < 0.03; 0.86-0.85 = 0.01 < 0.05; 0.86-0.80 = 0.06 is not < 0.05
    assert labels(rows) == ['1', '=2', '=2', '4']
    assert [r['next_rank'] for r in rank(rows)][1] == 4


def test_no_chaining_the_anchor_alone_decides():
    # A ties B (0.05 < 0.1), B would tie C (0.07 < 0.1), but A and C are 0.12 apart: C is its own group.
    rows = [row(0.90, 0.40, 0.50), row(0.85, 0.40, 0.50), row(0.78, 0.40, 0.50)]
    assert labels(rows) == ['=1', '=1', '3']


def run(model, build, kind, usd=None, status='ok'):
    cost = {'kind': kind, **({'usd': usd} if kind == 'usd' else {})}
    return {'model_name': model, 'provider': 'P', 'build_id': build, 'pieces_total': 10, 'status': status, 'cost': cost,
            'fully_right': {'4': 5, '8': 6, '20': 7}, 'place_any_colour': {'4': 6, '8': 7, '20': 8}, 'steps_before_first_mistake': 2}


def test_cost_is_a_number_only_when_every_run_is_usd():
    builds = [{'build_id': 'b', 'pieces': 10, 'random_baseline': 1}]
    cost = lambda *runs: standings(builds, list(runs))[0]['cost']
    assert cost(run('M', 'b', 'usd', 0.2), run('M', 'b', 'usd', 0.4)) == pytest.approx(0.3)
    assert cost(run('M', 'b', 'subscription'), run('M', 'b', 'subscription')) == 'subscription'
    assert cost(run('M', 'b', 'free')) == 'free'
    assert cost(run('M', 'b', 'usd', 0.2), run('M', 'b', 'subscription')) == 'mixed'


def test_a_run_that_is_not_ok_scores_zero_pieces_but_counts():
    builds = [{'build_id': 'b', 'pieces': 10, 'random_baseline': 1}]
    rows = standings(builds, [run('M', 'b', 'free'), run('M', 'b', 'free', status='failed')])
    assert rows[0]['runs'] == 2 and rows[0]['low'] == 0 and rows[0]['mean'] == pytest.approx(0.25)


class Images(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def test_build_test_writes_the_page(tmp_path):
    build_test(tmp_path, FIXTURES)
    text = (tmp_path / 'build-test' / 'index.html').read_text()
    assert '<h1 class="display page">Can AI build from instructions?</h1>' in text
    assert 'Code on GitHub</a>' in text and 'https://github.com/Ulef1005/build-test' in text
    assert 'Brick Work does not build models.' in text
    assert 'Back of the Box Builds' in text and 'LDraw.org' in text
    assert text.count('Open the Brick Work demo') == 1
    assert 'Sample data' in text
    tags = Images(text).tags
    images = [attrs for tag, attrs in tags if tag == 'img' and '/img/' not in attrs.get('src', '') or tag == 'img' and attrs.get('src', '').startswith('img/')]
    pictures = [attrs for tag, attrs in tags if tag == 'img' and attrs.get('src', '').startswith('img/')]
    assert pictures and images
    for attrs in pictures:
        assert ':' in attrs['alt'], attrs
        assert (tmp_path / 'build-test' / attrs['src']).is_file()
    for tag, attrs in tags:
        if tag in ('img', 'source'):
            assert 'http' not in attrs.get('src', ''), attrs
    assert 'Build test' in text.split('</header>')[0] or not build_site.has_build_test()


def copy_fixtures(tmp_path):
    target = tmp_path / 'data'
    shutil.copytree(FIXTURES, target)
    return target


def test_load_raises_on_an_unknown_build_id(tmp_path):
    data = copy_fixtures(tmp_path)
    file = sorted((data / 'runs').glob('*.json'))[0]
    run_data = json.loads(file.read_text())
    run_data['build_id'] = 'no-such-build'
    file.write_text(json.dumps(run_data))
    with pytest.raises(ValueError, match='no-such-build'):
        load(data)


def test_load_raises_on_a_missing_picture(tmp_path):
    data = copy_fixtures(tmp_path)
    (data / 'img' / 'house-1-front.webp').unlink()
    with pytest.raises(FileNotFoundError, match='house-1-front.webp'):
        load(data)


def test_load_raises_on_schema_and_licence(tmp_path):
    data = copy_fixtures(tmp_path)
    builds = json.loads((data / 'builds.json').read_text())
    (data / 'builds.json').write_text(json.dumps({**builds, 'schema': 2}))
    with pytest.raises(ValueError, match='schema'):
        load(data)
    builds['builds'][0]['licence'] = 'cc-by'
    (data / 'builds.json').write_text(json.dumps(builds))
    with pytest.raises(ValueError, match='licence'):
        load(data)


def test_the_nav_and_footer_have_no_build_test_without_data(tmp_path, monkeypatch):
    monkeypatch.setattr(build_site, 'SITE', tmp_path)
    text = build_site.page('Other', '<p>x</p>', 1, current=None)
    assert 'Build test' not in text
    (tmp_path / 'build-test').mkdir()
    (tmp_path / 'build-test' / 'builds.json').write_text('{}')
    text = build_site.page('Other', '<p>x</p>', 1, current=None)
    assert text.count('>Build test</a>') == 3     # the top bar, the menu and the footer
    assert 'href="../build-test/"' in text
    assert build_test_site.slug('Model 2.5 Pro') == 'model-2-5-pro'
