"""The parts of the AI Build-Off pages (scripts/build_off_site.py), on a small world made from the build test's fixture data."""
import copy
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from scripts import build_off_site as off
from scripts import build_site, build_test_site

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / 'tests/fixtures/build_test'
SOURCE = build_site.SITE / 'ai-build-off'
EM_DASH = chr(0x2014)
VIDEO = 'https://www.youtube.com/watch?v=abc'
# The best score of each AI model on both builds; its first run is one piece worse.
SCORES = {'Alpha 1': 5, 'Beta 2': 4, 'Gamma 3': 3, 'Delta 4': 2, 'Epsilon 5': 1, 'Zeta 6': 1}
PIECE = '1 16 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n'


def ldr(*steps):
    return '0 Model\n' + ''.join(PIECE * n + '0 STEP\n' for n in steps)


def make_run(template, model, build, number, right):
    run_id = f'{build_test_site.slug(model)}-{build["build_id"]}-{number}'
    run = copy.deepcopy(template)
    for field in ('piece_marks', 'left_out_pieces', 'display_fit', 'cells'):
        run.pop(field, None)
    run.update(run_id=run_id, model_name=model, build_id=build['build_id'], pieces_total=build['pieces'], steps_before_first_mistake=0,
               fully_right=dict.fromkeys(('4', '8', '20'), right), place_any_colour=dict.fromkeys(('4', '8', '20'), right),
               model_3d=f'{run_id}.glb')
    return run


def entry(number=1, slug='match-1-car', **changes):
    return {'number': number, 'slug': slug, 'noun': 'car', 'build_id': 'car-9', 'runs': ['alpha-1-car-9-2', 'beta-2-car-9-2'], 'video': VIDEO,
            'length': '0:58', 'still': 'still.webp', 'share': 'share.jpg', 'wrong': 'The wheel is back to front.',
            'transcript': ['Welcome!', 'Bye.'], 'steps': ['step-1.webp', 'step-2.webp'], 'steps_pdf': 'steps.pdf', 'ldraw': 'car.ldr', **changes}


def without(data, *fields):
    return {key: value for key, value in data.items() if key not in fields}


@pytest.fixture
def world(tmp_path):
    fixture_builds, fixture_runs = build_test_site.load(FIXTURE)
    car, home = copy.deepcopy(fixture_builds[0]), copy.deepcopy(fixture_builds[0])
    car.update(build_id='car-9', name='Car 9', pieces=5, steps=2, designer='Paul', source='Idea Book 1, page 3')
    home.update(build_id='house-9', name='House 9', pieces=7, steps=3, designer='Paul', source='Idea Book 1, pages 4 to 6')
    builds = [car, home]
    runs = [make_run(fixture_runs[0], model, build, number, right - 2 + number)
            for model, right in SCORES.items() for build in builds for number in (1, 2)]
    folder = tmp_path / 'ai-build-off'
    folder.mkdir()
    for name in ('still.webp', 'next.webp', 'step-1.webp', 'step-2.webp', 'still-arena.webp'):
        Image.new('RGB', (32, 18), 'red').save(folder / name)
    for name in ('share.jpg', 'share-ai-build-off.jpg'):
        Image.new('RGB', (32, 18), 'red').save(folder / name)
    (folder / 'steps.pdf').write_bytes(b'%PDF-1.4\n')
    (folder / 'car.ldr').write_text(ldr(3, 2))
    (folder / 'build-off.css').write_text('#main{}')
    following = {'noun': 'house', 'build_id': 'house-9', 'models': ['Alpha 1', 'Gamma 3'], 'still': 'next.webp'}
    made = SimpleNamespace(folder=folder, builds=builds, runs=runs, following=following)

    def load(*matches, following=following):
        raw = {'matches': list(matches)}
        if following is not None:
            raw['next'] = following
        (folder / 'matches.json').write_text(json.dumps(raw))
        return off.load_matches(folder, builds, runs)

    def body(*matches, dialog='', **kwargs):
        data = load(*matches, **kwargs)
        return off.match_body(data['matches'][0], data, builds, runs, dialog)

    def run(run_id):
        return next(r for r in runs if r['run_id'] == run_id)
    made.load, made.body, made.run = load, body, run
    return made


# ---------------------------------------------------------------- data

def test_no_folder_or_no_file_gives_no_matches(world):
    empty = {'matches': [], 'next': None}
    assert off.load_matches(None, world.builds, world.runs) == empty
    assert off.load_matches(world.folder, world.builds, world.runs) == empty


def test_matches_come_newest_first_with_build_sides_and_folder(world):
    data = world.load(entry(), entry(3, 'match-3-car'), entry(2, 'match-2-car', runs=['beta-2-car-9-2', 'alpha-1-car-9-2']))
    assert [match['number'] for match in data['matches']] == [3, 2, 1]
    assert data['matches'][0]['build'] is world.builds[0]
    assert [run['model_name'] for run in data['matches'][1]['sides']] == ['Beta 2', 'Alpha 1']
    assert data['matches'][0]['folder'] == world.folder
    assert data['next']['build'] is world.builds[1]


def test_next_and_the_optional_fields_may_be_left_out(world):
    data = world.load(without(entry(), 'wrong', 'steps', 'steps_pdf', 'ldraw'), following=None)
    assert data['next'] is None
    assert len(data['matches']) == 1


@pytest.mark.parametrize('field', ['number', 'slug', 'noun', 'build_id', 'runs', 'video', 'length', 'still', 'share', 'transcript'])
def test_a_missing_match_field_is_an_error(world, field):
    with pytest.raises(ValueError, match=rf'matches\.json.*missing field {field}'):
        world.load(without(entry(), field))


@pytest.mark.parametrize('changes, message', [
    ({'score': 26}, 'unknown field score'),
    ({'number': 0}, 'number must be a positive'),
    ({'number': True}, 'number must be a positive'),
    ({'number': '1'}, 'number must be a positive'),
    ({'slug': 'Match-1'}, 'slug .* must be lowercase'),
    ({'slug': 'match--1'}, 'slug .* must be lowercase'),
    ({'slug': '-match'}, 'slug .* must be lowercase'),
    ({'slug': 7}, 'slug .* must be lowercase'),
    ({'slug': 'alpha-1'}, "page of the AI model 'Alpha 1'"),
    ({'slug': 'house-9'}, 'is a build id'),
    ({'noun': ' '}, 'noun must be a non-empty string'),
    ({'wrong': ''}, 'wrong must be a non-empty string'),
    ({'transcript': []}, 'transcript must be a non-empty list'),
    ({'transcript': 'Welcome!'}, 'transcript must be a non-empty list'),
    ({'transcript': ['Welcome!', '']}, 'transcript paragraph must be a non-empty string'),
    ({'length': '58'}, 'length .* must look like'),
    ({'length': '0:75'}, 'length .* must look like'),
    ({'length': 58}, 'length .* must look like'),
    ({'build_id': 'boat-1'}, "unknown build_id 'boat-1'"),
    ({'build_id': ['car-9']}, 'unknown build_id'),
    ({'runs': ['alpha-1-car-9-2']}, 'two different run ids'),
    ({'runs': ['alpha-1-car-9-2', 'alpha-1-car-9-2']}, 'two different run ids'),
    ({'runs': ['alpha-1-car-9-2', 3]}, 'two different run ids'),
    ({'runs': ['alpha-1-car-9-2', 'nobody-1']}, "unknown run 'nobody-1'"),
    ({'runs': ['alpha-1-car-9-2', 'beta-2-house-9-2']}, "is of the build 'house-9'"),
    ({'runs': ['alpha-1-car-9-2', 'alpha-1-car-9-1']}, 'both runs are of the AI model'),
    ({'runs': ['alpha-1-car-9-1', 'beta-2-car-9-2']}, "not the best run of Alpha 1, that is 'alpha-1-car-9-2'"),
    ({'still': 'img/still.webp'}, 'still .* plain file name'),
    ({'still': '.still.webp'}, 'still .* plain file name'),
    ({'still': 'sti\nll.webp'}, 'still .* plain file name'),
    ({'still': None}, 'still .* plain file name'),
    ({'still': 'share.jpg'}, r'still .* must end in \.webp'),
    ({'still': 'gone.webp'}, 'still gone.webp is missing'),
    ({'share': 'still.webp'}, r'share .* must end in \.jpg or \.png'),
    ({'steps_pdf': 'car.ldr'}, r'steps_pdf .* must end in \.pdf'),
    ({'ldraw': 'steps.pdf'}, r'ldraw .* must end in \.ldr'),
    ({'steps': ['step-1.webp']}, 'steps must be a list of 2 pictures'),
    ({'steps': 'step-1.webp'}, 'steps must be a list of 2 pictures'),
    ({'steps': ['step-1.webp', 'share.jpg']}, r'steps .* must end in \.webp'),
    ({'start_angles': 72}, 'start_angles must be an object, got 72'),
    ({'start_angles': None}, 'start_angles must be an object'),
    ({'start_angles': [['beta-2-car-9-2', 72]]}, 'start_angles must be an object'),
    ({'start_angles': {'nobody-1': 72}}, "start_angles names the run 'nobody-1', which is not in this match"),
    ({'start_angles': {'beta-2-car-9-1': 72}}, "start_angles names the run 'beta-2-car-9-1', which is not in this match"),
    *(({'start_angles': {'beta-2-car-9-2': bad}}, "start_angles of 'beta-2-car-9-2' must be whole degrees from 0 to 85")
      for bad in (-1, 86, 72.5, 72.0, '72', True, None)),
])
def test_a_wrong_match_is_an_error_that_names_file_and_match(world, changes, message):
    with pytest.raises(ValueError, match=message) as error:
        world.load(entry(**changes))
    assert 'matches.json, match ' in str(error.value)


@pytest.mark.parametrize('angles', [{}, {'beta-2-car-9-2': 0}, {'beta-2-car-9-2': 85}, {'alpha-1-car-9-2': 30, 'beta-2-car-9-2': 72}])
def test_start_angles_are_whole_degrees_by_run(world, angles):
    assert world.load(entry(start_angles=angles))['matches'][0]['start_angles'] == angles


@pytest.mark.parametrize('video', ['', 'https://www.youtube.com/watch?v=aB3-_x', 'https://youtu.be/aB3-_x', 'https://www.youtube.com/shorts/aB3-_x',
                                   'https://www.youtube.com/watch?v=abc&t=5s', 'https://www.youtube.com/watch?v=abc#t=5', 'https://youtu.be/abc?si=abc',
                                   'https://www.youtube.com/shorts/abc?si=abc'])
def test_a_video_is_empty_or_a_youtube_video(world, video):
    assert world.load(entry(video=video))['matches'][0]['video'] == video


@pytest.mark.parametrize('video', [
    'https://', 'https://?x', 'https://#f', 'https://example.com/watch?v=abc', 'https://www.youtube.com.example.com/watch?v=abc',
    'https://www.youtube.com/watch?v=', 'https://www.youtube.com/watch?v=&t=5s', 'https://www.youtube.com/watch', 'https://youtu.be/',
    'https://youtu.be/?si=abc', 'https://www.youtube.com/shorts/', 'https://www.youtube.com/@brick-work', 'http://www.youtube.com/watch?v=abc',
    'https://www.youtube.com/watch?v=abc/x', 'https://www.youtube.com/watch?v=abc&t=5s x', ' https://youtu.be/abc', 'https://youtu.be/abc\n', ' ',
    None, 7, ['https://youtu.be/abc'],
])
def test_any_other_video_is_an_error(world, video):
    with pytest.raises(ValueError, match='matches.json, match 1: video .* must be empty or a YouTube video address'):
        world.load(entry(video=video))


@pytest.mark.parametrize('name', ['all', 'results', 'how', 'score', 'cost', 'main', 'img', 'logos', '3d', 'build-test', 'build-off'])
def test_reserved_slugs(world, name):
    with pytest.raises(ValueError, match='is reserved'):
        world.load(entry(slug=name))


def test_number_and_slug_are_unique(world):
    with pytest.raises(ValueError, match='duplicate number 1'):
        world.load(entry(), entry(1, 'match-2-car'))
    with pytest.raises(ValueError, match="duplicate slug 'match-1-car'"):
        world.load(entry(), entry(2))


def test_an_unpublished_match_is_checked_too(world):
    with pytest.raises(ValueError, match='length'):
        world.load(entry(video='', length='soon'))


def test_files_must_be_regular_files(world):
    (world.folder / 'link.webp').symlink_to(world.folder / 'still.webp')
    (world.folder / 'dir.webp').mkdir()
    with pytest.raises(ValueError, match='must not be a symlink'):
        world.load(entry(still='link.webp'))
    with pytest.raises(ValueError, match='is missing'):
        world.load(entry(still='dir.webp'))


def test_steps_need_the_ldraw_file(world):
    with pytest.raises(ValueError, match='steps needs ldraw'):
        world.load(without(entry(), 'ldraw'))


@pytest.mark.parametrize('steps, message', [((3, 3), 'has 6 pieces but car-9 has 5'), ((5,), 'has 1 steps with pieces but car-9 has 2')])
def test_the_ldraw_file_must_fit_the_build(world, steps, message):
    (world.folder / 'car.ldr').write_text(ldr(*steps))
    with pytest.raises(ValueError, match=message):
        world.load(entry())


def test_an_ldraw_step_without_pieces_does_not_count(world):
    (world.folder / 'car.ldr').write_text(ldr(3, 0, 2))
    assert off.ldraw_steps(world.folder / 'car.ldr') == [3, 2]
    assert world.load(entry())['matches']


@pytest.mark.parametrize('raw, message', [
    ('[]', 'must be an object'),
    ('{}', 'missing field matches'),
    ('{"matches": {}}', 'matches must be a list'),
    ('{"matches": [], "later": 1}', 'unknown field later'),
    ('{"matches": [3]}', 'entry 1 of matches: must be an object'),
    ('{"matches": [', 'not valid JSON'),
])
def test_a_wrong_top_level_is_an_error(world, raw, message):
    (world.folder / 'matches.json').write_text(raw)
    with pytest.raises(ValueError, match=message) as error:
        off.load_matches(world.folder, world.builds, world.runs)
    assert 'matches.json' in str(error.value)


@pytest.mark.parametrize('changes, message', [
    ({'date': 'soon'}, 'unknown field date'),
    ({'noun': ''}, 'noun must be'),
    ({'build_id': 'boat-1'}, 'unknown build_id'),
    ({'models': ['Alpha 1']}, 'two different AI models'),
    ({'models': ['Alpha 1', 'Alpha 1']}, 'two different AI models'),
    ({'models': ['Alpha 1', 'Nobody']}, "unknown AI model 'Nobody'"),
    ({'still': 'gone.webp'}, 'is missing'),
])
def test_a_wrong_next_is_an_error(world, changes, message):
    with pytest.raises(ValueError, match=message) as error:
        world.load(entry(), following={**world.following, **changes})
    assert 'matches.json, next' in str(error.value)


@pytest.mark.parametrize('field', ['noun', 'build_id', 'models', 'still'])
def test_a_missing_next_field_is_an_error(world, field):
    with pytest.raises(ValueError, match=f'missing field {field}'):
        world.load(entry(), following=without(world.following, field))


def test_the_real_matches_load_against_the_real_data():
    builds, runs = build_test_site.load(build_site.SITE / 'build-test')
    data = off.load_matches(SOURCE, builds, runs)
    assert data['matches']
    assert all(match['video'] == '' or match['video'].startswith('https://') for match in data['matches'])
    for match in data['matches']:
        assert EM_DASH not in off.match_body(match, data, builds, runs, '')
    first = next(match for match in data['matches'] if match['number'] == 1)
    assert [run['run_id'] for run in first['sides']] == ['gpt-6.2-sol-car-2-3', 'opus-5-6-car-2-2']
    assert first['noun'] == 'car' and first['build']['pieces'] == 26
    assert off.scores_of(first) == [26, 25]
    assert first['start_angles'] == {'opus-5-6-car-2-2': 72}
    second = next(match for match in data['matches'] if match['number'] == 2)
    assert [run['run_id'] for run in second['sides']] == ['gpt-6.2-sol-house-1-1', 'sonnet-5-6-house-1-1']
    assert second['noun'] == 'house' and second['build']['pieces'] == 161
    assert off.scores_of(second) == [36, 40]
    assert data['next'] is None


def test_the_real_share_picture_is_the_one_of_match_1():
    raw = json.loads((SOURCE / 'matches.json').read_text(encoding='utf-8'))
    assert next(match for match in raw['matches'] if match['number'] == 1)['share'] == off.SHARE == 'share-ai-build-off.jpg'
    with Image.open(SOURCE / off.SHARE) as image:
        assert (image.format, image.size) == ('JPEG', (1200, 630))


def test_the_real_list_of_the_best_at_the_car():
    builds, runs = build_test_site.load(build_site.SITE / 'build-test')
    text = off.best_section({'noun': 'car', 'build_id': 'car-2'}, builds, runs)
    assert re.findall(r'<li><i>(.*?)</i><span>(.*?)</span>', text) == [
        ('=1', 'GPT-6.2 Sol'), ('=1', 'GPT-6.2 Sol Pro'), ('3', 'Opus 5.6'), ('4', 'Sonnet 5.6'), ('5', 'GPT-6.1 Terra Pro')]


def test_published_and_preview(world):
    data = world.load(entry(), entry(2, 'match-2-car', video=''))
    assert [match['number'] for match in off.published(data)] == [1]
    assert [match['number'] for match in off.published(data, preview=True)] == [2, 1]


def test_watch_url(world):
    unpublished, shown = world.load(entry(), entry(2, 'match-2-car', video=''))['matches']
    assert off.watch_url(shown) == VIDEO
    assert off.watch_url(unpublished) == build_site.CHANNEL_URL
    assert 'href=""' not in off.hero_main([unpublished, shown]) + off.earlier([shown, unpublished])


# ---------------------------------------------------------------- blocks

@pytest.mark.parametrize('scores, text, classes', [((5, 4), 'Alpha 1 wins', ('<b class="w">5</b>', '<b>4</b>')),
                                                    ((3, 4), 'Beta 2 wins', ('<b>3</b>', '<b class="w">4</b>')),
                                                    ((4, 4), 'A draw', ('<b>4</b>', '<b>4</b>'))])
def test_the_winner_comes_from_the_runs(world, scores, text, classes):
    for run_id, score in zip(('alpha-1-car-9-2', 'beta-2-car-9-2'), scores):
        world.run(run_id)['fully_right']['4'] = score
    for run_id in ('alpha-1-car-9-1', 'beta-2-car-9-1'):
        world.run(run_id)['fully_right']['4'] = 0
    match = world.load(entry())['matches'][0]
    assert off.winner(match) == text
    assert f'<div class="a-win"><b>{text}</b></div>' in off.board(match, '', '')
    line = off.row(match, '')
    assert f'<span class="a-sc">{classes[0]}{classes[1]}</span>' in line
    assert line.count(' w"') == (0 if text == 'A draw' else 1)


def test_the_board(world):
    match = world.load(entry())['matches'][0]
    text = off.board(match, '../', 'ACTS')
    assert '<b>Match 1: the car</b><span>5 pieces, 2 steps</span>' in text
    assert 'aria-label="Watch match 1, 0:58"' in text
    assert f'<a class="a-vid" href="{VIDEO}" data-yt="abc" ' in text
    assert '<img src="../match-1-car/still.webp" alt="" width="32" height="18">' in text
    assert '<details class="a-res">' in text
    assert 'target=' not in text
    assert '<div class="a-acts">ACTS</div><p class="a-credit">Files by Paul, with the permission of ' in text
    assert '<span class="a-nb">AI-generated voice.</span>' in text
    match['build'].update(pieces=1, steps=1)
    assert '<span>1 piece, 1 step</span>' in off.board(match, '', '')


def test_the_main_hero(world):
    matches = world.load(entry(), entry(2, 'match-2-car'))['matches']
    text = off.hero_main(matches, extra='<p>EXTRA</p>')
    assert text.index('<h1 class="a-title">AI Build-Off</h1>') < text.index('Who builds it right?') < text.index('EXTRA') < text.index('a-board')
    assert 'Match 2: the car' in text and 'Match 1' not in text
    assert f'<a class="a-btn gold" href="{VIDEO}" data-yt="abc">Watch the match</a>' in text
    assert '<a class="a-btn" href="match-2-car/#build">Build the car yourself</a>' in text
    assert f'<a class="a-link" href="{build_site.CHANNEL_URL}">Subscribe on YouTube</a>' in text


def test_the_main_hero_without_a_match_or_without_a_build_section(world):
    text = off.hero_main([])
    assert '<h1' in text and 'a-lede' in text
    assert 'a-board' not in text and '<a ' not in text
    bare = world.load(without(entry(), 'steps', 'steps_pdf', 'ldraw'))['matches']
    assert 'yourself' not in off.hero_main(bare)


@pytest.mark.parametrize('number', [1, 2, 3])
def test_earlier_matches(world, number):
    matches = world.load(*(entry(n, f'match-{n}-car') for n in range(1, number + 1)))['matches']
    text = off.earlier(matches)
    assert text.count('class="a-row"') == number - 1
    if number == 1:
        assert text == ''
        return
    assert '<h2 class="a-h">Earlier matches</h2>' in text
    assert f'href="match-{number}-car/"' not in text
    assert re.findall(r'class="a-link" href="([^"]+)"', text) == [f'match-{n}-car/' for n in range(number - 1, 0, -1)]
    assert 'aria-label="Watch match 1, 0:58"' in text
    assert 'aria-label="Match page: Alpha 1 vs Beta 2: the car"' in text


def test_the_next_block(world):
    text = off.next_block(world.load(entry()), '../')
    assert '<img src="../build-off/next.webp" alt="The house on the arena floor" width="32" height="18">' in text
    assert '<h2 class="a-h">Next: the house</h2><p class="a-sub">Alpha 1 vs Gamma 3. 7 pieces in 3 steps.</p>' in text
    assert 'AI-generated voice' not in text
    assert off.next_block({'matches': [], 'next': None}, '') == ''


def test_the_fixed_blocks():
    assert 'href="../demo/collection/sets/">Try the demo</a>' in off.demo_strip('../')
    how = off.how_block()
    assert re.findall(r'<li><b>(.*?)</b>', how) == ['Same start', 'One answer', 'We build it']
    assert off.BEST_RUN_NOTE in how
    assert off.section('lit', 'T', '', 'B', id='x') == '<div class="a-sec lit" id="x"><div><div><h2 class="a-h">T</h2></div>B</div></div>'
    assert '<p class="a-sub">S</p>' in off.section('', 'T', 'S', '')


# ---------------------------------------------------------------- the match page

def test_the_headings_of_the_match_page(world):
    text = world.body(entry(), dialog='<dialog></dialog>')
    assert re.findall(r'<h([123])[^>]*>(.*?)</h\1>', text) == [
        ('1', 'Alpha 1 vs Beta 2: the car'), ('2', 'Build the car yourself'), ('3', 'The building steps'), ('3', 'The correct model'),
        ('3', 'How the test works'), ('2', 'Best at the car'), ('2', 'Transcript'), ('2', 'Next: the house')]
    assert text.endswith('<dialog></dialog></div>')
    assert text.count('<div') == text.count('</div>')


def test_the_buttons_of_the_match_page(world):
    text = world.body(entry())
    acts = text[text.index('<div class="a-acts">'):text.index('<p class="a-credit">')]
    labels = [re.sub('<[^>]+>', '', found) for found in re.findall(r'<(?:a|button)\b.*?</(?:a|button)>', acts)]
    assert labels == ['Watch the match', 'Turn Alpha 1 in 3D', 'Turn Beta 2 in 3D', 'Build the car yourself']
    assert acts.count('class="a-btn bt-3d-open js-only"') == 2
    assert 'data-3d="../3d/alpha-1-car-9-2.glb"' in acts
    assert re.findall(r'data-3d-title="(.*?)"', acts) == ['Alpha 1, the car', 'Beta 2, the car']
    assert re.findall(r'data-3d-caption="(.*?)"', acts) == [
        f'Built by {model} from the instructions. Brick Work does not build models.' for model in ('Alpha 1', 'Beta 2')]
    assert acts.count(' data-3d-mistakes="off"') == 2 and acts.count(' data-3d-files="Paul"') == 2
    assert 'fully right' not in acts and 'data-3d-elevation' not in acts
    assert '<a class="a-link" href="#build">' in acts
    assert '<p class="a-crumb"><a href="../">All matches</a></p>' in text


def test_the_start_angle_is_on_the_button_of_its_run_only(world):
    text = world.body(entry(start_angles={'beta-2-car-9-2': 72}))
    first, second = re.findall(r'<button [^>]*>', text)
    assert 'data-3d-id="alpha-1-car-9-2"' in first and 'data-3d-elevation' not in first
    assert 'data-3d-id="beta-2-car-9-2"' in second and ' data-3d-elevation="72"' in second
    assert ' data-3d-elevation="0"' in world.body(entry(start_angles={'alpha-1-car-9-2': 0}))


def test_a_run_without_a_3d_model_has_no_button(world):
    world.run('alpha-1-car-9-2')['model_3d'] = None
    text = world.body(entry())
    assert 'Turn Alpha 1 in 3D' not in text
    assert 'Turn Beta 2 in 3D' in text


def test_the_steps_and_the_downloads(world):
    (world.folder / 'car.ldr').write_text(ldr(4, 1))
    text = world.body(entry())
    assert '<figcaption>Step 1: 4 pieces</figcaption>' in text
    assert '<figcaption>Step 2: 1 piece</figcaption>' in text
    assert '<img src="step-1.webp" alt="Step 1" width="32" height="18">' in text
    assert '<a class="a-btn gold" href="steps.pdf" download>Download PDF</a>' in text
    assert '<a class="a-btn gold" href="car.ldr" download>Download LDraw file</a>' in text
    assert 'All 2 steps, the same pictures the AI models got.' in text
    assert 'LDraw file with 5 pieces.' in text
    assert 'It does not hold the car and the house' in text


def test_the_code_card_names_one_noun_without_another_one(world):
    assert 'It does not hold the car.' in world.body(entry(), following=None)
    assert 'It does not hold the car.' in world.body(entry(), following={**world.following, 'noun': 'car'})


def test_the_optional_parts_are_left_out(world):
    bare = world.body(without(entry(), 'wrong', 'steps', 'steps_pdf', 'ldraw'), following=None)
    for part in ('Wrong piece', 'id="build"', '#build', 'yourself', 'Pink marks', 'Download', 'Next:', 'MIT licence'):
        assert part not in bare
    assert off.BEST_RUN_NOTE in bare
    pdf_only = world.body(without(entry(), 'steps', 'ldraw'))
    assert 'id="build"' in pdf_only and 'Download PDF' in pdf_only
    assert 'Pink marks' not in pdf_only and 'a-steps' not in pdf_only and 'Download LDraw file' not in pdf_only
    ldraw_only = world.body(without(entry(), 'steps', 'steps_pdf'))
    assert 'Download LDraw file' in ldraw_only and 'Download PDF' not in ldraw_only


def test_best_at_the_build(world):
    text = world.body(entry())
    assert 'The five best of 6 AI models, pieces fully right.' in text
    listed = re.findall(r'<li><i>(.*?)</i><span>(.*?)</span><b>(.*?)</b></li>', text)
    assert listed == [('1', 'Alpha 1', '100%'), ('2', 'Beta 2', '80%'), ('3', 'Gamma 3', '60%'), ('4', 'Delta 4', '40%'), ('=5', 'Epsilon 5', '20%')]
    assert '<a class="a-link" href="../#results">Full league table</a>' in text
    world.runs[:] = [run for run in world.runs if run['model_name'] != 'Zeta 6']
    assert 'All 5 AI models, pieces fully right.' in world.body(entry())


def test_a_model_with_one_run_of_each_build_is_ranked_among_the_others(world):
    world.runs[:] = [run for run in world.runs if run['model_name'] != 'Gamma 3' or run['run_id'].endswith('-2')]
    assert build_test_site.single_models(world.builds, world.runs) == {'Gamma 3'}
    text = world.body(entry())
    assert 'The five best of 6 AI models, pieces fully right.' in text
    assert re.findall(r'<li><i>(.*?)</i><span>(.*?)</span>', text) == [
        ('1', 'Alpha 1'), ('2', 'Beta 2'), ('3', 'Gamma 3'), ('4', 'Delta 4'), ('=5', 'Epsilon 5')]


def test_the_closing_credits(world):
    assert 'Car 9 and House 9 from Idea Book 1. Files by Paul, with the permission of' in world.body(entry())
    assert 'Car 9 from Idea Book 1. Files by Paul, with' in world.body(entry(), following=None)
    world.builds[1]['designer'] = 'Mary'
    assert 'Files by Paul and Mary, with the permission of' in world.body(entry())


def test_values_are_escaped(world):
    for run in world.runs:
        if run['model_name'] == 'Alpha 1':
            run['model_name'] = 'Al<pha "1"'
    world.builds[0].update(name='Car <9>', designer='P<aul')
    following = {**world.following, 'models': ['Al<pha "1"', 'Gamma 3'], 'noun': 'ho<use'}
    data = world.load(entry(noun='c<ar', wrong='wr<ong', transcript=['tr<anscript']), entry(2, 'match-2-car'), following=following)
    match = data['matches'][1]
    text = (off.match_body(match, data, world.builds, world.runs, '') + off.hero_main([match]) + off.earlier(data['matches']))
    for raw in ('Al<pha', 'P<aul', 'Car <9', 'ho<use', 'c<ar', 'wr<ong', 'tr<anscript', 'pha "1"'):
        assert raw not in text
        assert build_test_site.e(raw) in text


# ---------------------------------------------------------------- texts

def test_the_descriptions(world):
    assert off.main_description(18) == ('Two AI models build the same LEGO model from the instructions. '
                                        'Watch the match and see how 18 AI models did in the full test.')
    full, no_pdf = entry(), without(entry(), 'steps_pdf')
    start = 'Alpha 1 and Beta 2 build the same 5-piece car from the instructions. '

    def description(raw):
        return off.match_description(world.load(raw)['matches'][0])
    assert description(full) == start + 'Watch the match, turn both builds in 3D and download the building steps.'
    assert description(no_pdf) == start + 'Watch the match and turn both builds in 3D.'
    world.run('beta-2-car-9-2')['model_3d'] = None
    assert description(full) == start + 'Watch the match and download the building steps.'
    assert description(no_pdf) == start + 'Watch the match.'


@pytest.mark.parametrize('video, found', [
    ('https://www.youtube.com/watch?v=aB3-_x&t=5s', ' data-yt="aB3-_x"'), ('https://youtu.be/aB3-_x?si=q', ' data-yt="aB3-_x"'),
    ('https://www.youtube.com/shorts/aB3-_x', ' data-yt="aB3-_x"'), ('', '')])
def test_the_player_knows_the_video(video, found):
    assert off.play_data({'video': video}) == found


def test_a_row_leads_to_the_match_page(world):
    line = off.row(world.load(entry())['matches'][0], '')
    assert '<a class="a-vid" href="match-1-car/" aria-label="Watch match 1, 0:58">' in line
    assert 'youtube' not in line


def test_the_title(world):
    assert off.match_title(world.load(entry())['matches'][0]) == 'Alpha 1 vs Beta 2: the car'


def test_the_pages_load_nothing_from_elsewhere(world):
    data = world.load(entry(), entry(2, 'match-2-car', video=''))
    matches = data['matches']
    text = ''.join([off.hero_main(matches), off.demo_strip('../'), off.earlier(matches), off.next_block(data, ''), off.how_block(),
                    *(off.match_body(match, data, world.builds, world.runs, '') for match in matches),
                    *(off.match_description(match) for match in matches), off.main_description(6)])
    assert '<iframe' not in text
    assert '<script src="http' not in text
    assert 'style="' not in text
    assert 'src="http' not in text
    assert 'youtube.com' not in re.sub(r'<a [^>]*href="https://www\.youtube\.com/[^"]*"', '', text)
    assert 'youtu.be' not in text
    assert EM_DASH not in text


# ---------------------------------------------------------------- files

def files_in(folder):
    return {file.relative_to(folder).as_posix() for file in folder.rglob('*') if file.is_file()}


def test_only_the_files_of_the_shown_matches_are_copied(world, tmp_path):
    Image.new('RGB', (32, 18), 'blue').save(world.folder / 'secret.webp')
    data = world.load(entry(), entry(2, 'match-2-car', video='', still='secret.webp'))
    target = tmp_path / 'out' / 'build-test'
    off.copy_assets(target, world.folder, off.published(data), data)
    assert files_in(target) == {'build-off/build-off.css', 'build-off/still-arena.webp', 'build-off/share-ai-build-off.jpg', 'build-off/next.webp'} | {
        f'match-1-car/{name}' for name in ('still.webp', 'share.jpg', 'step-1.webp', 'step-2.webp', 'steps.pdf', 'car.ldr')}


def test_the_shared_files_are_copied_without_a_match(world, tmp_path):
    target = tmp_path / 'out'
    off.copy_assets(target, world.folder, [], {'matches': [], 'next': None})
    assert files_in(target) == {'build-off/build-off.css', 'build-off/still-arena.webp', 'build-off/share-ai-build-off.jpg'}


def test_the_stylesheet():
    css = (SOURCE / 'build-off.css').read_text(encoding='utf-8')
    for banned in ('!important', 'http', 'data:', '@import', EM_DASH, 'a-logo', 'data-theme-toggle'):
        assert banned not in css
    assert set(re.findall(r'url\(([^)]*)\)', css)) == {'still-arena.webp'}
    assert css.count('{') == css.count('}')


def test_no_em_dash_in_the_sources():
    for file in (SOURCE / 'matches.json', ROOT / 'scripts/build_off_site.py'):
        assert EM_DASH not in file.read_text(encoding='utf-8')


# ---------------------------------------------------------------- the buttons of build_test_site

def test_the_3d_button_takes_a_label_and_a_class(world):
    build, run = world.builds[0], world.run('alpha-1-car-9-2')
    plain = build_test_site.run_button(build, run, 'Alpha 1', 2, '')
    assert plain.startswith('<button type="button" class="btn bt-3d-open js-only" data-3d-id="alpha-1-car-9-2" ')
    assert plain.endswith('</svg><span>Turn in 3D</span></button>')
    named = build_test_site.run_button(build, run, 'Alpha 1', 2, '', label='Turn A<1 in 3D', cls='a-btn')
    assert named == plain.replace('class="btn ', 'class="a-btn ').replace('<span>Turn in 3D</span>', '<span>Turn A&lt;1 in 3D</span>')
