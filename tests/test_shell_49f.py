"""The shell geometry (#492: top bar 60, sub row 44, phone bar 56 + 40, tab bar 78) and the Jump sheet without helper copy."""
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
import pytest

from tests import rendered
from tests.app4 import app4, client, coll, pair, read, world

ROOT = Path(__file__).resolve().parents[1]


def test_jump_has_no_helper_copy_keyboard_line_or_add(client):
    soup = BeautifulSoup(client.get('/').data, 'html.parser')
    jump = soup.select_one('#global-jump')
    assert jump and not jump.has_attr('data-add-url')
    assert jump.select_one('#jump-message').text.strip() == ''
    assert not jump.select('#jump-add, a.button')
    for text in ('Search owned and wanted', 'Enter opens copy', 'Esc closes'):
        assert text not in jump.text
    assert jump.select_one('#jump-query[placeholder]') and jump.select_one('.jump-cancel')


def test_bottom_bar_variable_and_jump_sheet_css():
    css = (ROOT / 'static/web/toni/shell.css').read_text().replace(':where(:not(.b-prime,.b-prime *))', '')
    # The shell's own variables: no bar under a desktop, the frame's tab bar (--tw-tabbar-h) plus the phone's inset below 1024 px (#245: no forced minimum).
    assert re.search(r'^:root\{[^}]*--bw-bottom:0px', css, re.M)
    assert '@media(max-width:1023.98px){:root{--tw-topbar-h:56px;--bw-sub-h:40px;--bw-bottom:var(--bw-rail-h)}}' in css
    assert '--bw-rail-h:max(var(--tw-tabbar-h),calc(56px + var(--tw-safe-bottom,0px)));' in css   # #655: the inset counted once
    assert not re.search(r'--bw-bottom-inset', css) and 'max(34px' not in css
    sheet = re.search(r'#global-jump\{([^}]+)\}', css[css.index('@media(max-width:767.98px)'):]).group(1)
    for value in ('position:fixed', 'inset:0', 'width:100%', 'height:100dvh', 'max-width:none', 'max-height:none', 'border-radius:0'):
        assert value in sheet


@rendered.group
def test_shell_chromium_geometry(client, tmp_path):
    chrome = rendered.chrome()
    soup = BeautifulSoup(client.get('/').data, 'html.parser')
    for link in soup.select('link[rel=stylesheet]'):
        style = soup.new_tag('style')
        style.string = (ROOT / urlsplit(link['href']).path.lstrip('/')).read_text()
        link.replace_with(style)
    for script in soup.select('script'):
        script.decompose()
    script = soup.new_tag('script')
    script.string = "window.adminTheme={mode:'light'};\n" + (ROOT / 'static/web/toni/shell.js').read_text()
    soup.body.append(script)
    (tmp_path / 'shell.html').write_text(str(soup))
    result = subprocess.run(['node', 'tests/toni_shell_geometry.cjs', chrome, str(tmp_path)],
                            capture_output=True, text=True, timeout=180, cwd=ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


def test_fixed_clearances_follow_bottom_bar_variable():
    css = {n: (ROOT / 'static/web/toni' / n).read_text().replace(':where(:not(.b-prime,.b-prime *))', '') for n in
           ('toni.css', 'shell.css', 'bw-planning.css')}
    assert '.savebar{bottom:var(--bw-bottom)}' in css['toni.css'] and '.toast-live{bottom:calc(var(--bw-bottom) + var(--tw-s-4))}' in css['toni.css']
    assert 'calc(var(--bw-bottom) + 35px)' in css['bw-planning.css']
    assert 'calc(84px' not in css['bw-planning.css']
    # The footer clears the tab bar below 1024 px by the same variable.
    assert '.footer{padding:20px 20px calc(20px + var(--bw-bottom))}' in css['shell.css']
