"""The pull list's header names the whole minifigures (#1918): its parts and minifigures explain the number of pieces the list counts."""
from bs4 import BeautifulSoup
import pytest

from tests.app4 import app4, client, coll, pair  # noqa: F401 (fixtures)


def header(client, lot, set_id):
    response = client.get(f'/collection/lots/{lot}/pull/{set_id}?show=all')
    assert response.status_code == 200, response.text[:300]
    soup = BeautifulSoup(response.text, 'html.parser')
    return soup.select_one('.bp-title + .sub').text, soup.select_one('.bp-prog').get_text(' ', strip=True)


@pytest.mark.parametrize('figures, words', [(2, '2 minifigures'), (1, '1 minifigure')])
def test_the_header_names_the_minifigures_the_list_counts(client, coll, monkeypatch, figures, words):
    from brickwork.core import pull_list
    set_id, real = coll.item('sets', '1000-1'), pull_list._entries
    monkeypatch.setattr(pull_list, '_entries', lambda scout, chosen: [(key, figures if whole else need, whole) for key, need, whole in real(scout, chosen)])
    lot = coll.lot('Bag')
    sub, progress = header(client, lot, set_id)
    assert sub.endswith(f' parts · {words}'), sub
    totals = pull_list.state(coll.db, lot, set_id)['totals']
    assert totals['figures_need'] == figures and progress.startswith(f"0 of {totals['need']} pieces found")
