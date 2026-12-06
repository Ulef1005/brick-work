"""LDraw ids of parts and colours (#1098): the optional Rebrickable files, the two catalogue tables the builder fills from them,
and the resolver's rules. Invented data only: the part numbers are the spike models' real LDraw ids (so a test is named after the
part it stands for), the rows and names are made up. The real Rebrickable and LDraw files are never used here."""
from contextlib import closing
import gzip
import json
import shutil
import sqlite3
from types import SimpleNamespace

import pytest

from brickwork.store4 import ldraw
from brickwork.store4.builder import build
from brickwork.store4.connect import _uri
from brickwork.store4.dump import Dump, OPTIONAL_HEADERS
from brickwork.store4.errors import DumpError
from tests.store4_dump import COLORS, PARTS, write_dump, write_mappings

STAMP = '2026-10-23T12:00:00.000Z'
T, F = 'True', 'False'


def part(num, name=None):
    return (num, name or f'Part {num}', '5', 'Plastic')


# Rebrickable parts of the invented dump. 3023 and 3001 are in the shared fixture already.
EXTRA_PARTS = [part(n) for n in ('2454a', '572', '3816', '973', '14769', '28974', '6259', '11090', '5059', '10314', '6191', '3040', '3040b',
                                 '3020', '3626bpr0001', 'SN001B', '3004', '3005')]
# (part_num, ext_system, ext_id, is_export_id, is_import_id): part_mappings rows
PART_MAPPINGS = [
    ('3004', 'LD', '3004', T, T),
    ('3005', 'LD', '3005', T, T),
    ('11090', 'LD', '11090', T, T),                        # 10294-1: 11090 has an LD row; its alternate 5059 is what an inventory lists
    ('10314', 'LD', '10314', T, T),                        # 10294-1: 10314 has an LD row; its mould 6191 is what an inventory lists
    ('28974', 'LD', '28974a', T, T),                       # 10294-1: an embedded name once stripped
    ('6259', 'LD', '6259', T, T),
    ('3040b', 'LD', '3040b', T, T),                        # 6085-1: two parts share the LD id, one is the import row
    ('3040', 'LD', '3040b', T, F),
    ('3020', 'LD', '3626BPR0001', T, F),                   # an invented LD id in capitals is stored in lower case
    ('3626bpr0001', 'LD', '3626bpr0001', F, F),            # two parts share this id and neither is flagged as the import
    ('3023', 'BL', '3023', T, T),                          # another system: never an LDraw row
    ('no-part', 'LD', 'no-part', T, T),                    # a part the dump does not have
    ('3004', 'LD', '3004', T, T),                          # a duplicate of the first row
]
# (id, ext_system, ext_id, ext_descr, is_export_id, is_import_id): color_mappings rows
COLOUR_MAPPINGS = [
    ('4', 'LD', '4', '["Red"]', T, T),                     # a code with one colour
    ('0', 'LD', '0', '["Black"]', T, T),
    ('112', 'LD', '112', '["Invented_Violet"]', T, T),       # 112 reads as Rebrickable 112, not 1001
    ('1001', 'LD', '112', '["Invented_Violet"]', T, F),
    ('284', 'LD', '284', '["Invented_Lilac"]', T, F),   # 284 reads as 1094 (the one import row), not 236
    ('1094', 'LD', '284', '["Invented_Lilac"]', T, T),
    ('236', 'LD', '284', '["Invented_Lilac"]', T, F),
    ('178', 'LD', '178', '["Invented_Gold"]', T, T),     # two import rows: the colour whose id is the code, marked inferred
    ('1084', 'LD', '178', '["Invented_Gold"]', T, T),
    ('9100', 'LD', '500', '["Invented_A"]', T, T),         # two import rows and neither id is the code: the lowest id
    ('9101', 'LD', '500', '["Invented_B"]', T, T),
    ('9102', 'LD', '501', '["Invented_C"]', T, F),         # no import row at all: none is preferred
    ('9103', 'LD', '501', '["Invented_D"]', T, F),
    ('15', 'BL', '1', '["White"]', T, T),                  # another system
    ('777', 'LD', '777', '["Not_In_File"]', T, T),         # a colour the dump does not have
    ('43', 'LD', 'x', '[]', T, T),                         # a code that is not a number
    ('4', 'LD', '4', '["Red"]', T, T),                     # a duplicate
]
EXTRA_COLORS = [(k, f'Colour {k}', '112233', F) for k in ('112', '1001', '284', '1094', '236', '178', '1084', '9100', '9101', '9102', '9103')]
RELATIONSHIPS = [('A', '11090', '5059'), ('M', '10314', '6191'), ('A', '3004', '3005'), ('M', '3004', '3020')]


def tables(**more):
    out = dict(colors=[*COLORS, *EXTRA_COLORS], parts=[*PARTS, *EXTRA_PARTS], part_relationships=RELATIONSHIPS,
               part_mappings=PART_MAPPINGS, color_mappings=COLOUR_MAPPINGS)
    out.update(more)
    return out


def make(tmp_path, name='d1', **more):
    """Build a catalogue from an invented dump with the LDraw files; returns (report, catalogue path)."""
    dump = write_dump(tmp_path / name, **tables(**more))
    target = tmp_path / 'catalogue.db'
    maps = tmp_path / 'maps' if (tmp_path / 'maps').exists() else write_mappings(tmp_path / 'maps')
    return build(dump, target, app_version='4.0.test', now=STAMP, mappings_dir=maps), target


def attached(cat):
    db = sqlite3.connect(':memory:', uri=True)
    db.row_factory = sqlite3.Row
    db.execute('ATTACH DATABASE ? AS catalogue', (_uri(cat, 'ro'),))
    return db


def item_ids(cat):
    with closing(sqlite3.connect(cat)) as db:
        return {k: i for i, k in db.execute("SELECT id, born_key FROM item WHERE born_namespace='parts'")}


def colour_ids(cat):
    with closing(sqlite3.connect(cat)) as db:
        return {k: i for i, k in db.execute('SELECT id, born_key FROM color')}


@pytest.fixture
def world(tmp_path):
    report, cat = make(tmp_path)
    with closing(attached(cat)) as db:
        yield SimpleNamespace(report=report, cat=cat, db=db, items=item_ids(cat), colours=colour_ids(cat), tmp=tmp_path,
                              resolver=lambda: ldraw.Resolver(db))


# ---------- the optional files in the dump ----------

def test_the_two_files_are_optional_and_the_twelve_stay_required(tmp_path):
    full = write_dump(tmp_path / 'full', **tables())
    plain = write_dump(tmp_path / 'plain')
    assert Dump(full).has('part_mappings') and Dump(full).has('color_mappings')
    assert not Dump(plain).has('part_mappings') and not Dump(plain).has('color_mappings')
    assert len(Dump(plain).files()) == 12 and len(Dump(full).files()) == 14
    (plain / 'themes.csv.gz').unlink()
    with pytest.raises(DumpError, match='themes.csv.gz'):
        Dump(plain)


def test_a_dump_without_the_files_builds_and_says_the_mapping_is_not_there(tmp_path):
    dump = write_dump(tmp_path / 'd')
    report = build(dump, tmp_path / 'catalogue.db', app_version='x', now=STAMP, mappings_dir=write_mappings(tmp_path / 'maps'))
    ld = report['counts']['ldraw']
    assert ld['present'] is False and ld['part_rows'] == 0 and ld['error'] is None
    assert [f['name'] for f in report['files']][-1] == 'themes.csv.gz'
    with closing(attached(tmp_path / 'catalogue.db')) as db:
        assert db.execute('SELECT count(*) FROM catalogue.ldraw_part').fetchone()[0] == 0
        assert ldraw.Resolver(db).available() is False and ldraw.summary(db) is None


def test_a_malformed_optional_file_skips_the_layer_and_the_build_succeeds(tmp_path):
    for label, body in (('header', b'part_num,system,id\n3023,LD,3023\n'), ('gzip', b'this is not gzip'), ('width', b'x'), ('deflate', b'')):
        out = tmp_path / label
        write_dump(out, **tables())
        path = out / 'part_mappings.csv.gz'
        if label == 'header':
            path.write_bytes(gzip.compress(body))
        elif label == 'gzip':
            path.write_bytes(body)
        elif label == 'deflate':                                                                  # a valid gzip header over a garbled stream
            good = bytearray(gzip.compress(b'part_num,ext_system,ext_id,is_export_id,is_import_id\n' + b'3023,LD,3023,True,True\n' * 400))
            good[len(good) // 2:len(good) // 2 + 8] = b'\xff' * 8
            path.write_bytes(bytes(good))
        else:
            path.write_bytes(gzip.compress((OPTIONAL_HEADERS['part_mappings'] + '\n3023,LD,3023\n').encode()))
        report = build(out, tmp_path / f'{label}.db', app_version='x', now=STAMP, mappings_dir=write_mappings(tmp_path / 'maps'))
        ld = report['counts']['ldraw']
        assert ld['present'] is False and ld['error'] and 'part_mappings.csv.gz' in ld['error'], label
        assert report['counts']['items'] > 0
        with closing(sqlite3.connect(tmp_path / f'{label}.db')) as db:
            assert db.execute('SELECT count(*) FROM ldraw_part').fetchone()[0] == 0
            assert db.execute('SELECT count(*) FROM ldraw_color').fetchone()[0] == 0


def test_an_unreadable_optional_file_is_reported_and_costs_only_the_layer(tmp_path, monkeypatch):
    dump = write_dump(tmp_path / 'd', **tables())
    real = type(dump).read_bytes

    def read_bytes(self):
        if self.name == 'color_mappings.csv.gz':
            raise PermissionError('denied')
        return real(self)
    monkeypatch.setattr(type(dump), 'read_bytes', read_bytes)
    report = build(dump, tmp_path / 'catalogue.db', app_version='x', now=STAMP, mappings_dir=write_mappings(tmp_path / 'maps'))
    ld = report['counts']['ldraw']
    assert ld['present'] is False and 'color_mappings' in ld['error'] and 'denied' in ld['error']


def test_a_required_file_is_still_refused_when_it_is_malformed(tmp_path):
    dump = write_dump(tmp_path / 'd', **tables())
    (dump / 'parts.csv.gz').write_bytes(gzip.compress(b'part_num,name\n3023,x\n'))
    with pytest.raises(DumpError, match='parts.csv.gz'):
        build(dump, tmp_path / 'catalogue.db', app_version='x', now=STAMP, mappings_dir=write_mappings(tmp_path / 'maps'))


# ---------- what the builder stores ----------

def test_the_builder_fills_the_part_table_and_counts_it(world):
    ld = world.report['counts']['ldraw']
    # 10 distinct LD rows survive: the BL row, the part the dump lacks and the duplicate are left out
    assert ld['present'] is True and ld['error'] is None
    assert ld['part_rows'] == 10 and ld['ldraw_ids'] == 8 and ld['multi_item_ids'] == 2
    assert world.report['counts']['mapping_skipped']['ldraw_part_not_in_file'] == 1
    assert world.report['counts']['mapping_skipped']['ldraw_part_duplicate'] == 1
    rows = world.db.execute('SELECT ldraw_id, item_id, is_import, is_export FROM catalogue.ldraw_part ORDER BY ldraw_id, item_id').fetchall()
    assert ('3626bpr0001', world.items['3020'], 0, 1) in [tuple(r) for r in rows]          # stored in lower case, flags as given
    assert not any(r[0].upper() == r[0] and r[0].isalpha() for r in rows)
    assert not [r for r in rows if r[1] == world.items['3023']]                               # the BL row is not an LDraw row


def test_the_dump_files_are_recorded_in_the_build_with_their_rows(world):
    files = {f['name']: f for f in json.loads(world.db.execute('SELECT files_json FROM catalogue.build').fetchone()[0])}
    assert files['part_mappings.csv.gz']['rows'] == len(PART_MAPPINGS) and files['color_mappings.csv.gz']['rows'] == len(COLOUR_MAPPINGS)
    assert len(files['part_mappings.csv.gz']['sha256']) == 64 and len(files) == 14


def test_the_builder_fills_the_colour_table_and_picks_one_colour_per_code(world):
    c = world.colours
    rows = world.db.execute('SELECT ldraw_code, color_id, status, inverse_preferred, is_import, ldraw_name FROM catalogue.ldraw_color').fetchall()
    by_code = {}
    for r in rows:
        by_code.setdefault(r['ldraw_code'], []).append(r)
    preferred = {code: [r['color_id'] for r in rs if r['inverse_preferred']] for code, rs in by_code.items()}
    assert preferred[4] == [c['4']] and by_code[4][0]['status'] == 'matched'                          # a single row is the pick
    assert preferred[112] == [c['112']] and [r['status'] for r in by_code[112]] == ['matched', 'matched']   # 112, not 1001
    assert preferred[284] == [c['1094']]                                                              # 284, the one import row: not 236
    assert {r['color_id']: r['status'] for r in by_code[284]}[c['1094']] == 'matched'
    assert preferred[178] == [c['178']] and {r['color_id']: r['status'] for r in by_code[178]}[c['178']] == 'inferred'    # id equals the code
    assert preferred[500] == [c['9100']] and {r['color_id']: r['status'] for r in by_code[500]}[c['9100']] == 'inferred'  # else the lowest id
    assert preferred[501] == []                                                                       # no import row: none is preferred
    assert all(len(v) <= 1 for v in preferred.values())
    assert len(by_code[112]) == 2 and len(by_code[284]) == 3                                          # every row is kept
    assert by_code[4][0]['ldraw_name'] == '["Red"]'
    ld = world.report['counts']['ldraw']
    assert ld['colour_rows'] == 13 and ld['colour_codes'] == 7 and ld['multi_colour_codes'] == 5
    skipped = world.report['counts']['mapping_skipped']
    assert skipped['ldraw_colour_not_in_file'] == 1 and skipped['ldraw_colour_duplicate'] == 1 and skipped['ldraw_colour_code_not_a_number'] == 1


def test_one_preferred_colour_per_code_is_a_constraint_of_the_file(world):
    with pytest.raises(sqlite3.IntegrityError):
        with closing(sqlite3.connect(world.cat)) as db:
            db.execute('UPDATE ldraw_color SET inverse_preferred=1 WHERE ldraw_code=112')


def test_the_ldraw_layer_does_not_touch_the_bricklink_links_or_digests(tmp_path):
    plain, cat1 = make(tmp_path, 'a', part_mappings=[], color_mappings=[])
    shutil.copy(cat1, tmp_path / 'plain.db')
    other = tmp_path / 'other'
    other.mkdir()
    _, cat2 = make(other)
    with closing(sqlite3.connect(tmp_path / 'plain.db')) as a, closing(sqlite3.connect(cat2)) as b:
        for sql in ('SELECT * FROM item_link ORDER BY id', 'SELECT * FROM color_link ORDER BY id', 'SELECT id, bl_digest FROM inventory ORDER BY id'):
            assert a.execute(sql).fetchall() == b.execute(sql).fetchall()


# ---------- the resolver: one test per rule ----------

def test_rule1_an_ld_row_is_matched_11090_and_10314(world):
    r = world.resolver().part('11090.dat')
    assert (r.item_id, r.rule, r.status, r.used_id, r.printed) == (world.items['11090'], 'ld_row', 'matched', '11090', False)
    assert world.resolver().part('10314').item_id == world.items['10314']


def test_rule1_the_ld_id_need_not_be_the_part_number_28974a(world):
    r = world.resolver().part('28974a')
    assert (r.item_id, r.rule, r.status) == (world.items['28974'], 'ld_row', 'matched')


def test_rule1_the_import_row_decides_when_two_parts_share_an_id_3040b(world):
    r = world.resolver().part('3040b')
    assert r.item_id == world.items['3040b'] and r.item_ids == tuple(sorted((world.items['3040b'], world.items['3040']))) and r.status == 'matched'


def test_rule1_two_parts_and_no_import_row_is_ambiguous_and_unmatched_3626bpr0001(world):
    r = world.resolver().part('3626BPR0001.DAT')
    assert (r.item_id, r.status, r.reason, r.rule) == (None, 'unmatched', 'ambiguous', 'ld_row')
    assert set(r.item_ids) == {world.items['3020'], world.items['3626bpr0001']}


def test_rule1_beats_identity_when_an_id_is_both_3004(world):
    # 3004 is a Rebrickable part number and has an LD row: the LD row is rule 1 and says matched
    r = world.resolver().part('3004')
    assert (r.rule, r.status) == ('ld_row', 'matched')


def test_rule3_a_rebrickable_part_number_is_the_part_3023(world):
    r = world.resolver().part('3023')
    assert (r.item_id, r.rule, r.status, r.used_id) == (world.items['3023'], 'identity', 'inferred', '3023')


def test_rule3_a_capital_in_rebrickables_number_is_ignored_sn001b(world):
    r = world.resolver().part('sn001b')
    assert (r.item_id, r.rule, r.status) == (world.items['SN001B'], 'identity', 'inferred')
    assert world.resolver().part('SN001B.dat').item_id == world.items['SN001B']


def test_rule4_a_missing_variant_letter_is_added_2454(world):
    r = world.resolver().part('2454')
    assert (r.item_id, r.rule, r.status, r.used_id) == (world.items['2454a'], 'variant', 'inferred', '2454a')


def test_rule4_a_trailing_letter_is_dropped_572a_and_3816b(world):
    assert world.resolver().part('572a').item_id == world.items['572'] and world.resolver().part('572a').rule == 'variant'
    r = world.resolver().part('3816b')
    assert (r.item_id, r.used_id, r.status) == (world.items['3816'], '3816', 'inferred')


def test_rule4_a_number_that_does_not_end_in_digit_letter_is_not_trimmed(world):
    assert world.resolver().part('30104k02').status == 'unmatched'
    assert world.resolver().part('xx').status == 'unmatched'


def test_rule5_a_print_is_the_plain_part_973p40_and_973p41(world):
    for name in ('973p40', '973p41.dat'):
        r = world.resolver().part(name)
        assert (r.item_id, r.rule, r.status, r.printed, r.used_id) == (world.items['973'], 'print', 'inferred', True, '973'), name


def test_rule5_the_print_stem_goes_through_the_variant_rule_too_2454p01_and_3626ap01(world):
    assert world.resolver().part('3626ap01').status == 'unmatched'
    assert world.resolver().part('2454p01').item_id == world.items['2454a']                     # stem 2454 -> variant 2454a
    assert world.resolver().part('2454p01').printed is True


def test_rule2_an_embedded_name_is_read_after_its_last_dash_28974a_and_6259(world):
    r = world.resolver().part('10294 - titanic - 28974a.dat')
    assert (r.item_id, r.rule, r.status, r.used_id) == (world.items['28974'], 'embedded>ld_row', 'inferred', '28974a')
    r = world.resolver().part('10294 - titanic - 6259.dat')
    assert (r.item_id, r.rule, r.status) == (world.items['6259'], 'embedded>ld_row', 'inferred')


def test_rule2_an_embedded_print_is_the_plain_part_14769pta(world):
    r = world.resolver().part('10294 - titanic - 14769pta.dat')
    assert (r.item_id, r.rule, r.printed, r.status) == (world.items['14769'], 'embedded>print', True, 'inferred')
    assert world.resolver().part('164 - 004757b.dat').status == 'unmatched'                     # an embedded name with no part behind it


def test_rule2_an_embedded_name_stays_ambiguous_when_its_ld_row_is_3626bpr0001(world):
    r = world.resolver().part('10294 - titanic - 3626bpr0001.dat')
    assert (r.status, r.reason, r.rule) == ('unmatched', 'ambiguous', 'embedded>ld_row')


def test_rule7_nothing_found_is_unmatched_with_a_reason_30499_79_30104k02_243c02_736_004757x(world):
    for name in ('30499', '79', '30104k02', '243c02', '736', '004757x'):
        r = world.resolver().part(name)
        assert (r.item_id, r.item_ids, r.status, r.reason, r.rule) == (None, (), 'unmatched', 'no_mapping', None), name


def test_a_sub_part_and_a_primitive_are_not_parts_s_and_p_directories(world):
    r = world.resolver().part('s\\3023s01.dat')
    assert (r.status, r.reason, r.item_id) == ('unmatched', 'subpart', None)
    assert world.resolver().part('S/3023S01.DAT').reason == 'subpart'
    assert world.resolver().part('p\\stud.dat').reason == 'primitive' and world.resolver().part('48\\1-4cyli.dat').reason == 'primitive'
    assert world.resolver().part('parts\\3023.dat').item_id == world.items['3023']             # the parts directory is no sign of a sub-part


def test_the_id_is_normalised_before_anything_else(world):
    assert ldraw.normalise(' PARTS\\3023.DAT ') == ('3023', None)
    r = world.resolver().part(' 3023.dat ')
    assert r.ldraw_id == '3023' and r.item_id == world.items['3023']


# ---------- rule 6: alternates and moulds ----------

def test_rule6_without_an_inventory_alternates_are_listed_not_taken_11090_and_10314(world):
    r = world.resolver().part('11090')
    assert r.item_id == world.items['11090'] and r.alternates == (('A', world.items['5059']),)
    r = world.resolver().part('10314')
    assert r.alternates == (('M', world.items['6191']),)


def test_rule6_an_alternate_in_the_inventory_replaces_the_part_11090(world):
    r = world.resolver().part('11090', within={world.items['5059'], world.items['3023']})
    assert (r.item_id, r.rule, r.status) == (world.items['5059'], 'alternate', 'inferred')
    assert world.items['11090'] in r.item_ids and r.reason is None


def test_rule6_a_mould_in_the_inventory_replaces_the_part_10314(world):
    r = world.resolver().part('10314', within={world.items['6191']})
    assert (r.item_id, r.rule, r.status) == (world.items['6191'], 'mold', 'inferred')


def test_rule6_the_part_itself_in_the_inventory_stays_as_it_was(world):
    r = world.resolver().part('11090', within={world.items['11090'], world.items['5059']})
    assert (r.item_id, r.rule, r.status) == (world.items['11090'], 'ld_row', 'matched')


def test_rule6_nothing_in_the_inventory_leaves_the_answer_and_a_relation_both_ways(world):
    r = world.resolver().part('11090', within={world.items['3023']})
    assert (r.item_id, r.rule) == (world.items['11090'], 'ld_row')
    r = world.resolver().part('5059')                                                          # the other side of the same pair is found too
    assert (r.rule, r.alternates) == ('identity', (('A', world.items['11090']),))
    r = world.resolver().part('3005', within={world.items['3004']})                            # parent side of an A row
    assert (r.item_id, r.rule) == (world.items['3004'], 'alternate')


def test_rule6_two_candidates_in_the_inventory_are_not_guessed_3004(world):
    r = world.resolver().part('3004', within={world.items['3005'], world.items['3020']})
    assert (r.item_id, r.rule, r.status) == (world.items['3004'], 'ld_row', 'matched')
    assert r.alternates == (('A', world.items['3005']), ('M', world.items['3020']))
    r = world.resolver().part('3004', within={world.items['3005'], world.items['3023']})
    assert (r.item_id, r.rule) == (world.items['3005'], 'alternate')
    assert world.resolver().part('11090', within=set()).item_id == world.items['11090']


# ---------- colours ----------

def test_a_colour_code_is_the_colour_rebrickable_marks_112_and_284(world):
    c = world.resolver().colour(112)
    assert (c.color_id, c.color_rule, c.status) == (world.colours['112'], 'ld_row', 'matched')
    assert world.resolver().colour('284').color_id == world.colours['1094']
    assert world.resolver().colour(4).color_id == world.colours['4']


def test_a_colour_rebrickable_did_not_choose_is_inferred_178_and_500(world):
    c = world.resolver().colour(178)
    assert (c.color_id, c.status) == (world.colours['178'], 'inferred')
    assert world.resolver().colour(500).color_id == world.colours['9100']


def test_a_colour_with_no_import_row_is_ambiguous_501(world):
    c = world.resolver().colour(501)
    assert (c.color_id, c.status, c.reason) == (None, 'unmatched', 'ambiguous')
    assert set(c.color_ids) == {world.colours['9102'], world.colours['9103']}


def test_inherit_edge_and_direct_colours_are_not_looked_up(world):
    assert [world.resolver().colour(code).reason for code in (16, 24, 0x2FF0000)] == ['inherit', 'inherit', 'direct']
    assert world.resolver().colour(99999).reason == 'no_mapping' and world.resolver().colour('red').reason == 'no_mapping'


def test_a_part_in_a_colour_has_the_weaker_status(world):
    r = world.resolver().resolve('11090', 112)
    assert (r.status, r.item_id, r.color_id) == ('matched', world.items['11090'], world.colours['112'])
    r = world.resolver().resolve('2454', 112)
    assert r.status == 'inferred' and r.rule == 'variant' and r.color_rule == 'ld_row'
    r = world.resolver().resolve('11090', 178)
    assert r.status == 'inferred'
    r = world.resolver().resolve('11090', 16)
    assert (r.status, r.reason, r.item_id, r.color_id) == ('unmatched', 'inherit', world.items['11090'], None)
    assert world.resolver().resolve('30499', 4).reason == 'no_mapping'
    r = world.resolver().resolve('5059', 4, within=None)
    assert r.color_id == world.colours['4']


# ---------- availability ----------

def test_an_older_catalogue_without_the_tables_answers_not_available(tmp_path):
    _, cat = make(tmp_path)
    with closing(sqlite3.connect(cat)) as db:
        db.executescript('DROP TABLE ldraw_part; DROP TABLE ldraw_color;')
    with closing(attached(cat)) as db:
        resolver = ldraw.Resolver(db)
        assert resolver.available() is False and ldraw.summary(db) is None
        assert resolver.part('3023').reason == 'unavailable' and resolver.colour(4).reason == 'unavailable'
        assert resolver.resolve('3023', 4).status == 'unmatched'


def test_no_catalogue_attached_is_not_available():
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    assert ldraw.Resolver(db).available() is False and ldraw.summary(db) is None


def test_the_summary_names_the_source_the_counts_and_the_files(world):
    s = ldraw.summary(world.db)
    assert s['available'] is True and s['part_rows'] == 10 and s['ldraw_ids'] == 8 and s['colour_codes'] == 7
    assert s['built_at'] and s['source'] == "Rebrickable's part_mappings and color_mappings"
    assert [f['name'] for f in s['files']] == ['part_mappings.csv.gz', 'color_mappings.csv.gz'] and s['files'][0]['rows'] == len(PART_MAPPINGS)


def test_a_resolver_remembers_what_it_found(world):
    queries = []
    world.db.set_trace_callback(queries.append)
    resolver = world.resolver()
    resolver.part('973p40')
    n = len(queries)
    assert n > 0
    resolver.part('973P40.DAT')
    assert len(queries) == n
    resolver.colour(112)
    n = len(queries)
    resolver.colour('112')
    assert len(queries) == n


def test_an_out_of_range_ldraw_colour_code_is_skipped_and_reported(tmp_path):
    report, cat = make(tmp_path, color_mappings=[*COLOUR_MAPPINGS, ('4', 'LD', '99999999999999999999', '["TooBig"]', T, T),
                                                 ('0', 'LD', '-1', '["Negative"]', T, T)])
    ld = report['counts']['ldraw']
    assert ld['present'] is True and ld['error'] and 'out of range' in ld['error']
    assert report['counts']['mapping_skipped']['ldraw_colour_code_out_of_range'] == 2
    assert ld['colour_rows'] == 13
    with closing(attached(cat)) as db:
        assert ldraw.last_error(db) == ld['error']


def test_a_lone_non_import_colour_row_is_preferred_and_inferred(tmp_path):
    _, cat = make(tmp_path, color_mappings=[('4', 'LD', '4', '["Red"]', T, T), ('0', 'LD', '0', '["Black"]', T, F)])
    with closing(attached(cat)) as db:
        rows = {r['ldraw_code']: r for r in db.execute('SELECT ldraw_code, status, inverse_preferred FROM catalogue.ldraw_color')}
        assert (rows[4]['status'], rows[4]['inverse_preferred']) == ('matched', 1)
        assert (rows[0]['status'], rows[0]['inverse_preferred']) == ('inferred', 1)
        resolver = ldraw.Resolver(db)
        assert resolver.colour(4).status == 'matched'
        assert resolver.colour(0).status == 'inferred' and resolver.colour(0).color_id is not None


def test_availability_checks_either_ldraw_table(tmp_path):
    _, cat = make(tmp_path, part_mappings=[], color_mappings=[('4', 'LD', '4', '["Red"]', T, T)])
    with closing(attached(cat)) as db:
        assert ldraw.has_rows(db) is True
        assert ldraw.Resolver(db).available() is True
        s = ldraw.summary(db)
        assert s is not None and s['available'] is True and s['colour_codes'] == 1
    with closing(sqlite3.connect(cat)) as db:
        db.execute('DELETE FROM ldraw_color')
        db.commit()
    with closing(attached(cat)) as db:
        assert ldraw.has_rows(db) is False
        assert ldraw.Resolver(db).available() is False
        assert ldraw.summary(db) is None


def test_a_primitive_and_a_part_with_the_same_basename_do_not_share_a_cache_entry(world):
    resolver = world.resolver()
    prim = resolver.part('p/3001')
    part_res = resolver.part('3001')
    assert (prim.status, prim.reason, prim.item_id) == ('unmatched', 'primitive', None)
    assert (part_res.status, part_res.reason, part_res.item_id) == ('inferred', None, world.items['3001'])


def test_an_ldraw_error_outlives_a_later_build_without_the_layer(tmp_path):
    report, cat = make(tmp_path, color_mappings=[*COLOUR_MAPPINGS, ('4', 'LD', '99999999999999999999', '["TooBig"]', T, T)])
    with closing(sqlite3.connect(cat)) as db:          # a BrickLink list load adds a build row whose counts have no ldraw entry
        db.execute("INSERT INTO build(id, kind, started_at, app_version, files_json, counts_json) "
                   "VALUES((SELECT max(id) + 1 FROM build), 'bricklink_list', '2026-12-06T00:00:00Z', '4.0', '[]', '{\"lists\": 1}')")
        db.commit()
    with closing(attached(cat)) as db:
        assert ldraw.last_error(db) == report['counts']['ldraw']['error'] and 'out of range' in ldraw.last_error(db)


def test_a_negative_or_huge_negative_colour_code_is_no_mapping(world):
    resolver = world.resolver()
    for code in (-1, -2**63 - 1):
        assert (resolver.colour(code).status, resolver.colour(code).reason) == ('unmatched', 'no_mapping')
