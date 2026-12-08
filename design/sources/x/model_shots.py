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
inside = lambda *names: [i for i, x in enumerate(BW['inst']) if x[3] in {SUB[n] for n in names}]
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
    # the frames after D3 (x2_frames.py): one kind only, the last complete step, sections by status, one part at its steps
    SHOTS |= {
        f'view-step30-{tag}': dict(v, step=29, newStep=True, **MISS), f'view-place-{tag}': dict(v, step=8, state=put('mark', PANEL), **MISS),
        f'view-sections-{tag}': dict(v, state=put('hatch', inside('Castle', 'Sarrasin', 'Drawbridge', 'Horse1')), rest='whole'),
    }
    if tag == 'd':   # on the states sheet only, one size
        SHOTS |= {
            f'view-only-missing-{tag}': dict(v, state=put('mark', BRICK, ARCH, FLAG), **MISS), f'view-only-damaged-{tag}': dict(v, state=put('damaged', PANEL), **MISS),
            f'view-sections-all-{tag}': dict(v, state=put('hatch', inside('Horse1', 'Horse4')) | put('damaged', inside('Horse2')) | put('pale', inside('MiniFig05-08', 'MiniFig01-02')), rest='whole'),
            f'view-place21-{tag}': dict(v, step=20, state=put('mark', PANEL), **MISS),
            f'view-gap31-{tag}': dict(v, step=30, state=put('mark', ARCH[:-1]) | put('gap', ARCH[-1:]), **MISS),
        }

MANY = GAPS + [pieces(p, c)[-1] for p, c in (('2345', 0), ('3010', 0), ('2462', 0), ('3004', 0), ('3021', 7), ('3020', 7), ('3035', 7), ('3460', 7), ('4460a', 0), ('3005', 0), ('3023', 0), ('3024', 0))]   # 16 pieces in 15 lines
SHOTS |= {'share-tall-d': dict(w=1620, h=1380, dist=.78, state=put('solid', GAPS), **MISS), 'share-many-d': dict(w=1440, h=900, dist=.74, state=put('solid', MANY), **MISS)}

# alternatives from loose stock, what loose stock lacks, the model pulled apart (x3_frames.py: #1103, #1110, #1263)
DGRAY = '#6D6E5C'
NEED = {('3004', 0): 28, ('3005', 0): 20, ('3004', 7): 14, ('3005', 7): 10, ('2357', 0): 8, ('3622', 0): 8, ('3010', 0): 6, ('4444', 0): 4, ('2345', 0): 4, ('4495a', 4): 4, ('3021', 7): 3, ('4477', 0): 3, ('4490', 0): 2}
NEEDED = [i for k, n in NEED.items() for i in pieces(*k)[-n:]]     # 114 pieces in 13 lines, the last ones of each line in step order
STUCK = min(BW['inst'][i][2] for i in NEEDED)                      # from 0: the first step that lacks a part
SECTIONS = [[i for i, n in enumerate(BW['subs']) if n.split(' > ')[0] == top] for top in dict.fromkeys(n.split(' > ')[0] for n in BW['subs'])]
for tag, (w, h), (vw, vh) in (('d', D, V), ('p', P, VP)):
    b, v = (dict(w=x, h=y, dist=.74 if tag == 'd' else .84) for x, y in ((w, h), (vw, vh)))
    SHOTS |= {
        f'view-alt-{tag}': dict(v, state=put('through', BRICK), **MISS), f'view-alt-preview-{tag}': dict(v, state=put('through', BRICK[:-2]) | put(DGRAY, BRICK[-2:]), **MISS),
        f'view-alt-taken-{tag}': dict(v, state=put('through', BRICK[:-2] + BRICK[-1:]) | put(DGRAY, BRICK[-2:-1]), **MISS),
        f'hero-need-{tag}': dict(b, state=put('ghost', NEEDED)), f'view-need-{tag}': dict(v, state=put('mark', NEEDED), **MISS),
        f'view-apart-{tag}': dict(v, state=put('ghost', GAPS), sections=SECTIONS, apart=1, dist=.84), f'view-half-{tag}': dict(v, state=put('ghost', GAPS), sections=SECTIONS, apart=.5, dist=.84),
    }
SHOTS |= {'view-need-step-d': dict(w=V[0], h=V[1], dist=.74, step=STUCK, newStep=True, state=put('gap', [i for i in NEEDED if BW['inst'][i][2] == STUCK]), **MISS)}

# the colour the missing pieces are shown in (x5_frames.py: #1440); LIGHT: a copy that lacks light grey pieces
SHOWN = {'orange': '#DA4E08', 'blue': '#0B5FC0', 'pink': '#B00D6B'}
LIGHT = pieces('3004', 7)[-3:] + pieces('3021', 7)[-1:] + pieces('3005', 7)[-3:] + pieces('2339', 7)[-1:]
for tag, (w, h), (vw, vh) in (('d', D, V), ('p', P, VP)):
    b, v = (dict(w=x, h=y, dist=.74 if tag == 'd' else .84) for x, y in ((w, h), (vw, vh)))
    SHOTS |= {f'hero-missing-orange-{tag}': dict(b, state=put('solid:' + SHOWN['orange'], GAPS), **MISS),
              f'view-missing-orange-{tag}': dict(v, state=put('mark:' + SHOWN['orange'], BRICK, ARCH, FLAG) | put('damaged', PANEL), **MISS)}
    if tag == 'd':
        SHOTS |= {'hero-light-d': dict(b, state=put('solid', LIGHT), **MISS), 'view-missing-line-orange-d': dict(v, state=put('through:' + SHOWN['orange'], ARCH), at=ARCH, **MISS)}
        SHOTS |= {f'hero-light-{n}-d': dict(b, state=put('solid:' + c, LIGHT), **MISS) for n, c in SHOWN.items()}
        SHOTS |= {f'view-missing-{n}-d': dict(v, state=put('mark:' + SHOWN[n], BRICK, ARCH, FLAG) | put('damaged', PANEL), **MISS) for n in ('blue', 'pink')}

# the rest of the model in its part colours, and Missing in the full view's Model tab (x6_frames.py: #1449)
PALE = '#E4E6E2'
for tag, (w, h), (vw, vh) in (('d', D, V), ('p', P, VP)):
    b, v = (dict(w=x, h=y, dist=.74 if tag == 'd' else .84) for x, y in ((w, h), (vw, vh)))
    for n, c in (('orange', SHOWN['orange']), ('pale', PALE)):
        SHOTS |= {f'hero-in-{n}-{tag}': dict(b, state=put('solid:' + c, GAPS), halo=True), f'view-gaps-in-{n}-{tag}': dict(v, state=put('solid:' + c, GAPS), halo=True),
                  f'view-missing-in-{n}-{tag}': dict(v, state=put('mark:' + c, BRICK, ARCH, FLAG) | put('damaged', PANEL), halo=True)}
    SHOTS |= {f'view-whole-{tag}': dict(v), f'view-gaps-orange-{tag}': dict(v, state=put('solid:' + SHOWN['orange'], GAPS), **MISS), f'view-gaps-{tag}': dict(v, state=put('solid', GAPS), **MISS)}
    if tag == 'd':
        SHOTS |= {f'hero-in-{n}-d': dict(b, state=put('solid:' + SHOWN[n], GAPS), halo=True) for n in ('blue', 'pink')}
        SHOTS |= {'hero-light-in-orange-d': dict(b, state=put('solid:' + SHOWN['orange'], LIGHT), halo=True), 'hero-light-in-pale-d': dict(b, state=put('solid:' + PALE, LIGHT), halo=True),
                  'view-missing-line-in-orange-d': dict(v, state=put('through:' + SHOWN['orange'], ARCH), at=ARCH, halo=True)}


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
