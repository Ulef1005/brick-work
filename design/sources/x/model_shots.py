"""Milestone X (#1097), D3: the pictures of the real 6085-1 model that the frames show, rendered from the converted file.

    BW_MODEL_GLB=<6085-1 .glb> BW_THREE=<node_modules/three> python3 model_shots.py <out folder> [name …]

The converted model and three.js 0.181.2 are not in this repo: only the pictures are (model: Stefan Frenz, CC BY 2.0, LDraw OMR; parts: LDraw.org).
The gaps are made up. Missing pieces are the last ones of their part and colour in step order (#1259), except in the Missing parts tab, which marks
every piece of the part and colour (#1102).
"""
import base64, functools, http.server, json, os, pathlib, struct, sys, threading, urllib.parse

HERE = pathlib.Path(__file__).resolve().parent
GLB, THREE = pathlib.Path(os.environ['BW_MODEL_GLB']), pathlib.Path(os.environ['BW_THREE']).resolve()
raw = GLB.read_bytes()
BW = json.loads(raw[20:20 + struct.unpack('<I', raw[12:16])[0]])['scenes'][0]['extras']['bw']


def pieces(part, colour):
    return [i for i, x in enumerate(BW['inst']) if BW['parts'][x[0]] == part + '.dat' and x[1] == colour]


BRICK, ARCH, FLAG, PANEL = pieces('3622', 0), pieces('4490', 0), pieces('4495a', 4), pieces('2345', 0)
GAPS = BRICK[-2:] + ARCH[-1:] + FLAG[-1:]
SUB = {n.split(' > ')[-1][7:-4]: i for i, n in enumerate(BW['subs'])}
put = lambda kind, *lists: {p: kind for ps in lists for p in ps}
D, P, V, VP = (1440, 900), (780, 780), (2080, 1480), (780, 720)     # hero desktop and phone, full view desktop and phone, in device px
MISS = dict(rest='pale', lines=.25)
SHOTS = {}
for tag, (w, h), (vw, vh) in (('d', D, V), ('p', P, VP)):
    b, v = (dict(w=x, h=y, dist=.74 if tag == 'd' else .84) for x, y in ((w, h), (vw, vh)))
    SHOTS |= {
        f'hero-{tag}': dict(b, state=put('ghost', GAPS)), f'hero-whole-{tag}': dict(b),
        f'hero-missing-{tag}': dict(b, state=put('solid', GAPS), **MISS),
        f'hero-line-{tag}': dict(b, state=put('through', BRICK[-2:]) | put('ghost', ARCH[-1:], FLAG[-1:]), at=BRICK[-2:], **MISS),
        f'film-{tag}': dict(b, step=23, az=1.15, state=put('ghost', GAPS)), f'end-{tag}': dict(b | dict(dist=.9), az=1.9, state=put('ghost', GAPS)),
        f'view-{tag}': dict(v, state=put('ghost', GAPS)), f'view-sub-{tag}': dict(v, sub=[SUB['Drawbridge']]),
        f'view-missing-{tag}': dict(v, state=put('mark', BRICK, ARCH, FLAG) | put('damaged', PANEL), **MISS),
        f'view-missing-line-{tag}': dict(v, state=put('through', ARCH), at=ARCH, **MISS),
        f'view-step-{tag}': dict(v, step=30, newStep=True, state=put('gap', ARCH[-1:]), **MISS),
        f'view-through-{tag}': dict(v, state=put('mark', BRICK, ARCH, FLAG) | put('damaged', PANEL), rest='glass', lines=.12),
        f'view-front-{tag}': dict(v, az=1.5708, el=.12), f'view-side-{tag}': dict(v, az=0, el=.12), f'view-top-{tag}': dict(v, az=1.5708, el=1.5),
        f'view-part-{tag}': dict(v, state=put('chosen', PANEL), at=PANEL, **MISS),
    }


class Files(http.server.SimpleHTTPRequestHandler):
    extensions_map = {'.js': 'text/javascript', '.html': 'text/html', '': 'application/octet-stream'}

    def translate_path(self, path):
        path = urllib.parse.unquote(path.split('?')[0].split('#')[0])
        if path == '/model.glb':
            return str(GLB)
        root, rest = (THREE, path[7:]) if path.startswith('/three/') else (HERE, path)
        target = (root / rest.lstrip('/')).resolve()
        return str(target) if target.is_relative_to(root) else ''       # '' opens nothing: 404 for '..' and links that leave the folder

    def log_message(self, *a):
        pass


def main(out, names):
    from playwright.sync_api import sync_playwright
    out = pathlib.Path(out); out.mkdir(parents=True, exist_ok=True)
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Files); threading.Thread(target=srv.serve_forever, daemon=True).start()
    info = json.loads((out / 'anchors.json').read_text()) if (out / 'anchors.json').exists() else {}
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=os.environ.get('BRAND_CHROMIUM'), args=['--use-angle=metal', '--ignore-gpu-blocklist'])
        pg = b.new_page(); pg.on('console', lambda m: m.type == 'error' and print('PAGE', m.text)); pg.on('pageerror', lambda e: print('PAGE', e))
        pg.goto(f'http://127.0.0.1:{srv.server_port}/model_shots.html'); pg.wait_for_function('window.ready', timeout=60000)
        for n in names or SHOTS:
            r = pg.evaluate('c => { const r = shoot(c); return { ...r, png: document.getElementById("cv").toDataURL("image/png") } }', SHOTS[n])
            (out / f'{n}.png').write_bytes(base64.b64decode(r['png'].split(',')[1])); info[n] = r['at']; print(n, r['counts'], r['at'][:2])
        b.close()
    (out / 'anchors.json').write_text(json.dumps(info, indent=1))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2:])
