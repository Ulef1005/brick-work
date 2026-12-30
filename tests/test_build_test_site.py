"""The build test page (#1603, slice 1): ranking and ties, cost kinds, the written page, and the load errors."""
import base64
import inspect
import json
import math
import re
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit

import pytest
from PIL import Image

from scripts import build_off_site, build_site, build_test_site, home_site, site_nav, videos_site
from scripts.build_test_site import build_test, load, rank, standings

ROOT = Path(__file__).resolve().parents[1]

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'build_test'


def row(best, low=None, high=None):
    return {'model': f'm{best}', 'best': best, 'low': best if low is None else low, 'high': best if high is None else high}


def labels(rows):
    return [r['label'] for r in rank(rows)]


def test_fixture_ranking_is_best_first_with_competition_ranks():
    builds, runs = load(FIXTURES)
    ranked = rank(standings(builds, runs))
    assert ranked
    means = [r['best'] for r in ranked]
    assert means == sorted(means, reverse=True)
    assert ranked[0]['rank'] == 1
    for position, r in enumerate(ranked, 1):
        assert r['rank'] <= position
        assert r['label'] == (f'={r["rank"]}' if r['tied'] else str(r['rank']))
    one = standings(builds, runs, build_id=builds[0]['build_id'])
    assert {r['model'] for r in one} == {r['model'] for r in ranked}


def test_competition_ranking_on_equal_best_runs():
    rows = [row(0.9), row(0.8), row(0.8), row(0.7)]
    assert labels(rows) == ['1', '=2', '=2', '4']
    assert [r['next_rank'] for r in rank(rows)][1] == 4
    assert labels([row(0.8), row(0.8), row(0.7)]) == ['=1', '=1', '3']
    assert labels([row(0.3 + 0.6), row(0.9)]) == ['=1', '=1']     # math.isclose


def test_there_is_no_spread_tie():
    # close best values with wide spreads do not tie any more
    rows = [row(0.90, 0.0, 1.0), row(0.86, 0.0, 1.0), row(0.85, 0.0, 1.0)]
    assert labels(rows) == ['1', '2', '3']
    assert not hasattr(build_test_site, 'spread') and not hasattr(build_test_site, 'equal_means')
    assert 'equal_means' not in rank(rows)[0]


def run(model, build, kind, usd=None, status='ok'):
    cost = {'kind': kind, **({'usd': usd} if kind == 'usd' else {})}
    return {'model_name': model, 'provider': 'P', 'build_id': build, 'pieces_total': 10, 'status': status, 'cost': cost,
            'fully_right': {'4': 5, '8': 6, '20': 7}, 'place_any_colour': {'4': 6, '8': 7, '20': 8}, 'steps_before_first_mistake': 2,
            'run_date': '2026-01-01'}


def count_run(model, build, number, fully, **changes):
    """A run of `model` on `build` with run id <model>-<build>-<number> and `fully` pieces fully right (of 10)."""
    return {**run(model, build, 'free'), 'run_id': f'{model}-{build}-{number}', 'fully_right': {'4': fully, '8': fully, '20': fully},
            'place_any_colour': {'4': fully, '8': fully, '20': fully}, **changes}


def test_cost_is_the_best_runs_cost_by_the_kind_rules():
    builds = [{'build_id': 'b', 'pieces': 10, 'random_baseline': 1}, {'build_id': 'c', 'pieces': 10, 'random_baseline': 1}]
    cost = lambda *runs: standings(builds, list(runs))[0]['cost']
    # the best run of each build counts: 0.4 (9 right) on b and 0.2 on c
    assert cost(count_run('M', 'b', 1, 5, cost={'kind': 'usd', 'usd': 0.2}), count_run('M', 'b', 2, 9, cost={'kind': 'usd', 'usd': 0.4}),
                count_run('M', 'c', 1, 5, cost={'kind': 'usd', 'usd': 0.2})) == pytest.approx(0.3)
    assert cost(run('M', 'b', 'subscription'), run('M', 'c', 'subscription')) == 'subscription'
    assert cost(run('M', 'b', 'free'), run('M', 'c', 'free')) == 'free'
    assert cost(run('M', 'b', 'usd', 0.2), run('M', 'c', 'subscription')) == 'mixed'
    # a worse run with another kind does not matter
    assert cost(count_run('M', 'b', 1, 9, cost={'kind': 'free'}), count_run('M', 'b', 2, 3, cost={'kind': 'subscription'}),
                count_run('M', 'c', 1, 5, cost={'kind': 'free'})) == 'free'


def test_standings_take_every_figure_from_the_best_run_of_each_build():
    builds = [{'build_id': 'b', 'pieces': 10, 'random_baseline': 1}, {'build_id': 'c', 'pieces': 10, 'random_baseline': 1}]
    runs = [count_run('M', 'b', 1, 2, steps_before_first_mistake=0), count_run('M', 'b', 2, 8, steps_before_first_mistake=3),
            count_run('M', 'c', 1, 6, steps_before_first_mistake=1)]
    result = standings(builds, runs)[0]
    assert result['best'] == pytest.approx(0.7) and result['within_one_stud'] == pytest.approx(0.7)
    assert result['steps_before'] == pytest.approx(2.0)
    assert result['runs'] == 3
    assert {k: v['run_id'] for k, v in result['best_runs'].items()} == {'b': 'M-b-2', 'c': 'M-c-1'}
    assert 'low' not in result and 'high' not in result and 'mean' not in result


def test_the_best_run_is_picked_and_a_tie_takes_the_lower_run_number():
    runs = [count_run('M', 'b', 10, 7), count_run('M', 'b', 2, 7), count_run('M', 'b', 3, 4)]
    assert build_test_site.best_run(runs, 'M', 'b')['run_id'] == 'M-b-2'     # 2 before 10, not file order
    runs.append(count_run('M', 'b', 4, 9))
    assert build_test_site.best_run(runs, 'M', 'b')['run_id'] == 'M-b-4'


def test_the_rank_comes_from_the_best_runs():
    builds = [{'build_id': 'b', 'pieces': 10, 'random_baseline': 1}]
    # A: runs 2 and 9 (mean 5.5, best 9); B: runs 8 and 8 (mean 8, best 8). By the best run A leads.
    runs = [count_run('A', 'b', 1, 2), count_run('A', 'b', 2, 9), count_run('B', 'b', 1, 8), count_run('B', 'b', 2, 8)]
    ranked = rank(standings(builds, runs))
    assert [r['model'] for r in ranked] == ['A', 'B'] and [r['label'] for r in ranked] == ['1', '2']
    same = rank(standings(builds, [count_run('A', 'b', 1, 8), count_run('A', 'b', 2, 1), count_run('B', 'b', 1, 8)]))
    assert [r['label'] for r in same] == ['=1', '=1']


def test_null_cost_is_unknown_and_zero_usd_is_omitted_from_chart():
    builds = [{'build_id': 'b', 'name': 'B', 'pieces': 10, 'steps': 1, 'designer': 'D', 'moc_url': 'https://example.com',
               'source': 'S', 'random_baseline': 1, 'picture': 'b.webp', 'pictures': None, 'parts': None}]
    null_best = {**count_run('M1', 'b', 1, 9), 'cost': None}
    usd_null_best = count_run('M1', 'b', 1, 9, cost={'kind': 'usd'})
    assert standings(builds, [null_best, count_run('M1', 'b', 2, 5, cost={'kind': 'usd', 'usd': 0.4})])[0]['cost'] == 'unknown'
    assert standings(builds, [usd_null_best, count_run('M1', 'b', 2, 5, cost={'kind': 'usd', 'usd': 0.4})])[0]['cost'] == 'unknown'
    rows = standings(builds, [run('M1', 'b', 'usd', 0.4)])
    assert rows[0]['cost'] == pytest.approx(0.4)

    all_null = standings(builds, [{**run('M2', 'b', 'usd', 0.2), 'cost': None}])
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
    assert ('<h1 class="a-title">AI Build-Off</h1>'
            '<p class="a-lede">Two AI models, one set of building instructions. Who builds it right?</p>') in text and text.count('<h1') == 1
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
    assert 'AI Build-Off' in text.split('</header>')[0] or not build_site.has_build_test()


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
    with pytest.raises(ValueError, match='house-1-front.webp'):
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
    assert 'AI Build-Off' not in text
    (tmp_path / 'build-test').mkdir()
    (tmp_path / 'build-test' / 'builds.json').write_text('{}')
    text = build_site.page('Other', '<p>x</p>', 1, current=None)
    assert text.count('>AI Build-Off</a>') == 3     # the top bar, the menu and the footer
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


CREDIT = 'Provider logos: Lobe Icons (MIT). The names and logos belong to their owners.'
MAIN_CREDIT = "Provider logos: Lobe Icons (MIT). The AI models' names and logos belong to their owners."


def logo_data(tmp_path, monkeypatch, providers):
    """A copy of the fixtures whose runs take their provider from `providers` (model name -> provider; the rest 'Nobody'), and stub logos."""
    data = copy_fixtures(tmp_path)
    for file in (data / 'runs').glob('*.json'):
        run_data = json.loads(file.read_text())
        run_data['provider'] = providers.get(run_data['model_name'], 'Nobody')
        file.write_text(json.dumps(run_data))
    logos = tmp_path / 'logo-src'
    logos.mkdir()
    for stem in set(build_test_site.PROVIDER_LOGOS.values()):
        (logos / f'{stem}.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
    monkeypatch.setattr(build_test_site, 'LOGO_DIR', logos)
    return data


def test_provider_logo_names():
    assert build_test_site.provider_logo('Anthropic') == 'anthropic'
    assert build_test_site.provider_logo('Moonshot AI') == 'moonshotai'
    assert build_test_site.provider_logo('x-ai') is None   # no xAI logo: the one found had no known source
    assert build_test_site.provider_logo('Alibaba') == 'qwen'
    assert build_test_site.provider_logo('Mistral AI') == 'mistral'
    assert build_test_site.provider_logo('Nobody') is None
    assert build_test_site.logo('Nobody', '') == ''
    assert build_test_site.logo('OpenAI', '../') == '<img class="bt-logo mono" src="../logos/openai.svg" alt="" width="16" height="16">'


def test_a_known_provider_gets_its_logo_everywhere(tmp_path, monkeypatch):
    data = logo_data(tmp_path, monkeypatch, {})
    builds, runs = load(data)
    ranked = rank(standings(builds, runs))
    top = ranked[0]['model']
    for file in (data / 'runs').glob('*.json'):
        run_data = json.loads(file.read_text())
        if run_data['model_name'] == top:
            run_data['provider'] = 'Anthropic'
            file.write_text(json.dumps(run_data))
    out = tmp_path / 'out'
    build_test(out, data)
    main = (out / 'build-test' / 'index.html').read_text()
    page = (out / 'build-test' / ranked[0]['slug'] / 'index.html').read_text()
    gallery = (out / 'build-test' / 'all' / 'index.html').read_text()
    small = '<img class="bt-logo mono" src="logos/anthropic.svg" alt="" width="16" height="16">'
    assert f'<a href="../build-test/{ranked[0]["slug"]}/">{small}{top}</a>' in main      # the table: the logo inside the link
    assert f'<a href="{ranked[0]["slug"]}/">{small}{top}</a>' in main                    # a picture row's caption
    far = '<img class="bt-logo mono" src="../logos/anthropic.svg" alt="" width="16" height="16">'
    assert f'<h1 class="display page"><img class="bt-logo big mono" src="../logos/anthropic.svg" alt="" width="16" height="16">{top}' in page
    assert f'<a href="../../build-test/{ranked[0]["slug"]}/">{far}{top}</a>' in page     # the excerpt
    assert f'<b>{far}{top}</b>' in gallery
    assert (out / 'build-test' / 'logos' / 'anthropic.svg').is_file()
    assert MAIN_CREDIT in main and CREDIT not in main
    assert CREDIT in page and CREDIT in gallery


def test_an_unknown_provider_gets_no_logo_and_no_credit(tmp_path, monkeypatch):
    data = logo_data(tmp_path, monkeypatch, {})
    out = tmp_path / 'out'
    build_test(out, data)
    for name in ('index.html', 'all/index.html'):
        text = (out / 'build-test' / name).read_text()
        assert 'bt-logo' not in text and 'Provider logos' not in text
    assert not (out / 'build-test' / 'logos').exists()


def test_only_the_used_logos_are_copied(tmp_path, monkeypatch):
    data = logo_data(tmp_path, monkeypatch, {})
    builds, runs = load(data)
    models = sorted({r['model_name'] for r in runs})
    providers = {models[0]: 'OpenAI', models[-1]: 'Mistral AI'}
    for file in (data / 'runs').glob('*.json'):
        run_data = json.loads(file.read_text())
        run_data['provider'] = providers.get(run_data['model_name'], 'Nobody')
        file.write_text(json.dumps(run_data))
    out = tmp_path / 'out'
    build_test(out, data)
    copied = sorted(p.name for p in (out / 'build-test' / 'logos').iterdir())
    assert copied == ['mistral.svg', 'openai.svg']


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
    first_model = json.loads(sorted((data / 'runs').glob('*.json'))[-1].read_text())['model_name']   # not the scored run's model
    drop_build = builds['builds'][1]['build_id']
    for file in (data / 'runs').glob('*.json'):
        run_data = json.loads(file.read_text())
        if run_data['model_name'] == first_model and run_data['build_id'] == drop_build:
            file.unlink()
    _, runs = load(data)   # a model without a scored run on every build is left out, not an error
    assert first_model not in {r['model_name'] for r in runs}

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
    assert '<h1 class="a-title">' in build_test_site.body_html(loaded_builds, loaded_runs, True, '../')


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
    assert ('AI Build-Off', 'build-test/') not in site_nav.nav_links()
    assert 'AI Build-Off' not in site_nav.bar('/')
    (tmp_path / 'build-test').mkdir()
    (tmp_path / 'build-test' / 'builds.json').write_text('{}')
    links = site_nav.nav_links()
    assert ('AI Build-Off', 'build-test/') in links
    assert links.index(('AI Build-Off', 'build-test/')) == links.index(('Use cases', 'use-cases/')) + 1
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


SYNTH = [{'build_id': 'b', 'name': 'Car', 'pieces': 10, 'steps': 2, 'designer': 'D', 'moc_url': 'https://example.com',
          'source': 'S', 'random_baseline': 1, 'picture': 'b.webp', 'pictures': None, 'parts': None}]


def page(*runs):
    return build_test_site.body_html(SYNTH, list(runs), False, '../')


def test_a_best_run_without_cost_makes_the_cost_unknown():
    assert standings(SYNTH, [run('M', 'b', 'usd', 0.4), {**count_run('M', 'b', 2, 9), 'cost': None}])[0]['cost'] == 'unknown'


def test_not_shown_names_the_reason_for_each_model():
    two = SYNTH + [{**SYNTH[0], 'build_id': 'c', 'name': 'Boat'}]
    both = lambda name, kind_b, kind_c, usd_b=None, usd_c=None: [run(name, 'b', kind_b, usd_b), run(name, 'c', kind_c, usd_c)]
    runs = [*both('Sub', 'subscription', 'subscription'), *both('Fre', 'free', 'free'), *both('Unk', 'unknown', 'unknown'),
            *both('Mix', 'usd', 'free', 0.2), *both('Zer', 'usd', 'usd', 0.0, 0.0), *both('Pai', 'usd', 'usd', 0.3, 0.3)]
    text = build_test_site.body_html(two, runs, False, '../')
    assert 'Not shown: Sub and Fre (subscription or free, no cost per run).' in text
    assert 'Not shown: Unk (cost not known).' in text
    assert 'Not shown: Mix (cost kinds differ between runs).' in text
    assert 'Not shown: Zer (no cost).' in text
    assert 'Pai (' not in text


def test_tie_note_for_equal_best_runs_and_none_for_close_ones():
    zero = {**run('A', 'b', 'free'), 'fully_right': {'4': 0, '8': 0, '20': 0}}
    text = page(zero, {**zero, 'model_name': 'B'})
    assert '<span class="mono">=1</span> Tied: the best runs are the same. The next rank is 3.' in text
    assert 'spread' not in text
    wide = lambda name, n: {**run(name, 'b', 'free'), 'fully_right': {'4': n, '8': n, '20': n}}
    close = page(wide('A', 5), wide('A', 9), wide('B', 6), wide('B', 7))   # best 0.9 and 0.7: no tie
    assert 'Tied' not in close
    same_best = page(wide('A', 5), wide('A', 9), wide('B', 9), wide('B', 1))
    assert 'Tied: the best runs are the same. The next rank is 3.' in same_best


def test_only_referenced_pictures_are_copied(tmp_path):
    data = copy_fixtures(tmp_path)
    (data / 'img' / 'unreferenced.webp').write_bytes(b'x')
    out = tmp_path / 'out'
    build_test(out, data)
    assert not (out / 'build-test' / 'img' / 'unreferenced.webp').exists()
    assert (out / 'build-test' / 'img' / 'house-1-front.webp').is_file()


def test_a_symlinked_picture_raises(tmp_path):
    data = copy_fixtures(tmp_path)
    target = data / 'img' / 'house-1-front.webp'
    other = tmp_path / 'other.webp'
    other.write_bytes(b'x')
    target.unlink()
    target.symlink_to(other)
    with pytest.raises(ValueError, match='symlink'):
        load(data)


def test_a_symlinked_img_folder_raises(tmp_path):
    data = copy_fixtures(tmp_path)
    moved = tmp_path / 'elsewhere'
    (data / 'img').rename(moved)
    (data / 'img').symlink_to(moved, target_is_directory=True)
    with pytest.raises(ValueError, match='symlink'):
        load(data)


def test_a_symlinked_builds_json_or_run_file_raises(tmp_path):
    data = copy_fixtures(tmp_path / 'a')
    moved = tmp_path / 'builds-elsewhere.json'
    (data / 'builds.json').rename(moved)
    (data / 'builds.json').symlink_to(moved)
    with pytest.raises(ValueError, match='symlink'):
        load(data)
    data = copy_fixtures(tmp_path / 'b')
    file = sorted((data / 'runs').glob('*.json'))[0]
    moved = tmp_path / 'run-elsewhere.json'
    file.rename(moved)
    file.symlink_to(moved)
    with pytest.raises(ValueError, match='symlink'):
        load(data)


def test_the_repeat_fields_are_ignored():
    repeat = {**run('M', 'b', 'usd', 0.2), 'attempt': 0, 'repeat_reason': '', 'repeat_extra_usd': -5}
    build_test_site.check_run(repeat, 'f.json', {'b': {**SYNTH[0]}})
    text = page(repeat)
    assert 'repeated' not in text and 'No run was repeated' not in text
    assert standings(SYNTH, [repeat])[0]['cost'] == pytest.approx(0.2)


def test_a_symlinked_data_or_runs_folder_raises(tmp_path):
    data = copy_fixtures(tmp_path / 'a')
    moved = tmp_path / 'runs-elsewhere'
    (data / 'runs').rename(moved)
    (data / 'runs').symlink_to(moved, target_is_directory=True)
    with pytest.raises(ValueError, match='symlink'):
        load(data)
    real = copy_fixtures(tmp_path / 'b')
    link = tmp_path / 'link'
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match='symlink'):
        load(link)


def test_a_failed_run_is_not_counted_and_not_shown(tmp_path):
    builds, runs = load(FIXTURES)
    assert all(r['status'] == 'ok' for r in runs)
    assert 'model-failed-house-1-1' not in {r['run_id'] for r in runs}
    assert 'Model Failed' not in {r['model'] for r in standings(builds, runs)}
    data = copy_fixtures(tmp_path)
    ok = next(d for d in (json.loads(f.read_text()) for f in sorted((data / 'runs').glob('*.json'))) if d['status'] == 'ok')
    failed = {**ok, 'run_id': ok['run_id'] + '-failed', 'status': 'failed', 'fully_right': {}, 'place_any_colour': {},
              'steps_before_first_mistake': None, 'cells': None}
    failed.pop('first_mistake_step', None)
    (data / 'runs' / 'zz-failed.json').write_text(json.dumps(failed))
    builds2, runs2 = load(data)
    assert len(runs2) == len(runs)
    alpha = next(r for r in standings(builds2, runs2) if r['model'] == ok['model_name'])
    assert alpha['runs'] == next(r for r in standings(builds, runs) if r['model'] == ok['model_name'])['runs']


def test_a_model_with_only_failed_runs_has_no_page(tmp_path):
    target = built(tmp_path)
    assert (target / 'model-alpha' / 'index.html').is_file()
    assert not (target / 'model-failed').exists()
    assert 'Model Failed' not in (target / 'index.html').read_text()
    assert 'model-failed' not in (target / 'all' / 'index.html').read_text()
    assert not any('model-failed' in url for url in build_site.site_urls(tmp_path))


def test_a_failed_run_is_still_checked(tmp_path):
    data = copy_fixtures(tmp_path)
    file = data / 'runs' / 'model-failed-house-1-1.json'
    run_data = json.loads(file.read_text())
    run_data['run_date'] = 'yesterday'
    file.write_text(json.dumps(run_data))
    with pytest.raises(ValueError, match='run_date'):
        load(data)


@pytest.mark.parametrize('usd', ['0.5', float('nan'), -1, True])
def test_a_failed_run_checks_cost_usd(tmp_path, usd):
    data = copy_fixtures(tmp_path)
    edit_run(data, 0, status='failed', cost={'kind': 'usd', 'usd': usd})
    with pytest.raises(ValueError, match='cost.usd'):
        load(data)


def test_cost_must_be_an_object_and_status_ok_or_failed(tmp_path):
    data = copy_fixtures(tmp_path / 'a')
    edit_run(data, 0, cost=0.42)
    with pytest.raises(ValueError, match='cost'):
        load(data)
    data = copy_fixtures(tmp_path / 'b')
    edit_run(data, 0, status='OK')
    with pytest.raises(ValueError, match='status'):
        load(data)
    data = copy_fixtures(tmp_path / 'c')
    edit_run(data, 0, status='ok', cost={'kind': 'usd', 'usd': None})
    load(data)


def test_a_huge_integer_usd_raises(tmp_path):
    data = copy_fixtures(tmp_path)
    file = sorted((data / 'runs').glob('*.json'))[0]
    run_data = json.loads(file.read_text())
    run_data['cost'] = {'kind': 'usd', 'usd': 10 ** 400}
    file.write_text(json.dumps(run_data))
    with pytest.raises(ValueError, match='cost.usd'):
        load(data)


def test_the_part_caption_has_a_space_after_the_cross():
    build = {**SYNTH[0], 'parts': [{'name': 'Brick 2 × 4', 'colour': 'white', 'count': 3, 'picture': 'p.webp'}]}
    text = build_test_site.body_html([build], [run('M', 'b', 'free')], False, '../')
    assert '3 × Brick 2 × 4, white' in text


def test_tie_note_for_three_models_with_equal_means():
    zero = {**run('A', 'b', 'free'), 'fully_right': {'4': 0, '8': 0, '20': 0}}
    text = page(zero, {**zero, 'model_name': 'B'}, {**zero, 'model_name': 'C'})
    assert 'Tied: the best runs are the same. The next rank is 4.' in text


@pytest.mark.parametrize('changes, match', [
    ({'cost': {'kind': 'usd', 'usd': float('nan')}, 'status': 'ok'}, 'cost.usd'),
    ({'cost': {'kind': 'usd', 'usd': float('inf')}, 'status': 'ok'}, 'cost.usd'),
    ({'cost': {'kind': 'usd', 'usd': '0.5'}, 'status': 'ok'}, 'cost.usd'),
    ({'cost': {'kind': 'usd', 'usd': -0.5}, 'status': 'ok'}, 'cost.usd'),
    ({'cost': {'kind': 'gold'}}, 'cost.kind'),
    ({'fully_right': {'4': 1, '8': 1}}, 'fully_right'),
    ({'place_any_colour': {'4': 1, '20': 1}}, 'place_any_colour'),
    ({'steps_before_first_mistake': -1}, 'steps_before_first_mistake'),
    ({'steps_before_first_mistake': 1000}, 'steps_before_first_mistake'),
    ({'steps_before_first_mistake': 1.5}, 'steps_before_first_mistake'),
    ({'steps_before_first_mistake': KeyError}, 'steps_before_first_mistake'),
    ({'status': 5}, 'status'),
    ({'status': KeyError}, 'status'),
])
def test_load_checks_numbers_and_required_keys(tmp_path, changes, match):
    data = copy_fixtures(tmp_path)
    edit_run(data, 0, **changes)
    with pytest.raises(ValueError, match=match):
        load(data)


def edit_run(data, index, **changes):
    file = sorted((data / 'runs').glob('*.json'))[index]
    run_data = json.loads(file.read_text())
    for key, value in changes.items():
        if value is KeyError:
            run_data.pop(key, None)
        else:
            run_data[key] = value
    file.write_text(json.dumps(run_data))


@pytest.mark.parametrize('changes, match', [
    ({'pieces_total': 25}, 'pieces_total'),
    ({'steps_total': 99}, 'steps_total'),
    ({'fully_right': {'4': 27, '8': 26, '20': 26}}, 'fully_right'),
    ({'fully_right': {'4': -1, '8': 26, '20': 26}}, 'fully_right'),
    ({'place_any_colour': {'4': 1.5, '8': 26, '20': 26}}, 'place_any_colour'),
    ({'run_date': '20 Jan 2027'}, 'run_date'),
    ({'run_date': '2027-02-30'}, 'run_date'),
    ({'model_name': ''}, 'model_name'),
    ({'model_name': 5}, 'model_name'),
    ({'run_id': KeyError}, 'run_id'),
    ({'price_basis': 'cheap'}, 'price_basis'),
])
def test_load_checks_run_data(tmp_path, changes, match):
    data = copy_fixtures(tmp_path)
    edit_run(data, 0, **changes)
    with pytest.raises(ValueError, match=match):
        load(data)


@pytest.mark.parametrize('field', ['pieces', 'steps'])
def test_load_requires_positive_integer_build_counts(tmp_path, field):
    data = copy_fixtures(tmp_path)
    builds = json.loads((data / 'builds.json').read_text())
    builds['builds'][0][field] = 1.5
    (data / 'builds.json').write_text(json.dumps(builds))
    with pytest.raises(ValueError, match=field):
        load(data)


def test_load_requires_positive_part_counts(tmp_path):
    data = copy_fixtures(tmp_path)
    builds = json.loads((data / 'builds.json').read_text())
    build = next((b for b in builds['builds'] if b.get('parts')), None)
    if build is None:
        pytest.skip('the fixture has no parts')
    build['parts'][0]['count'] = 0
    (data / 'builds.json').write_text(json.dumps(builds))
    with pytest.raises(ValueError, match='part count'):
        load(data)


class Markup(int):
    def __new__(cls, value, text):
        obj = super().__new__(cls, value)
        obj.text = text
        return obj

    def __str__(self):
        return self.text


def test_pieces_steps_and_count_are_escaped():
    build = {**SYNTH[0], 'pieces': Markup(10, '<b>1</b>'), 'steps': Markup(2, '<i>2</i>'),
             'parts': [{'name': 'P', 'colour': 'C', 'count': Markup(3, '<u>3</u>'), 'picture': 'p.webp'}]}
    text = build_test_site.body_html([build], [run('M', 'b', 'free')], False, '../')
    assert '<b>1</b>' not in text and '<i>2</i>' not in text and '<u>3</u>' not in text
    assert '&lt;u&gt;3&lt;/u&gt; ×' in text


def test_batch_texts_all_some_and_none():
    batch = {**run('M', 'b', 'usd', 0.2), 'price_basis': 'batch'}
    text = page(batch, {**batch, 'model_name': 'N'})
    note = "Cost per run at batch prices: all runs went through Anthropic's batch processing, which charges half the list price. A live call costs about twice as much."
    assert note in text
    assert 'All runs used batch processing. It lowers the cost, not the score: same model, same request, same effort.' in text
    some = page(batch, run('N', 'b', 'usd', 0.2))
    assert 'Cost per run at batch prices: some runs went through' in some
    assert 'Some runs used batch processing.' in some
    none = page(run('M', 'b', 'usd', 0.2), {**run('N', 'b', 'usd', 0.2), 'price_basis': 'live'})
    assert 'batch prices' not in none and 'used batch processing' not in none


def test_the_fair_list_names_the_best_run():
    text = page(run('M', 'b', 'usd', 0.2))
    assert "The best of 1 runs of each build counts. Each AI model's page shows every run." in text
    assert 'spread' not in text and 'bt-range' not in text and 'Lowest to highest run' not in text
    assert "The best run of each AI model counts, build by build, every build counting the same." in text


def test_the_fixture_has_batch_and_a_failed_run():
    builds, runs = load(FIXTURES)
    text = build_test_site.body_html(builds, runs, True, '../')
    assert 'Some runs used batch processing.' in text
    assert 'Model Failed' not in text and 'was repeated' not in text


def built(tmp_path):
    build_test(tmp_path, FIXTURES)
    return tmp_path / 'build-test'


def fixture_rows():
    builds, runs = load(FIXTURES)
    return builds, runs, rank(standings(builds, runs))


def test_a_model_page_for_every_model_with_a_matching_headline(tmp_path):
    target = built(tmp_path)
    builds, runs, ranked = fixture_rows()
    main = (target / 'index.html').read_text()
    for row_ in ranked:
        text = (target / row_['slug'] / 'index.html').read_text()
        percent = f'{row_["best"] * 100:.0f}%'
        assert f'{row_["model"]} put {percent} of the pieces fully right{build_test_site.average_text(builds)}</h1>' in text
        assert f'<td class="mono bt-main">{percent}</td>' in main
        assert f'href="../{row_["slug"]}/"' not in main and f'href="../build-test/{row_["slug"]}/"' in main
        assert f'Home</a> / <a href="../../build-test/">AI Build-Off</a> / {row_["model"]}' in text
        assert 'Sample data' in text and 'Turn in 3D' not in text
        assert f'of {len(ranked)} AI models.' in text
        for b in builds:
            assert f'<h2>{b["name"]}: ' in text and 'pieces fully right</h2>' in text


def test_model_pages_link_to_their_neighbours(tmp_path):
    target = built(tmp_path)
    _, _, ranked = fixture_rows()
    middle = (target / ranked[2]['slug'] / 'index.html').read_text()
    assert f'href="../{ranked[1]["slug"]}/"' in middle and f'href="../{ranked[3]["slug"]}/"' in middle
    assert f'All {len(ranked)} results' in middle and 'href="../#results"' in middle
    first = (target / ranked[0]['slug'] / 'index.html').read_text()
    assert 'Previous:' not in first and 'Next:' in first
    assert 'Next:' not in (target / ranked[-1]['slug'] / 'index.html').read_text()
    assert 'class="bt-me"' in middle


def test_the_cell_strip_counts_and_label():
    strip = build_test_site.cell_strip('FFCXXF')
    assert strip.count('<i class="f">') == 3 and strip.count('<i class="c">') == 1 and strip.count('<i class="x">') == 2
    assert 'aria-label="3 fully right, 1 wrong colour, 2 wrong place or left out"' in strip


def test_a_model_page_shows_the_cell_strip_of_a_run(tmp_path):
    target = built(tmp_path)
    text = (target / 'model-alpha' / 'index.html').read_text()
    assert 'aria-label="24 fully right, 2 wrong colour, 0 wrong place or left out"' in text
    assert 'One cell per piece, in building order.' in text


def test_the_gallery_has_a_row_per_model_and_a_view_per_run(tmp_path):
    text = (built(tmp_path) / 'all' / 'index.html').read_text()
    builds, runs, ranked = fixture_rows()
    n_runs = max(len(build_test_site.runs_of(runs, r['model'], b['build_id'])) for r in ranked for b in builds)
    assert text.count('class="bt-gview"') == n_runs
    assert text.count('class="bt-grow bt-mrow"') == n_runs * len(ranked)
    assert f'id="run-{n_runs}"' in text and f'id="run-{n_runs + 1}"' not in text
    assert 'Every build by every AI model</h1>' in text and 'href="#run-1">Run 1</a>' in text
    assert f'<span class="mono">{len(ranked)}</span> AI models' in text and 'The instructions' in text
    assert 'href="all/"' in (built(tmp_path) / 'index.html').read_text()


def synth_runs(count):
    return [{**run(f'M{i}', 'b', 'free'), 'fully_right': {'4': i, '8': i, '20': i}, 'picture': f'm{i}.webp'} for i in range(count)]


def rows_part(text):
    """The picture rows and their notes: from the rows to the button row."""
    start = text.index('<div class="bt-rows">')
    return text[start:text.index('<div class="btns">', start)]


def test_the_picture_rows_show_every_model():
    many = build_test_site.body_html(SYNTH, synth_runs(9), False, '../')
    assert many.count('class="bt-fig bt-ai"') == 9
    assert re.findall(r'<a href="(m\d)/">', rows_part(many)) == [f'm{i}' for i in range(8, -1, -1)]
    assert 'Here is what' not in many
    assert 'The best run of each AI model. The number is the count of pieces that are fully right.' in many
    plain = build_test_site.body_html(SYNTH, [{k: v for k, v in r.items() if k != 'picture'} for r in synth_runs(2)], False, '../')
    assert plain.count('class="card bt-plain bt-ai"') == 2 and re.findall(r'<a href="(m\d)/">', rows_part(plain)) == ['m1', 'm0']


def test_on_a_phone_each_picture_row_is_one_strip():
    css = (ROOT / 'scripts' / 'site' / 'marketing.css').read_text()
    rule = re.search(r'@media \(max-width:640px\)\{\s*\.bt-row\{([^}]*)\}', css)[1]
    assert 'grid-auto-flow:column' in rule and 'overflow-x:auto' in rule


def test_the_picture_rows_show_the_best_run():
    low = {**count_run('M', 'b', 1, 3), 'picture': 'low.webp'}
    high = {**count_run('M', 'b', 2, 8), 'picture': 'high.webp'}
    text = page(low, high)
    assert 'src="img/high.webp"' in text and 'src="img/low.webp"' not in text
    assert '<span class="mono">8 of 10</span>' in text and '<span class="mono">3 of 10</span>' not in text
    tie = page({**low, 'fully_right': {'4': 8, '8': 8, '20': 8}}, high)
    assert 'src="img/low.webp"' in tie and 'src="img/high.webp"' not in tie     # the lower run number wins a tie


def test_the_picture_rows_hold_both_groups_in_one_rank_order():
    main = [count_run(name, 'b', k, f) for name, best in (('A', 9), ('B', 7), ('C', 5), ('D', 3)) for k, f in ((1, best), (2, 1))]
    single = [count_run(name, 'b', 1, f) for name, f in (('S', 8), ('T', 6), ('U', 4), ('V', 2))]
    assert build_test_site.single_models(SYNTH, main + single) == {'S', 'T', 'U', 'V'}
    rows = rows_part(page(*main, *single))
    assert re.findall(r'<a href="([a-z])/">', rows) == ['a', 's', 'b', 't', 'c', 'u', 'd', 'v']


def test_the_gallery_says_best_of_n_runs():
    text = build_test_site.gallery_body(SYNTH, [count_run('M', 'b', 1, 3), count_run('M', 'b', 2, 8)], False, '../../')
    assert 'Rank 1, fully right, best of 2 runs' in text


def test_the_scored_caption_needs_scored_run_id(tmp_path):
    builds, runs = load(FIXTURES)
    scored = next(r for r in runs if r['run_id'] == builds[0]['scored_run_id'])
    text = (built(tmp_path) / 'index.html').read_text()
    caption = f'{scored["model_name"]}, run 1: {scored["fully_right"]["4"]} of {builds[0]["pieces"]} fully right.'
    assert caption in text
    assert 'bt-scored' not in page(run('M', 'b', 'free'))


@pytest.mark.parametrize('changes, match', [
    ({'cells': 'F' * 25}, 'cells'),
    ({'cells': 'F' * 25 + 'Z'}, 'cells'),
    ({'cells': 26}, 'cells'),
    ({'picture': '../evil.webp'}, 'picture name'),
    ({'picture': 5}, 'picture name'),
])
def test_load_checks_cells_and_picture(tmp_path, changes, match):
    data = copy_fixtures(tmp_path)
    edit_run(data, 0, **changes)
    with pytest.raises(ValueError, match=match):
        load(data)


@pytest.mark.parametrize('scored', ['no-such-run', 'model-alpha-car-2-1', 5])
def test_load_checks_scored_run_id(tmp_path, scored):
    data = copy_fixtures(tmp_path)
    builds = json.loads((data / 'builds.json').read_text())
    builds['builds'][0]['scored_run_id'] = scored
    (data / 'builds.json').write_text(json.dumps(builds))
    with pytest.raises(ValueError, match='scored_run_id'):
        load(data)


LONG = {**SYNTH[0], 'steps': 5}


def model_page(builds, *runs, model='M'):
    return build_test_site.model_body(builds, list(runs), False, '../../', model)


def test_the_first_mistake_text_comes_from_steps_before():
    text = model_page([LONG], {**run('M', 'b', 'free'), 'steps_before_first_mistake': 3, 'run_id': 'M-b-1'})
    assert 'First mistake in step 4' in text
    done = model_page([LONG], {**run('M', 'b', 'free'), 'steps_before_first_mistake': 5, 'run_id': 'M-b-1'})
    assert 'No mistake' in done and 'First mistake in step' not in done


def test_first_mistake_step_must_match_steps_before():
    builds = {'b': LONG}
    good = {**run('M', 'b', 'free'), 'steps_before_first_mistake': 3}
    build_test_site.check_run({**good, 'first_mistake_step': 4}, 'f.json', builds)
    build_test_site.check_run({**good, 'steps_before_first_mistake': 5, 'first_mistake_step': None}, 'f.json', builds)
    with pytest.raises(ValueError, match='first_mistake_step'):
        build_test_site.check_run({**good, 'first_mistake_step': 5}, 'f.json', builds)
    with pytest.raises(ValueError, match='first_mistake_step'):
        build_test_site.check_run({**good, 'steps_before_first_mistake': 5, 'first_mistake_step': 6}, 'f.json', builds)
    with pytest.raises(ValueError, match='first_mistake_step'):
        build_test_site.check_run({**good, 'first_mistake_step': None}, 'f.json', builds)


def test_cells_must_match_the_counts_of_an_ok_run():
    builds = {'b': LONG}
    ok = run('M', 'b', 'free')     # 5 fully right, 6 in the right place
    build_test_site.check_run({**ok, 'cells': 'FFFFFCXXXX'}, 'f.json', builds)
    with pytest.raises(ValueError, match='cells'):
        build_test_site.check_run({**ok, 'cells': 'FFFFFFXXXX'}, 'f.json', builds)
    with pytest.raises(ValueError, match='cells'):
        build_test_site.check_run({**ok, 'cells': 'FFFFFCCXXX'}, 'f.json', builds)


def test_a_model_page_has_no_no_valid_answer_card_and_a_cell_strip_per_run():
    ok = {**run('M', 'b', 'free'), 'cells': 'FFFFFCXXXX', 'run_id': 'M-b-1'}
    text = model_page(SYNTH, ok)
    assert 'bt-cells' in text and 'No valid answer' not in text
    assert 'Best runs of 1 scored runs: 1 builds, 1 run each' in text
    assert 'Lowest run 50%, highest run 50%' in text
    assert text.count('Each figure is from the best run of each build.') == 2
    assert 'bt-cells' in build_test_site.gallery_body(SYNTH, [ok], False, '../../')


def test_runs_are_ordered_by_the_trailing_number_of_run_id():
    runs = [{**run('M', 'b', 'free'), 'run_id': f'M-b-{n}'} for n in (10, 2)]
    assert [r['run_id'] for r in build_test_site.runs_of(runs, 'M', 'b')] == ['M-b-2', 'M-b-10']


def test_the_scored_caption_needs_a_scored_picture_and_a_run_of_the_build():
    scored_build = {**SYNTH[0], 'pictures': {'model': 'm.webp', 'scored': 's.webp'}, 'scored_run_id': 'M-b-1'}
    runs = [{**run('M', 'b', 'free'), 'run_id': 'M-b-1'}]
    assert 'bt-scored' in build_test_site.body_html([scored_build], runs, False, '../')
    no_picture = {**scored_build, 'pictures': {'model': 'm.webp'}}
    assert 'bt-scored' not in build_test_site.body_html([no_picture], runs, False, '../')
    two_builds = [scored_build, {**SYNTH[0], 'build_id': 'c', 'name': 'Boat'}]
    elsewhere = [{**run('M', 'b', 'free'), 'run_id': 'M-b-2'}, {**run('M', 'c', 'free'), 'run_id': 'M-b-1'}]
    assert 'bt-scored' not in build_test_site.body_html(two_builds, elsewhere, False, '../')


def test_load_ignores_scored_run_id_without_a_scored_picture(tmp_path):
    data = copy_fixtures(tmp_path)
    builds = json.loads((data / 'builds.json').read_text())
    builds['builds'][0]['pictures'] = {k: v for k, v in (builds['builds'][0]['pictures'] or {}).items() if k != 'scored'}
    builds['builds'][0]['scored_run_id'] = 'no-such-run'
    (data / 'builds.json').write_text(json.dumps(builds))
    load(data)


def test_a_tied_model_shows_the_tie_mark_on_all_three_stat_cards():
    a, b = run('A', 'b', 'free'), run('B', 'b', 'free')
    text = model_page(SYNTH, {**a, 'run_id': 'A-b-1'}, {**b, 'run_id': 'B-b-1'}, model='A')
    assert text.count('Rank =1 of 2') == 3
    assert 'Joint 1st of 2 AI models' in text


def test_model_body_skips_a_build_without_runs_of_the_model():
    other = {**SYNTH[0], 'build_id': 'c', 'name': 'Boat'}
    text = model_page([SYNTH[0], other], {**run('M', 'b', 'free'), 'run_id': 'M-b-1'})
    assert 'id="b"' in text and 'id="c"' not in text
    assert 'Boat: ' not in text


def test_every_new_page_has_resolving_links_and_alt_text(tmp_path):
    target = built(tmp_path)
    pages = sorted(target.glob('*/index.html'))
    _, _, ranked = fixture_rows()
    assert len(pages) == len(ranked) + 1
    for file in pages:
        for tag, attrs in Images(file.read_text()).tags:
            if tag == 'img' and 'img/' in attrs.get('src', ''):
                assert ':' in attrs['alt'], attrs
                assert (file.parent / attrs['src']).is_file(), attrs
            href = attrs.get('href', '') if tag == 'a' else ''
            if href and not href.startswith(('http', '#', 'mailto:')):
                destination = (file.parent / href.partition('#')[0]).resolve()
                if destination.is_relative_to(target.resolve()):
                    assert (destination / 'index.html' if destination.is_dir() else destination).exists(), (file, href)


def test_the_sitemap_lists_the_model_pages_and_the_gallery(tmp_path):
    built(tmp_path)
    urls = build_site.site_urls(tmp_path)
    assert 'build-test/all/' in urls and 'build-test/model-alpha/' in urls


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


PNG_1X1 = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==')


def test_share_page_of_a_model_has_the_headline_rank_and_both_captions(tmp_path):
    from scripts import build_test_share
    builds, runs, ranked = fixture_rows()
    build_test_share.write_pages(FIXTURES, tmp_path)
    top = ranked[0]
    text = (tmp_path / f'share-{top["slug"]}.html').read_text()
    assert f'{top["model"]} put {top["best"] * 100:.0f}% of the pieces fully right{build_test_site.average_text(builds)}' in text
    position = ('Joint ' if top['tied'] else '') + build_test_site.ordinal(top['rank'])
    assert f'{position} of {len(ranked)} AI models. Best of ' in text and ' runs, ' in text
    first = builds[0]
    assert f'{first["name"]}, files by {first["designer"]}, Back of the Box Builds' in text
    best = build_test_site.best_run(runs, top['model'], first['build_id'])
    assert f'Best run: {build_test_site.run_count(best)} of {first["pieces"]}' in text
    assert 'The instructions' in text and 'Its build' in text and 'Sample data' in text and 'Parts: LDraw.org' in text


def write_share(data, names, digest=None, content=PNG_1X1):
    """Share pictures and img/share.json in a COPY of the fixtures (never in tests/fixtures)."""
    assert FIXTURES not in Path(data).parents and Path(data) != FIXTURES
    for name in names:
        (data / 'img' / name).write_bytes(content)
    (data / 'img' / 'share.json').write_text(json.dumps({'data': digest or build_test_site.data_digest(data), 'pictures': list(names)}))


def og_images(file):
    return re.findall(r'<meta property="og:image" content="([^"]*)"', file.read_text())


def test_og_image_of_a_model_is_set_exactly_when_the_png_exists(tmp_path):
    _, _, ranked = fixture_rows()
    plain = tmp_path / 'plain'
    build_test(plain, FIXTURES)
    assert 'share-' not in (plain / 'build-test' / ranked[0]['slug'] / 'index.html').read_text()
    data = copy_fixtures(tmp_path)
    write_share(data, [f'share-{ranked[0]["slug"]}.png'])
    out = tmp_path / 'out'
    build_test(out, data)
    target = out / 'build-test'
    assert f'build-test/img/share-{ranked[0]["slug"]}.png' in (target / ranked[0]['slug'] / 'index.html').read_text()
    assert 'share-' not in (target / ranked[1]['slug'] / 'index.html').read_text()
    assert (target / 'img' / f'share-{ranked[0]["slug"]}.png').is_file()


@pytest.mark.parametrize('share', ['none', 'current', 'stale'])
def test_the_main_page_and_the_gallery_always_have_the_fixed_share_picture(tmp_path, share):
    data = copy_fixtures(tmp_path)
    if share != 'none':
        write_share(data, ['share-model-alpha.png', 'share-build-test.png'], digest='0' * 64 if share == 'stale' else None)
    out = tmp_path / 'out'
    build_test(out, data)
    target = out / 'build-test'
    address = f'{build_site.origin()}{build_site.site_base()}build-test/build-off/share-ai-build-off.jpg'
    for file in (target / 'index.html', target / 'all' / 'index.html'):
        assert og_images(file) == [address]
        assert 'share-build-test' not in file.read_text()
    assert (target / 'build-off' / 'share-ai-build-off.jpg').read_bytes() == (build_test_site.BUILD_OFF_DIR / build_off_site.SHARE).read_bytes()


def test_an_old_share_json_with_the_main_picture_still_gives_the_models_theirs(tmp_path):
    _, _, ranked = fixture_rows()
    data = copy_fixtures(tmp_path)
    names = [f'share-{r["slug"]}.png' for r in ranked]
    write_share(data, [*names, 'share-build-test.png'])
    out = tmp_path / 'out'
    build_test(out, data)
    target = out / 'build-test'
    for r, name in zip(ranked, names):
        assert og_images(target / r['slug'] / 'index.html') == [f'{build_site.origin()}{build_site.site_base()}build-test/img/{name}']
    assert {p.name for p in (target / 'img').glob('share-*')} == set(names)


def test_the_share_cli_without_chrome_writes_only_html(tmp_path):
    from scripts import build_test_share
    data = copy_fixtures(tmp_path)
    out = tmp_path / 'share'
    build_test_share.main([str(data), str(out)])
    assert {p.suffix for p in out.iterdir()} == {'.html', '.woff2', '.png'}   # the pages, and the fonts and lockup beside them
    assert {p.name for p in out.glob('*.html')} == {f'share-{r["slug"]}.html' for r in fixture_rows()[2]}
    assert not list((data / 'img').glob('share-*.png'))
    assert not (data / 'img' / 'share.json').exists()


def test_the_share_pages_refer_to_fonts_and_lockup_beside_them(tmp_path):
    from scripts import build_test_share
    out = tmp_path / 'share'
    build_test_share.write_pages(FIXTURES, out)
    text = (out / 'share-model-alpha.html').read_text()
    assert 'url("IBMPlexSans-Regular.woff2")' in text and 'src="lockup-horizontal-light.png"' in text
    assert 'file://' not in text.split('<div class="right">')[0]
    for name in build_test_share.FONT_FILES + (build_test_share.LOCKUP_NAME,):
        assert (out / name).is_file()


def fake_chrome(tmp_path, name, writes):
    script = tmp_path / name
    body = ('import sys\nfor arg in sys.argv:\n    if arg.startswith("--screenshot="):\n'
            + (f'        open(arg.split("=", 1)[1], "wb").write({writes!r})\n' if writes is not None else '        pass\n')
            + 'sys.stderr.write("fake chrome says no")\nsys.exit(0 if ' + repr(writes is not None) + ' else 3)\n')
    script.write_text(f'#!{sys.executable}\n{body}')
    script.chmod(0o755)
    return str(script)


def test_render_writes_pictures_and_share_json_with_a_fake_chrome(tmp_path):
    from scripts import build_test_share
    data = copy_fixtures(tmp_path)
    written = build_test_share.write_pages(data, tmp_path / 'share')
    build_test_share.render(fake_chrome(tmp_path, 'chrome-ok', PNG_1X1), written, data)
    names = [png for _, png in written]
    for name in names:
        assert (data / 'img' / name).read_bytes() == PNG_1X1
    info = json.loads((data / 'img' / 'share.json').read_text())
    assert info == {'data': build_test_site.data_digest(data), 'pictures': names}
    out = tmp_path / 'out'
    build_test(out, data)
    assert 'build-test/img/share-model-alpha.png' in (out / 'build-test' / 'model-alpha' / 'index.html').read_text()


def test_the_share_script_leaves_the_old_main_picture_alone(tmp_path):
    from scripts import build_test_share
    data, out = copy_fixtures(tmp_path), tmp_path / 'share'
    chrome = fake_chrome(tmp_path, 'chrome-ok', PNG_1X1)
    names = {f'share-{r["slug"]}.png' for r in fixture_rows()[2]}
    build_test_share.render(chrome, build_test_share.write_pages(data, out), data)
    assert not list(out.glob('share-build-test*'))
    assert {p.name for p in (data / 'img').glob('share-*')} == names
    old = data / 'img' / 'share-build-test.png'
    old.write_bytes(b'the old picture')
    build_test_share.render(chrome, build_test_share.write_pages(data, out), data)
    assert old.read_bytes() == b'the old picture' and not list(out.glob('share-build-test*'))
    assert set(json.loads((data / 'img' / 'share.json').read_text())['pictures']) == names


def test_render_failure_raises_and_leaves_img_unchanged(tmp_path):
    from scripts import build_test_share
    data = copy_fixtures(tmp_path)
    written = build_test_share.write_pages(data, tmp_path / 'share')
    before = sorted(p.name for p in (data / 'img').iterdir())
    with pytest.raises(RuntimeError, match='fake chrome says no'):
        build_test_share.render(fake_chrome(tmp_path, 'chrome-none', None), written, data)
    assert sorted(p.name for p in (data / 'img').iterdir()) == before
    with pytest.raises(RuntimeError):     # exit 0 but not a PNG
        build_test_share.render(fake_chrome(tmp_path, 'chrome-junk', b'not a png'), written, data)
    assert sorted(p.name for p in (data / 'img').iterdir()) == before


def test_the_digest_covers_builds_and_every_run_in_name_order(tmp_path):
    data = copy_fixtures(tmp_path)
    first = build_test_site.data_digest(data)
    assert first == build_test_site.data_digest(FIXTURES)
    edit_run(data, 0, run_date='2026-02-02')
    assert build_test_site.data_digest(data) != first


def test_a_mismatching_digest_gives_no_og_image_and_copies_no_share_pictures(tmp_path):
    data = copy_fixtures(tmp_path)
    write_share(data, ['share-model-alpha.png'], digest='0' * 64)
    out = tmp_path / 'out'
    build_test(out, data)
    assert 'share-' not in (out / 'build-test' / 'model-alpha' / 'index.html').read_text()
    assert not list((out / 'build-test' / 'img').glob('share-*'))


def test_a_share_picture_that_is_not_a_png_gives_no_og_image(tmp_path):
    data = copy_fixtures(tmp_path)
    write_share(data, ['share-model-alpha.png'], content=b'GIF89a not a png')
    out = tmp_path / 'out'
    build_test(out, data)
    assert 'share-' not in (out / 'build-test' / 'model-alpha' / 'index.html').read_text()
    assert not list((out / 'build-test' / 'img').glob('share-*'))


@pytest.mark.parametrize('name', ['Build Test', 'Build Off', 'Logos'])
def test_the_model_slug_build_test_is_reserved(tmp_path, name):
    data = copy_fixtures(tmp_path)
    edit_run(data, 0, model_name=name)
    with pytest.raises(ValueError, match='reserved slug'):
        load(data)


@pytest.mark.parametrize('name', ['share-x.webp', 'Share-X.webp', 'share.json'])
def test_load_refuses_data_pictures_named_share(tmp_path, name):
    data = copy_fixtures(tmp_path)
    builds = json.loads((data / 'builds.json').read_text())
    old = builds['builds'][0]['picture']
    (data / 'img' / name).write_bytes((data / 'img' / old).read_bytes())
    builds['builds'][0]['picture'] = name
    (data / 'builds.json').write_text(json.dumps(builds))
    with pytest.raises(ValueError, match='reserved for the share pictures'):
        load(data)


@pytest.mark.parametrize('bad', ['Two\nLines', 'Tab\there', 'Nul\x00', 'Del\x7f'])
def test_load_refuses_control_characters_in_names(tmp_path, bad):
    data = copy_fixtures(tmp_path / 'model')
    edit_run(data, 0, model_name=bad)
    with pytest.raises(ValueError, match='control characters'):
        load(data)
    data = copy_fixtures(tmp_path / 'build')
    builds = json.loads((data / 'builds.json').read_text())
    builds['builds'][0]['name'] = bad
    (data / 'builds.json').write_text(json.dumps(builds))
    with pytest.raises(ValueError, match='control characters'):
        load(data)


# ---------------------------------------------------------------- list basis, provider names, logos, the single-run group

def test_price_basis_list_is_accepted_and_is_not_batch(tmp_path):
    data = copy_fixtures(tmp_path)
    for file in (data / 'runs').glob('*.json'):
        run_data = json.loads(file.read_text())
        run_data['price_basis'] = 'list'
        file.write_text(json.dumps(run_data))
    builds, runs = load(data)
    assert build_test_site.batch_state(runs) is None
    assert 'batch prices' not in build_test_site.body_html(builds, runs, False, '../')
    mixed = [{**r, 'price_basis': 'batch'} if i == 0 else r for i, r in enumerate(runs)]
    assert build_test_site.batch_state(mixed) == 'some'
    run_data = json.loads(next((data / 'runs').glob('*.json')).read_text())
    run_data['price_basis'] = 'cheap'
    next((data / 'runs').glob('*.json')).write_text(json.dumps(run_data))
    with pytest.raises(ValueError, match='"batch", "live" or "list"'):
        load(data)


def test_provider_display_names():
    names = {'anthropic': 'Anthropic', 'openai': 'OpenAI', 'google': 'Google', 'deepseek': 'DeepSeek', 'moonshotai': 'Moonshot AI',
             'qwen': 'Qwen', 'meta': 'Meta', 'minimax': 'MiniMax', 'nvidia': 'NVIDIA', 'tencent': 'Tencent', 'z-ai': 'Z.ai',
             'mistralai': 'Mistral AI', 'xiaomi': 'Xiaomi', 'x-ai': 'xAI'}
    for key, shown in names.items():
        assert build_test_site.provider_name(key) == shown
    assert build_test_site.provider_name('Anthropic') == 'Anthropic'
    assert build_test_site.provider_name('Nobody Inc') == 'Nobody Inc'
    two = {**SYNTH[0], 'build_id': 'b'}
    text = build_test_site.body_html([two], [{**run('M', 'b', 'free'), 'provider': 'moonshotai'}], False, '../')
    assert '<span class="bt-prov">Moonshot AI</span>' in text and '>moonshotai<' not in text


def test_the_new_logos_are_mapped_and_not_mono():
    for provider, stem in (('minimax', 'minimax'), ('nvidia', 'nvidia'), ('tencent', 'tencent'), ('mistralai', 'mistral')):
        assert build_test_site.provider_logo(provider) == stem
        assert (build_test_site.LOGO_DIR / f'{stem}.svg').is_file()
    for stem in ('minimax', 'nvidia', 'tencent'):
        assert stem not in build_test_site.MONO_LOGOS
        assert 'mono' not in build_test_site.logo(stem, '')
    for provider in ('z-ai', 'x-ai', 'xiaomi'):
        assert build_test_site.provider_logo(provider) is None


TWO_BUILDS = SYNTH + [{**SYNTH[0], 'build_id': 'c', 'name': 'Boat'}]


def grouped_runs():
    """Main: A (best 9, two runs on b) and B (6, two runs on c); single: S (best 9) and T (3), one run on each build."""
    both = lambda name, fully, extra=(): [count_run(name, b, 1, fully) for b in ('b', 'c')] + list(extra)
    return [*both('A', 9, [count_run('A', 'b', 2, 4)]), *both('B', 6, [count_run('B', 'c', 2, 2)]), *both('S', 9), *both('T', 3)]


def test_single_run_models_are_grouped_and_ranked_on_their_own():
    runs = grouped_runs()
    assert build_test_site.single_models(TWO_BUILDS, runs) == {'S', 'T'}
    main, single = build_test_site.grouped_rank(TWO_BUILDS, runs)
    assert [(r['model'], r['label']) for r in main] == [('A', '1'), ('B', '2')]
    assert [(r['model'], r['label']) for r in single] == [('S', '1'), ('T', '2')]   # the rank starts again at 1
    text = build_test_site.body_html(TWO_BUILDS, runs, False, '../')
    group = '<tbody class="bt-single"><tr class="bt-group"><th scope="rowgroup" colspan="8">One run of each build</th></tr>'
    assert text.count(group) == 3     # All builds and each build tab
    table_text = text[text.index('id="all"'):text.index('<div class="bt-rows">')]     # the picture rows also link the models
    assert (table_text.index('>A</a>') < table_text.index('>B</a>') < table_text.index(group) < table_text.index('>S</a>')
            < table_text.index('>T</a>'))
    assert text.count('<tbody>') == 3
    note = 'One run of each build: these AI models ran once per build, so they had fewer chances. They are ranked on their own.'
    assert text.count(note) == 1
    assert '>1 to 2</span> runs of each build' in text    # the counts come from the main group
    assert '<span class="mono">4</span> AI models' in text


def test_without_single_run_models_there_is_no_group_row_and_no_note():
    runs = [*[count_run(n, 'b', k, 5 + k) for n in 'AB' for k in (1, 2)]]
    text = page(*runs)
    assert 'bt-single' not in text and 'bt-group' not in text and 'One run of each build' not in text
    alone = page(count_run('S', 'b', 1, 5), count_run('T', 'b', 1, 4))     # every model single-run: one group, no group row
    assert 'bt-single' not in alone and 'One run of each build' not in alone and '1 runs of each build' in alone


def write_data(tmp_path, runs):
    """A data folder (two builds, TWO_BUILDS) with the given runs; returns its path."""
    data = tmp_path / 'data'
    (data / 'runs').mkdir(parents=True)
    (data / 'img').mkdir()
    builds = [{**b, 'licence': build_test_site.LICENCE, 'picture': f'{b["build_id"]}.webp', 'pictures': None, 'parts': None,
               'steps': 2} for b in TWO_BUILDS]
    (data / 'builds.json').write_text(json.dumps({'schema': 1, 'builds': builds}))
    for b in builds:
        (data / 'img' / b['picture']).write_bytes(b'x')
    for r in runs:
        r = {**r, 'schema': 1, 'cells': None, 'steps_total': 2}
        (data / 'runs' / f'{r["run_id"]}.json').write_text(json.dumps(r))
    return data


def test_the_headline_compares_all_shown_models_over_both_groups(tmp_path):
    # main: A (best 5 of 10) and B (best 4); single: S (best 8, beats the main group) and T (best 1, the last of all)
    runs = [count_run('A', b, k, f) for b in ('b', 'c') for k, f in ((1, 5), (2, 3))]
    runs += [count_run('B', b, k, f) for b in ('b', 'c') for k, f in ((1, 4), (2, 2))]
    runs += [count_run('S', b, 1, 8) for b in ('b', 'c')] + [count_run('T', b, 1, 1) for b in ('b', 'c')]
    text = build_test_site.body_html(TWO_BUILDS, runs, False, '../')
    assert ('4 AI models got the building instructions of the same two LEGO models. '
            'The best one gets 80% of the pieces right on average, the last one 10%.</p>') in text
    assert f'<p class="a-credit">Best runs of S: 8 of 10 pieces on {TWO_BUILDS[0]["name"]} and 8 of 10 on {TWO_BUILDS[1]["name"]}. {build_test_site.SEEN_NOTE}</p>' in text
    data = write_data(tmp_path, runs)
    assert f'Best: S with 80% on average over the two builds. {build_test_site.SEEN_NOTE} ' in build_test_site.llms_section(data)
    assert '4 AI models built' in build_test_site.llms_section(data) and '1 to 2 runs of each build' in build_test_site.llms_section(data)
    tied = [count_run('A', b, k, f) for b in ('b', 'c') for k, f in ((1, 8), (2, 3))] + [count_run('S', b, 1, 8) for b in ('b', 'c')]
    assert 'Joint best: A and S with 80% and 80%' in build_test_site.llms_section(write_data(tmp_path / 'tie', tied))


def test_the_tie_note_looks_in_both_groups():
    runs = [count_run(n, b, k, f) for n, f in (('A', 9), ('B', 5)) for b in ('b', 'c') for k in (1, 2)]
    runs += [count_run(n, b, 1, 7) for n in ('S', 'T') for b in ('b', 'c')]
    text = build_test_site.body_html(TWO_BUILDS, runs, False, '../')
    assert 'Tied: the best runs are the same. The next rank is 3.' in text


def test_the_model_page_ranks_within_its_own_group(tmp_path):
    data = tmp_path / 'data'
    (data / 'runs').mkdir(parents=True)
    (data / 'img').mkdir()
    builds = [{**b, 'licence': build_test_site.LICENCE, 'picture': f'{b["build_id"]}.webp', 'pictures': None, 'parts': None,
               'steps': 2} for b in TWO_BUILDS]
    (data / 'builds.json').write_text(json.dumps({'schema': 1, 'builds': builds}))
    for b in builds:
        (data / 'img' / b['picture']).write_bytes(b'x')
    for r in grouped_runs():
        r = {**r, 'schema': 1, 'cells': None, 'steps_total': 2}
        (data / 'runs' / f'{r["run_id"]}.json').write_text(json.dumps(r))
    out = tmp_path / 'out'
    build_test(out, data)
    target = out / 'build-test'
    single = (target / 's' / 'index.html').read_text()
    assert 'of 2 among the AI models with one run of each build' in single
    assert 'Rank 1 of 2 among the AI models with one run of each build' in single
    assert 'class="bt-me"' in single and 'One run of each build</th>' in single and '>B</a>' not in single
    assert '>T</a>' in single      # the excerpt shows the model's own group, ranked
    main = (target / 'b' / 'index.html').read_text()
    assert 'Rank 2 of 2' in main and 'among the AI models with one run' not in main and 'bt-single' not in main
    assert '2nd of 2 AI models.' in main
    llms = build_test_site.llms_section(data)
    assert '4 AI models built' in llms and '2 to 2' not in llms


# ---------------------------------------------------------------- list cost, not-shown line, grouped ranks in the gallery and share pictures

def listed(model, build, number, fully, usd, list_usd, basis='batch'):
    return count_run(model, build, number, fully, cost={'kind': 'usd', 'usd': usd}, cost_list_usd=list_usd, price_basis=basis)


LIST_NOTE = ("Cost per run at each AI model's normal price. Some runs went through batch processing, which costs about half; "
             "that changes the cost, not the score.")


def test_cost_list_usd_is_checked_and_replaces_the_cost(tmp_path):
    data = copy_fixtures(tmp_path)
    edit_run(data, 0, cost_list_usd=-1)
    with pytest.raises(ValueError, match='cost_list_usd'):
        load(data)
    edit_run(data, 0, cost_list_usd='1')
    with pytest.raises(ValueError, match='cost_list_usd'):
        load(data)
    edit_run(data, 0, cost_list_usd=0.5)
    for file in sorted((data / 'runs').glob('*.json')):     # one price basis: every usd run needs the list cost
        run_data = json.loads(file.read_text())
        if (run_data.get('cost') or {}).get('kind') == 'usd':
            run_data['cost_list_usd'] = 0.5
            file.write_text(json.dumps(run_data))
    load(data)
    builds = [{'build_id': 'b', 'pieces': 10, 'random_baseline': 1}]
    row_ = standings(builds, [listed('M', 'b', 1, 5, 0.1, 0.2), listed('M', 'b', 2, 9, 0.2, 0.4)])[0]
    assert row_['cost'] == pytest.approx(0.4) and row_['cost_list']      # the best run's list cost
    no_field = standings(builds, [count_run('M', 'b', 1, 9, cost={'kind': 'usd', 'usd': 0.1}), listed('M', 'b', 2, 5, 0.3, 0.6)])[0]
    assert no_field['cost'] == pytest.approx(0.1) and not no_field['cost_list']
    missing = standings(builds, [count_run('M', 'b', 1, 9, cost={'kind': 'usd', 'usd': 0.1})])[0]
    assert missing['cost'] == pytest.approx(0.1) and not missing['cost_list']      # fallback to the current logic


def test_the_list_cost_note_replaces_the_batch_note_only_when_every_cost_is_a_list_cost():
    text = page(listed('M', 'b', 1, 5, 0.1, 0.2), listed('N', 'b', 1, 5, 0.1, 0.2, 'list'))
    assert LIST_NOTE in text and 'batch prices' not in text and '$0.20' in text
    old = page(listed('M', 'b', 1, 5, 0.1, 0.2), {**count_run('N', 'b', 1, 5, cost={'kind': 'usd', 'usd': 0.1}), 'price_basis': 'batch'})
    assert LIST_NOTE not in old and 'Cost per run at batch prices' in old
    none = page(listed('M', 'b', 1, 5, 0.1, 0.2, 'list'))
    assert LIST_NOTE not in none and 'batch prices' not in none     # no batch run, no note


def test_the_dropped_models_are_named_under_the_cost_chart(tmp_path):
    data = copy_fixtures(tmp_path)
    builds, runs, dropped = build_test_site.load_full(data)
    assert (builds, runs) == load(data) and dropped == []
    first = sorted((data / 'runs').glob('*.json'))
    for k, name in enumerate(('zeta', 'Alpha')):      # two models with a run on one build only
        run_data = json.loads(first[k].read_text())
        run_data.update(model_name=name, run_id=f'only-{name}')
        (data / 'runs' / f'only-{name}.json').write_text(json.dumps(run_data))
    _, _, dropped = build_test_site.load_full(data)
    assert dropped == ['Alpha', 'zeta']
    line = 'Also tried, not shown: Alpha and zeta. They gave a finished answer on only one of the two builds.'
    assert line in build_test_site.body_html(builds, runs, False, '../', dropped)
    assert 'Also tried' not in build_test_site.body_html(builds, runs, False, '../', [])
    three = builds + [{**builds[0], 'build_id': 'third'}]
    assert 'Also tried' not in build_test_site.body_html(three, runs, False, '../', dropped)     # wording approved for two builds only
    assert 'Also tried' not in build_test_site.body_html(builds[:1], runs, False, '../', dropped)
    assert 'Also tried, not shown: zeta.' in build_test_site.body_html(builds, runs, False, '../', ['zeta'])


def test_the_gallery_ranks_by_group():
    text = build_test_site.gallery_body(TWO_BUILDS, grouped_runs(), False, '../../')
    assert 'Rank 1, fully right, best of 3 runs' in text and 'Rank 2, fully right, best of 3 runs' in text
    assert text.count('Rank 1 among the AI models with one run of each build, fully right, best of 2 runs') == 2     # once in each of the two run views
    assert text.count('Rank 2 among the AI models with one run of each build, fully right, best of 2 runs') == 2     # once in each of the two run views


def test_the_share_pages_rank_by_group(tmp_path):
    from scripts import build_test_share
    data = tmp_path / 'data'
    (data / 'runs').mkdir(parents=True)
    (data / 'img').mkdir()
    builds = [{**b, 'licence': build_test_site.LICENCE, 'picture': f'{b["build_id"]}.webp', 'pictures': None, 'parts': None,
               'steps': 2} for b in TWO_BUILDS]
    (data / 'builds.json').write_text(json.dumps({'schema': 1, 'builds': builds}))
    for b in builds:
        (data / 'img' / b['picture']).write_bytes(b'x')
    for r in grouped_runs():
        r = {**r, 'schema': 1, 'cells': None, 'steps_total': 2}
        (data / 'runs' / f'{r["run_id"]}.json').write_text(json.dumps(r))
    out = tmp_path / 'share'
    build_test_share.write_pages(data, out)
    assert '2nd of 2 AI models. Best of 3 runs' in (out / 'share-b.html').read_text()
    single = (out / 'share-s.html').read_text()
    assert '2 among the AI models with one run of each build.' in single and '1st of 2 among' in single
    assert build_test_site.SHARE_FORMAT == 'share-5: the score is an average over the builds'


def test_the_cost_kind_rules_come_before_the_list_cost():
    builds = [{'build_id': 'b', 'pieces': 10, 'random_baseline': 1}, {'build_id': 'c', 'pieces': 10, 'random_baseline': 1}]
    def cost(first, second):
        return standings(builds, [{**count_run('M', 'b', 1, 5, cost=first[0]), 'cost_list_usd': first[1]},
                                  {**count_run('M', 'c', 1, 5, cost=second[0]), 'cost_list_usd': second[1]}])[0]
    usd = {'kind': 'usd', 'usd': 0.1}
    assert cost((usd, 0.2), (usd, 0.4))['cost'] == pytest.approx(0.3)
    assert cost((usd, 0.2), (usd, 0.4))['cost_list']
    assert cost(({'kind': 'free'}, 0.2), ({'kind': 'free'}, 0.4))['cost'] == 'free'
    assert cost(({'kind': 'subscription'}, 0.2), ({'kind': 'subscription'}, 0.4))['cost'] == 'subscription'
    assert cost((usd, 0.2), ({'kind': 'free'}, 0.4))['cost'] == 'mixed'
    assert cost((usd, 0.2), ({'kind': 'unknown'}, 0.4))['cost'] == 'unknown'
    assert not cost(({'kind': 'free'}, 0.2), ({'kind': 'free'}, 0.4))['cost_list']


def test_load_refuses_a_list_cost_on_some_usd_runs_only(tmp_path):
    data = copy_fixtures(tmp_path)
    files = sorted((data / 'runs').glob('*.json'))
    usd_files = [f for f in files if json.loads(f.read_text()).get('status') == 'ok'
                 and (json.loads(f.read_text()).get('cost') or {}).get('kind') == 'usd']
    assert len(usd_files) > 1
    for index, file in enumerate(files):
        run_data = json.loads(file.read_text())
        if file != usd_files[0] and (run_data.get('cost') or {}).get('kind') == 'usd':
            run_data['cost_list_usd'] = 1.0
        file.write_text(json.dumps(run_data))
    with pytest.raises(ValueError, match=usd_files[0].name):
        load(data)
    run_data = json.loads(usd_files[0].read_text())
    run_data['cost_list_usd'] = 1.0
    usd_files[0].write_text(json.dumps(run_data))
    load(data)


@pytest.mark.parametrize('provider', [KeyError, None, '', '  ', 5])
def test_load_checks_the_provider(tmp_path, provider):
    data = copy_fixtures(tmp_path)
    edit_run(data, 0, provider=provider)
    with pytest.raises(ValueError, match='provider'):
        load(data)


def test_one_run_each_is_singular(tmp_path):
    runs = [count_run('M', b, 1, 5) for b in ('b', 'c')] + [count_run('N', b, 1, 4) for b in ('b', 'c')]
    build_test(tmp_path / 'out', write_data(tmp_path, runs))
    text = (tmp_path / 'out' / 'build-test' / 'm' / 'index.html').read_text()
    assert '2 builds, 1 run each' in text and '1 runs each' not in text
    many = [count_run('M', b, k, 5) for b in ('b', 'c') for k in (1, 2)] + [count_run('N', b, 1, 4) for b in ('b', 'c')]
    build_test(tmp_path / 'out2', write_data(tmp_path / 'two', many))
    assert '2 builds, 2 runs each' in (tmp_path / 'out2' / 'build-test' / 'm' / 'index.html').read_text()


def test_names_do_not_wrap_in_the_table():
    css = (Path(__file__).resolve().parents[1] / 'scripts' / 'site' / 'marketing.css').read_text()
    assert '.site .bt-table th[scope=row] a{white-space:nowrap}' in css


def test_the_cost_chart_labels_do_not_overlap():
    dots = [(100 + 25 * i, 60 + 9 * (i % 4), f'Model number {i}') for i in range(15)]
    placed = build_test_site.place_labels(dots, 640)
    boxes = [p['box'] for p in placed if p]
    assert boxes and len(boxes) + sum(1 for p in placed if p is None) == 15
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert not (a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3])
    rows = [{'model': f'Model number {i}', 'cost': 0.1 * 1.25 ** i, 'best': 0.05 + 0.012 * (i % 4)} for i in range(15)]
    chart = build_test_site.cost_chart(rows)
    assert chart.count('<circle') == 15 and chart.count('<title>') == 15      # every dot stays, with its hover title
    stacked = build_test_site.place_labels([(100, 100, 'Same spot')] * 15, 640)
    assert 0 < sum(1 for p in stacked if p) < 15      # labels that find no room are dropped
    crowded = build_test_site.cost_chart([{'model': f'Model {i}', 'cost': 0.5, 'best': 0.5} for i in range(15)])
    assert crowded.count('<circle') == 15 and crowded.count('<title>') == 15 and 0 < crowded.count('class="dotlabel"') < 15
    for p in boxes:                                   # no label covers a dot
        for x, y, _ in dots:
            assert not (p[0] < x + 7 and x - 7 < p[2] and p[1] < y + 7 and y - 7 < p[3])
    edge = build_test_site.place_labels([(100 + 30 * i, 20, f'Top model {i}') for i in range(6)], 640, 0, 316)
    assert all(p is None or (p['box'][1] >= 0 and p['box'][3] <= 316) for p in edge)   # labels stay inside the plot area
    alone = build_test_site.place_labels([(100, 100, 'Solo')], 640)
    assert alone[0]['anchor'] == 'start' and alone[0]['y'] == 104


# ---------------------------------------------------------------- runs through a subscription, several run dates

VIA = ' ran through a Claude subscription, not through the API like the other AI models.'
VIA_FAIR = (' got the same pieces, pictures and rules, and no tools. Claude Code adds a short text of its own to each run, '
            'and our limit of 100,000 tokens per answer did not apply there.</li>')


def via_run(model, fully, build='b', **changes):
    return count_run(model, build, 1, fully, via='subscription', **changes)


def test_via_must_be_subscription_or_absent():
    builds = {'b': SYNTH[0]}
    build_test_site.check_run(run('M', 'b', 'free'), 'f.json', builds)
    build_test_site.check_run({**run('M', 'b', 'free'), 'via': 'subscription'}, 'f.json', builds)
    for bad in ('api', '', None, True, ['subscription']):
        with pytest.raises(ValueError, match='f.json: via'):
            build_test_site.check_run({**run('M', 'b', 'free'), 'via': bad}, 'f.json', builds)


def test_the_main_page_says_which_models_ran_through_a_subscription():
    one = page(via_run('M', 5), count_run('N', 'b', 1, 4))
    assert f'<p class="small">M{VIA}</p>' in one
    assert f'<li>M{VIA} It{VIA_FAIR}' in one
    two = page(via_run('Low', 3), count_run('N', 'b', 1, 5), via_run('High', 9))     # rank order, not run order
    assert f'<p class="small">High and Low{VIA}</p>' in two
    assert f'<li>High and Low{VIA} They{VIA_FAIR}' in two
    none = page(count_run('M', 'b', 1, 5), count_run('N', 'b', 1, 4))
    own = 'This is our own unscientific test, not an official eval.</p>'
    assert f'<p class="a-credit">M ran through a Claude subscription, so its runs have no price. {own}' in one
    assert f'<p class="a-credit">High and Low ran through a Claude subscription, so their runs have no price. {own}' in two
    assert f'<p class="a-credit">{own}' in none and 'Claude subscription' not in none
    assert 'subscription, not through' not in none and 'Claude Code' not in none
    for text in (one, none):
        assert '<li>The same pieces, pictures and rules for every AI model.</li>' in text
        assert '<li>A lasting ranking. Each AI model was tested on one date, and AI models change.</li>' in text


def test_the_answer_limit_sentence_names_the_longest_subscription_answer():
    limit = 'our limit of 100,000 tokens per answer did not apply there'
    runs = [via_run('M', 5, tokens_out=57121), via_run('N', 4, tokens_out=300), count_run('O', 'b', 1, 3, tokens_out=99000)]
    assert f'{limit}; none of these runs passed 58,000.</li>' in page(*runs)
    assert f'{limit}.</li>' in page(*runs, via_run('P', 2))     # one count is missing: no claim


def test_the_token_count_of_a_subscription_run_is_checked():
    builds = {'b': SYNTH[0]}
    build_test_site.check_run({**run('M', 'b', 'free'), 'via': 'subscription', 'tokens_out': 57121}, 'f.json', builds)
    for bad in (-5000, 1.5, '9', True):
        with pytest.raises(ValueError, match='f.json: tokens_out'):
            build_test_site.check_run({**run('M', 'b', 'free'), 'via': 'subscription', 'tokens_out': bad}, 'f.json', builds)


def test_an_ai_model_cannot_mix_subscription_and_other_runs(tmp_path):
    runs = [via_run('M', 5, 'b'), count_run('M', 'c', 1, 5)]
    with pytest.raises(ValueError, match='M has runs through a subscription and runs without "via"'):
        build_test_site.load_full(write_data(tmp_path, runs))


def test_the_one_date_sentence_is_only_used_when_it_is_true():
    runs = [count_run('M', 'b', 1, 5, run_date='2026-12-16'), count_run('N', 'b', 1, 4, run_date='2026-12-22')]
    assert '<li>A lasting ranking. Each AI model was tested on one date, and AI models change.</li>' in page(*runs)
    text = page(*runs, count_run('M', 'b', 2, 3, run_date='2026-12-22'))
    assert '<li>A lasting ranking. The runs are from 16 and 22 December 2026, and AI models change.</li>' in text
    assert 'tested on one date' not in text


def test_the_page_says_the_builds_are_public():
    assert 'The builds are on a public website, so an AI model may have seen them before the test.</p>' in page(count_run('M', 'b', 1, 5))


def test_a_score_over_one_build_is_not_called_an_average():
    assert build_test_site.average_text(SYNTH[:1]) == ''
    assert build_test_site.average_text(TWO_BUILDS) == ' on average over the two builds'


def test_only_the_subscription_models_page_has_the_sentence():
    runs = [via_run('M', 5), count_run('N', 'b', 1, 4)]
    text = model_page(SYNTH, *runs, model='M')
    assert f'<p class="small">M{VIA}</p>' in text
    assert text.index('class="lede"') < text.index(VIA) < text.index('class="sec alt"')
    assert VIA not in model_page(SYNTH, *runs, model='N')
    assert VIA not in model_page(SYNTH, count_run('M', 'b', 1, 5))


def test_llms_says_which_models_ran_through_a_subscription(tmp_path):
    runs = [via_run('M', 5, b) for b in ('b', 'c')] + [count_run('N', b, 1, 4) for b in ('b', 'c')]
    text = build_test_site.llms_section(write_data(tmp_path, runs))
    assert f'Best: M with 50% on average over the two builds. {build_test_site.SEEN_NOTE} M{VIA} Random guessing: ' in text
    plain = [count_run(n, b, 1, 5) for n in 'MN' for b in ('b', 'c')]
    assert 'subscription' not in build_test_site.llms_section(write_data(tmp_path / 'plain', plain))


def test_a_name_in_the_subscription_sentence_is_escaped_in_html_only(tmp_path):
    runs = [via_run('A&B', 5, b) for b in ('b', 'c')] + [count_run('N', b, 1, 4) for b in ('b', 'c')]
    data = write_data(tmp_path, runs)
    build_test(tmp_path / 'out', data)
    target = tmp_path / 'out' / 'build-test'
    for file in (target / 'index.html', target / 'a-b' / 'index.html'):
        text = file.read_text()
        assert f'<p class="small">A&amp;B{VIA}</p>' in text and f'A&B{VIA}' not in text
    llms = build_test_site.llms_section(data)
    assert f'A&B{VIA}' in llms and '&amp;' not in llms


@pytest.mark.parametrize('isos, shown', [
    (['2026-12-16', '2026-12-16'], '16 December 2026'),
    (['2026-12-22', '2026-12-16'], '16 and 22 December 2026'),
    (['2026-12-22', '2026-12-16', '2026-12-18'], '16, 18 and 22 December 2026'),
    (['2026-12-02', '2026-11-30'], '30 November and 2 December 2026'),
    (['2027-01-02', '2026-12-30'], '30 December 2026 and 2 January 2027'),
])
def test_dates_text(isos, shown):
    assert build_test_site.dates_text(isos) == shown


def test_the_pages_show_every_run_date():
    runs = [count_run('M', 'b', 1, 5, run_date='2026-12-22'), count_run('N', 'b', 1, 4, run_date='2026-12-16')]
    assert 'Run on 16 and 22 December 2026' in page(*runs)
    assert 'Run on 22 December 2026.' in model_page(SYNTH, *runs)
    both = [*runs, count_run('M', 'b', 2, 3, run_date='2026-11-30')]
    assert 'Run on 30 November and 22 December 2026.' in model_page(SYNTH, *both)


# --- Turn in 3D (#1603, slice 3D) -------------------------------------------------------------

GLB = Path(__file__).resolve().parent / 'fixtures' / 'model3d' / 'fixture.glb'


def data_with_models(tmp_path, runs=('model-alpha-house-1-1',), build=None):
    data = copy_fixtures(tmp_path)
    (data / 'models').mkdir()
    for name in runs:
        shutil.copy(GLB, data / 'models' / f'{name}.glb')
        file = data / 'runs' / f'{name}.json'
        content = json.loads(file.read_text())
        content['model_3d'] = f'{name}.glb'
        file.write_text(json.dumps(content))
    if build:
        shutil.copy(GLB, data / 'models' / 'instructions.glb')
        (data / 'models' / 'instructions.bw.json').write_text('{"batches": []}')
        builds = json.loads((data / 'builds.json').read_text())
        for entry in builds['builds']:
            if entry['build_id'] == build:
                entry['model_3d'] = 'instructions.glb'
        (data / 'builds.json').write_text(json.dumps(builds))
    return data


def pages_text(out):
    return {p: p.read_text() for p in (out / 'build-test').rglob('*.html')}


def test_without_model_3d_there_is_no_button_no_line_no_files(tmp_path):
    out = tmp_path / 'out'
    build_test(out, copy_fixtures(tmp_path))
    assert not (out / 'build-test' / '3d').exists()
    for text in pages_text(out).values():
        assert 'Turn in 3D' not in text and 'bt-3d' not in text and 'data-3d' not in text
        assert 'in 3D where it placed bricks' not in text


L01 = "Every run is on the AI model's page, in 3D where it placed bricks."


def test_the_button_and_the_l01_line_only_come_with_model_3d(tmp_path):
    out = tmp_path / 'out'
    data = data_with_models(tmp_path)
    build_test(out, data)
    _, runs = load(data)
    with_model = next(r for r in runs if r['run_id'] == 'model-alpha-house-1-1')
    is_best = build_test_site.best_run(runs, with_model['model_name'], 'house-1')['run_id'] == with_model['run_id']
    pages = {p.parent.name: t for p, t in pages_text(out).items()}
    with_button = sorted(name for name, text in pages.items() if 'Turn in 3D' in text)
    assert with_button == (['build-test', 'model-alpha'] if is_best else ['model-alpha'])
    assert pages['model-alpha'].count('data-3d-id="model-alpha-house-1-1"') == 1
    assert pages['model-alpha'].count('Turn in 3D') == 1
    assert L01 in pages['build-test']
    assert all(L01 not in text for name, text in pages.items() if name != 'build-test')


def test_the_instructions_card_gets_its_own_button(tmp_path):
    out = tmp_path / 'out'
    build_test(out, data_with_models(tmp_path, runs=(), build='house-1'))
    pages = {p.parent.name: t for p, t in pages_text(out).items()}
    assert 'data-3d-id="house-1"' in pages['model-alpha'] and 'data-3d-only' in pages['model-alpha']
    assert (out / 'build-test' / '3d' / 'instructions.glb').is_file()
    assert not (out / 'build-test' / '3d' / 'instructions.bw.json').exists()      # the viewer reads the table from the GLB: the sidecar is not published
    assert (out / 'build-test' / '3d' / 'build-test-3d-fit.js').is_file()


def test_files_are_copied_only_for_shown_runs(tmp_path):
    data = data_with_models(tmp_path, runs=('model-alpha-house-1-1', 'model-failed-house-1-1'))
    (data / 'models' / 'unused.glb').write_bytes(b'x')
    out = tmp_path / 'out'
    build_test(out, data)
    copied = sorted(p.name for p in (out / 'build-test' / '3d').glob('*.glb'))
    assert copied == ['model-alpha-house-1-1.glb']
    three = out / 'build-test' / '3d' / 'three'
    assert (three / 'build' / 'three.module.min.js').is_file()
    assert (three / 'examples' / 'jsm' / 'loaders' / 'GLTFLoader.js').is_file()
    assert (out / 'build-test' / '3d' / 'build-test-3d.js').is_file()


@pytest.mark.parametrize('name', ['../a.glb', 'sub/a.glb', 'a\\b.glb', '.hidden.glb', 'share-a.glb', 'a.txt', 'missing.glb', ''])
def test_bad_model_3d_names_are_refused(tmp_path, name):
    data = data_with_models(tmp_path)
    file = data / 'runs' / 'model-alpha-house-1-1.json'
    content = json.loads(file.read_text())
    content['model_3d'] = name
    file.write_text(json.dumps(content))
    with pytest.raises(ValueError):
        load(data)


def test_a_bad_build_model_3d_and_a_symlinked_model_are_refused(tmp_path):
    data = data_with_models(tmp_path)
    builds = json.loads((data / 'builds.json').read_text())
    builds['builds'][0]['model_3d'] = '../x.glb'
    (data / 'builds.json').write_text(json.dumps(builds))
    with pytest.raises(ValueError):
        load(data)
    data = data_with_models(tmp_path / 'two')
    link = data / 'models' / 'model-alpha-house-1-1.glb'
    other = tmp_path / 'other.glb'
    other.write_bytes(b'x')
    link.unlink()
    link.symlink_to(other)
    with pytest.raises(ValueError, match='symlink'):
        load(data)


WINDOW_CREDIT = ('<p>Files by <span id="bt-3d-files"></span>, with the permission of '
                 '<a class="link" href="https://www.backoftheboxbuilds.com/">Back of the Box Builds</a>. '
                 'Part shapes: <a class="link" href="https://www.ldraw.org/">LDraw.org</a></p>')


def test_the_dialog_has_the_approved_texts_and_loads_nothing_on_page_load(tmp_path):
    out = tmp_path / 'out'
    build_test(out, data_with_models(tmp_path, build='house-1'))
    text = (out / 'build-test' / 'model-alpha' / 'index.html').read_text()
    for wanted in ['Turn in 3D', 'Loading the 3D model', 'This 3D model could not be loaded.', 'Try again', 'Drag to turn',
                   'Show the instructions model', WINDOW_CREDIT,
                   'Brick Work is an independent project and is not affiliated with the LEGO Group. LEGO® is a trademark of the LEGO Group.']:
        assert wanted in text, wanted
    assert 'Show mistakes' not in text
    assert not re.search(r'<script[^>]+src="[^"]*(3d|three)', text) and 'type="importmap"' not in text   # the viewer loads on the first click
    assert "createElement('script')" in text and "import('../3d/build-test-3d.js')" in text


def test_model_3d_does_not_change_the_data_digest(tmp_path):
    plain = copy_fixtures(tmp_path / 'a')
    digest = build_test_site.data_digest(plain)
    file = plain / 'runs' / 'model-alpha-house-1-1.json'
    raw = file.read_text()
    end = len(raw[:raw.rindex('}')].rstrip())       # right after the last value, before the closing line break
    file.write_text(raw[:end] + ',\n  "model_3d": "x.glb"' + raw[end:])
    assert build_test_site.data_digest(plain) == digest
    builds = plain / 'builds.json'
    raw = builds.read_text()
    builds.write_text(raw.replace('"build_id": "house-1",', '"build_id": "house-1", "model_3d": "i.glb",', 1))
    assert build_test_site.data_digest(plain) == digest


FIELDS_3D = {'model_3d': 'x.glb', 'piece_marks': 'FFCX', 'left_out_pieces': [1, 4], 'display_fit': {'turn': 90, 'shift': [-1.5, 0.0, 2]}}


@pytest.mark.parametrize('indent', [None, 2, 4])
@pytest.mark.parametrize('position', ['first', 'middle', 'last', 'all-first', 'all-last'])
def test_the_3d_fields_do_not_change_the_data_digest_in_any_layout(tmp_path, indent, position):
    plain = copy_fixtures(tmp_path / 'a')
    file = plain / 'runs' / 'model-alpha-house-1-1.json'
    base = json.loads(file.read_text())
    file.write_text(json.dumps(base, indent=indent))
    digest = build_test_site.data_digest(plain)
    keys = list(base)
    extra = dict(FIELDS_3D) if position.startswith('all') else {'model_3d': 'x.glb', 'display_fit': FIELDS_3D['display_fit']}
    at = {'first': 0, 'all-first': 0, 'middle': 3, 'last': len(keys), 'all-last': len(keys)}[position]
    mixed = {**{k: base[k] for k in keys[:at]}, **extra, **{k: base[k] for k in keys[at:]}}
    file.write_text(json.dumps(mixed, indent=indent))
    assert build_test_site.data_digest(plain) == digest
    assert 'piece_marks' in file.read_text() or not position.startswith('all')


def test_the_digest_keeps_a_left_out_field_and_other_data(tmp_path):
    plain = copy_fixtures(tmp_path / 'a')
    digest = build_test_site.data_digest(plain)
    file = plain / 'runs' / 'model-alpha-house-1-1.json'
    base = json.loads(file.read_text())
    file.write_text(json.dumps({**base, 'left_out': 3}))
    assert build_test_site.data_digest(plain) != digest        # `left_out` is a different field and counts


# --- Show mistakes (#1606): piece_marks, left_out_pieces, display_fit ------------------------------------

def ldr(lines):
    return '0 Name: x.ldr\n0 STEP\n' + ''.join(f'1 {c} {i * 20} 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n' for i, c in enumerate(lines))


def data_with_marks(tmp_path, marks='FCX', left=(1,), fit=None, build='house-1', pieces=3):
    """A run with 3D model, .ldr and marks; the instructions model of the build has `pieces` pieces."""
    data = data_with_models(tmp_path, build=build)
    (data / 'models' / 'model-alpha-house-1-1.ldr').write_text(ldr('1' * len(marks)))
    (data / 'models' / 'house-1.ldr').write_text(ldr('1' * pieces))
    set_run(data, piece_marks=marks, left_out_pieces=list(left), display_fit=fit or {'turn': 90, 'shift': [-110.277, 0.0, -47.416]})
    return data


def set_run(data, **fields):
    file = data / 'runs' / 'model-alpha-house-1-1.json'
    content = json.loads(file.read_text())
    content.update(fields)
    file.write_text(json.dumps(content))


def test_marks_come_with_a_switch_and_a_key_with_the_approved_texts(tmp_path):
    out = tmp_path / 'out'
    build_test(out, data_with_marks(tmp_path))
    text = (out / 'build-test' / 'model-alpha' / 'index.html').read_text()
    assert 'Show mistakes' in text
    for wanted in ['Wrong place, or left out. A left-out piece is see-through where it belongs.', 'Right place, wrong colour', 'Fully right']:
        assert f'<span>{wanted}</span>' in text, wanted
    assert 'data-3d-marks="FCX"' in text and 'data-3d-left="1"' in text and 'data-3d-fit="{&quot;turn&quot;:90,&quot;shift&quot;:[-110.277,0.0,-47.416]}"' in text
    assert re.search(r'id="bt-3d-mistakes" checked', text)                        # on by default
    assert not re.search(r'<script[^>]+src="[^"]*(3d|three)', text) and 'type="importmap"' not in text


def test_no_marks_no_switch_no_key_no_attributes(tmp_path):
    out = tmp_path / 'out'
    data = data_with_models(tmp_path, build='house-1')
    set_run(data, display_fit={'turn': 0, 'shift': [0, 0, 0]}, left_out_pieces=[0])
    build_test(out, data)
    text = (out / 'build-test' / 'model-alpha' / 'index.html').read_text()
    assert 'Show mistakes' not in text and 'bt-3d-key' not in text and 'data-3d-marks' not in text and 'data-3d-left' not in text
    assert 'data-3d-fit' in text
    out = tmp_path / 'out2'
    set_run(data, piece_marks='')                                                  # an empty string is no marks
    build_test(out, data)
    assert 'Show mistakes' not in (out / 'build-test' / 'model-alpha' / 'index.html').read_text()


def test_marks_go_only_to_runs_with_a_model_and_left_out_only_with_an_instructions_model(tmp_path):
    out = tmp_path / 'out'
    data = data_with_marks(tmp_path, build=None)           # the build has no model_3d
    build_test(out, data)
    text = (out / 'build-test' / 'model-alpha' / 'index.html').read_text()
    assert 'data-3d-marks="FCX"' in text and 'data-3d-left' not in text and 'data-3d-inst=' not in text
    failed = (out / 'build-test' / 'model-failed' / 'index.html')
    assert not failed.exists() or 'data-3d-marks' not in failed.read_text()


@pytest.mark.parametrize('fields, message', [
    ({'piece_marks': 'FCXF'}, 'has 4 marks'),
    ({'piece_marks': 'FC'}, 'has 2 marks'),
    ({'piece_marks': 'FCZ'}, 'piece_marks must be'),
    ({'piece_marks': 'fcx'}, 'piece_marks must be'),
    ({'piece_marks': ['F']}, 'piece_marks must be'),
    ({'left_out_pieces': [3]}, 'beyond the 3 pieces'),
    ({'left_out_pieces': [-1]}, 'left_out_pieces must be'),
    ({'left_out_pieces': [1, 1]}, 'left_out_pieces must be'),
    ({'left_out_pieces': [1.5]}, 'left_out_pieces must be'),
    ({'left_out_pieces': 'x'}, 'left_out_pieces must be'),
    ({'display_fit': {'turn': 45, 'shift': [0, 0, 0]}}, 'display_fit must be'),
    ({'display_fit': {'turn': 90, 'shift': [0, 0]}}, 'display_fit must be'),
    ({'display_fit': {'turn': 90, 'shift': [0, 0, 'a']}}, 'display_fit must be'),
    ({'display_fit': {'turn': 90}}, 'display_fit must be'),
    ({'display_fit': [90, 0]}, 'display_fit must be'),
])
def test_bad_3d_fields_are_refused(tmp_path, fields, message):
    data = data_with_marks(tmp_path)
    set_run(data, **fields)
    with pytest.raises(ValueError, match=message):
        load(data)


def test_good_3d_fields_load_and_all_of_them_are_optional(tmp_path):
    load(data_with_marks(tmp_path, marks='', left=(), fit={'turn': 270, 'shift': [1, 2.5, -3]}))
    data = data_with_marks(tmp_path / 'b')
    load(data)
    file = data / 'runs' / 'model-alpha-house-1-1.json'
    content = json.loads(file.read_text())
    for key in ('piece_marks', 'left_out_pieces', 'display_fit'):
        del content[key]
    file.write_text(json.dumps(content))
    load(data)


def test_the_marks_of_a_run_without_its_ldr_are_not_counted(tmp_path):
    data = data_with_marks(tmp_path)
    (data / 'models' / 'model-alpha-house-1-1.ldr').unlink()
    load(data)


def test_a_model_called_3d_is_refused(tmp_path):
    data = copy_fixtures(tmp_path)
    file = data / 'runs' / 'model-alpha-house-1-1.json'
    content = json.loads(file.read_text())
    content['model_name'] = '3D'
    file.write_text(json.dumps(content))
    with pytest.raises(ValueError, match='reserved slug'):
        load(data)


def test_a_run_without_an_instructions_model_gets_no_instructions_attributes(tmp_path):
    out = tmp_path / 'out'
    build_test(out, data_with_models(tmp_path))
    text = (out / 'build-test' / 'model-alpha' / 'index.html').read_text()
    assert 'data-3d-only' not in text and 'data-3d-inst' not in text


def test_the_viewer_files_have_no_stale_or_unsafe_pieces():
    css = (ROOT / 'scripts' / 'site' / 'marketing.css').read_text()
    rules = re.findall(r'([^{}]*\.bt-3d-open[^{}]*)\{([^}]*)\}', css)
    shown = [sel.strip() for sel, body in rules if 'display' in body and 'none' not in body]
    assert shown and all(sel.startswith('.js ') for sel in shown), shown       # nothing shows the button except under .js
    assert any(sel.strip().startswith('html:not(.js)') and 'display:none' in body for sel, body in rules)   # and without JS it is hidden above .btn
    assert 'The page needs no JavaScript' not in (ROOT / 'scripts' / 'build_test_site.py').read_text()


@pytest.mark.parametrize('ensure_ascii', [True, False])
@pytest.mark.parametrize('indent', [None, 2])
def test_the_digest_survives_json_escapes_in_the_3d_fields_and_the_names(tmp_path, indent, ensure_ascii):
    plain = copy_fixtures(tmp_path / 'a')
    file = plain / 'runs' / 'model-alpha-house-1-1.json'
    base = json.loads(file.read_text())
    base['note'] = 'caf\u00e9 "quoted", {braces} [and] \\ slashes'
    file.write_text(json.dumps(base, indent=indent, ensure_ascii=ensure_ascii))
    digest = build_test_site.data_digest(plain)
    fields = {'model_3d': 'na\u00efve "q", x]\\.glb', 'piece_marks': 'FC', 'left_out_pieces': [1], 'display_fit': {'turn': 0, 'shift': [1, 2, 3]}}
    for at in (0, 3, len(base)):
        keys = list(base)
        file.write_text(json.dumps({**{k: base[k] for k in keys[:at]}, **fields, **{k: base[k] for k in keys[at:]}}, indent=indent, ensure_ascii=ensure_ascii))
        assert build_test_site.data_digest(plain) == digest, at


def test_a_run_id_must_be_a_plain_name(tmp_path):
    data = data_with_marks(tmp_path)
    set_run(data, run_id='../x')
    with pytest.raises(ValueError, match='run_id'):
        load(data)


def test_the_main_page_ends_with_the_way_to_the_app(tmp_path):
    build_test(tmp_path, FIXTURES)
    text = (tmp_path / 'build-test' / 'index.html').read_text()
    block = text[text.index('id="your-set"'):text.index('</main>')]
    assert text.index('id="results"') < text.index('class="bt-row"') < text.index('The job behind the test') < text.index('id="your-set"')
    assert '<h2' in block and block.count('<h2') == 1      # no other section follows
    assert ('<p>Brick Work is a free, self-hosted app for your brick collection. It shows which pieces your sets are missing. '
            'When LDraw.org has a 3D model of a set, the app shows your copy in 3D') in block
    assert 'We make a free app' not in text
    assert block.count('href="../demo/collection/item/5/"') == 2
    assert 'build-test-castle-missing-dark.png' in block and 'build-test-castle-missing-light' not in block
    assert 'Stefan Frenz' in block and 'https://creativecommons.org/licenses/by/2.0/' in block      # the model's licence asks for both
    assert all('id="your-set"' not in page.read_text() for page in (tmp_path / 'build-test').glob('*/index.html'))


def test_the_3d_view_opens_from_the_side_of_the_front_pictures():
    """The pictures are drawn from +x, +z of the LDraw model at 40 degrees; the GLB turns z round, so there the camera stands at +x, -z."""
    text = (build_test_site.ROOT / 'scripts/site/build-test-3d.js').read_text()
    turn = math.radians(float(re.search(r'const AZIMUTH = \((\d+) \* Math\.PI\) / 180;', text).group(1)))
    assert math.degrees(math.atan2(-math.cos(turn), math.sin(turn))) == pytest.approx(40)


@pytest.mark.skipif(shutil.which('node') is None, reason='node is needed for the display fit check')
@pytest.mark.parametrize('turn', [0, 90, 180, 270])
def test_display_fit_in_the_viewer_equals_the_scorers_formula(turn):
    """p_display = Ry(turn) p + shift in LDraw units and axes (y down); the GLB is 0.05 * (x, -y, -z), the viewer group turns by +turn about y."""
    shift = [-110.277, 12.5, -47.416]
    script = ROOT / 'scripts' / 'site' / 'build-test-3d-fit.js'
    out = subprocess.run(['node', '--input-type=module', '-e',
                          f'import {{ displayTransform }} from {json.dumps(script.as_uri())};'
                          f'console.log(JSON.stringify(displayTransform({{ turn: {turn}, shift: {json.dumps(shift)} }})));'],
                         capture_output=True, text=True, check=True, timeout=60)
    t = json.loads(out.stdout)
    turn_rad = math.radians(turn)
    ry = {0: [[1, 0, 0], [0, 1, 0], [0, 0, 1]], 90: [[0, 0, -1], [0, 1, 0], [1, 0, 0]], 180: [[-1, 0, 0], [0, 1, 0], [0, 0, -1]],
          270: [[0, 0, 1], [0, 1, 0], [-1, 0, 0]]}[turn]
    for p in ([100.0, -30.0, 7.0], [-20.0, 40.0, 90.0], [0.0, 0.0, 1.0]):          # asymmetric points: a wrong sign or order shows
        want = [sum(ry[r][c] * p[c] for c in range(3)) + shift[r] for r in range(3)]
        want_glb = [0.05 * want[0], -0.05 * want[1], -0.05 * want[2]]
        q = [0.05 * p[0], -0.05 * p[1], -0.05 * p[2]]
        x = q[0] * math.cos(t['rotationY']) + q[2] * math.sin(t['rotationY']) + t['position'][0]      # three.js rotation about y
        z = -q[0] * math.sin(t['rotationY']) + q[2] * math.cos(t['rotationY']) + t['position'][2]
        got = [x, q[1] + t['position'][1], z]
        assert got == pytest.approx(want_glb, abs=1e-9), (turn, p)
    assert turn_rad == pytest.approx(t['rotationY'])


@pytest.mark.skipif(shutil.which('node') is None, reason='node is needed for the start of the 3D window')
@pytest.mark.parametrize('data, mistakes, elevation', [
    ({}, True, 0.42),
    ({'3dMistakes': 'off'}, False, 0.42),
    ({'3dElevation': '72'}, True, math.radians(72)),
    ({'3dMistakes': 'off', '3dElevation': '0'}, False, 0),
    *(({'3dElevation': bad}, True, 0.42) for bad in ('', ' ', 'high', '-5', '86', '720', '1e1', 'NaN')),
])
def test_how_the_3d_window_of_a_button_starts(data, mistakes, elevation):
    script = ROOT / 'scripts' / 'site' / 'build-test-3d-fit.js'
    out = subprocess.run(['node', '--input-type=module', '-e',
                          f'import {{ startOf }} from {json.dumps(script.as_uri())}; console.log(JSON.stringify(startOf({json.dumps(data)})));'],
                         capture_output=True, text=True, check=True, timeout=60)
    assert json.loads(out.stdout) == {'mistakes': mistakes, 'elevation': pytest.approx(elevation)}


def test_the_viewer_starts_each_window_from_its_button():
    text = build_test_site.VIEWER_JS.read_text()
    opened = text[text.index('export function open(button)'):]
    assert 'startOf(button.dataset)' in opened
    assert 'showMistakes: start.mistakes, elevation: start.elevation' in opened
    placed = text[text.index('function place()'):text.index('function load(')]
    assert 'const { elevation } = current;' in placed and 'ELEVATION' not in text


def test_the_viewer_fits_again_for_left_out_pieces_only_while_the_camera_is_unmoved():
    text = build_test_site.VIEWER_JS.read_text()
    relook = text[text.index('function relook()'):text.index('function show()')]
    refit = 'if (ghosts && !moved) place(); else render();'
    assert relook.count('place()') == 1 and relook.count('moved') == 1
    assert relook.index('.then(instScene') < relook.index('look(instScene);') < relook.index(refit)     # a turn made while the instructions model loads counts
    placed = text[text.index('function place()'):text.index('function load(')]
    assert 'moved = false;' in placed and 'moved = true' not in placed
    zoomed = text[text.index('function zoom(factor)'):text.index('function place()')]
    assert zoomed.index('return;') < zoomed.index('moved = true;')
    started = text[text.index('function startThree()'):text.index('function resize()')]
    assert "controls.addEventListener('start', () => { moved = true; });" in started
    assert "controls.addEventListener('change', render);" in started     # 'change' also fires from the viewer's own controls.update()
    assert text.count('moved = true;') == 2 and text.count('moved = false;') == 2     # the declaration and place()


# --- the main page: every model, the 3D buttons in the rows, the order of the page --------------------------

WITH_INST = [{**SYNTH[0], 'model_3d': 'i.glb'}]
DIALOG = '<dialog class="bt-3d"'
OPENER = "createElement('script')"


def buttons(text):
    return [attrs for tag, attrs in Images(text).tags if tag == 'button' and 'data-3d' in attrs]


def model_run(number, fully, model='M', **changes):
    return count_run(model, 'b', number, fully, model_3d=f'{model}-{number}.glb', **changes)


def test_the_run_button_on_the_main_page_is_the_best_runs():
    best = model_run(2, 8, piece_marks='FFFFFFFFXX', display_fit={'turn': 90, 'shift': [1, 2, 3]}, picture='m.webp')
    text = build_test_site.body_html(WITH_INST, [model_run(1, 3), best], False, '../')
    found = buttons(rows_part(text))
    assert [a['data-3d-id'] for a in found] == ['b', 'M-b-2']
    attrs = found[1]
    assert attrs['data-3d'] == '3d/M-2.glb' and attrs['data-3d-inst'] == '3d/i.glb'
    assert attrs['data-3d-marks'] == 'FFFFFFFFXX'
    assert json.loads(attrs['data-3d-fit']) == {'turn': 90, 'shift': [1, 2, 3]}
    assert attrs['data-3d-eyebrow'] == 'Car' and attrs['data-3d-title'] == 'Run 2: 8 of 10 fully right'
    assert attrs['data-3d-caption'] == 'Built by M from the instructions, run 2. Brick Work does not build models.'
    assert rows_part(text).count('</button></figcaption></figure>') == 2     # the button is the caption's last child


def test_the_instructions_button_on_the_main_page():
    found = buttons(build_test_site.body_html(WITH_INST, [count_run('M', 'b', 1, 5)], False, '../'))
    assert len(found) == 1
    assert 'data-3d-only' in found[0] and found[0]['data-3d'] == '3d/i.glb' and found[0]['data-3d-id'] == 'b'


def test_every_3d_button_names_the_designer_of_its_build():
    ann = 'Ann <A> & "Bo"'
    two = [{**WITH_INST[0], 'designer': ann}, {**WITH_INST[0], 'build_id': 'c', 'name': 'Boat', 'designer': 'Cy', 'model_3d': 'c.glb'}]
    runs = [model_run(1, 5), count_run('M', 'c', 1, 5, model_3d='M-c.glb')]
    for text in (build_test_site.body_html(two, runs, False, '../'), model_page(two, *runs)):
        assert {a['data-3d-id']: a['data-3d-files'] for a in buttons(text)} == {'b': ann, 'M-b-1': ann, 'c': 'Cy', 'M-c-1': 'Cy'}
        assert 'data-3d-files="Ann &lt;A&gt; &amp; &quot;Bo&quot;"' in text and 'Ann <A>' not in text
        assert text.count(WINDOW_CREDIT) == 1


def test_the_captions_of_the_window_leave_the_files_credit_to_its_own_paragraph():
    build = {**WITH_INST[0], 'source': 'The Book, pages 4-9'}
    caption = 'The instructions model: Car, from The Book.'
    main, other = (build_test_site.body_html([build], [model_run(1, 5)], False, '../'), model_page([build], model_run(1, 5)))
    for text in (main, other, build_test_site.instructions_button(build, '')):
        found = buttons(text)
        captions = [attrs[key] for attrs in found for key in ('data-3d-caption', 'data-3d-inst-caption') if key in attrs]
        assert captions and not [words for words in captions if 'Files by' in words or 'permission' in words]
        assert [attrs['data-3d-caption'] for attrs in found if 'data-3d-only' in attrs] == [caption]
        assert all(attrs['data-3d-inst-caption'] == caption for attrs in found if 'data-3d-only' not in attrs)
    for text in (main, other):
        assert len(buttons(text)) == 2 and text.count(WINDOW_CREDIT) == 1


def test_the_window_takes_the_designer_from_the_button_with_and_without_the_viewer():
    failed = build_test_site.OPEN_3D[build_test_site.OPEN_3D.index('function failed(button)'):build_test_site.OPEN_3D.index('function open(button)')]
    assert "document.getElementById('bt-3d-files').textContent = button.dataset['3dFiles'] || '';" in failed
    viewer = build_test_site.VIEWER_JS.read_text()
    assert "files: $('bt-3d-files')" in viewer
    assert "ui.files.textContent = b['3dFiles'] || '';" in viewer[viewer.index('function show()'):viewer.index('export function open')]


def test_the_3d_paths_of_the_main_page_and_of_a_model_page():
    main = build_test_site.body_html(WITH_INST, [model_run(1, 5)], False, '../')
    assert "import('./3d/build-test-3d.js')" in main and "'three': './3d/three/build/three.module.min.js'" in main
    assert "'three/addons/': './3d/three/examples/jsm/'" in main and '../3d/' not in main
    other = model_page(WITH_INST, model_run(1, 5))
    assert "import('../3d/build-test-3d.js')" in other and 'data-3d="../3d/M-1.glb"' in other
    assert not re.search(r'(?<!\.)\./3d/', other)


def test_the_dialog_is_on_the_main_page_once_and_only_with_a_shown_button():
    text = build_test_site.body_html(WITH_INST, [model_run(1, 5), model_run(1, 4, 'N')], False, '../')
    assert text.count(DIALOG) == 1 and text.count(OPENER) == 1
    without = page(count_run('M', 'b', 1, 5))
    assert DIALOG not in without and OPENER not in without
    hidden = page(count_run('M', 'b', 1, 8), model_run(2, 3))     # only a run that is not the best one has a model
    assert DIALOG not in hidden and OPENER not in hidden and 'data-3d' not in hidden
    assert L01 in hidden


def test_show_mistakes_on_the_main_page_depends_on_the_best_runs():
    worse = page(model_run(1, 8), model_run(2, 3, piece_marks='FFFXXXXXXX'))
    assert DIALOG in worse and 'Show mistakes' not in worse
    assert 'Show mistakes' in page(model_run(1, 8, piece_marks='FFFFFFFFXX'), model_run(2, 3))


def test_a_run_that_placed_no_bricks():
    nothing = count_run('Z', 'b', 1, 0)
    alone = rows_part(page(nothing, model_run(1, 5, 'N')))
    assert '>Z</a><span class="mono">0 of 10</span></div>' in alone
    assert [a['data-3d-id'] for a in buttons(alone)] == ['N-b-1']
    better = buttons(rows_part(page(nothing, model_run(2, 4, 'Z'))))
    assert [(a['data-3d-id'], a['data-3d-title']) for a in better] == [('Z-b-2', 'Run 2: 4 of 10 fully right')]
    all_wrong = buttons(rows_part(page(model_run(1, 0, 'Z'))))     # bricks placed, none right: it still opens in 3D
    assert [(a['data-3d-id'], a['data-3d-title']) for a in all_wrong] == [('Z-b-1', 'Run 1: 0 of 10 fully right')]


def test_the_sentence_under_the_league_table_heading():
    start = '<p class="a-sub">The league table of our test: '
    runs = [count_run(name, b, 1, 5) for name in 'MN' for b in ('b', 'c')]
    assert (f'{start}2 AI models got the building instructions of the same two LEGO models. The best one gets 50% of the pieces right on average, '
            'the last one 50%.</p>') in build_test_site.body_html(TWO_BUILDS, runs, False, '../')
    assert (f'{start}1 AI models got the building instructions of the same LEGO model. The best one gets 50% of the pieces right, '
            'the last one 50%.</p>') in page(count_run('M', 'b', 1, 5))
    ten = [{**SYNTH[0], 'build_id': f'b{i}', 'name': f'B{i}'} for i in range(10)]
    text = build_test_site.body_html(ten, [count_run('M', b['build_id'], 1, 5) for b in ten], False, '../')
    assert 'the same 10 LEGO models.' in text
    assert text.count('This is our own unscientific test, not an official eval.') == 1


def test_the_order_of_the_main_page():
    text = build_test_site.body_html(SYNTH, [count_run('M', 'b', 1, 5)], True, '../')
    rows = text.index('<div class="bt-rows">')
    head = text[:rows]
    assert 'Each AI model got a box of bricks' not in head and 'bt-counts' not in head
    assert text.index('Who builds it right?') < text.index('Sample data') < text.index('a-sec a-bw') < text.index('id="results"') < rows
    explanation = text.index('Each AI model got a box of bricks')
    assert rows < text.index('id="how"') < explanation < text.index('class="small bt-counts"')
    assert text.index('class="small bt-counts"') < text.index('How we score it')
    assert text.count('Sample data') == 1
    assert rows < text.index('<div class="btns">') < text.index('How a match works') < text.index('id="how"')
    assert text.count('<div') == text.count('</div>')


def test_the_score_comes_before_the_bars_on_the_main_page_only(tmp_path):
    target = built(tmp_path)
    main, other = (target / 'index.html').read_text(), (target / 'model-alpha' / 'index.html').read_text()
    pairs = (('<th scope="col">Fully right</th>', '<th scope="col" class="bt-barhead">'), ('<td class="mono bt-main">', '<td class="bt-barcell">'))
    for score, bar in pairs:
        assert main.count(score) == main.count(bar) > 0
        assert main.index(score) < main.index(bar)
        excerpt = other[other.index('<table class="bt-table">'):]
        assert excerpt.index(bar) < excerpt.index(score)


def test_more_than_eight_kinds_of_piece_are_folded():
    def grid(count):
        parts = [{'name': f'Part {i}', 'colour': 'red', 'count': 1, 'picture': f'p{i}.webp'} for i in range(count)]
        text = build_test_site.body_html([{**SYNTH[0], 'parts': parts}], [count_run('M', 'b', 1, 5)], False, '../')
        assert text.count('<figure class="bt-part">') == count
        return text
    assert 'a-all' not in grid(8)
    before, fold, after = grid(9).partition('</div><details class="a-res a-all"><summary><span class="sh">Show all 9 kinds of piece</span>'
                                            '<span class="hi">Show fewer</span></summary><div class="bt-parts">')
    assert fold and before.count('<figure class="bt-part">') == 8 and after.count('<figure class="bt-part">') == 1


def test_the_fourth_card_says_no_feedback():
    text = page(count_run('M', 'b', 1, 5))
    assert ('<h3>No feedback</h3><p class="small">It gets no tools and no picture of its own build. What it says is what gets scored.</p>') in text
    assert 'No second try' not in text


def test_each_picture_row_is_a_named_focusable_group():
    text = build_test_site.body_html([{**SYNTH[0], 'name': 'A&B'}], [count_run('M', 'b', 1, 5)], False, '../')
    assert '<div class="bt-row" tabindex="0" role="group" aria-label="A&amp;B">' in text


# --- the page shell: the YouTube channel, the always-dark page, the guard in site.js --------------------------

def test_the_footer_links_the_youtube_channel_after_github():
    text = build_site.page('Other', '<p>x</p>', 1, current=None)
    project = text[text.index('<b>Project</b>'):text.index('<b>Legal</b>')]
    assert (f'<li><a href="https://github.com/{build_site.repository()}">GitHub</a></li>'
            '<li><a href="https://www.youtube.com/&#64;brick-work">YouTube</a></li>') in project
    named = [(tag, attrs) for tag, attrs in Images(text).tags if any('youtu' in (value or '') for value in attrs.values())]
    assert named == [('a', {'href': 'https://www.youtube.com/@brick-work'})]     # a plain link: nothing is loaded from YouTube
    assert text.count('youtube.com') == 1


def test_the_structured_data_names_github_and_youtube():
    data = json.loads(re.search(r'<script type="application/ld\+json">(.*)</script>', build_site.json_ld(), re.S)[1])
    assert data['sameAs'] == [f'https://github.com/{build_site.repository()}', 'https://www.youtube.com/@brick-work']


def test_a_dark_page_is_dark_without_javascript():
    text = build_site.page('AI Build-Off', '<p>x</p>', 1, current=None, path='build-test/', dark=True, suffix=False)
    assert '<html lang="en" class="tw-dark" data-theme-fixed>' in text
    assert re.findall(r'<meta name="theme-color"[^>]*>', text) == [f'<meta name="theme-color" content="{build_site.THEME_DARK}">']
    assert 'data-theme-toggle' not in text
    assert 'lockup-horizontal-light' not in text and 'prefers-color-scheme' not in text
    logo = build_site.lockup('../', dark=True)
    assert logo in text and '<source' not in logo
    assert logo.startswith('<picture><img src="../assets/lockup-horizontal-dark.png" alt="Brick Work" width="')
    light = build_site.lockup('../')
    assert logo.partition(' alt=')[2] == light.partition(' alt=')[2]     # the same alt, size and loading attributes


def test_suffix_false_keeps_the_site_name_off_the_titles():
    text = build_site.page('AI Build-Off', '<p>x</p>', 1, current=None, path='build-test/', suffix=False)
    assert '<title>AI Build-Off</title>' in text
    assert '<meta property="og:title" content="AI Build-Off">' in text and '<meta name="twitter:title" content="AI Build-Off">' in text
    default = build_site.page('AI Build-Off', '<p>x</p>', 1, current=None, path='build-test/')
    assert '<title>AI Build-Off · Brick Work</title>' in default
    assert '<meta property="og:title" content="AI Build-Off · Brick Work">' in default


def test_a_default_page_follows_the_system_and_has_the_theme_button():
    text = build_site.page('Other', '<p>x</p>', 1, current=None)
    assert '<!doctype html>\n<html lang="en">\n<head>' in text and 'data-theme-fixed' not in text
    assert (f'<meta name="theme-color" content="{build_site.THEME_LIGHT}" media="(prefers-color-scheme: light)">\n'
            f'<meta name="theme-color" content="{build_site.THEME_DARK}" media="(prefers-color-scheme: dark)">\n') in text
    assert text.count('name="theme-color"') == 2
    assert '<button class="js-only" type="button" data-theme-toggle aria-label="Switch theme">Theme</button>' in text
    assert ('<picture><source media="(prefers-color-scheme: dark)" srcset="../assets/lockup-horizontal-dark.png">'
            '<img src="../assets/lockup-horizontal-light.png" alt="Brick Work"') in text


def test_a_dark_picture_names_no_light_file():
    name = 'build-test-castle-missing'
    text = build_site.picture(name, 'The castle', '../', dark=True)
    assert f'{name}-light' not in text and 'media=' not in text
    sources = [attrs for tag, attrs in Images(text).tags if tag == 'source']
    assert [(s['srcset'], s['type']) for s in sources] == [(f'../assets/img/{name}-dark.avif', 'image/avif')]
    assert f'src="../assets/img/{name}-dark.png"' in text
    crop = build_site.picture(name, 'The castle', '../', crop=(0, 0, 10, 10), dark=True)
    assert crop.startswith('<div class="crop"') and f'{name}-light' not in crop
    with pytest.raises(RuntimeError, match='does not fit'):
        build_site.picture(name, 'The castle', '../', crop=(0, 0, 100000, 10), dark=True)
    assert f'{name}-light.png' in build_site.picture(name, 'The castle', '../')


SITE_JS_STUBS = """
const log = {storage: [], toggled: [], selectors: [], listeners: 0};
const classes = new Set(fixed ? ['tw-dark'] : []);
const source = {media: 'as built'};
const button = {setAttribute() {}, addEventListener() { log.listeners += 1; }};
const root = {
  hasAttribute: name => fixed && name === 'data-theme-fixed',
  classList: {
    add: name => classes.add(name),
    contains: name => classes.has(name),
    toggle: (name, on) => { log.toggled.push(name); if (on) classes.add(name); else classes.delete(name); },
  },
};
const documentStub = {
  documentElement: root,
  querySelector: () => (fixed ? null : button),
  querySelectorAll: selector => { log.selectors.push(selector); return selector === 'picture source' ? [source] : []; },
};
const windowStub = {matchMedia: () => ({matches: true, addEventListener() { log.listeners += 1; }})};
const storageStub = {
  getItem: key => { log.storage.push(key); return 'light'; },
  setItem: key => { log.storage.push(key); },
};
new Function('document', 'window', 'localStorage', code)(documentStub, windowStub, storageStub);
console.log(JSON.stringify({...log, classes: [...classes].sort(), media: source.media}));
"""


def run_site_js(fixed):
    """What site.js does on a page with or without data-theme-fixed: the system is dark, the visitor's stored choice is light."""
    code = (ROOT / 'scripts' / 'site' / 'site.js').read_text()
    out = subprocess.run(['node', '-e', f'const fixed = {json.dumps(fixed)}; const code = {json.dumps(code)};{SITE_JS_STUBS}'],
                         capture_output=True, text=True, check=True, timeout=60)
    return json.loads(out.stdout)


@pytest.mark.skipif(shutil.which('node') is None, reason='node is needed to run site.js')
def test_site_js_leaves_the_theme_of_a_fixed_page_alone():
    result = run_site_js(True)
    assert result['storage'] == [] and result['toggled'] == [] and result['listeners'] == 0
    assert result['media'] == 'as built'
    assert result['classes'] == ['js', 'tw-dark']
    assert result['selectors'] == ['[data-walkthrough]', '[data-yt]', '[data-copy]']     # the code after the theme still runs


@pytest.mark.skipif(shutil.which('node') is None, reason='node is needed to run site.js')
def test_site_js_applies_the_stored_choice_on_other_pages():
    result = run_site_js(False)
    assert result['storage'] == ['bw-site-theme'] and result['toggled'] == ['tw-dark', 'tw-light']
    assert result['classes'] == ['js', 'tw-light'] and result['media'] == 'not all'
    assert result['listeners'] == 2     # the system setting and the theme button
    assert '[data-walkthrough]' in result['selectors']


# --- the matches of the AI Build-Off: which are shown, the main page around them, the match pages -------------

def match_sides():
    """The best runs of the two leading AI models on the first build of the fixtures."""
    builds, runs, ranked = fixture_rows()
    return [build_test_site.best_run(runs, r['model'], builds[0]['build_id']) for r in ranked[:2]]


def match_folder(tmp_path, *numbers, hidden=()):
    """A match folder with one match per number on the first build of the fixtures; those in `hidden` have no video address."""
    builds, _ = load(FIXTURES)
    build, sides = builds[0], match_sides()
    folder = tmp_path / 'ai-build-off'
    folder.mkdir(parents=True)
    pictures = ['next.webp', 'still-arena.webp', 'share-ai-build-off.jpg', *(f'{kind}-{n}.{end}' for n in numbers for kind, end in (('still', 'webp'), ('step', 'webp'), ('share', 'jpg')))]
    for name in pictures:
        Image.new('RGB', (32, 18), 'red').save(folder / name)
    (folder / 'build-off.css').write_text('#main{}')
    piece = '1 16 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n'
    entries = []
    for n in numbers:
        (folder / f'steps-{n}.pdf').write_bytes(b'%PDF-1.4\n')
        (folder / f'model-{n}.ldr').write_text(piece * (build['pieces'] - build['steps']) + (piece + '0 STEP\n') * build['steps'])
        entries.append({'number': n, 'slug': f'match-{n}-cottage', 'noun': f'cottage {n}', 'build_id': build['build_id'],
                        'runs': [r['run_id'] for r in sides], 'video': '' if n in hidden else f'https://www.youtube.com/watch?v=match{n}',
                        'length': '0:58', 'still': f'still-{n}.webp', 'share': f'share-{n}.jpg', 'wrong': f'Chimney {n} is upside down.',
                        'transcript': [f'Welcome to round {n}!'], 'steps': [f'step-{n}.webp'] * build['steps'], 'steps_pdf': f'steps-{n}.pdf',
                        'ldraw': f'model-{n}.ldr'})
    following = {'noun': 'barn', 'build_id': builds[1]['build_id'], 'models': [r['model_name'] for r in sides], 'still': 'next.webp'}
    (folder / 'matches.json').write_text(json.dumps({'matches': entries, 'next': following}))
    return folder


def built_matches(tmp_path, *numbers, hidden=(), preview=False, data=FIXTURES):
    """The folder build-test/ of a build with these matches."""
    build_test(tmp_path / 'out', data, match_folder(tmp_path, *numbers, hidden=hidden), preview=preview)
    return tmp_path / 'out' / 'build-test'


def traces(target, number):
    """What the output holds of one match: its files and folders by name, and its texts in any file."""
    names = {f'match-{number}-cottage', *(f'{kind}-{number}.{end}' for kind, end in
                                          (('still', 'webp'), ('step', 'webp'), ('share', 'jpg'), ('steps', 'pdf'), ('model', 'ldr')))}
    texts = (f'match-{number}-cottage', f'cottage {number}', f'Chimney {number} is upside down.', f'Welcome to round {number}!')
    found = {path.name for path in target.rglob('*') if path.name in names}
    contents = [path.read_bytes() for path in target.rglob('*') if path.is_file()]
    return found | {text for text in texts if any(text.encode() in content for content in contents)}


def test_an_unpublished_match_appears_nowhere_without_the_switch(tmp_path, monkeypatch):
    monkeypatch.setattr(build_site, 'lastmod', lambda path: None)

    def sitemap(target):
        build_site.build_seo_files(target.parent)
        return (target.parent / 'sitemap-pages.xml').read_text()
    url = 'build-test/match-2-cottage/'
    default = built_matches(tmp_path / 'default', 1, 2, hidden=(2,))
    assert traces(default, 2) == set()
    assert len(traces(default, 1)) == 9
    assert url not in build_site.site_urls(default.parent) and url not in sitemap(default)
    assert 'build-test/match-1-cottage/' in build_site.site_urls(default.parent)
    preview = built_matches(tmp_path / 'preview', 1, 2, hidden=(2,), preview=True)
    assert len(traces(preview, 2)) == 9
    assert url in build_site.site_urls(preview.parent) and url in sitemap(preview)


LEAGUE = ['Can AI build sets?', 'Every build']
FULL_TEST = ['How a match works', 'The full test', 'One box, the whole booklet, one answer',
             'A piece counts only if shape, colour, place and turn all match', 'What the test does not show', 'How we keep it fair',
             'Cost per run and score', 'The job behind the test', 'What is your own set missing?']


@pytest.mark.parametrize('numbers, middle', [
    ((), [*LEAGUE, 'Next: the barn']),
    ((1,), [*LEAGUE, 'Next: the barn']),
    ((1, 2), [*LEAGUE, 'Earlier matches']),
    ((1, 2, 3), ['Earlier matches', *LEAGUE]),
])
def test_the_headings_of_the_main_page(tmp_path, numbers, middle):
    text = (built_matches(tmp_path, *numbers) / 'index.html').read_text()
    assert [title for _, title in re.findall(r'<h([12])\b[^>]*>(.*?)</h\1>', text)] == ['AI Build-Off', *middle, *FULL_TEST]
    assert text.count('class="a-board"') == min(len(numbers), 1)
    assert text.count('class="a-row"') == max(len(numbers) - 1, 0)
    assert ('class="a-next"' in text) == (len(numbers) < 2)


def test_only_the_main_and_the_match_pages_are_always_dark(tmp_path):
    target = built_matches(tmp_path, 1)
    for name, stylesheet in (('index.html', 'build-off/build-off.css'), ('match-1-cottage/index.html', '../build-off/build-off.css')):
        text = (target / name).read_text()
        assert '<html lang="en" class="tw-dark" data-theme-fixed>' in text
        assert re.findall(r'<meta name="theme-color"[^>]*>', text) == [f'<meta name="theme-color" content="{build_site.THEME_DARK}">']
        assert 'data-theme-toggle' not in text and 'prefers-color-scheme' not in text
        assert 'lockup-horizontal-dark.png' in text and '-light.' not in text[text.index('<body>'):]
        assert f'<link rel="stylesheet" href="{stylesheet}">' in text and '<main id="main" class="marketing a-page">' in text
    for name in ('model-alpha', 'all'):
        text = (target / name / 'index.html').read_text()
        assert '<html lang="en">' in text and 'data-theme-fixed' not in text
        assert text.count('name="theme-color"') == 2 and 'data-theme-toggle' in text and 'lockup-horizontal-light.png' in text
        assert 'build-off.css' not in text and '<main id="main" class="marketing">' in text


def test_the_matches_do_not_change_the_model_pages_and_the_gallery(tmp_path):
    plain, target = built(tmp_path / 'plain'), built_matches(tmp_path, 1, 2)
    pages = sorted(file.relative_to(plain) for file in plain.glob('*/index.html'))
    assert pages
    for file in pages:
        assert (target / file).read_bytes() == (plain / file).read_bytes()


def test_the_main_page_has_no_breadcrumb_and_the_match_page_links_all_matches(tmp_path):
    target = built_matches(tmp_path, 1)
    main = (target / 'index.html').read_text()
    assert 'Home</a> /' not in main and 'pagehead' not in main and 'a-crumb' not in main
    assert '<p class="a-crumb"><a href="../">All matches</a></p>' in (target / 'match-1-cottage' / 'index.html').read_text()


def test_the_title_and_description_of_the_main_page(tmp_path):
    builds, _, ranked = fixture_rows()
    for numbers, description in (((), build_test_site.DESCRIPTION.format(n=len(ranked), b=len(builds))),
                                 ((1,), build_off_site.main_description(len(ranked)))):
        text = (built_matches(tmp_path / str(len(numbers)), *numbers) / 'index.html').read_text()
        assert '<title>AI Build-Off: can AI build LEGO sets from the instructions?</title>' in text
        assert f'<meta name="description" content="{build_test_site.e(description)}">' in text


def test_the_head_of_the_match_page(tmp_path):
    target = built_matches(tmp_path, 1)
    text = (target / 'match-1-cottage' / 'index.html').read_text()
    builds, _ = load(FIXTURES)
    first, second = (build_test_site.e(r['model_name']) for r in match_sides())
    address = f'{build_site.origin()}{build_site.site_base()}build-test/match-1-cottage/'
    assert f'<title>{first} vs {second}: the cottage 1 · Brick Work</title>' in text
    assert f'<link rel="canonical" href="{address}">' in text
    assert (f'<meta name="description" content="{first} and {second} build the same {builds[0]["pieces"]}-piece cottage 1 from the instructions. '
            'Watch the match and download the building steps.">') in text
    assert f'<meta property="og:image" content="{address}share-1.jpg">' in text
    assert (target / 'match-1-cottage' / 'share-1.jpg').is_file()


def test_every_link_of_the_main_and_match_pages_into_the_build_test_resolves(tmp_path):
    target = built_matches(tmp_path, 1, 2, 3).resolve()
    for file in (target / 'index.html', *sorted(target.glob('match-*/index.html'))):
        checked = 0
        for _, attrs in Images(file.read_text()).tags:
            for address in (attrs.get('href') or '', attrs.get('src') or ''):
                if not address or address.startswith(('http', '#', 'mailto:', 'data:')):
                    continue
                destination = (file.parent / unquote(address.partition('#')[0])).resolve()
                if destination.is_relative_to(target):
                    assert (destination / 'index.html' if destination.is_dir() else destination).is_file(), (file, address)
                    checked += 1
        assert checked > 5
    assert (target / 'build-off' / 'still-arena.webp').is_file()


def test_the_3d_buttons_of_the_match_page(tmp_path):
    sides = match_sides()
    data = data_with_models(tmp_path, runs=[r['run_id'] for r in sides], build='house-1')
    target = built_matches(tmp_path, 1, data=data)
    file = target / 'match-1-cottage' / 'index.html'
    text = file.read_text()
    found = buttons(text)
    assert [attrs['data-3d-id'] for attrs in found] == [r['run_id'] for r in sides]
    assert re.findall(r'<button [^>]*bt-3d-open[^>]*>.*?<span>(.*?)</span></button>', text) == [f'Turn {r["model_name"]} in 3D' for r in sides]
    for attrs in found:
        for address in (attrs['data-3d'], attrs['data-3d-inst']):
            assert address.startswith('../3d/') and (file.parent / address).resolve().is_file()
    assert text.count(DIALOG) == 1 and text.count(OPENER) == 1
    assert "import('../3d/build-test-3d.js')" in text and (target / '3d' / 'build-test-3d.js').is_file()
    assert 'Show mistakes' not in text
    run_file = data / 'runs' / f'{sides[1]["run_id"]}.json'
    run_file.write_text(json.dumps({**json.loads(run_file.read_text()), 'piece_marks': 'F'}))
    build_test(tmp_path / 'marked', data, tmp_path / 'ai-build-off')
    assert 'Show mistakes' in (tmp_path / 'marked' / 'build-test' / 'match-1-cottage' / 'index.html').read_text()


def test_the_3d_window_of_the_match_page_keeps_the_result_back(tmp_path):
    sides = match_sides()
    data = data_with_models(tmp_path, runs=[r['run_id'] for r in sides], build='house-1')
    for side in sides:
        run_file = data / 'runs' / f'{side["run_id"]}.json'
        run_file.write_text(json.dumps({**json.loads(run_file.read_text()), 'piece_marks': 'F'}))
    target = built_matches(tmp_path, 1, data=data)
    text = (target / 'match-1-cottage' / 'index.html').read_text()
    found = buttons(text)
    designer = next(b['designer'] for b in load(data)[0] if b['build_id'] == 'house-1')
    assert [attrs['data-3d-title'] for attrs in found] == [f'{r["model_name"]}, the cottage 1' for r in sides]
    assert [attrs['data-3d-mistakes'] for attrs in found] == ['off', 'off']
    assert [attrs['data-3d-files'] for attrs in found] == [designer, designer]
    window = text[text.index(DIALOG):text.index('</dialog>')]
    assert WINDOW_CREDIT in window and window.count('<span>Fully right</span>') == 1
    said = [re.sub('<[^>]+>', ' ', window.replace('<span>Fully right</span>', '')), *re.findall(r'aria-label="(.*?)"', window)]     # the key's own line is the exception
    said += re.findall(r'<button [^>]*bt-3d-open[^>]*>.*?<span>(.*?)</span></button>', text)
    for attrs in found:
        said += [attrs[f'data-3d-{name}'] for name in ('eyebrow', 'title', 'caption', 'inst-title', 'inst-caption')]
        assert 'aria-label' not in attrs and 'title' not in attrs
    for words in said:
        assert not re.search(r'\brun\b|\d+ of \d+|fully right', words, re.I), words
    for name in ('.', *(build_test_site.slug(r['model_name']) for r in sides)):     # everywhere else the window opens with the result, as before
        others = buttons((target / name / 'index.html').read_text())
        assert others and not [attrs for attrs in others if 'data-3d-mistakes' in attrs or 'data-3d-elevation' in attrs]
        titles = [attrs['data-3d-title'] for attrs in others if 'data-3d-only' not in attrs]
        assert titles and all(re.fullmatch(r'Run \d+: \d+ of \d+ fully right', title) for title in titles)
        assert all(attrs['data-3d-files'] for attrs in others)


def test_a_match_without_3d_models_has_no_dialog(tmp_path):
    data = data_with_models(tmp_path, runs=(), build='house-1')     # only the instructions have a model: the match page has no button for it
    text = (built_matches(tmp_path, 1, data=data) / 'match-1-cottage' / 'index.html').read_text()
    assert buttons(text) == [] and DIALOG not in text and OPENER not in text


def test_the_new_pages_ask_no_other_host(tmp_path):
    target = built_matches(tmp_path, 1, 2)

    def loaded(name):
        tags = Images((target / name).read_text()).tags
        assert not [tag for tag, _ in tags if tag in ('iframe', 'video', 'embed', 'object')]
        return [attrs.get(key) or '' for tag, attrs in tags if tag in ('script', 'img', 'link', 'source') for key in ('src', 'srcset', 'href')]

    def hosts(addresses):
        return {urlsplit(address).netloc for address in addresses} - {''}
    today = hosts(loaded('model-alpha/index.html'))
    for name in ('index.html', 'match-1-cottage/index.html', 'match-2-cottage/index.html'):
        addresses = loaded(name)
        assert hosts(addresses) <= today
        assert not [address for address in addresses if 'youtu' in address or 'ytimg' in address]


def test_the_published_site_shows_no_unpublished_match(monkeypatch, tmp_path):
    assert inspect.signature(build_site.build).parameters['preview_matches'].default is False
    assert inspect.signature(build_test).parameters['preview'].default is False
    calls = []

    def fake_build(out, preview_matches=False):
        calls.append(preview_matches)
        return out
    monkeypatch.setattr(build_site, 'build', fake_build)
    build_site.main([str(tmp_path)])
    build_site.main([str(tmp_path), '--preview-matches'])
    assert calls == [False, True]
    workflows = [file for file in (ROOT / '.github' / 'workflows').iterdir() if file.is_file()]
    assert workflows
    for file in workflows:
        text = file.read_text()
        assert 'preview-matches' not in text and 'preview_matches' not in text, file.name


class Recorded(Exception):
    """Stops the site build once the arguments of build_test are recorded."""


@pytest.mark.parametrize('given, preview', [({}, False), ({'preview_matches': False}, False), ({'preview_matches': True}, True)])
def test_the_site_build_passes_the_preview_switch_on(tmp_path, monkeypatch, given, preview):
    calls = []
    signature = inspect.signature(build_test)

    def fake_build_test(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        calls.append(bound.arguments)
        raise Recorded
    monkeypatch.setattr(build_test_site, 'build_test', fake_build_test)
    monkeypatch.setattr(build_site, 'has_build_test', lambda: True)
    for slow in ('build_docs', 'build_pages', 'write_avif'):
        monkeypatch.setattr(build_site, slow, lambda out: None)
    monkeypatch.setattr(videos_site, 'build', lambda out: None)
    monkeypatch.setattr(home_site, 'build', lambda out: None)
    with pytest.raises(Recorded):
        build_site.build(tmp_path / 'out', **given)
    assert [call['preview'] for call in calls] == [preview]
    assert calls[0]['matches'] == build_site.SITE / 'ai-build-off'


def test_a_missing_match_folder_is_an_error_before_anything_is_written(tmp_path):
    old = tmp_path / 'out' / 'build-test' / 'old.html'
    old.parent.mkdir(parents=True)
    old.write_text('kept')
    missing = tmp_path / 'no-such-folder'
    with pytest.raises(ValueError, match=re.escape(str(missing))):
        build_test(tmp_path / 'out', FIXTURES, missing)
    assert old.read_text() == 'kept'
    assert list((tmp_path / 'out').rglob('*')) == [old.parent, old]


def test_a_match_folder_without_matches_json_gives_the_page_without_matches(tmp_path):
    folder = match_folder(tmp_path, 1)
    (folder / 'matches.json').unlink()
    build_test(tmp_path / 'out', FIXTURES, folder, preview=True)
    target = tmp_path / 'out' / 'build-test'
    text = (target / 'index.html').read_text()
    assert '<h1 class="a-title">AI Build-Off</h1>' in text and 'class="a-board"' not in text
    assert not list(target.glob('match-*'))
    assert (target / 'build-off' / 'build-off.css').is_file()


def test_lastmod_watches_the_matches_for_the_pages_that_show_them(tmp_path, monkeypatch):
    shutil.copytree(FIXTURES, tmp_path / 'build-test')
    matches = str(match_folder(tmp_path, 1) / 'matches.json')
    monkeypatch.setattr(build_site, 'SITE', tmp_path)
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(stdout='false\n' if cmd[1] == 'rev-parse' else '2027-01-20\n')
    monkeypatch.setattr(build_site.subprocess, 'run', fake_run)
    for path, watched in (('build-test/', True), ('build-test/match-1-cottage/', True), ('build-test/model-alpha/', False), ('build-test/all/', False)):
        assert build_site.lastmod(path) == '2027-01-20'
        assert (matches in calls[-1]) == watched, path
        assert str(tmp_path / 'build-test' / 'builds.json') in calls[-1]
