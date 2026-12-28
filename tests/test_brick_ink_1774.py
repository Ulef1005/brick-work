"""#1774: the text on a brick colour, one rule in Python (`add.colour_ink`) and in the scripts (`BrickRequest.ink`)."""
import json
from pathlib import Path
import subprocess

from brickwork.core.add import colour_ink
from tests.rendered import need_node

ROOT = Path(__file__).resolve().parent.parent
STEPS = [f'{n:02X}' for n in range(0, 256, 15)]
COLOURS = [r + g + b for r in STEPS for g in STEPS for b in STEPS]


def luminance(rgb):
    channels = [int(rgb[n:n + 2], 16) / 255 for n in (0, 2, 4)]
    return sum((c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4) * w for c, w in zip(channels, (.2126, .7152, .0722)))


def contrast(a, b):
    low, high = sorted((luminance(a), luminance(b)))
    return (high + .05) / (low + .05)


def test_the_text_on_every_brick_colour_is_readable():
    for rgb in COLOURS:
        ink, choice = colour_ink(rgb), {c: contrast(rgb, c[1:]) for c in ('#1A1816', '#FFFFFF')}
        assert contrast(rgb, ink[1:]) >= 4.5, (rgb, ink)
        assert ink == ('#000000' if max(choice.values()) < 4.5 else max(choice, key=choice.get)), rgb


def test_known_colours():
    assert {rgb: colour_ink(rgb) for rgb in ('05131D', 'FFFFFF', 'C91A09', 'F2CD37')} == {
        '05131D': '#FFFFFF', 'FFFFFF': '#1A1816', 'C91A09': '#FFFFFF', 'F2CD37': '#1A1816'}
    assert '#000000' in {colour_ink(rgb) for rgb in COLOURS}
    assert colour_ink(None) == '#FFFFFF'                       # no colour, no chip: the value is never shown


def test_the_scripts_follow_the_same_rule():
    script = f"""globalThis.window=globalThis;require({json.dumps(str(ROOT / 'static/web/toni/bw-request.js'))});
const ink=(window.BrickRequest||{{}}).ink;console.log(JSON.stringify([{json.dumps(COLOURS)}.map(ink),[null,'','red'].map(ink)]));"""
    ran = subprocess.run([need_node(), '-e', script], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    colours, none = json.loads(ran.stdout)
    assert colours == [colour_ink(rgb) for rgb in COLOURS] and none == [None, None, None]


def test_no_page_script_has_a_rule_of_its_own():
    own = sorted(p.name for p in (ROOT / 'static/web/toni').glob('bw-*.js') if '.7152' in p.read_text(encoding='utf-8'))
    # bw-part3d-draw.js uses the weight in edgeColour for edge lines, not text.
    assert own == ['bw-part3d-draw.js', 'bw-request.js']
