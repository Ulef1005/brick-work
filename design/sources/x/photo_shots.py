"""Stand-ins for a user's own photos (#1437): an invented castle of plain bricks on a table, rendered by photo_shots.html.

    BW_THREE=<three package> BRAND_CHROMIUM=<browser> python3 photo_shots.py [out]     write <out>/photos/NN.jpg (out: design/screens-b)
"""
import base64, http.server, io, os, pathlib, sys, threading
from PIL import Image
from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
OUT = (pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parents[1] / 'screens-b') / 'photos'
THREE = pathlib.Path(os.environ['BW_THREE']).expanduser().resolve()
L, P, MID = (1600, 1200), (1200, 1600), (16, 7, 12)
# size, field of view, camera, target; 01 and 02 are also shown large, the rest only as previews
SHOTS = [(L, 38, (-22, 30, 58), MID), (P, 46, (34, 46, 76), (16, 4, 13)), (L, 34, (62, 22, 40), MID), (L, 30, (6, 13, 46), (14, 8, 16)), (P, 34, (-20, 20, 40), (5, 8, 14)), (L, 40, (16, 66, 34), (16, 0, 11)),
         (L, 28, (44, 12, 40), (27, 8, 18)), (P, 30, (20, 34, 50), (16, 13, 8)), (L, 26, (50, 18, 34), (38, 1, 13)), (L, 34, (-36, 14, 30), (8, 7, 12)), (P, 38, (2, 16, 50), (15, 11, 8)), (L, 30, (30, 44, 44), (18, 5, 12))]


class Q(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, p):
        p = p.split('?')[0]
        return str(THREE / p[7:] if p.startswith('/three/') else HERE / p[1:])

    def log_message(self, *a):
        pass


class Srv(http.server.ThreadingHTTPServer):
    request_queue_size = 128


if __name__ == '__main__':
    srv = Srv(('127.0.0.1', 0), Q); threading.Thread(target=srv.serve_forever, daemon=True).start()
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ['BRAND_CHROMIUM'], args=['--use-angle=metal', '--enable-gpu', '--ignore-gpu-blocklist'])
        pg = b.new_page(); pg.on('pageerror', lambda e: print('!!', e))
        pg.goto(f'http://127.0.0.1:{srv.server_port}/photo_shots.html'); pg.wait_for_function('window.ready', timeout=60000)
        for i, (size, fov, cam, to) in enumerate(SHOTS, 1):
            im = Image.open(io.BytesIO(base64.b64decode(pg.evaluate('a => shot(...a)', [*size, fov, cam, to]).split(',')[1]))).convert('RGB')
            if i > 2:
                im.thumbnail((320, 320), Image.LANCZOS)
            im.save(OUT / f'{i:02d}.jpg', quality=84)
        b.close()
    print(len(SHOTS), 'photos in', OUT)
