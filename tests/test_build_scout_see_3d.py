"""#1486 part D1: Build Scout's set page links the full view only for a set with a ready model."""
from bs4 import BeautifulSoup

from tests.app4 import app4, client, coll, pair, world  # noqa: F401 (fixtures)
from tests.model3d_helpers import add_model


def test_no_model_has_no_see_3d_link(client, world):
    response = client.get(f'/workbench/build-scout/{world.keep}')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    assert soup.find('a', string='See in 3D') is None


def test_ready_model_shows_see_3d_link(client, coll, world, tmp_path):
    add_model(coll.db, world.keep, state='ready', fixture='model3d_ties', tmp_path=tmp_path)
    coll.db.commit()
    response = client.get(f'/workbench/build-scout/{world.keep}')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    links = soup.find_all('a', string='See in 3D')
    assert len(links) == 1
    assert links[0]['href'] == f'/collection/item/{world.keep}/3d?build=stock'


def test_pending_model_has_no_see_3d_link(client, coll, world, tmp_path):
    add_model(coll.db, world.gate, state='pending', fixture='model3d_ties', tmp_path=tmp_path)
    coll.db.commit()
    response = client.get(f'/workbench/build-scout/{world.gate}')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    assert soup.find('a', string='See in 3D') is None
