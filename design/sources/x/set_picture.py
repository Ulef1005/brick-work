"""The set picture of 6085-1 (not-mit/models/images/sets/6085-1.png, #1261): our own render of the LDraw model, cropped to the model.

    python3 set_picture.py GLB OUT.png THREE_FOLDER [CHROME]

GLB is the converted 6085-1 (not-mit/models/6085-1.glb), THREE_FOLDER a three.js 0.181.2 package folder (node_modules/three), CHROME a Chrome binary
(default: `python3 scripts/chrome.py path`). It renders 2400 x 1800 through model_shots.html with the edge lines at 30 % opacity, puts the picture on white,
crops to the model plus a 3 % margin and scales it to 1000 px on its longer side with Lanczos, which makes the lines thin. Needs Pillow and node.
Model: Stefan Frenz, CC BY 2.0, LDraw Official Model Repository; parts: LDraw.org (see not-mit/NOTICE.md)."""
import json, pathlib, subprocess, sys, tempfile

from PIL import Image

HERE = pathlib.Path(__file__).resolve().parent
CONFIG = dict(w=2400, h=1800, dist=1.0, lines=0.3)
MARGIN, LONG_SIDE = 0.03, 1000


def main(glb, out, three, chrome=None):
    chrome = chrome or subprocess.run([sys.executable, str(HERE.parents[2] / 'scripts' / 'chrome.py'), 'path'], check=True, capture_output=True, text=True).stdout.strip()
    with tempfile.TemporaryDirectory() as tmp:
        raw = pathlib.Path(tmp) / 'raw.png'
        subprocess.run(['node', str(HERE / 'render_shot.cjs'), chrome, glb, str(raw), json.dumps(CONFIG), three], check=True, timeout=300)
        image = Image.open(raw).convert('RGBA')
    left, top, right, bottom = image.split()[3].point(lambda v: 255 if v > 40 else 0).getbbox()
    m = int(max(right - left, bottom - top) * MARGIN)
    cropped = image.crop((max(0, left - m), max(0, top - m), min(image.width, right + m), min(image.height, bottom + m)))
    page = Image.new('RGBA', cropped.size, (255, 255, 255, 255))
    page.alpha_composite(cropped)
    page = page.convert('RGB')
    scale = LONG_SIDE / max(page.size)
    page.resize((round(page.width * scale), round(page.height * scale)), Image.LANCZOS).save(out, optimize=True)


if __name__ == '__main__':
    main(*sys.argv[1:])
