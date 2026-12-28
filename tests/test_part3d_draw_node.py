"""#1969: the pure helper of the part drawing, in Node. The imports are cut out: the helper needs neither three.js nor a page."""
import json
from pathlib import Path
import re
import subprocess

from tests import rendered

SOURCE = Path(__file__).resolve().parents[1] / 'static' / 'web' / 'toni' / 'bw-part3d-draw.js'


def test_edge_colour(tmp_path):
    node = rendered.need_node()
    module = tmp_path / 'draw.mjs'
    module.write_text(re.sub(r'^import .*$', '', SOURCE.read_text(encoding='utf-8'), flags=re.MULTILINE), encoding='utf-8')
    script = (f'import {{edgeColour}} from {json.dumps(module.as_uri())};\n'
              "console.log(JSON.stringify(['000000', 'FFFFFF', 'C91A09', 'F2CD37'].map(edgeColour)));\n")
    runner = tmp_path / 'run.mjs'
    runner.write_text(script, encoding='utf-8')
    result = subprocess.run([node, str(runner)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == ['595959', '737373', '5A0C04', '6D5C19']
