"""API v2: the order in which `GET /lots/{id}/candidate-sets` refuses a request (P112 #942)."""
from tests.api2 import call, v2  # noqa: F401
from tests.app4 import app4  # noqa: F401
from tests.test_candidate_sets import coll, db, lot, pair  # noqa: F401 — the fixtures of the service tests

PATH = '/lots/{}/candidate-sets'


def test_the_ignore_common_flag_is_read_before_the_limit(v2, lot):
    answer = call(v2, PATH.format(lot.id) + '?ignore_common=maybe&limit=0')
    assert answer.status_code == 400 and answer.json['code'] == 'unknown_filter'


def test_the_limit_is_refused_before_the_score_and_the_lot_length(v2, lot):
    answer = call(v2, PATH.format(lot.id) + '?limit=0&min_score=101')
    assert answer.status_code == 422 and 'limit is 1 to 100' in answer.get_data(as_text=True)
    answer = call(v2, PATH.format('x' * 100) + '?year_from=2005&year_to=2001')
    assert answer.status_code == 422 and 'year_from and year_to' in answer.get_data(as_text=True)
