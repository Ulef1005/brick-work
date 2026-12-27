"""The review card and the last step of Part Spotter (#1954, #1955): target chips, the only colour, the own places and the new lot's fields fit at 320, 375, 390 and 1440 in light and dark.
A real render of the page with its own stylesheets and scripts inlined, offline, no screenshots."""
import json
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from tests import rendered
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
LOCATION = 'Cabinet A'
STORAGE = 'Drawer' + 'x' * 54                       # 60 characters without a space
LOT = 'Flea market bag from the spring sale 24!'    # 40 characters


def local(url):
    return (ROOT / urlsplit(url).path.lstrip('/')).read_text(encoding='utf-8')


@rendered.group
def test_review_card_fits(client, coll, world, tmp_path):
    chrome = rendered.chrome()
    storage = coll.storage(STORAGE, parent_id=coll.storage(LOCATION))
    response = client.get('/workbench/part-to-inventory')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    for link in soup.select('link[rel=stylesheet]'):
        style = soup.new_tag('style')
        style.string = local(link['href'])
        link.replace_with(style)
    deferred = []
    for script in soup.select('script[src]'):
        later = script.has_attr('defer')
        script.string = local(script['src']).replace('</script', '<\\/script')
        del script['src']
        if later:
            del script['defer']
            deferred.append(script.extract())
    for script in deferred:
        soup.body.append(script)
    base_classes = [c for c in soup.html.get('class', []) if c not in ('tw-light', 'tw-dark')]
    for mode in ('light', 'dark'):
        soup.html['class'] = base_classes + [f'tw-{mode}']
        (tmp_path / f'review-{mode}.html').write_text(str(soup), encoding='utf-8')
    (tmp_path / 'manifest.json').write_text(json.dumps(dict(storage=storage, name=STORAGE, lot=LOT)))
    result = subprocess.run(['node', 'tests/toni_part_spotter_review_geometry.cjs', chrome, str(tmp_path)],
                            capture_output=True, text=True, timeout=300, cwd=ROOT)
    print(result.stdout)
    assert result.returncode == 0, result.stdout + result.stderr
