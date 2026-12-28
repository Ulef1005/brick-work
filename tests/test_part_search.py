"""The word index of the parts and the search over it: the reading of a query, the order, and when the file is built. Invented parts only, no network."""
from contextlib import closing
import csv
import json
import logging
import os
from pathlib import Path
import random
import re
import sqlite3

import pytest

from brickwork.core import drainer, part_search as ps
from brickwork.core.connect import connect
from brickwork.store4 import ldraw_library, swap
from brickwork.store4.cli import Paths
from brickwork.store4.errors import BuildBusy
from tests.app4 import Coll, make_pair

SHAPE = {'state', 'hits', 'total', 'missing', 'size', 'colour', 'colours', 'colour_start', 'hidden', 'hidden_all', 'keywords', 'left_out_colours',
         'corrected', 'near'}
COLOURS = {9101: 'Reddish Brown', 9102: 'Blue-Violet', 9103: 'Medium Dark Flesh', 9104: 'Light Bluish Gray', 9105: 'Dark Red', 9106: 'Coral',
           9107: 'Vexil', 9108: 'Vexil Deep'}
PARTS = [('99001', 'Syn Brick 2 x 4', 9001), ('99002', 'Syn Plate 1 x 2', 9002), ('99003', 'Syn Slope 1 x 1 x 2/3', 9001),
         ('99004', 'Syn Tile 1 1/2 x 2', 9002), ('99005', 'Syn Brick 1 x 10', 9001), ('99794b', 'Syn Plate 1 x 2 with Stud', 9002),
         ('99010', 'Syn Brick 2 x 4 with Face Print', 9001), ('99011', 'Syn Brick 2 x 4 with Second Print', 9001),
         ('99012', 'Syn Sticker Sheet', 9058), ('99020', 'Syn Quill Holder', 9001), ('99021', 'Syn Plain Thing', 9003),
         ('99022', 'Syn Round Thing', 9001), ('99023', 'Syn Odd Thing', 9001), ('99030', 'Syn Batteries Box', 9001),
         ('99031', 'Syn Tank 1 x 1', 9001), ('99032', 'Syn Light Metal Coral Thing', 9001)]
USED = [('99001', 9101), ('99001', 9105), ('99001', 9104), ('99002', 9102), ('99002', 9104), ('99003', 9103), ('99005', 9107),
        ('99794b', 9108), ('99004', 9106), ('99010', 9101), ('99020', 9105)]


def _dump():
    inventories = [[9901 + n, 1, f'99{n}-1'] for n in range(3)]
    rows = [[9901, part, colour, 1, 'False', ''] for part, colour in USED]
    rows += [[9902, '99001', 9101, 1, 'False', ''], [9902, '99002', 9102, 1, 'False', ''], [9903, '99001', 9101, 1, 'False', '']]
    return {
        'themes': [[9600, 'Syn Theme', '']],
        'sets': [[f'99{n}-1', f'Syn Search Set {n}', 2000, 9600, 1, ''] for n in range(3)],
        'inventories': inventories,
        'inventory_parts': rows,
        'colors': [[cid, name, '112233', 'False', 0, 0, 2000, 2020] for cid, name in COLOURS.items()],
        'part_categories': [[9001, 'Syn Bricks'], [9002, 'Syn Plates'], [9003, 'Syn Quill Things'], [9058, 'Stickers']],
        'parts': [[number, name, category, 'Plastic'] for number, name, category in PARTS],
        'part_relationships': [['P', '99010', '99001'], ['P', '99011', '99010']],
    }


def _library(folder):
    """A tiny LDraw library with keywords for one part, and the catalogue's mapping of its file to that part."""
    release = Paths(folder).ldraw / '2026-01'
    (release / 'ldraw' / 'parts').mkdir(parents=True)
    (release / 'ldraw' / 'LDConfig.ldr').write_text('0 invented\n')
    (release / 'manifest.json').write_text(json.dumps(dict(release='2026-01', downloaded_at='2026-01-01T00:00:00Z')))
    (release / 'ldraw' / 'parts' / 'syn99023.dat').write_text(
        '0 Invented\n0 !KEYWORDS quill, ice planet 2002\n0 !KEYWORDS BrickLink 424242, x77\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 a.dat\n'
        '0 !KEYWORDS toolate\n')
    with closing(sqlite3.connect(folder / 'catalogue.db')) as db, db:
        db.execute("INSERT INTO ldraw_part(ldraw_id,item_id,is_import,is_export,build_id) "
                   "SELECT 'syn99023', id, 1, 1, build_id FROM item WHERE born_namespace='parts' AND born_key='99023'")


def _quill(name, category, rows):
    return ('quill',) if name == 'Syn Round Thing' else ()


@pytest.fixture(autouse=True)
def writable(monkeypatch):
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    monkeypatch.setattr(drainer.site_builds, 'refresh_if_due', lambda db: None)      # a drain must not reach for the network


@pytest.fixture(scope='module')
def world(tmp_path_factory):
    """(brickwork.db, index, index with synonyms), built once."""
    folder = tmp_path_factory.mktemp('search')
    path = make_pair(folder, extra_dump=_dump())
    _library(folder)
    library = ldraw_library.current(Paths(folder))
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv('BW_READ_ONLY', raising=False)
        ps.build(folder / 'catalogue.db', ps.index_path(path), ldraw=library)
        patch.setattr(ps, 'synonym_phrases', _quill)
        synonyms = folder / 'with_synonyms.db'
        ps.build(folder / 'catalogue.db', synonyms, ldraw=library)
    return path, ps.index_path(path), synonyms


@pytest.fixture
def pair(tmp_path):
    return make_pair(tmp_path, extra_dump=_dump())


def _numbers(found):
    return [hit['number'] for hit in found['hits']]


def _find(world, query, **kwargs):
    return ps.search(world[0], query, **kwargs)


# --- the result and the order -----------------------------------------------------------------------------

def test_the_shape_of_the_result(world):
    found = _find(world, 'syn brick 2 x 4')
    assert set(found) == SHAPE and found['state'] == 'ready' and found['keywords'] is True
    assert found['size'] == '2x4'
    assert found['hits'][0] == dict(item_id=found['hits'][0]['item_id'], number='99001', name='Syn Brick 2 x 4', category='Syn Bricks',
                                    colours=3, print=False)
    status = ps.status(world[0])
    assert status['state'] == 'ready' and status['parts'] >= len(PARTS) and status['built_at'] and status['keywords']


def test_name_before_category_before_synonyms_before_keywords(world):
    assert _numbers(ps.search_index(world[2], 'quill ')) == ['99020', '99021', '99022', '99023']
    assert _numbers(_find(world, 'quill ')) == ['99020', '99021', '99023']


def test_keywords_are_filtered(world):
    assert _numbers(_find(world, 'ice planet 2002 ')) == ['99023']
    assert _find(world, '424242 ')['total'] == 0
    assert _find(world, 'toolate ')['total'] == 0
    assert [ps.keep_keyword(e) for e in ('fiat 500', 'ice planet 2002', 'Set 6085-1', 'x77', '3001', 'lego')] == [True, True, False, False, False, True]


def test_it_works_without_a_library(pair):
    assert ps.refresh_if_due(pair) is True
    found = ps.search(pair, 'syn quill ')
    assert found['keywords'] is False and _numbers(found) == ['99020', '99021']


# --- sizes and numbers -------------------------------------------------------------------------------------

def test_sizes_in_any_order_half_typed_and_closed(world):
    assert _numbers(_find(world, 'syn 4 x 2 ')) == _numbers(_find(world, 'syn 2x4 '))
    half = set(_numbers(_find(world, 'syn 1 x 1')))
    assert half >= {'99005', '99003', '99031'} and '99002' not in half
    assert _numbers(_find(world, 'syn 1 x 1 tank')) == ['99031']
    assert set(_numbers(_find(world, 'syn x 10 '))) == {'99005'}
    assert _numbers(_find(world, 'syn 1 1/2 x 2 ')) == ['99004']
    assert _numbers(_find(world, 'syn 1 x 1 x 2/3 slope')) == ['99003']
    assert _find(world, 'syn 1 x')['size'] == '1'


def test_a_number_comes_first_with_and_without_mould_letters(world):
    assert _numbers(_find(world, '99794b'))[0] == '99794b'
    assert _numbers(_find(world, '99794 '))[0] == '99794b'
    assert _numbers(_find(world, '99001'))[0] == '99001'


def _scanned_letters(reading, prefix):
    fields = (('name', 2), ('category', 4), ('synonyms', 5), ('keywords', 6), ('number', 7))
    return ps._levels([(level, reading.scan(field, prefix, lambda t: re.search('[a-z]', t))) for field, level in fields])


def test_letter_rows_match_the_scan(world):
    db, info = ps._open(world[1])
    with closing(db):
        assert db.execute("SELECT 1 FROM term WHERE field='number#' AND term='99'").fetchone()
        reading = ps._Reading(db, info, True)
        seen = 0
        for prefix in ('1', '2', '99', '990'):
            got = reading.letter_word(prefix)
            assert got == _scanned_letters(reading, prefix)
            seen |= got[0][-1]
    assert seen


def test_long_query_is_cut(world):
    text = 'syn brick '.ljust(200)
    assert _find(world, text) == _find(world, text + '2 x 4 zzzz')


def test_finished_at_max_query(world):
    text = 'syn' + ' ' * (ps.MAX_QUERY - 7) + 'quil'
    assert len(text) == ps.MAX_QUERY
    unfinished = ps.search_index(world[1], text)
    assert unfinished == ps.search_index(world[1], text + ' ')
    assert unfinished['missing'] == [] and _numbers(unfinished) == ['99020', '99021', '99023']
    finished = ps.search_index(world[1], text, finished=True)
    assert finished['missing'] == ['quil'] and finished['total'] == _find(world, 'syn ')['total']


def test_taking_a_word_away_gives_the_earlier_result(world):
    first = _find(world, 'syn brick ')
    _find(world, 'syn brick 2 x 4 ')
    assert _find(world, 'syn brick ') == first


# --- prints ------------------------------------------------------------------------------------------------

def test_prints_are_hidden_counted_and_shown(world):
    hidden = _find(world, 'syn brick 2 x 4 ')
    assert _numbers(hidden) == ['99001'] and hidden['hidden'] == 2 and hidden['hidden_all'] == 2
    shown = _find(world, 'syn brick 2 x 4 ', prints=True)
    assert shown['total'] == 3 and shown['hidden'] == 0 and [h['print'] for h in shown['hits']] == [False, True, True]


def test_the_rule_for_prints_and_stickers(world):
    assert ps.is_variant({'P'}, 'x') and ps.is_variant({'T'}, 'x') and ps.is_variant(set(), 'Stickers')
    assert not ps.is_variant({'M', 'A'}, 'Bricks')
    assert ps._base(3, {3: [2], 2: [1]}, {1: 'a', 2: 'b', 3: 'c'}) == 1
    assert ps._base(1, {1: [2], 2: [1]}, {1: 'a', 2: 'b'}) == 2
    with closing(sqlite3.connect(world[1])) as db:
        rows = {r[0]: r[1:] for r in db.execute('SELECT number, item_id, variant, base_item_id FROM part')}
    assert rows['99011'][1:] == (1, rows['99001'][0])
    assert rows['99012'][1:] == (1, None)


# --- colours -----------------------------------------------------------------------------------------------

def test_colours_longest_first_and_switched_off(world):
    found = _find(world, 'syn vexil deep ')
    assert _numbers(found) == ['99794b'] and found['colour']['name'] == 'Vexil Deep' and found['colour']['exact'] == 1
    open_one = _find(world, 'syn vexil')
    assert open_one['colour']['name'] == 'Vexil' and open_one['colour']['open'] and open_one['total'] == 2
    off = _find(world, 'syn vexil deep ', colour=False)
    assert off['total'] == _find(world, 'syn ')['total'] and off['colour']['name'] == 'Vexil Deep'


def test_shape_words_are_left_out_and_reported(world):
    found = _find(world, 'syn coral ')
    assert 'Coral' in found['left_out_colours'] and found['colour'] is None and _numbers(found) == ['99032']


def test_dark_and_two_colours(world):
    found = _find(world, 'syn dark ')
    assert found['colour_start'] == 'dark' and {'99001', '99020'} <= set(_numbers(found))
    both = _find(world, 'syn reddish brown dark red ')
    assert _numbers(both) == ['99001'] and [c['name'] for c in both['colours']] == ['Reddish Brown', 'Dark Red']
    assert _find(world, 'syn light bluish grey ')['total'] == 2


# --- missing words, groups and pages -------------------------------------------------------------------------

def test_a_missing_word_is_named(world):
    found = _find(world, 'syn tank zzzz')
    assert found['missing'] == ['zzzz'] and _numbers(found) == ['99031']
    none = _find(world, 'qqqq zzzz')
    assert none['total'] == 0 and none['missing'] == ['qqqq', 'zzzz'] and none['hits'] == []


def test_within_a_group_of_parts(world):
    node = ps.Node((9001,), '2x4')
    assert _numbers(_find(world, '', within=node)) == ['99001']
    assert _find(world, '', within=node, prints=True)['total'] == 3
    assert '99002' not in _numbers(_find(world, 'syn', within=ps.Node((9001,)), limit=100))


def test_paging_adds_up_and_holds_each_part_once(world):
    whole = _find(world, '', prints=True, limit=1000)
    assert len(whole['hits']) == whole['total']
    paged = [n for at in range(0, whole['total'], 3) for n in _numbers(_find(world, '', prints=True, limit=3, offset=at))]
    assert paged == _numbers(whole) and len(set(paged)) == len(paged)
    assert paged.index('99001') < paged.index('99005')


def test_sets_of_documents_survive_the_blob():
    for docs in ([], [0], [5, 700000], list(range(200))):
        assert ps._unpack(ps._pack(docs)) == sum(1 << d for d in docs)
    assert ps._bits(sum(1 << d for d in range(0, 20000, 7)), 1000, 3) == [7000, 7007, 7014]


# --- adding text never raises the count -------------------------------------------------------------------------

def check_narrowing(index_file, text):
    """Letter by letter the count never rises, except where no part has every word."""
    for prints in (False, True):
        before = None
        for end in range(len(text) + 1):
            found = ps.search_index(index_file, text[:end], prints=prints, limit=0)
            if before and not found['missing'] and not before['missing']:
                assert found['total'] <= before['total'], (text[:end], prints, before['total'], found['total'])
            before = found


CORNERS = ('tank', 'reddish brown brick', 'blue violet', 'medium dark flesh', 'light bluish gray plate 1 x 2', 'batteries', 'boxes', '1 1/2 x 2',
           '1 x 1 x 2/3 slope', '1x2 brick', 'x2', 'x81', 'brick with stud', 'dark red', '1 xylophone', '1 x 1 2/3', '3001', '3794b')


def _queries():
    pool = ['1', '2', '4', '10', 'x', '1 x', '1 x 2', '2x4', '1 1/2', '2/3', 'x 1', '99001', '99794b', '99', '3001', 'a', 'with', 'the',
            'without', 'around', 'few', *sorted(ps.SIZE_WORDS)]
    for name in [p[1] for p in PARTS] + list(COLOURS.values()):
        pool += ps.words(name)
    pick = random.Random(1969)
    return [' '.join(pick.choice(pool) for _ in range(pick.randint(1, 4))) for _ in range(300)]


@pytest.mark.parametrize('which', [1, 2], ids=['plain', 'synonyms'])
def test_narrowing(world, which):
    for text in (*CORNERS, *_queries()):
        check_narrowing(world[which], text)


# --- when it is built -----------------------------------------------------------------------------------------

def _listing(folder):
    return sorted(p.name for p in folder.iterdir())


def _rename(pair, number, name):
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as db, db:
        db.execute("UPDATE item SET name=? WHERE born_namespace='parts' AND born_key=?", (name, number))


def test_no_catalogue(tmp_path):
    path = tmp_path / 'brickwork.db'
    assert ps.search(path, 'brick')['state'] == 'no_catalogue'
    assert ps.refresh_if_due(path) is False and ps.due(path) is False


def test_a_search_never_builds(pair):
    before = _listing(pair.parent)
    found = ps.search(pair, 'brick')
    assert found['state'] == 'preparing' and set(found) == SHAPE
    assert _listing(pair.parent) == before


def test_read_only_writes_nothing_and_uses_a_file_that_is_there(pair, monkeypatch):
    monkeypatch.setenv('BW_READ_ONLY', '1')
    before = _listing(pair.parent)
    assert ps.refresh_if_due(pair) is False and ps.due(pair) is False
    assert ps.search(pair, 'brick')['state'] == 'unavailable'
    assert _listing(pair.parent) == before
    ps.build(pair.parent / 'catalogue.db', ps.index_path(pair))
    assert ps.search(pair, 'syn tank')['state'] == 'ready'


def test_a_changed_name_rebuilds_and_a_loaded_link_does_not(pair):
    assert ps.due(pair) is True
    assert ps.refresh_if_due(pair) is True
    assert ps.due(pair) is False and ps.refresh_if_due(pair) is False
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as db, db:
        item = db.execute("SELECT id FROM item WHERE born_namespace='parts' AND born_key='99031'").fetchone()[0]
        db.execute('''INSERT INTO item_link(item_id,provider,provider_kind,provider_key,status,method,origin,evidence_digest,build_id)
                      VALUES(?,'bricklink','P','syn-bl','matched','bricklink_list','bricklink_list','x',1)''', (item,))
    assert ps.refresh_if_due(pair) is False
    _rename(pair, '99031', 'Syn Barrel 1 x 1')
    assert ps.refresh_if_due(pair) is True
    assert _numbers(ps.search(pair, 'syn barrel')) == ['99031']


def test_a_second_builder_is_refused_and_the_refresh_stays_quiet(pair, caplog):
    with swap.build_lock(ps.index_path(pair)):
        with pytest.raises(BuildBusy):
            ps.build(pair.parent / 'catalogue.db', ps.index_path(pair))
        with caplog.at_level(logging.INFO, logger=ps.__name__):
            assert ps.refresh_if_due(pair) is False
    assert not ps.due(pair)


def test_a_reader_with_the_old_file_goes_on(pair):
    ps.refresh_if_due(pair)
    with closing(sqlite3.connect(ps.index_path(pair).as_uri() + '?mode=ro&immutable=1', uri=True)) as old:
        _rename(pair, '99031', 'Syn Barrel 1 x 1')
        ps.refresh_if_due(pair)
        assert old.execute("SELECT name FROM part WHERE number='99031'").fetchone()[0] == 'Syn Tank 1 x 1'
    assert _numbers(ps.search(pair, 'syn barrel')) == ['99031']


def test_a_failed_build_leaves_the_old_file_and_waits(pair, monkeypatch):
    ps.refresh_if_due(pair)
    before = ps.index_path(pair).read_bytes()
    _rename(pair, '99031', 'Syn Barrel 1 x 1')

    def broken(name, category, rows):
        raise RuntimeError('broken')

    monkeypatch.setattr(ps, 'synonym_phrases', broken)
    with pytest.raises(RuntimeError):
        ps.refresh_if_due(pair)
    assert ps.index_path(pair).read_bytes() == before
    assert not swap.new_path(ps.index_path(pair)).exists()
    assert ps.refresh_if_due(pair) is False and ps.due(pair) is False


def test_draining_makes_a_deleted_file_again(pair):
    drainer.drain_once(pair)
    ps.index_path(pair).unlink()
    assert ps.due(pair)
    drainer.drain_once(pair)
    assert ps.search(pair, 'syn tank')['state'] == 'ready'


def test_the_collection_can_be_written_during_the_build(pair, monkeypatch):
    opened, probes = [], []
    real_connect = drainer.connect
    real_write = ps._write

    def tracked_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        opened.append(conn)
        return conn

    def probe(label):
        if label in probes:
            return
        assert opened
        for conn in opened:
            with pytest.raises(sqlite3.ProgrammingError):
                conn.execute('SELECT 1')
        with closing(sqlite3.connect(pair, isolation_level=None)) as other:
            other.execute('PRAGMA busy_timeout=0')
            other.execute('BEGIN EXCLUSIVE')
            other.execute("INSERT OR REPLACE INTO setting(key, value) VALUES(?, '1')", (f'invented_probe_{label}',))
            other.execute('COMMIT')
        probes.append(label)

    def writing(name, category, rows):
        probe('synonym')
        return ()

    def write_wrapper(*args, **kwargs):
        probe('write')
        return real_write(*args, **kwargs)

    monkeypatch.setattr(drainer, 'connect', tracked_connect)
    monkeypatch.setattr(ps, 'synonym_phrases', writing)
    monkeypatch.setattr(ps, '_write', write_wrapper)
    drainer.drain_once(pair)
    assert probes == ['synonym', 'write']

    with closing(sqlite3.connect(pair, isolation_level=None)) as holder:
        holder.execute('PRAGMA busy_timeout=0')
        holder.execute('BEGIN EXCLUSIVE')
        other_index = pair.parent / 'while_locked.db'
        ps.build(pair.parent / 'catalogue.db', other_index)
        holder.execute('ROLLBACK')
    assert ps.search_index(other_index, 'syn tank')['state'] == 'ready'


def test_long_single_letter_query_is_capped_and_bounded(world, monkeypatch):
    for letter in ('a', '1'):
        long_query = ' '.join([letter] * 100)
        first_20 = ' '.join([letter] * ps.MAX_WORDS) + ' '
        assert ps.search_index(world[1], long_query) == ps.search_index(world[1], first_20)

    calls = 0
    real_evaluate = ps._Reading.evaluate

    def counted(self, pieces, growing):
        nonlocal calls
        calls += 1
        return real_evaluate(self, pieces, growing)

    monkeypatch.setattr(ps._Reading, 'evaluate', counted)
    ps.search_index(world[1], ' '.join(['1'] * 15 + ['z'] * 85))
    assert calls <= 60


def test_colour_prefix_lookups_match_plain_scan(world):
    db, info = ps._open(world[1])
    with closing(db):
        reading = ps._Reading(db, info, True)
        full = info['full']
        phrases = [
            ('reddish',), ('reddish', 'brown'), ('reddish', 'brown', 'x'), ('red',),
            ('blue',), ('blue', 'violet'), ('medium',), ('medium', 'dark'), ('medium', 'dark', 'flesh'),
            ('light',), ('light', 'bluish'), ('light', 'bluish', 'gray'), ('light', 'bluish', 'gre'),
            ('dark',), ('dark', 'red'), ('vexil',), ('vexil', 'deep'), ('vex',), ('gre',), ('gray',),
            ('zzz',), ('light', 'gre'), ('medium', 'dar'), ('dark', 'r'), ('blue', 'v'), ('vexil', 'd'),
        ]
        assert reading.begins(()) == list(full)
        for phrase in phrases:
            assert reading.begins(phrase) == [t for t in full if t[:len(phrase)] == phrase], phrase
            m, last = len(phrase), ps._alternatives(phrase[-1])
            expected_growing = [t for t in full if len(t) >= m and t[:m - 1] == phrase[:-1] and t[m - 1].startswith(last)]
            assert reading.growing_names(phrase) == expected_growing, phrase


def test_unchanged_stamp_updates_source_through_a_copy(pair, monkeypatch):
    ps._looked.clear()
    assert ps.refresh_if_due(pair) is True
    target = ps.index_path(pair)
    catalogue = pair.parent / 'catalogue.db'
    old_meta = ps._meta(target)
    old_source = old_meta['source']

    with closing(sqlite3.connect(target.as_uri() + '?mode=ro&immutable=1', uri=True)) as old:
        with closing(sqlite3.connect(catalogue)) as db, db:
            item = db.execute("SELECT id FROM item WHERE born_namespace='parts' AND born_key='99031'").fetchone()[0]
            db.execute('''INSERT INTO item_link(item_id,provider,provider_kind,provider_key,status,method,origin,evidence_digest,build_id)
                          VALUES(?,'bricklink','P','syn-src','matched','bricklink_list','bricklink_list','x',1)''', (item,))
        stat = os.stat(catalogue)
        os.utime(catalogue, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

        assert ps.refresh_if_due(pair) is False
        new_meta = ps._meta(target)
        expected_source = ps._source(catalogue, None, ps._synonym_hash(ps.SYNONYMS))
        assert new_meta['source'] == expected_source and new_meta['source'] != old_source

        with monkeypatch.context() as patch:
            patch.setattr(ps, 'stamp', lambda *args: (_ for _ in ()).throw(AssertionError('stamp should not run')))
            assert ps.refresh_if_due(pair) is False

        ps._looked.clear()
        assert ps.due(pair) is False
        assert old.execute("SELECT name FROM part WHERE number='99031'").fetchone()[0] == 'Syn Tank 1 x 1'

    before = target.read_bytes()
    stat = os.stat(catalogue)
    os.utime(catalogue, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    monkeypatch.setattr(ps, 'stamp', lambda c, r, s: new_meta['stamp'])

    def fail_publish(*args, **kwargs):
        raise OSError('disk full')

    monkeypatch.setattr(swap, 'publish', fail_publish)
    assert ps.refresh_if_due(pair) is False
    assert target.read_bytes() == before
    assert not swap.new_path(target).exists()


def test_keyword_read_error_marks_again_and_retries_after_an_hour(tmp_path, monkeypatch):
    pair_path = make_pair(tmp_path, extra_dump=_dump())
    _library(tmp_path)
    ps._looked.clear()
    now = [1000.0]
    monkeypatch.setattr(ps.time, 'monotonic', lambda: now[0])
    real_read_keywords = ps.read_keywords
    failed = []

    def flaky(ldraw_dir):
        if not failed:
            failed.append(True)
            raise OSError('temporary read error')
        return real_read_keywords(ldraw_dir)

    monkeypatch.setattr(ps, 'read_keywords', flaky)
    assert ps.refresh_if_due(pair_path) is True
    assert failed == [True]
    status = ps.status(pair_path)
    assert status['state'] == 'ready' and status['keywords'] is False
    assert ps._meta(ps.index_path(pair_path))['again'] == '1'
    assert ps.due(pair_path) is False
    assert ps.wait(pair_path) is None

    now[0] += ps.RETRY_SECONDS
    assert ps.due(pair_path) is True

    now[0] = 1000.0
    ps._looked.clear()
    assert ps.due(pair_path) is True

    assert ps.refresh_if_due(pair_path) is True
    status = ps.status(pair_path)
    assert status['state'] == 'ready' and status['keywords'] is True
    assert ps._meta(ps.index_path(pair_path))['again'] == '0'
    ps._looked.clear()
    assert ps.due(pair_path) is False


def test_build_busy_sets_wait_and_drainer_waits_for_it(pair, monkeypatch):
    target = ps.index_path(pair)
    ps._looked.clear()
    assert ps.wait(pair) is None

    with swap.build_lock(target):
        assert ps.refresh_if_due(pair) is False
        wait = ps.wait(pair)
        assert wait is not None and 0 < wait <= ps.BUSY_SECONDS

    # A failed build (RETRY_SECONDS) must not report a wait.
    ps._looked.clear()
    with monkeypatch.context() as patch:
        patch.setattr(ps, 'synonym_phrases', lambda *args: (_ for _ in ()).throw(RuntimeError('boom')))
        with pytest.raises(RuntimeError):
            ps.refresh_if_due(pair)
    assert ps.wait(pair) is None

    # drainer.loop waits for the lock to be released and then builds, sleeping at least 1 second even when BUSY_SECONDS is 0.
    monkeypatch.setattr(ps, 'BUSY_SECONDS', 0)
    ps._looked.clear()
    sleeps = []
    cm = swap.build_lock(target)
    cm.__enter__()

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 1:
            cm.__exit__(None, None, None)

    try:
        drainer.loop(pair, fake_sleep)
    except BaseException:
        if not sleeps:
            cm.__exit__(None, None, None)
        raise
    assert sleeps == [1]
    assert ps.search(pair, 'syn tank')['state'] == 'ready'
    assert ps.wait(pair) is None


def test_release_error_after_build_busy_clears_wait_and_recovers(pair, monkeypatch):
    target = ps.index_path(pair)
    ps._looked.clear()
    with swap.build_lock(target):
        assert ps.refresh_if_due(pair) is False
        wait = ps.wait(pair)
        assert wait is not None and 0 < wait <= ps.BUSY_SECONDS

    def broken_release(path):
        raise OSError('library path gone')

    with monkeypatch.context() as patch:
        patch.setattr(ps, '_release', broken_release)
        with pytest.raises(OSError, match='library path gone'):
            ps.refresh_if_due(pair)
        assert ps.wait(pair) is None
        assert ps._looked[str(target)][0] is None
        assert ps._looked[str(target)][2] is False
        sleeps = []
        drainer.loop(pair, sleeps.append)
        assert sleeps == []

    assert ps.due(pair) is True
    assert ps.refresh_if_due(pair) is True
    assert ps.search(pair, 'syn tank')['state'] == 'ready'
    assert ps.wait(pair) is None


def test_vulgar_fractions_fold_and_search(world):
    assert ps._fold('1½') == '1 1/2'
    assert ps._fold('½') == '1/2'
    assert ps._fold('1½x2') == '1 1/2x2'
    assert ps.words('1½ x 2') == ['1', '1', '2', 'x', '2']
    assert _numbers(_find(world, 'syn 1½ x 2 ')) == ['99004']
    assert _numbers(_find(world, 'syn 1½x2 ')) == ['99004']


def test_large_limit_and_batched_doc_lookup(world, monkeypatch):
    whole = _find(world, '', prints=True, limit=100000)
    assert whole['state'] == 'ready' and len(whole['hits']) == whole['total']
    monkeypatch.setattr(ps, '_DOC_BATCH', 2)
    batched = _find(world, '', prints=True, limit=100000)
    assert batched == whole


# --- synonyms, filler words and typing mistakes ----------------------------------------------------------------

def _write_synonyms(path, text):
    path.write_text('words,when,unless\n' + text, encoding='utf-8')
    return ps.read_synonyms(path)


def test_synonym_rules(tmp_path):
    assert not ps.read_synonyms(tmp_path / 'missing.csv')
    assert ps.synonym_phrases('Brick 2 x 4', 'Bricks', []) == ()
    assert not _write_synonyms(tmp_path / 'empty.csv', '')

    for bad, text in ((tmp_path / 'no_words.csv', ',brick,\n'), (tmp_path / 'no_when.csv', 'cheese,,\n')):
        with pytest.raises(ValueError, match='2'):
            _write_synonyms(bad, text)

    rules = _write_synonyms(
        tmp_path / 'rules.csv',
        'cheese;wedge,slope + 30 1 x 2 x 2/3,printed\n'
        'block,^brick|cube,^plate\n'
        'wedge;holder,quill things,\n'
        'roundish,brick thing,\n',
    )
    assert ps.synonym_phrases('Slope 30 1x2x2/3', 'Slopes', rules) == ('cheese', 'wedge')
    assert ps.synonym_phrases('Slope 30 1 x 2 x 2/3 Printed', 'Slopes', rules) == ()
    assert ps.synonym_phrases('Bricks 2 x 4', 'Plates', rules) == ('block',)
    assert ps.synonym_phrases('Tile 1 x 2', 'Bricks', rules) == ()
    assert ps.synonym_phrases('Plate Cube', 'Bricks', rules) == ()
    assert ps.synonym_phrases('Cube Plate', 'Bricks', rules) == ('block',)
    assert ps.synonym_phrases('Plain', 'Quill Thing', rules) == ('wedge', 'holder')
    assert ps.synonym_phrases('Slope 30 1 x 2 x 2/3', 'Quill Things', rules) == ('cheese', 'wedge', 'holder')
    assert ps.synonym_phrases('Tile Brick', 'Thing', rules) == ()


def test_synonyms_find_parts_behind_name_and_narrow(tmp_path):
    make_pair(tmp_path, extra_dump=_dump())
    syn_file = tmp_path / 'synonyms.csv'
    _write_synonyms(syn_file, 'quill,round,\n')
    index_file = tmp_path / 'syn_index.db'
    _library(tmp_path)
    library = ldraw_library.current(Paths(tmp_path))
    ps.build(tmp_path / 'catalogue.db', index_file, ldraw=library, synonyms=syn_file)
    assert _numbers(ps.search_index(index_file, 'quill ')) == ['99020', '99021', '99022', '99023']

    shipped_index = tmp_path / 'shipped.db'
    ps.build(tmp_path / 'catalogue.db', shipped_index, ldraw=library, synonyms=ps.SYNONYMS)
    for text in (*CORNERS, *_queries()):
        check_narrowing(shipped_index, text)


def test_filler_words(world, tmp_path):
    expected_fillers = {'all', 'any', 'has', 'kind', 'lego', 'looks', 'part', 'parts', 'piece', 'pieces', 'some', 'thing', 'things', 'this'}
    assert expected_fillers <= ps.CONNECTING
    assert {'around', 'few', 'joins', 'tightly'} <= ps.CONNECTING
    for word in ('stops', 'without', 'left', 'inside', 'hold', *ps.SIZE_WORDS):
        assert word not in ps.CONNECTING

    everything = _find(world, '')['total']
    assert _find(world, 'thing')['total'] == everything
    assert _find(world, 'thing ')['total'] == everything
    assert _numbers(_find(world, 'syn thing brick')) == _numbers(_find(world, 'syn brick'))
    assert _find(world, 'left ')['missing'] == ['left']
    assert _find(world, 'inside ')['missing'] == ['inside']

    dump = _dump()
    dump['parts'].append(['99099', 'Syn Piecemaker', 9001, 'Plastic'])
    extra_pair = make_pair(tmp_path, extra_dump=dump)
    ps.build(tmp_path / 'catalogue.db', ps.index_path(extra_pair))
    assert '99099' in _numbers(ps.search(extra_pair, 'piece', limit=100))


SIZED = [('99101', 'Quorl Plate 1 x 1', 9002), ('99102', 'Quorl Small Plate 1 x 1', 9002), ('99103', 'Quorl Small Long Plate 1 x 2', 9002),
         ('99104', 'Quorl Plate 1 x 2', 9002), ('99105', 'Quorl Long Plate 1 x 4', 9002), ('99106', 'Quorl Brick without Studs'),
         ('99107', 'Quorl Brick'), ('99108', 'Quorl Plate with Small Hole', 9002), ('99109', 'Quorl Round Flat Plate 1 x 1', 9002)]


@pytest.fixture(scope='module')
def sized(tmp_path_factory):
    used = [('99101', 9101, 3), ('99104', 9104, 2), ('99105', 9104, 1)]
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv('BW_READ_ONLY', raising=False)
        return _made(tmp_path_factory.mktemp('sized'), SIZED, used=used)


def _all(index_file, query):
    return _numbers(ps.search_index(index_file, query, limit=100))


def test_size_words_rank_and_leave_out_nothing(sized):
    small, long = {'99102', '99103', '99108'}, {'99103', '99105'}
    for end in ('', ' '):
        plain = _all(sized, 'quorl plate' + end)
        ranked = _all(sized, 'quorl small plate' + end)
        assert ranked == sorted(plain, key=lambda n: n not in small) and ranked != plain
        assert _all(sized, 'quorl plate small' + end) == ranked
        both = _all(sized, 'quorl small long plate' + end)
        assert both == sorted(plain, key=lambda n: -((n in small) + (n in long))) and both[0] == '99103'
    paged = [n for at in range(0, len(both), 2) for n in _numbers(ps.search_index(sized, 'quorl small long plate ', limit=2, offset=at))]
    assert paged == both and len(set(paged)) == len(paged)


def test_a_half_typed_size_word_leaves_out_nothing_and_none_is_missing(sized):
    found = ps.search_index(sized, 'quorl plate sma')
    assert found['total'] == ps.search_index(sized, 'quorl plate ')['total'] and found['missing'] == []
    assert set(_numbers(found)[:3]) == {'99102', '99103', '99108'}
    assert ps.search_index(sized, 'quorl zzzz small ')['missing'] == ['zzzz']
    for query in ('quorl round brick small ', 'quorl round brick sma', 'small quorl round brick'):
        found = ps.search_index(sized, query)
        assert found['near'] and all(set(entry['missing']) <= {'round', 'brick'} for entry in found['near']), query
        assert set(found['missing']) <= {'round', 'brick'}, query


def test_without_leaves_out_nothing_unless_a_word_follows(sized):
    bricks = _all(sized, 'quorl brick ')
    for query in ('quorl brick witho', 'quorl brick without', 'quorl brick without ', 'quorl brick without the', 'quorl brick without the ',
                  'quorl brick without tall', 'quorl brick without t'):
        found = ps.search_index(sized, query)
        assert sorted(_numbers(found)) == sorted(bricks) and found['missing'] == [], query
    for query in ('quorl brick without studs', 'quorl brick without studs ', 'quorl without studs '):
        assert _all(sized, query) == ['99106'], query
    found = ps.search_index(sized, 'quorl brick without zzzz ')
    assert found['missing'] == ['zzzz'] and sorted(_numbers(found)) == sorted(bricks)


@pytest.mark.parametrize('text', [
    'small round flat plate 1x1', 'plate without studs', 'plate without the small hole', 'tiny', 'brick without tall',
    'long light bluish gray plate', 'without studs brick', 'quorl brick small without', 'quorl without 1x2 plate', 'few plate around without'])
def test_narrowing_with_size_words_and_without(world, sized, text):
    for index_file in (sized, world[1], world[2]):
        check_narrowing(index_file, text)


def test_shipped_everyday_words():
    rules = ps.read_synonyms(ps.SYNONYMS)

    def said(name, category):
        return set(ps.synonym_phrases(name, category, rules))

    assert {'cube', 'block'} <= said('Brick 2 x 4', 'Bricks')
    assert 'half' in said('Hinge Brick 1 x 2 Base', 'Hinges')
    assert 'half' not in said('Hinge Tile 1 x 3 Locking with 1 Finger on Top', 'Hinges')
    assert 'without bumps' in said('Tile 2 x 2', 'Tiles')
    assert 'bunch' in said('Plant, Leaves 6 x 5', 'Plants')
    assert 'block' not in said('Brick Separator', 'Other')


def test_typing_mistakes_basics_and_narrowing(world):
    assert ps.INDEX_VERSION == '4'
    for typed in ('batteriex ', 'batteies ', 'batteriess ', 'batteires '):
        found = _find(world, f'syn {typed}')
        assert _numbers(found) == ['99030'], typed
        assert found['corrected'] == [{'typed': typed.strip(), 'word': 'batteries'}]
        assert found['missing'] == []

    # Four letters, growing last word, digits, known hits, connecting words, colour words and no near word are left alone.
    for query in ('syn brik ', 'syn batteires', 'syn brik1 ', 'syn plate ', 'syn thing ', 'syn vexil '):
        assert _find(world, query)['corrected'] == [], query
    missing = _find(world, 'syn zzzzz ')
    assert missing['corrected'] == [] and missing['missing'] == ['zzzzz']

    # Correction fires once a space follows a mistyped word, including colour words.
    colour_typo = _find(world, 'syn vexli ')
    assert colour_typo['corrected'] == [{'typed': 'vexli', 'word': 'vexil'}]
    assert colour_typo['total'] == 2

    # The count may rise only where `corrected` changes.
    for text in ('syn batteires ', 'syn batteires box', 'syn vexli ', 'syn slpoe 1 x 1'):
        for prints in (False, True):
            before = None
            for end in range(len(text) + 1):
                found = ps.search_index(world[1], text[:end], prints=prints, limit=0)
                if before and not found['missing'] and not before['missing'] and found['corrected'] == before['corrected']:
                    assert found['total'] <= before['total'], (text[:end], prints, before['total'], found['total'])
                before = found


def test_typing_mistake_ordering_and_plural_stem(tmp_path):
    dump = {
        'themes': [[9600, 'Syn Theme', '']],
        'sets': [['990-1', 'Syn Rank Set', 2000, 9600, 1, '']],
        'inventories': [[9910, 1, '990-1']],
        'inventory_parts': [[9910, str(num), 9101, 1, 'False', ''] for num in range(99101, 99110)],
        'colors': [[9101, 'Red', 'C91A09', 'False', 0, 0, 2000, 2020]],
        'part_categories': [[9001, 'Syn Widgets']],
        'parts': [
            ['99101', 'Syn Florp', 9001, 'Plastic'],
            ['99102', 'Syn Alpha', 9001, 'Plastic'],
            ['99103', 'Syn Beta', 9001, 'Plastic'],
            ['99104', 'Syn Zbrock One', 9001, 'Plastic'],
            ['99105', 'Syn Zbrock Two', 9001, 'Plastic'],
            ['99106', 'Syn Zbrack', 9001, 'Plastic'],
            ['99107', 'Syn Clarp', 9001, 'Plastic'],
            ['99108', 'Syn Clorp', 9001, 'Plastic'],
            ['99109', 'Syn Sparkle', 9001, 'Plastic'],
        ],
        'part_relationships': [],
    }
    pair_path = make_pair(tmp_path, extra_dump=dump)
    release = Paths(tmp_path).ldraw / '2026-01'
    (release / 'ldraw' / 'parts').mkdir(parents=True)
    (release / 'ldraw' / 'LDConfig.ldr').write_text('0 invented\n')
    (release / 'manifest.json').write_text(json.dumps(dict(release='2026-01', downloaded_at='2026-01-01T00:00:00Z')))
    with closing(sqlite3.connect(tmp_path / 'catalogue.db')) as db, db:
        for num in ('99102', '99103'):
            (release / 'ldraw' / 'parts' / f'syn{num}.dat').write_text('0 Invented\n0 !KEYWORDS flarp\n')
            db.execute("INSERT INTO ldraw_part(ldraw_id,item_id,is_import,is_export,build_id) "
                       "SELECT ?, id, 1, 1, build_id FROM item WHERE born_namespace='parts' AND born_key=?", (f'syn{num}', num))
    library = ldraw_library.current(Paths(tmp_path))
    index_file = ps.index_path(pair_path)
    ps.build(tmp_path / 'catalogue.db', index_file, ldraw=library)

    # Name word (rank 0, 1 part) beats keyword-only word (rank 1, 2 parts, alphabetically earlier).
    assert ps.search_index(index_file, 'flirp ')['corrected'] == [{'typed': 'flirp', 'word': 'florp'}]
    # More parts (2) beats fewer parts (1, alphabetically earlier) at the same rank.
    assert ps.search_index(index_file, 'zbreck ')['corrected'] == [{'typed': 'zbreck', 'word': 'zbrock'}]
    # Alphabetical tie-break when rank and part count match.
    assert ps.search_index(index_file, 'clerp ')['corrected'] == [{'typed': 'clerp', 'word': 'clarp'}]
    # Plural typo falls back to stem.
    assert ps.search_index(index_file, 'sparlkes ')['corrected'] == [{'typed': 'sparlkes', 'word': 'sparkle'}]


def test_unused_colour_is_not_suggested(tmp_path):
    dump = _dump()
    dump['colors'].append([9199, 'Zorvium', '112233', 'False', 0, 0, 2000, 2020])
    pair_path = make_pair(tmp_path, extra_dump=dump)
    index_file = ps.index_path(pair_path)
    ps.build(tmp_path / 'catalogue.db', index_file)
    found = ps.search_index(index_file, 'zorvum ')
    assert found['corrected'] == [] and found['missing'] == ['zorvum']


def test_index_without_word_table_is_unusable(tmp_path):
    pair_path = make_pair(tmp_path, extra_dump=_dump())
    index_file = ps.index_path(pair_path)
    ps.build(tmp_path / 'catalogue.db', index_file)
    with closing(sqlite3.connect(index_file)) as db, db:
        db.execute('DROP TABLE word')
    ps._cache.pop(str(index_file.resolve()), None)
    assert ps._open(index_file) is None
    assert ps.search_index(index_file, 'syn brick')['state'] == 'preparing'


# --- near matches ----------------------------------------------------------------------------------------------

def _made(folder, parts, *, used=(), prints=(), synonyms=''):
    """An index over invented parts of its own. `parts`: (number, name[, category]); `used`: (number, colour id, in how many sets, at
    most 3); `prints`: (print, its base)."""
    dump = _dump()
    dump['parts'] = [[p[0], p[1], p[2] if len(p) > 2 else 9001, 'Plastic'] for p in parts]
    dump['inventory_parts'] = [[9901 + n, number, colour, 1, 'False', ''] for number, colour, sets in used for n in range(sets)]
    dump['part_relationships'] = [['P', child, parent] for child, parent in prints]
    make_pair(folder, extra_dump=dump)
    rules = folder / 'near_synonyms.csv'
    rules.write_text('words,when,unless\n' + synonyms, encoding='utf-8')
    index_file = folder / 'near.db'
    ps.build(folder / 'catalogue.db', index_file, synonyms=rules)
    return index_file


def _near(found):
    return [(entry['number'], entry['missing']) for entry in found['near']]


def test_the_ordinary_part_that_lacks_one_word_is_near(tmp_path):
    index_file = _made(tmp_path, [('99101', 'Quorl Mivbrick 1 x 6'), ('99102', 'Mivbrick 1 x 6')])
    found = ps.search_index(index_file, 'quorl mivbrick 1x6')
    assert _numbers(found) == ['99101'] and found['total'] == 1 and found['missing'] == []
    assert _near(found) == [('99102', ['quorl'])]
    assert set(found['near'][0]) == set(found['hits'][0]) | {'missing'}
    assert ps.search_index(index_file, 'quorl mivbrick 1x6', limit=0)['near'] == []


def test_each_near_part_names_its_own_missing_word(tmp_path):
    index_file = _made(tmp_path, [('99101', 'Quorl Zib Fleep'), ('99102', 'Quorl Zib'), ('99103', 'Quorl Fleep')])
    found = ps.search_index(index_file, 'quorl zib fleep ')
    assert _numbers(found) == ['99101'] and dict(_near(found)) == {'99102': ['fleep'], '99103': ['zib']}


def test_a_size_a_number_and_a_colour_are_never_the_lacking_word(tmp_path):
    parts = [('99101', 'Quorl Mivbrick 1 x 6'), ('99102', 'Mivbrick 1 x 6'), ('99103', 'Quorl Mivbrick 1 x 6'),
             ('99104', 'Quorl Mivbrick 1 x 8'), ('99105', 'Mivbrick 1 x 6'), ('99106', 'Quorl Gadrel 4021'),
             ('99107', 'Gadrel 4021'), ('99108', 'Quorl Gadrel')]
    used = [('99101', 9107, 1), ('99102', 9107, 1), ('99103', 9105, 1), ('99104', 9107, 1)]
    index_file = _made(tmp_path, parts, used=used)
    for query in ('quorl vexil mivbrick 1x6', 'quorl vexil mivbrick 1x6 '):
        found = ps.search_index(index_file, query)
        assert _numbers(found) == ['99101'] and _near(found) == [('99102', ['quorl'])], query
    found = ps.search_index(index_file, 'quorl gadrel 4021 ')
    assert _numbers(found) == ['99106'] and _near(found) == [('99107', ['quorl'])]


def test_when_there_are_near_matches(tmp_path):
    parts = [(f'991{n:02d}', f'Quorl Zib {letter}') for n, letter in enumerate('bcdefghij')] + [('99150', 'Zib Plain')]
    index_file = _made(tmp_path, parts)
    found = ps.search_index(index_file, 'quorl zib ')
    assert found['total'] == 9 and _near(found) == [('99150', ['quorl'])]
    assert not set(_numbers(found)) & {number for number, _ in _near(found)}
    for one_word in ('zib', 'zib ', 'with the zib', 'with the zib '):
        assert ps.search_index(index_file, one_word)['near'] == [], one_word
    more = tmp_path / 'more'
    more.mkdir()
    ten = ps.search_index(_made(more, [*parts, ('99109', 'Quorl Zib k')]), 'quorl zib ')
    assert ten['total'] == 10 and ten['near'] == []


def test_all_but_two_only_when_all_but_one_gives_nothing(tmp_path):
    parts = [('99101', 'Quorl Zib Fleep'), ('99102', 'Quorl')]
    index_file = _made(tmp_path, parts)
    assert _near(ps.search_index(index_file, 'quorl zib fleep ')) == [('99102', ['zib', 'fleep'])]
    assert _near(ps.search_index(index_file, 'quorl zib ')) == [('99102', ['zib'])]
    assert _near(ps.search_index(index_file, 'zib fleep ')) == []          # nothing lacks both of two
    more = tmp_path / 'more'
    more.mkdir()
    index_file = _made(more, [*parts, ('99103', 'Quorl Zib')])
    assert _near(ps.search_index(index_file, 'quorl zib fleep ')) == [('99103', ['fleep'])]


def test_near_is_best_first_and_at_most_twenty(tmp_path):
    parts = [('99101', 'Quorl Zib Fleep'), ('99102', 'Zib Fleep Rare'), ('99103', 'Zib Fleep Top'), ('99104', 'Wombel Fleep')]
    used = [('99103', 9101, 2), ('99104', 9101, 3)]
    index_file = _made(tmp_path, parts, used=used, synonyms='zib,wombel,\n')
    assert [n for n, _ in _near(ps.search_index(index_file, 'quorl zib fleep '))] == ['99103', '99102', '99104']
    more = tmp_path / 'more'
    more.mkdir()
    index_file = _made(more, parts + [(f'992{n:02d}', 'Zib Fleep') for n in range(22)], used=used, synonyms='zib,wombel,\n')
    found = ps.search_index(index_file, 'quorl zib fleep ')
    assert len(found['near']) == ps.NEAR_LIMIT == 20 and found['total'] == 1
    assert found['near'][0]['number'] == '99103' and '99104' not in [n for n, _ in _near(found)]


def test_near_keeps_to_the_prints_and_the_group_asked_for(tmp_path):
    parts = [('99101', 'Quorl Zib'), ('99102', 'Zib Plain'), ('99103', 'Zib Painted'), ('99104', 'Quorl Zib', 9002),
             ('99105', 'Zib Other', 9002)]
    index_file = _made(tmp_path, parts, prints=[('99103', '99102')])
    assert [n for n, _ in _near(ps.search_index(index_file, 'quorl zib '))] == ['99102', '99105']
    assert [n for n, _ in _near(ps.search_index(index_file, 'quorl zib ', prints=True))] == ['99102', '99103', '99105']
    assert [n for n, _ in _near(ps.search_index(index_file, 'quorl zib ', within=ps.Node((9002,))))] == ['99105']


def test_a_growing_last_word_may_lack_like_a_finished_one(tmp_path):
    index_file = _made(tmp_path, [('99101', 'Zongo Mivbrick'), ('99102', 'Mivbrick Plain')])
    for query, lacking in (('mivbrick zon', 'zon'), ('mivbrick zongo', 'zongo'), ('mivbrick zongo ', 'zongo')):
        found = ps.search_index(index_file, query)
        assert _numbers(found) == ['99101'] and _near(found) == [('99102', [lacking])], query


def test_a_size_word_still_being_typed_keeps_the_longer_words_first(tmp_path):
    index_file = _made(tmp_path, [('99101', 'Aplain Mivbrick'), ('99102', 'Minifig Zongo'), ('99103', 'Quorl Mini')])
    found = _numbers(ps.search_index(index_file, 'mini'))
    assert found[0] == '99103' and found.index('99102') < found.index('99101')
    assert _numbers(ps.search_index(index_file, 'mini '))[0] == '99103'
    longer = _numbers(ps.search_index(index_file, 'minif'))
    assert '99102' in longer and set(found[1:len(longer) + 1]) == set(longer)      # the same parts stay on top


def test_a_filler_at_the_end_is_not_missing_while_typed(tmp_path):
    index_file = _made(tmp_path, [('99101', 'Longo Mivbrick'), ('99102', 'Mivbrick Plain')])
    found = ps.search_index(index_file, 'mivbrick lon')                 # may become "long", which leaves out nothing
    assert _numbers(found) == ['99101', '99102'] and not found['missing']


def test_near_matches_put_the_size_word_first(tmp_path):
    index_file = _made(tmp_path, [('99101', 'Quorl Zib'), ('99102', 'Quorl Zib Small'), ('99103', 'Quorl Zib Wump')])
    assert [n for n, _ in _near(ps.search_index(index_file, 'quorl zib wump small '))] == ['99102', '99101']


def test_total_does_not_count_near(world):
    for text in ('syn brick 2 x 4 face', 'syn tank zzzz', 'syn reddish brown quill holder', 'syn vexil deep stud tile'):
        for end in range(len(text) + 1):
            found = ps.search_index(world[1], text[:end], limit=1000)
            assert found['total'] == len(found['hits']) == ps.search_index(world[1], text[:end], limit=0)['total'], text[:end]
            assert not set(_numbers(found)) & {entry['number'] for entry in found['near']}, text[:end]


def test_a_word_is_not_corrected_to_one_that_finds_nothing_shown(tmp_path):
    parts = [('99101', 'Zib Plain'), ('99102', 'Zib Florpum'), ('99103', 'Zib Clarp'), ('99104', 'Zib Clorp')]
    index_file = _made(tmp_path, parts, prints=[('99102', '99101'), ('99103', '99101')])
    found = ps.search_index(index_file, 'florpium ')
    assert found['corrected'] == [] and found['missing'] == ['florpium']
    assert ps.search_index(index_file, 'florpium ', prints=True)['corrected'] == [{'typed': 'florpium', 'word': 'florpum'}]
    assert ps.search_index(index_file, 'clerp ')['corrected'] == [{'typed': 'clerp', 'word': 'clorp'}]
    assert ps.search_index(index_file, 'clerp ', prints=True)['corrected'] == [{'typed': 'clerp', 'word': 'clarp'}]


def test_a_correction_fits_the_other_words(tmp_path):
    index_file = _made(tmp_path, [('99101', 'Florpa Lid'), ('99102', 'Florpa Box'), ('99103', 'Flurpa Zib')])
    assert ps.search_index(index_file, 'flrpa ')['corrected'] == [{'typed': 'flrpa', 'word': 'florpa'}]
    found = ps.search_index(index_file, 'flrpa zib ')
    assert found['corrected'] == [{'typed': 'flrpa', 'word': 'flurpa'}] and _numbers(found) == ['99103']
    none_fits = ps.search_index(index_file, 'flrpa qqqq ')
    assert none_fits['corrected'] == [{'typed': 'flrpa', 'word': 'florpa'}] and none_fits['missing'] == ['qqqq']


def test_correction_can_be_switched_off(tmp_path):
    index_file = _made(tmp_path, [('99101', 'Florpa Lid')])
    found = ps.search_index(index_file, 'flrpa ', correct=False)
    assert found['corrected'] == [] and found['missing'] == ['flrpa'] and found['total'] == 0


def test_near_is_empty_in_every_other_state(tmp_path, pair, monkeypatch):
    assert ps.search(tmp_path / 'none' / 'brickwork.db', 'syn tank')['near'] == []
    assert ps.search(pair, 'syn tank')['near'] == []
    monkeypatch.setenv('BW_READ_ONLY', '1')
    assert ps.search(pair, 'syn tank')['near'] == []


def test_ignore_rules_ship_synonym_file():
    root = Path(__file__).resolve().parents[1]
    for name in ('.gitignore', '.dockerignore'):
        lines = [line.strip() for line in (root / name).read_text(encoding='utf-8').splitlines()]
        assert '!brickwork/core/part_synonyms.csv' in lines, name
        assert lines.index('!brickwork/core/part_synonyms.csv') > lines.index('*.csv'), name


def test_shipped_synonym_file():
    assert ps.SYNONYMS.is_file()
    root = Path(__file__).resolve().parents[1]
    rules = ps.read_synonyms(ps.SYNONYMS)

    words_path = root / 'tests' / 'fixtures' / 'catalogue_words.txt'
    known = {line.strip() for line in words_path.read_text(encoding='utf-8').splitlines()
             if line.strip() and not line.strip().startswith('#')}

    with open(ps.SYNONYMS, encoding='utf-8-sig', newline='') as f:
        reader = csv.reader(f)
        header = next(reader, None)
        assert header == ['words', 'when', 'unless']
        seen = set()
        for row in reader:
            line_no = reader.line_num
            if not row or not any(cell.strip() for cell in row):
                continue
            assert len(row) == 3, f'line {line_no}: expected 3 columns'
            key = tuple(cell.strip() for cell in row)
            assert key not in seen, f'line {line_no}: duplicate row'
            seen.add(key)
            for entry in row[0].split(';'):
                for token in ps.words(entry):
                    assert not re.fullmatch(r'\d{3,}\w*', token), f'line {line_no}: part number {token!r} in {entry!r}'
            for col in (row[1], row[2]):
                for part in re.split(r'[|+]', col):
                    cleaned = part.strip().lstrip('^')
                    for token in ps.words(cleaned):
                        if re.search(r'[a-z]', token):
                            assert ps.stem(token) in known, f'line {line_no}: {token!r} not in catalogue_words.txt'
        assert len(rules) == len(seen)
