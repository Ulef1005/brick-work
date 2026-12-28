"""#1863 (slice 3 of #1554): own models are converted and read by id, in the core and over the API."""
import gzip
import json
from pathlib import Path
import re

from PIL import Image, PngImagePlugin
import pytest

from brickwork.core import checker, collection, model_convert, model_instance, models3d, omr_source, own_models, share_card, undo
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction
from brickwork.web import model_views
from tests.api2 import app4, call, coll, pair, v2, world  # noqa: F401
from tests.model3d_helpers import _require_temp_media_root, add_model
from tests.test_api2_reads import full  # noqa: F401
from tests.test_model_convert import _convert_jobs, _install_library, _run
from tests.test_other_models import BOX4, _alternate, _copy, _line, _mark, ties_env  # noqa: F401

AS = {'via': 'app', 'actor': None}
NUMBER = '1000-1'
LINK = 'https://www.example.test/castle'
REPOSITORY = 'LDraw Official Model Repository'
TS = '2026-12-25T10:00:00.000Z'


def _place(x, y=0, ref='bwown.dat'):
    return f'1 4 {x} {y} 0 1 0 0 0 1 0 0 0 1 {ref}'


def _model(*lines):
    return ('\n'.join(('0 Castle', '0 Name: castle.ldr', *lines)) + '\n').encode()


CASTLE = _model(_place(0), _place(100, -24))


@pytest.fixture
def real(coll, pair):  # noqa: F811
    """A set, the small parts library with one part of its own, and the media root."""
    library = _install_library(pair)
    (library / 'parts').mkdir(exist_ok=True)
    (library / 'parts' / 'bwown.dat').write_text('0 Own test part\n0 Name: bwown.dat\n0 !LDRAW_ORG Part\n3 16 0 0 0 20 0 0 0 0 20\n', encoding='utf-8')
    root = Path(media_root(coll.db))
    _require_temp_media_root(root)
    return {'db': coll.db, 'coll': coll, 'root': root, 'library': library, 'set_id': coll.item('sets', NUMBER)}


def _add(env, content=CASTLE, **details):
    return own_models.add(env['db'], env['root'], env['set_id'], content, 'castle.ldr', **details, **AS)


def _remove(env, model_id):
    return own_models.remove(env['db'], env['set_id'], model_id, **AS)


def _convert(env, model_id):
    job = _convert_jobs(env['db'], model_id)[-1]
    return _run(env['db'], job['id'])


def _run_step(db, model_id):
    return model_convert.run_step(db, {'payload': json.dumps({'model': model_id}), 'attempts': 0})


def _make_own(db, model_id, digit='a', *, author='Anna', licence='CC BY 4.0', link=None):
    """Turn a seeded repository row into an own row; its files stay."""
    db.execute(
        "UPDATE set_model SET origin='own', omr_file=?, omr_url=NULL, file_name='mine.ldr', flags='[\"alternate\"]', author=?, licence=?, link=?"
        ' WHERE id=?',
        ('own/' + digit * 64, author, licence, link, model_id),
    )
    db.commit()
    return model_id


def _set_removed(db, model_id):
    db.execute('UPDATE set_model SET removed_at=? WHERE id=?', (TS, model_id))
    db.commit()


# ---------- conversion ----------

def test_an_upload_becomes_ready_through_the_converter(real):
    db = real['db']
    model_id, _ = _add(real)
    assert len(_convert_jobs(db, model_id)) == 1
    assert model_convert.queue_stale(db) == 0                    # the job is live
    status, _ = _convert(real, model_id)
    assert status['state'] == 'done'
    row = models3d.get(db, model_id, include_own=True)
    assert (row['state'], row['triangles'] > 0) == ('ready', True)
    assert (real['root'] / row['glb_path']).is_file()
    assert model_convert.queue_stale(db) == 0
    assert [(e['model_id'], e['origin'], e['link']) for e in models3d.other_models(db, real['set_id'])] == [(model_id, 'own', None)]
    assert models3d.main(db, real['set_id']) is None


def test_a_second_queue_stale_queues_nothing(real):
    db = real['db']
    real['coll'].project(real['set_id'])                         # a job needs the set's row in the collection
    with transaction(db):
        model = add_model(db, real['set_id'], state='pending')
    _make_own(db, model['id'])
    assert model_convert.queue_stale(db) == 1
    assert model_convert.queue_stale(db) == 0
    assert len(_convert_jobs(db, model['id'])) == 1


def test_a_model_removed_after_queueing_is_converted_and_stays_hidden(real):
    """A restore beside the live job queues no second one, so that job has to convert whatever it finds."""
    db = real['db']
    model_id, _ = _add(real)
    removed = _remove(real, model_id)
    assert _convert(real, model_id)[0]['state'] == 'done'
    row = models3d.stored_row(db, model_id)
    assert row['state'] == 'ready' and row['removed_at'] is not None
    assert models3d.get(db, model_id, include_own=True) is None
    assert model_convert.queue_stale(db) == 0
    with pytest.raises(ValueError), transaction(db):
        model_convert.queue(db, model_id)
    undo.undo_event(db, removed, **AS)
    assert models3d.get(db, model_id, include_own=True)['state'] == 'ready'
    assert len(_convert_jobs(db, model_id)) == 1


def test_an_unknown_id_stays_an_error(real):
    assert _run_step(real['db'], 999_999)[0] == 'failed'


def test_a_model_removed_while_it_is_converted_gets_its_result_and_stays_hidden(real, monkeypatch):
    db = real['db']
    model_id, _ = _add(real)
    install = model_convert.install_outputs

    def remove_then_install(*args):
        _remove(real, model_id)
        return install(*args)

    monkeypatch.setattr(model_convert, 'install_outputs', remove_then_install)
    status, _ = _convert(real, model_id)
    assert status['state'] == 'done'
    row = models3d.stored_row(db, model_id)
    assert (row['state'], row['removed_at'] is not None) == ('ready', True)
    assert models3d.get(db, model_id, include_own=True) is None


@pytest.mark.parametrize('way', ['restore', 'undo'])
def test_a_pending_model_that_comes_back_is_queued(real, way):
    db = real['db']
    model_id, _ = _add(real)
    removed = _remove(real, model_id)
    db.execute("UPDATE main.job SET state='failed'")             # the job was cancelled: the row is still `pending`
    db.commit()
    if way == 'restore':
        own_models.restore(db, real['set_id'], model_id, **AS)
    else:
        undo.undo_event(db, removed, **AS)
    assert len(_convert_jobs(db, model_id)) == 2
    status, _ = _convert(real, model_id)
    assert status['state'] == 'done'
    assert models3d.get(db, model_id, include_own=True)['state'] == 'ready'


def test_a_restore_beside_a_live_job_queues_no_second_one(real):
    model_id, _ = _add(real)
    _remove(real, model_id)
    own_models.restore(real['db'], real['set_id'], model_id, **AS)
    assert len(_convert_jobs(real['db'], model_id)) == 1


def test_a_file_without_steps_has_layers(real):
    db = real['db']
    model_id, _ = _add(real)
    _convert(real, model_id)
    result = models3d.steps(db, model_id)
    assert result['kind'] == 'layers'
    assert len(result['steps']) == 2


def test_a_failed_conversion_is_not_listed_and_reads_failed_in_the_api(real, v2):  # noqa: F811
    db = real['db']
    model_id, _ = _add(real)
    source = real['root'] / models3d.stored_row(db, model_id)['source_path']
    source.write_text('0 FILE a.ldr\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 a.ldr\n', encoding='utf-8')
    status, _ = _convert(real, model_id)
    assert status['state'] == 'failed'
    assert models3d.get(db, model_id, include_own=True)['state'] == 'failed'
    assert models3d.other_models(db, real['set_id']) == []
    response = call(v2, f'/sets/by-number/{NUMBER}/models?provider=rebrickable')
    assert response.status_code == 200, response.get_data(as_text=True)
    [entry] = response.json['data']['models']
    assert (entry['id'], entry['state'], entry['origin'], entry['display_url'], entry['still_url']) == (model_id, 'failed', 'own', None, None)


def test_a_file_reference_never_reads_a_file_outside_the_parts_library(real):
    db, root, library = real['db'], real['root'], real['library']
    marker = '0 ZZMARKER\n3 4 0 0 0 500 0 0 0 500 0\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 zzmarkerpart.dat\n'
    absolute = root / 'outside' / 'secret.dat'
    for target in (absolute, root / 'secret.dat', root / 'data' / 'secret.dat', library.parent / 'secret.dat', library.parent.parent / 'secret.dat'):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(marker, encoding='utf-8')
    control, _ = _add(real, _model(_place(0)))
    _convert(real, control)
    refs = ('../../secret.dat', str(absolute), '..\\..\\secret.dat')
    model_id, _ = _add(real, _model(_place(0), *(_place(0, ref=ref) for ref in refs)))
    _, step = _convert(real, model_id)
    assert 'zzmarker' not in str(step).lower()
    for path in (root / 'data' / 'models').glob(f'{model_id}.*'):
        data = path.read_bytes()
        if path.suffix == '.gz':
            data = gzip.decompress(data)
        assert b'zzmarker' not in data.lower()
    row = models3d.get(db, model_id, include_own=True)
    assert row['state'] == 'ready'
    assert row['triangles'] == models3d.get(db, control, include_own=True)['triangles']


# ---------- reads ----------

def test_an_own_model_is_compared_with_a_copy_and_with_loose_stock(ties_env):  # noqa: F811
    db = ties_env['db']
    _line(ties_env, 10)
    model_id = _make_own(db, _alternate(ties_env, [BOX4] * 4), link=LINK)
    copy_id = _copy(ties_env)
    _mark(ties_env, copy_id, missing=7)
    [entry] = models3d.other_models(db, ties_env['set_id'], copy_id=copy_id)
    assert (entry['model_id'], entry['origin'], entry['link'], entry['missing'], entry['result']) == (model_id, 'own', LINK, 1, 'missing')
    assert len(models3d.copy_state(db, copy_id, model_id)['missing']) == 1
    assert models3d.buildable(db, model_id)['model_id'] == model_id
    assert models3d.stock_gaps(db, model_id) is not None
    assert models3d.alternate_of(db, model_id, ties_env['set_id'])['id'] == model_id
    assert models3d.match_report(db, model_id)['instances'] == 4
    assert models3d.sections(db, model_id, copy_id=copy_id) is not None
    assert models3d.steps(db, model_id, copy_id=copy_id) is not None
    assert models3d.not_matched_of(db, model_id)['not_matched'] == 0


def test_a_removed_own_model_is_in_no_read_by_id(ties_env):  # noqa: F811
    db, set_id = ties_env['db'], ties_env['set_id']
    model_id = _make_own(db, _alternate(ties_env, [BOX4] * 4))
    copy_id = _copy(ties_env)
    _set_removed(db, model_id)
    assert models3d.get(db, model_id, include_own=True) is None
    for read in (models3d.sidecar, models3d.placements, models3d.match_report, models3d.buildable, models3d.stock_gaps,
                 models3d.sections, models3d.section_counts, models3d.steps, models3d.not_matched_of):
        assert read(db, model_id) is None, read.__name__
    assert models3d.copy_state(db, copy_id, model_id) is None
    assert models3d.alternate_of(db, model_id, set_id) is None
    assert models3d.other_models(db, set_id) == []
    assert checker.section_rows(db, copy_id, model_id) is None
    assert model_instance.instance(db, collection, set_id, model_id, 0, copy_id=copy_id) is None


def test_main_stills_and_still_path_never_give_an_own_model(ties_env):  # noqa: F811
    db, set_id = ties_env['db'], ties_env['set_id']
    db.execute('DELETE FROM set_model WHERE id=?', (ties_env['model_id'],))
    model_id = _make_own(db, _alternate(ties_env, [BOX4] * 4))
    stamp = models3d.converted_digits(models3d.get(db, model_id, include_own=True))
    info = PngImagePlugin.PngInfo()
    info.add_text('bw-key', stamp)
    root = Path(media_root(db))
    _require_temp_media_root(root)
    Image.new('RGB', (1024, 1024)).save(root / 'data' / 'models' / f'{model_id}.still.png', pnginfo=info)
    assert models3d.main(db, set_id) is None
    assert models3d.still_path(db, model_id) is None
    assert models3d.stills(db, [set_id]) == {}
    assert [e['model_id'] for e in models3d.other_models(db, set_id)] == [model_id]


@pytest.mark.parametrize('author, shown', [('Anna', 'Anna'), (None, 'builder not stated')])
def test_the_share_card_credit_of_an_own_model(ties_env, author, shown):  # noqa: F811
    db, set_id = ties_env['db'], ties_env['set_id']
    model_id = _make_own(db, _alternate(ties_env, [BOX4] * 4), author=author, licence='CC0 of my own', link=LINK)
    credit = share_card._credit(db, set_id, model_id)
    assert credit == {'author': shown, 'licence': 'CC0 of my own', 'source': None, 'parts': 'LDraw.org'}
    assert REPOSITORY not in str(credit)
    db.execute('UPDATE set_model SET link=NULL, licence=NULL WHERE id=?', (model_id,))
    assert share_card._credit(db, set_id, model_id) == {'author': shown, 'licence': None, 'source': None, 'parts': 'LDraw.org'}
    _set_removed(db, model_id)
    assert share_card._credit(db, set_id, model_id)['source'] == REPOSITORY      # falls back to the set's main model


def test_the_api_reads_an_own_model_by_id_and_answers_404_once_it_is_removed(v2, coll, monkeypatch):  # noqa: F811
    monkeypatch.setattr(models3d, 'buildable', lambda _db, _id, **_kw: {'total': 1})      # the seeded set has no part list; the routes are what is tested
    copy_id = coll.add_copy(NUMBER, condition='used')
    set_id = coll.item('sets', NUMBER)
    model_id = _make_own(coll.db, add_model(coll.db, set_id, state='ready', fixture='model3d_ties')['id'], link=LINK)
    listing = f'/sets/by-number/{NUMBER}/models'
    path = f'{listing}/{model_id}'
    [entry] = call(v2, f'{listing}?provider=rebrickable').json['data']['models']
    assert (entry['id'], entry['origin'], entry['link'], entry['still_url']) == (model_id, 'own', LINK, None)
    for tail in ('match', 'buildable', 'sections', 'steps', f'steps?copy={copy_id}', 'instances/0', 'places?part=3001&color=4'):
        url = f'{path}/{tail}{"&" if "?" in tail else "?"}provider=rebrickable'
        response = call(v2, url)
        assert response.status_code == 200, (url, response.get_data(as_text=True))
    _set_removed(coll.db, model_id)
    assert call(v2, f'{listing}?provider=rebrickable').json['data']['models'] == []
    for tail in ('match', 'buildable', 'sections', 'steps', 'instances/0', 'places?part=3001&color=4'):
        url = f'{path}/{tail}{"&" if "?" in tail else "?"}provider=rebrickable'
        assert call(v2, url).status_code == 404, url


# ---------- pages ----------

HEADING_ID = 'id="bm-others-title"'
NO_MODEL = 'No 3D model of this set yet'


@pytest.fixture
def web(app4, coll):  # noqa: F811
    """The signed-in web client on a set the collection knows."""
    app4.config['LOGIN_DISABLED'] = True
    set_id = coll.item('sets', NUMBER)
    coll.project(set_id)
    return {'client': app4.test_client(), 'coll': coll, 'db': coll.db, 'set_id': set_id}


def _seed(env, state='ready'):
    with transaction(env['db']):
        model = add_model(env['db'], env['set_id'], state=state, fixture='model3d_ties')
    return model['id']


def _own(env, state='ready', **details):
    """An own row. Seed it before a repository row of the same set: it gives up the seeded `omr_file`."""
    model_id = _make_own(env['db'], _seed(env, state), **details)
    env['db'].commit()
    return model_id


def _get(env, url):
    response = env['client'].get(url)
    assert response.status_code == 200, (url, response.status_code)
    return response.get_data(as_text=True)


def _set_page(env, query=''):
    return _get(env, f'/collection/item/{env["set_id"]}{query}')


def _full(env, query=''):
    return _get(env, f'/collection/item/{env["set_id"]}/3d{query}')


def _credits(html, tag):
    return re.findall(rf'<{tag} class="bm-credit">(.*?)</{tag}>', html, re.DOTALL)


@pytest.mark.parametrize('author, licence, link', [('Anna', 'CC BY 4.0', LINK), (None, None, None), (None, 'CC0 of my own', LINK)])
def test_the_credit_of_an_own_model_on_both_pages(web, author, licence, link):
    model_id = _own(web, author=author, licence=licence, link=link)
    [in_list] = _credits(_set_page(web), 'span')
    [in_full] = _credits(_full(web, f'?model={model_id}'), 'p')
    for credit in (in_list, in_full):
        assert credit.startswith(f'Model: {author or "builder not stated"}')
        assert REPOSITORY not in credit and 'Unknown' not in credit
        if licence:
            assert f'{licence}</a>' in credit if licence == 'CC BY 4.0' else f' · {licence}' in credit
        if link:
            assert f'<a href="{LINK}" target="_blank" rel="noopener noreferrer">example.test</a>' in credit
        else:
            assert 'example.test' not in credit
    assert 'parts: <a href="https://www.ldraw.org/"' in in_full
    if not licence and not link:
        assert in_list == 'Model: builder not stated'


def test_the_end_card_credit_of_an_own_model():
    assert model_views._format_credit(None, None, None, own=True) == 'Model: builder not stated · parts: LDraw.org'
    assert model_views._format_credit('Anna', 'CC0 of my own', '25 Dec 2026', own=True) == (
        'Model: Anna · CC0 of my own · converted 25 Dec 2026 · parts: LDraw.org'
    )


@pytest.mark.parametrize('with_copy', [False, True])
def test_a_set_with_own_models_only(web, with_copy):
    model_id = _own(web)
    if with_copy:
        web['coll'].add_copy(NUMBER, condition='used')
    html = _set_page(web)
    assert html.count(HEADING_ID) == 1
    assert NO_MODEL not in html
    response = web['client'].get(f'/collection/item/{web["set_id"]}/3d')
    assert response.status_code == 302
    assert response.headers['Location'].endswith(f'/collection/item/{web["set_id"]}')
    full = _full(web, f'?model={model_id}')
    assert f'/models/{model_id}.glb' in full
    assert re.search(rf'href="[^"]*/collection/item/{web["set_id"]}\?[^"]*model=', full) is None


def test_a_none_answer_keeps_its_text_beside_the_list(web, monkeypatch):
    class NoRequest:
        def fetch(self, *args, **kwargs):
            raise AssertionError('no request is expected')

    # Since #1586, an unowned set makes no claim about a missing model without a model source.
    monkeypatch.setattr(omr_source, 'ADAPTER', NoRequest())
    _own(web)
    _seed(web, 'none')
    html = _set_page(web)
    assert NO_MODEL in html
    assert html.count(HEADING_ID) == 1


def test_a_pending_repository_model_beside_a_ready_own_one(web):
    model_id = _own(web)
    _seed(web, 'pending')
    html = _set_page(web)
    assert html.count(HEADING_ID) == 1
    assert f'/3d?model={model_id}' in html


def test_the_set_page_never_shows_an_own_model_in_the_hero(web):
    own_id = _own(web)
    main_id = _seed(web)
    html = _set_page(web, f'?model={own_id}')
    assert f'data-model-url="/models/{main_id}.glb' in html
    assert f'data-model-url="/models/{own_id}.glb' not in html
    assert re.search(rf'<option value="[^"]*model={own_id}\b', html) is None
    assert html.count(HEADING_ID) == 1


@pytest.mark.parametrize('state', ['failed', 'pending'])
def test_an_own_model_that_is_not_ready_has_no_link(web, state):
    own_id = _own(web, state)
    _seed(web)
    html = _set_page(web)
    assert html.count(HEADING_ID) == 1 and f'model={own_id}' not in html


def test_a_removed_own_model_is_gone_from_every_route(web, monkeypatch):
    monkeypatch.setattr(models3d, 'buildable', lambda _db, _id, **_kw: {'total': 1})      # the seeded set has no part list; the routes are what is tested
    copy_id = web['coll'].add_copy(NUMBER, condition='used')
    own_id = _own(web)
    main_id = _seed(web)
    set_id = web['set_id']
    urls = (
        f'/models/{own_id}.glb',
        f'/models/copy-state/{copy_id}?model={own_id}',
        f'/collection/item/{set_id}/3d/part?model={own_id}&inst=0',
        f'/models/buildable/{set_id}?model={own_id}',
    )
    for url in urls:
        assert web['client'].get(url).status_code == 200, url
    _set_removed(web['db'], own_id)
    for url in urls:
        assert web['client'].get(url).status_code == 404, url
    html = _full(web, f'?model={own_id}')
    assert f'/models/{main_id}.glb' in html
    assert f'/models/{own_id}.glb' not in html
