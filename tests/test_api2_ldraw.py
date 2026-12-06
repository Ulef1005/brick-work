"""`GET /catalogue/ldraw` and the `ldraw` block of the catalogue status (#1098). The catalogue is the fixture catalogue built with
invented LDraw rows; the part numbers and colours are the fixture's own."""
import pytest

from tests.api2 import call, v2, validate  # noqa: F401
from tests.app4 import app4, coll, make_pair, world  # noqa: F401

PART_MAPPINGS = [['3001', 'LD', '3001', 'True', 'True'], ['3023', 'LD', '3023a', 'True', 'True'], ['3001', 'LD', '3002', 'True', 'False'],
                 ['3023', 'LD', '3002', 'True', 'False']]
COLOUR_MAPPINGS = [['4', 'LD', '4', '["Red"]', 'True', 'True'], ['15', 'LD', '15', '["White"]', 'True', 'True'],
                   ['0', 'LD', '99', '["A"]', 'True', 'False'], ['4', 'LD', '99', '["A"]', 'True', 'False']]


@pytest.fixture
def pair(tmp_path):
    """The rich fixture catalogue, built with the optional LDraw files."""
    return make_pair(tmp_path, rich=True, extra_dump={'part_mappings': PART_MAPPINGS, 'color_mappings': COLOUR_MAPPINGS})


def data(response):
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.json['data']


def test_a_part_and_a_colour_are_resolved_and_the_answer_follows_the_contract(v2, coll):
    response = call(v2, '/catalogue/ldraw?part=3001.dat&color=4')
    body = data(validate(response, 'get_catalogue_ldraw'))
    assert body['available'] is True
    assert body['part']['status'] == 'matched' and body['part']['rule'] == 'ld_row' and body['part']['ldraw_id'] == '3001'
    assert body['part']['item']['id'] == coll.item('parts', '3001') and body['part']['item']['rebrickable'] == {'key': '3001'}
    assert body['colour']['status'] == 'matched' and body['colour']['color']['id'] == coll.colour('4') and body['colour']['ldraw_code'] == 4


def test_a_part_alone_or_a_colour_alone_is_answered_with_the_other_null(v2, coll):
    body = data(call(v2, '/catalogue/ldraw?part=3023a'))
    assert body['colour'] is None and body['part']['item']['id'] == coll.item('parts', '3023')
    body = data(call(v2, '/catalogue/ldraw?color=15'))
    assert body['part'] is None and body['colour']['color']['id'] == coll.colour('15')


def test_a_rule_that_widens_the_mapping_is_inferred_and_named(v2, coll):
    body = data(call(v2, '/catalogue/ldraw?part=3001p01'))
    assert (body['part']['status'], body['part']['rule'], body['part']['printed'], body['part']['used_id']) == ('inferred', 'print', True, '3001')
    assert body['part']['item']['id'] == coll.item('parts', '3001')
    body = data(call(v2, '/catalogue/ldraw?part=' + '10294%20-%20titanic%20-%203023a.dat'))
    assert (body['part']['status'], body['part']['rule']) == ('inferred', 'embedded>ld_row')


def test_what_is_not_found_is_unmatched_with_a_reason_and_no_item(v2, coll):
    body = data(validate(call(v2, '/catalogue/ldraw?part=30499&color=16'), 'get_catalogue_ldraw'))
    assert (body['part']['status'], body['part']['reason'], body['part']['item']) == ('unmatched', 'no_mapping', None)
    assert (body['colour']['status'], body['colour']['reason'], body['colour']['color']) == ('unmatched', 'inherit', None)


def test_an_ambiguous_id_names_every_candidate_and_picks_none(v2, coll):
    body = data(validate(call(v2, '/catalogue/ldraw?part=3002&color=99'), 'get_catalogue_ldraw'))
    assert body['part']['item'] is None and body['part']['reason'] == 'ambiguous'
    assert {c['id'] for c in body['part']['candidates']} == {coll.item('parts', '3001'), coll.item('parts', '3023')}
    assert body['colour']['reason'] == 'ambiguous' and body['colour']['color'] is None


def test_a_request_with_neither_part_nor_color_or_a_bad_color_is_422(v2, coll):
    for path in ('/catalogue/ldraw', '/catalogue/ldraw?part=', '/catalogue/ldraw?color=red', '/catalogue/ldraw?color=-1',
                 '/catalogue/ldraw?color=%C2%B2', '/catalogue/ldraw?part=' + 'x' * 201):
        response = call(v2, path)
        assert response.status_code == 422, path
    assert call(v2, '/catalogue/ldraw?part=1&x=2').status_code == 400


def test_the_status_says_where_the_mapping_comes_from(v2, coll):
    status = data(call(v2, '/catalogue/status'))
    ld = status['ldraw']
    assert ld['available'] is True and ld['part_rows'] == 4 and ld['ldraw_ids'] == 3 and ld['colour_codes'] == 3
    assert ld['source'] == "Rebrickable's part_mappings and color_mappings" and ld['built_at'].startswith('2026-10-23')
    assert [f['name'] for f in ld['files']] == ['part_mappings.csv.gz', 'color_mappings.csv.gz'] and ld['files'][0]['rows'] == 4
    validate(call(v2, '/catalogue/status'), 'get_catalogue_status')

