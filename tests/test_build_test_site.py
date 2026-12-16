"""The build test page (#1603, slice 1): ranking and ties, cost kinds, the written page, and the load errors."""
import json
import shutil
from html.parser import HTMLParser
from pathlib import Path

import pytest

from scripts import build_site, build_test_site, site_nav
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


def test_ties_with_equal_means_and_zero_spread():
    rows = [row(0.8, 0.8, 0.8), row(0.8, 0.8, 0.8), row(0.7, 0.7, 0.7)]
    assert labels(rows) == ['=1', '=1', '3']


def run(model, build, kind, usd=None, status='ok'):
    cost = {'kind': kind, **({'usd': usd} if kind == 'usd' else {})}
    return {'model_name': model, 'provider': 'P', 'build_id': build, 'pieces_total': 10, 'status': status, 'cost': cost,
            'fully_right': {'4': 5, '8': 6, '20': 7}, 'place_any_colour': {'4': 6, '8': 7, '20': 8}, 'steps_before_first_mistake': 2,
            'run_date': '2026-01-01'}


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


def test_null_cost_is_unknown_and_zero_usd_is_omitted_from_chart():
    builds = [{'build_id': 'b', 'name': 'B', 'pieces': 10, 'steps': 1, 'designer': 'D', 'moc_url': 'https://example.com',
               'source': 'S', 'random_baseline': 1, 'picture': 'b.webp', 'pictures': None, 'parts': None}]
    failed_null = {**run('M1', 'b', 'usd', 0.2), 'cost': None, 'status': 'failed'}
    failed_usd_null = run('M1', 'b', 'usd', None, status='failed')
    rows = standings(builds, [run('M1', 'b', 'usd', 0.4), failed_null, failed_usd_null])
    assert rows[0]['cost'] == pytest.approx(0.4)

    all_null = standings(builds, [{**run('M2', 'b', 'usd', 0.2), 'cost': None, 'status': 'failed'}])
    assert all_null[0]['cost'] == 'unknown'

    zero_runs = [run('Zero', 'b', 'usd', 0.0), run('Zero', 'b', 'usd', 0.0)]
    zero_rows = standings(builds, zero_runs)
    assert zero_rows[0]['cost'] == 0.0
    assert build_test_site.cost_chart(zero_rows) == ''
    html_text = build_test_site.body_html(builds, zero_runs, False, '../')
    assert '<svg' not in html_text
    assert 'One dot per AI model' not in html_text
    assert 'Not shown: Zero' in html_text

    mixed_chart = build_test_site.cost_chart(zero_rows + rows)
    assert 'M1' in mixed_chart
    assert 'Zero' not in mixed_chart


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


def test_build_test_skips_hidden_img_files_and_clears_stale_output(tmp_path):
    data = copy_fixtures(tmp_path)
    (data / 'img' / '.DS_Store').write_bytes(b'junk')
    out = tmp_path / 'out'
    stale = out / 'build-test'
    (stale / 'img').mkdir(parents=True)
    (stale / 'old.html').write_text('stale')
    (stale / 'img' / 'old.webp').write_bytes(b'old')

    build_test(out, data)
    assert not (stale / 'img' / '.DS_Store').exists()
    assert not (stale / 'old.html').exists()
    assert not (stale / 'img' / 'old.webp').exists()
    assert (stale / 'index.html').is_file()


def test_all_builds_tab_rule_includes_all_target(tmp_path):
    build_test(tmp_path, FIXTURES)
    text = (tmp_path / 'build-test' / 'index.html').read_text()
    assert '.bt-wrap:has(#all:target) .bt-tabs a[href="#all"]' in text


def test_load_validates_build_id_and_run_id_uniqueness(tmp_path):
    for i, bad_id in enumerate(('1-house', 'House-1', 'all', 'results', 'how', 'score', 'cost', 'main')):
        data = copy_fixtures(tmp_path / f'bad_{i}')
        builds = json.loads((data / 'builds.json').read_text())
        old_id = builds['builds'][0]['build_id']
        builds['builds'][0]['build_id'] = bad_id
        (data / 'builds.json').write_text(json.dumps(builds))
        for file in (data / 'runs').glob('*.json'):
            run_data = json.loads(file.read_text())
            if run_data['build_id'] == old_id:
                run_data['build_id'] = bad_id
                file.write_text(json.dumps(run_data))
        with pytest.raises(ValueError, match='build_id'):
            load(data)

    dup_build = copy_fixtures(tmp_path / 'dup_build')
    builds = json.loads((dup_build / 'builds.json').read_text())
    builds['builds'][1]['build_id'] = builds['builds'][0]['build_id']
    (dup_build / 'builds.json').write_text(json.dumps(builds))
    with pytest.raises(ValueError, match='duplicate build_id'):
        load(dup_build)

    dup_run = copy_fixtures(tmp_path / 'dup_run')
    run_files = sorted((dup_run / 'runs').glob('*.json'))
    first_id = json.loads(run_files[0].read_text())['run_id']
    second = json.loads(run_files[1].read_text())
    second['run_id'] = first_id
    run_files[1].write_text(json.dumps(second))
    with pytest.raises(ValueError, match='duplicate run_id'):
        load(dup_run)


def test_load_requires_complete_runs_and_steps_before_averages_over_builds(tmp_path):
    data = copy_fixtures(tmp_path)
    builds = json.loads((data / 'builds.json').read_text())
    first_model = json.loads(sorted((data / 'runs').glob('*.json'))[0].read_text())['model_name']
    drop_build = builds['builds'][1]['build_id']
    for file in (data / 'runs').glob('*.json'):
        run_data = json.loads(file.read_text())
        if run_data['model_name'] == first_model and run_data['build_id'] == drop_build:
            file.unlink()
    with pytest.raises(ValueError, match='missing runs'):
        load(data)

    synth_builds = [{'build_id': 'a', 'name': 'A', 'pieces': 10, 'steps': 4, 'designer': 'D', 'moc_url': 'https://example.com',
                     'source': 'S', 'random_baseline': 1, 'picture': 'a.webp', 'pictures': {'model': 'am.webp', 'scored': 'as.webp'}, 'parts': []},
                    {'build_id': 'b', 'name': 'B', 'pieces': 10, 'steps': 4, 'designer': 'D', 'moc_url': 'https://example.com',
                     'source': 'S', 'random_baseline': 1, 'picture': 'b.webp', 'pictures': {'model': 'bm.webp', 'scored': 'bs.webp'}, 'parts': []}]
    r1 = {**run('M', 'a', 'free'), 'steps_before_first_mistake': 4}
    r2 = {**run('M', 'a', 'free'), 'steps_before_first_mistake': 4}
    r3 = {**run('M', 'b', 'free'), 'steps_before_first_mistake': 1}
    assert standings(synth_builds, [r1, r2, r3])[0]['steps_before'] == pytest.approx(2.5)

    uniform_html = build_test_site.body_html(synth_builds, [r1, r3], False, '../')
    assert '<span class="mono">1</span> runs of each build' in uniform_html
    varied_html = build_test_site.body_html(synth_builds, [r1, r2, r3], False, '../')
    assert '<span class="mono">1 to 2</span> runs of each build' in varied_html


def test_load_rejects_empty_data_and_accepts_null_pictures_and_parts(tmp_path):
    empty_builds = copy_fixtures(tmp_path / 'empty_builds')
    builds = json.loads((empty_builds / 'builds.json').read_text())
    (empty_builds / 'builds.json').write_text(json.dumps({**builds, 'builds': []}))
    with pytest.raises(ValueError, match='empty'):
        load(empty_builds)

    no_runs = copy_fixtures(tmp_path / 'no_runs')
    for file in (no_runs / 'runs').glob('*.json'):
        file.unlink()
    with pytest.raises(ValueError, match='no runs'):
        load(no_runs)

    zero_pieces = copy_fixtures(tmp_path / 'zero_pieces')
    builds = json.loads((zero_pieces / 'builds.json').read_text())
    builds['builds'][0]['pieces'] = 0
    (zero_pieces / 'builds.json').write_text(json.dumps(builds))
    with pytest.raises(ValueError, match='pieces'):
        load(zero_pieces)

    zero_total = copy_fixtures(tmp_path / 'zero_total')
    file = sorted((zero_total / 'runs').glob('*.json'))[0]
    run_data = json.loads(file.read_text())
    run_data['pieces_total'] = 0
    file.write_text(json.dumps(run_data))
    with pytest.raises(ValueError, match='pieces_total'):
        load(zero_total)

    nulls = copy_fixtures(tmp_path / 'nulls')
    builds = json.loads((nulls / 'builds.json').read_text())
    builds['builds'][0]['pictures'] = None
    builds['builds'][0]['parts'] = None
    (nulls / 'builds.json').write_text(json.dumps(builds))
    loaded_builds, loaded_runs = load(nulls)
    assert '<h1 class="display page">' in build_test_site.body_html(loaded_builds, loaded_runs, True, '../')


def test_load_rejects_untrusted_paths_and_urls(tmp_path):
    for i, bad_pic in enumerate(('../evil.webp', 'sub/evil.webp', 'sub\\evil.webp', '.hidden.webp')):
        data = copy_fixtures(tmp_path / f'pic_{i}')
        builds = json.loads((data / 'builds.json').read_text())
        builds['builds'][0]['picture'] = bad_pic
        (data / 'builds.json').write_text(json.dumps(builds))
        with pytest.raises(ValueError, match='picture name'):
            load(data)

    bad_run_pic = copy_fixtures(tmp_path / 'bad_run_pic')
    run_file = sorted((bad_run_pic / 'runs').glob('*.json'))[0]
    run_data = json.loads(run_file.read_text())
    run_data['picture'] = '../evil.webp'
    run_file.write_text(json.dumps(run_data))
    with pytest.raises(ValueError, match='picture name'):
        load(bad_run_pic)

    bad_moc = copy_fixtures(tmp_path / 'bad_moc')
    builds = json.loads((bad_moc / 'builds.json').read_text())
    builds['builds'][0]['moc_url'] = 'http://example.com'
    (bad_moc / 'builds.json').write_text(json.dumps(builds))
    with pytest.raises(ValueError, match='moc_url'):
        load(bad_moc)

    bad_designer = copy_fixtures(tmp_path / 'bad_designer')
    builds = json.loads((bad_designer / 'builds.json').read_text())
    builds['builds'][0]['designer_url'] = 'javascript:alert(1)'
    (bad_designer / 'builds.json').write_text(json.dumps(builds))
    with pytest.raises(ValueError, match='designer_url'):
        load(bad_designer)


def test_site_nav_includes_build_test_only_when_data_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(site_nav, 'SITE', tmp_path)
    assert ('Build test', 'build-test/') not in site_nav.nav_links()
    assert 'Build test' not in site_nav.bar('/')
    (tmp_path / 'build-test').mkdir()
    (tmp_path / 'build-test' / 'builds.json').write_text('{}')
    links = site_nav.nav_links()
    assert ('Build test', 'build-test/') in links
    assert links.index(('Build test', 'build-test/')) == links.index(('Use cases', 'use-cases/')) + 1
    assert 'href="/build-test/"' in site_nav.bar('/')


def test_lastmod_build_test_uses_newest_of_builds_and_runs(tmp_path, monkeypatch):
    data = tmp_path / 'build-test'
    shutil.copytree(FIXTURES, data)
    monkeypatch.setattr(build_site, 'SITE', tmp_path)
    calls = []

    class Result:
        def __init__(self, stdout):
            self.stdout = stdout

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:3] == ['git', 'rev-parse', '--is-shallow-repository']:
            return Result('false\n')
        return Result('2027-01-20\n')

    monkeypatch.setattr(build_site.subprocess, 'run', fake_run)
    assert build_site.lastmod('build-test/') == '2027-01-20'
    git_log_cmd = calls[-1]
    assert str(data / 'builds.json') in git_log_cmd
    for run_file in (data / 'runs').glob('*.json'):
        assert str(run_file) in git_log_cmd


def test_slug_collapses_non_alnum_and_load_rejects_collisions(tmp_path):
    assert build_test_site.slug('Claude 3.7 (Sonnet)!') == 'claude-3-7-sonnet'
    assert build_test_site.slug('--Model..A--') == 'model-a'
    data = copy_fixtures(tmp_path)
    file = sorted((data / 'runs').glob('*.json'))[-1]
    run_data = json.loads(file.read_text())
    run_data['model_name'] = 'Model-Alpha'
    file.write_text(json.dumps(run_data))
    with pytest.raises(ValueError, match='share slug'):
        load(data)
