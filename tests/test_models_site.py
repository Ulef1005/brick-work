"""Checks for scripts/models_site.py, the 3D model list, token resolution and asset build."""
import html as html_mod
import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from scripts import build_site, home_site, models_site

EXPECTED_MODELS = [
    ('6085-1', "Black Monarch's Castle", 'Stefan Frenz', 1619, 'CC BY 2.0'),
    ('10182-1', 'Cafe Corner', 'Max Martin Richter', 997, 'CC BY 2.0'),
    ('6285-1', 'Black Seas Barracuda', 'Philippe Hurbain', 1512, 'CC BY 2.0'),
    ('924-1', 'Space Transporter', 'Willy Tschager', 118, 'CC BY 2.0'),
    ('5770-1', 'Lighthouse Island', 'Takeshi Takahashi', 1735, 'CC BY 2.0'),
    ('31028-1', 'Sea Plane', 'Merlijn Wissink', 287, 'CC BY 2.0'),
    ('21028-1', 'New York City', 'Damien Roux', 284, 'CC BY 2.0'),
]


def _assert_balanced_divs(markup):
    class Counter(HTMLParser):
        def __init__(self):
            super().__init__()
            self.depth = 0
            self.min_depth = 0

        def handle_starttag(self, tag, attrs):
            if tag == 'div':
                self.depth += 1

        def handle_endtag(self, tag):
            if tag == 'div':
                self.depth -= 1
                self.min_depth = min(self.min_depth, self.depth)

    counter = Counter()
    counter.feed(markup)
    assert counter.min_depth == 0
    assert counter.depth == 0


def test_models_list_order_and_files():
    models = models_site.load_models()
    got = [(m['number'], m['name'], m['author'], m['omr'], m['licence']) for m in models]
    assert got == EXPECTED_MODELS
    for model in models:
        number = model['number']
        assert (models_site.MODELS_DIR / f'{number}.webp').is_file()
        assert (models_site.MODELS_DIR / f'{number}-still.webp').is_file()
        assert models_site.glb_path(number).is_file()


@pytest.mark.parametrize('payload', [
    [],
    {'not': 'a list'},
    [{'number': '', 'name': 'A', 'author': 'B', 'omr': 1, 'licence': 'CC BY 2.0'}],
    [{'number': '1', 'name': '', 'author': 'B', 'omr': 1, 'licence': 'CC BY 2.0'}],
    [{'number': '1', 'name': 'A', 'author': '', 'omr': 1, 'licence': 'CC BY 2.0'}],
    [{'number': '1', 'name': 'A', 'author': 'B', 'omr': 1, 'licence': ''}],
    [{'number': '1', 'name': 'A', 'author': 'B', 'omr': 1, 'licence': 'CC BY-NC 4.0'}],
    [{'number': '1', 'name': 'A', 'author': 'B', 'omr': '1', 'licence': 'CC BY 2.0'}],
    [{'number': '1', 'name': 'A', 'author': 'B', 'omr': True, 'licence': 'CC BY 2.0'}],
    [{'number': '1', 'name': 'A', 'author': 'B', 'omr': 0, 'licence': 'CC BY 2.0'}],
    [
        {'number': '1', 'name': 'A', 'author': 'B', 'omr': 1, 'licence': 'CC BY 2.0'},
        {'number': '1', 'name': 'C', 'author': 'D', 'omr': 2, 'licence': 'CC BY 2.0'},
    ],
])
def test_load_models_rejects_bad_lists(tmp_path, payload):
    (tmp_path / 'models.json').write_text(json.dumps(payload), encoding='utf-8')
    with pytest.raises(ValueError):
        models_site.load_models(tmp_path)


def test_markup_all_token_kinds():
    single_model = models_site.markup('model:6085-1', '../')
    _assert_balanced_divs(single_model)
    assert 'id=' not in single_model
    assert 'data-v3="model"' in single_model
    assert 'data-n="6085-1"' in single_model
    assert '../assets/models3d/6085-1-still.webp' in single_model
    assert 'width="900" height="760"' in single_model
    assert 'class="v3-mt"' not in single_model
    assert 'class="v3-sw"' not in single_model
    assert html_mod.unescape(single_model).find("Black Monarch's Castle, set 6085-1") != -1

    with_model_tiles = models_site.markup('models:924-1', '../')
    _assert_balanced_divs(with_model_tiles)
    assert 'id=' not in with_model_tiles
    assert 'data-v3="model" data-n="924-1"' in with_model_tiles
    assert '../assets/models3d/924-1-still.webp' in with_model_tiles
    tiles = re.findall(r'<div class="v3-t" data-n="([^"]+)" data-t="([^"]+)"><img src="([^"]+)" width="(\d+)" height="(\d+)" alt=""', with_model_tiles)
    assert len(tiles) == 7
    assert [t[0] for t in tiles] == [m[0] for m in EXPECTED_MODELS]
    assert all(int(t[3]) > 0 and int(t[4]) > 0 for t in tiles)

    single_part = models_site.markup('part:3001', '')
    _assert_balanced_divs(single_part)
    assert 'id=' not in single_part
    assert 'data-v3="part" data-n="3001"' in single_part
    assert 'assets/parts/3001.webp' in single_part
    assert 'width="320" height="320"' in single_part
    assert 'class="v3-sw" role="group" aria-label="Colour" hidden' in single_part
    assert len(re.findall(r'<span class="v3-s" data-c="', single_part)) == 7
    assert 'class="v3-pt"' not in single_part

    all_parts = models_site.markup('parts:3001', '')
    _assert_balanced_divs(all_parts)
    assert 'id=' not in all_parts
    assert len(re.findall(r'<div class="v3-t" data-n="', all_parts)) == 36
    assert len(re.findall(r'<span class="v3-s" data-c="', all_parts)) == 7

    five_parts = models_site.markup('parts:3001:5', '')
    _assert_balanced_divs(five_parts)
    assert 'id=' not in five_parts
    assert len(re.findall(r'<div class="v3-t" data-n="', five_parts)) == 5
    assert len(re.findall(r'<span class="v3-s" data-c="', five_parts)) == 7


@pytest.mark.parametrize('token', [
    'model:',
    'model:9999-1',
    'models:',
    'models:9999-1',
    'part:',
    'part:9999',
    'parts:3001:x',
    'parts:3001:0',
    'parts:3001:-1',
    'parts:3001:',
    'unknown:6085-1',
])
def test_bad_tokens_raise_value_error(token):
    with pytest.raises(ValueError, match=re.escape(token)):
        models_site.markup(token, '')


def test_fill_resolves_3d_tokens_and_existing_tokens():
    sample_pic = next((build_site.SITE / 'img').glob('*-light.png')).name.removesuffix('-light.png')
    filled = build_site.fill('{up}|{pic:' + sample_pic + '|Sample}|{model:924-1}', '../')
    assert filled.startswith('../|<picture>')
    assert 'data-v3="model" data-n="924-1"' in filled

    with pytest.raises(ValueError, match=r'model:'):
        build_site.fill('{model:}', '../')
    with pytest.raises(ValueError, match=r'parts:3001:x'):
        build_site.fill('{parts:3001:x}', '../')


def test_page_head_and_credit_only_when_used():
    plain = build_site.page('Plain', '<p>Hello</p>', 1, current=None, path='plain/')
    assert 'viewer3d' not in plain
    assert 'type="importmap"' not in plain
    assert 'three.module.min.js' not in plain
    assert 'v3-credit' not in plain

    one_model_body = build_site.fill('{model:924-1}', '../')
    one_model_page = build_site.page('One', one_model_body, 1, current=None, path='one/')
    assert '../assets/viewer3d.css' in one_model_page
    assert '../assets/viewer3d.js' in one_model_page
    importmap = re.search(r'<script type="importmap">(.*?)</script>', one_model_page, re.S)
    assert importmap
    assert json.loads(importmap[1])['imports'] == {
        'three': '../build-test/3d/three/build/three.module.min.js',
        'three/addons/': '../build-test/3d/three/examples/jsm/',
    }
    credits = re.findall(r'<p class="small muted fine v3-credit">.*?</p>', one_model_page, re.S)
    assert len(credits) == 1
    assert 'Space Transporter (924-1) by Willy Tschager' in credits[0]
    assert 'Cafe Corner' not in credits[0]
    assert 'https://creativecommons.org/licenses/by/2.0/' in credits[0]
    assert 'href="../assets/models3d/CREDITS.txt"' in credits[0]
    assert 'Parts: LDraw.org Parts Library' in credits[0] and 'https://creativecommons.org/licenses/by/4.0/' in credits[0]
    assert 'assets/parts/CREDITS.txt' not in credits[0]      # that file lists only the authors of the single parts

    # models: lists all seven once; duplicate single model still listed once.
    multi_body = build_site.fill('{models:6085-1}{model:6085-1}{part:3001}', '../')
    multi_page = build_site.page('Multi', multi_body, 1, current=None, path='multi/')
    credits = re.findall(r'<p class="small muted fine v3-credit">.*?</p>', multi_page, re.S)
    assert len(credits) == 2
    model_credit, part_credit = credits
    unescaped_credit = html_mod.unescape(model_credit)
    for number, name, author, _omr, _lic in EXPECTED_MODELS:
        assert unescaped_credit.count(f'{name} ({number}) by {author}') == 1
    assert 'LDraw.org Parts Library' in part_credit
    assert 'https://creativecommons.org/licenses/by/4.0/' in part_credit
    assert 'href="../assets/parts/CREDITS.txt"' in part_credit


def test_a_text_may_name_a_token():
    for text in ('Use `{model:NUMBER}` for a set.', '```\n{part:3001}\n```', 'A {model:6085-1} in a sentence.'):
        rendered = build_site.render(text, '../')
        assert 'data-v3' not in rendered and '{' in rendered, text


def test_a_token_alone_in_an_html_block_becomes_a_stage():
    assert 'data-v3="model"' in build_site.render('<div class="x">\n{model:924-1}\n</div>', '../')
    with pytest.raises(ValueError):
        build_site.render('<div class="x">{model:9999-1}</div>', '../')


def test_styles_of_every_page_with_a_stage():
    site_dir = Path(build_site.__file__).parent / 'site'
    assert re.search(r'\.v3-credit a \{\s*text-decoration: underline', (site_dir / 'viewer3d.css').read_text(encoding='utf-8'))
    assert '.hm-duo .v3-mt button span {' in (site_dir / 'home.css').read_text(encoding='utf-8')      # without JavaScript the names stay


def test_markdown_token_not_wrapped_in_p():
    rendered = build_site.render('Before.\n\n{models:6085-1}\n\nAfter.\n', '../')
    assert '<p>Before.</p>' in rendered
    assert '<p>After.</p>' in rendered
    assert '<p><div' not in rendered
    assert 'data-v3="model" data-n="6085-1"' in rendered
    assert 'class="v3-mt"' in rendered
    built = build_site.page('MD', rendered, 1, current=None, path='md/')
    assert '../assets/viewer3d.js' in built
    assert 'v3-credit' in built


def test_credits_text_and_build(tmp_path):
    models = models_site.load_models()
    text = models_site.credits_text(models)
    assert 'LDraw Official Model Repository' in text
    assert 'https://creativecommons.org/licenses/by/2.0/' in text
    assert 'These models were converted to GLB and rendered for Brick Work.' in text
    for model in models:
        assert model['author'] in text
        assert f'https://library.ldraw.org/omr/set/{model["number"]}' in text
        assert f'https://library.ldraw.org/media/omr_models/{model["omr"]}/{model["number"]}.mpd' in text

    models_site.build(tmp_path)
    for name in ('viewer3d.js', 'viewer3d.css', 'home-viewer.js'):
        assert (tmp_path / 'assets' / name).is_file()
    out_models = tmp_path / 'assets/models3d'
    assert (out_models / 'CREDITS.txt').read_text(encoding='utf-8') == text
    for number in ('6085-1', '21028-1'):
        assert not (models_site.MODELS_DIR / f'{number}.glb').exists()
        assert (models_site.EXTRA_GLB_DIR / f'{number}.glb').is_file()
    for model in models:
        number = model['number']
        assert (out_models / f'{number}.webp').is_file()
        assert (out_models / f'{number}-still.webp').is_file()
        assert (out_models / f'{number}.glb').read_bytes() == models_site.glb_path(number).read_bytes()


def test_notice_and_brand_records():
    repo = Path(__file__).resolve().parent.parent
    models = models_site.load_models()

    notice = (repo / 'not-mit' / 'NOTICE.md').read_text(encoding='utf-8')
    heading = "## The website's 3D models (`site-models/`)"
    assert heading in notice
    section = notice.split(heading, 1)[1].split('\n## ', 1)[0]
    for model in models:
        number = model['number']
        assert number in section
        assert model['name'] in section
        assert model['author'] in section
        assert f'https://library.ldraw.org/omr/set/{number}' in section
        assert f'https://library.ldraw.org/media/omr_models/{model["omr"]}/{number}.mpd' in section

    allowed = {'models.json'}
    for model in models:
        number = model['number']
        allowed.update({f'{number}.glb', f'{number}.webp', f'{number}-still.webp'})
    present = {
        p.relative_to(models_site.MODELS_DIR).as_posix()
        for p in models_site.MODELS_DIR.rglob('*')
        if p.is_file()
    }
    assert present <= allowed

    assert build_site.AREAS
    brand = (repo / 'design' / 'BRAND.md').read_text(encoding='utf-8').lower()
    for area, value in build_site.AREAS.items():
        for colour in re.findall(r'#[0-9a-fA-F]{6}\b', str(value)):
            assert colour.lower() in brand, f'BRAND.md missing {colour} for area {area!r}'
