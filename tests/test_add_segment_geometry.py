"""Add segmented control geometry (#1487): the real /manage/add render (not a fixture), offline, no screenshots."""
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from tests import rendered
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


@rendered.group
def test_add_segmented_checked_span_reaches_container_bottom(client, tmp_path):
    # Real /manage/add render (not a fixture), offline, no screenshots.
    chrome = rendered.chrome()
    response = client.get('/manage/add')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    for link in soup.select('link[rel=stylesheet]'):
        style = soup.new_tag('style')
        style.string = (ROOT / urlsplit(link['href']).path.lstrip('/')).read_text(encoding='utf-8')
        link.replace_with(style)
    for script in soup.select('script'):
        script.decompose()
    base_classes = [c for c in soup.html.get('class', []) if c not in ('tw-light', 'tw-dark')]
    script = soup.new_tag('script')
    soup.body.append(script)
    for mode in ('light', 'dark'):
        # theme.js applies tw-light / tw-dark on <html> (document.documentElement).
        soup.html['class'] = base_classes + [f'tw-{mode}']
        script.string = f"window.adminTheme={{mode:'{mode}'}};"
        (tmp_path / f'add-{mode}.html').write_text(str(soup), encoding='utf-8')
    result = subprocess.run(['node', 'tests/toni_add_geometry.cjs', chrome, str(tmp_path)],
                            capture_output=True, text=True, timeout=300, cwd=ROOT)
    print(result.stdout)
    assert result.returncode == 0, result.stdout + result.stderr
