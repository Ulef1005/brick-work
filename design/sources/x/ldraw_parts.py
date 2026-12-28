"""Draws LDraw parts as PNG for the design frames of #1969. Run (needs numpy and Pillow): python -I ldraw_parts.py <ldraw folder> <out folder> [name=part:rrggbb:size[:yaw[:pitch]] ...]"""
import math
import os
import sys

import numpy as np
from PIL import Image

ROOT, OUT = sys.argv[1], sys.argv[2]
IDX = {}
for sub in ('parts', 'p', 'p/48', 'parts/s'):
    d = os.path.join(ROOT, sub)
    if os.path.isdir(d):
        for f in os.listdir(d):
            if f.lower().endswith('.dat'):
                IDX[(sub + '/' + f).lower()] = os.path.join(d, f)
FIXED = {0: (27, 42, 52), 4: (180, 0, 0), 14: (250, 200, 10), 15: (244, 244, 244), 7: (138, 146, 141), 8: (84, 89, 85), 1: (30, 90, 168)}


def find(n):
    n = n.replace('\\', '/').lower().strip()
    return next((IDX[b + n] for b in ('parts/', 'p/') if b + n in IDX), None)


def load(path, m, t, col, tris, edges, conds, depth=0):
    for line in open(path, errors='replace'):
        a = line.split()
        if not a or a[0] not in '12345' or depth > 12:
            continue
        c = int(a[1], 0) if a[1].lstrip('-').isdigit() else 16
        c = col if c in (16, 24) else c
        if a[0] == '1':
            v = [float(x) for x in a[2:14]]
            f = find(' '.join(a[14:]))
            if f:
                load(f, m @ np.array(v[3:]).reshape(3, 3), m @ np.array(v[:3]) + t, c, tris, edges, conds, depth + 1)
            continue
        n = {'2': 2, '3': 3, '4': 4, '5': 4}[a[0]]
        p = np.array([float(x) for x in a[2:2 + 3 * n]]).reshape(n, 3) @ m.T + t
        if a[0] == '2':
            edges.append(p)
        elif a[0] == '5':
            conds.append(p)
        else:
            tris.append((p[[0, 1, 2]], c))
            if n == 4:
                tris.append((p[[0, 2, 3]], c))


def smooth(P, N):
    """Vertex normals: the mean of the faces at a point that lie within 32 degrees of the face."""
    at = {}
    keys = np.round(P * 20).astype(int)
    for i in range(len(P)):
        for k in range(3):
            at.setdefault(tuple(keys[i, k]), []).append(i)
    out = np.empty((len(P), 3, 3))
    for i in range(len(P)):
        for k in range(3):
            n = N[at[tuple(keys[i, k])]]
            d = n @ N[i]
            s = (n * np.sign(d)[:, None])[np.abs(d) > math.cos(math.radians(32))].sum(0)
            out[i, k] = s / (np.linalg.norm(s) or 1)
    return out


def render(part, rgb, size, yaw=35, pitch=28, ss=3):
    tris, edges, conds = [], [], []
    load(find(part + '.dat'), np.eye(3), np.zeros(3), 16, tris, edges, conds)
    P = np.array([t[0] for t in tris]); C = np.array([rgb if t[1] == 16 else FIXED.get(t[1], rgb) for t in tris], float)
    flip = np.array([1, -1, -1.])                                      # LDraw's y points down
    y, x = math.radians(yaw), math.radians(pitch)
    R = np.array([[1, 0, 0], [0, math.cos(x), -math.sin(x)], [0, math.sin(x), math.cos(x)]]) @ np.array([[math.cos(y), 0, math.sin(y)], [0, 1, 0], [-math.sin(y), 0, math.cos(y)]])
    P = (P * flip) @ R.T
    N = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]); ln = np.linalg.norm(N, axis=1); ok = ln > 1e-6
    P, C, N = P[ok], C[ok], N[ok] / ln[ok][:, None]
    V = smooth(P, N)
    lo, hi = P.reshape(-1, 3).min(0), P.reshape(-1, 3).max(0)
    S = size * ss; k = S * .86 / max(hi[0] - lo[0], hi[1] - lo[1]); mid = (lo + hi) / 2
    scr = lambda q: np.stack([(q[..., 0] - mid[0]) * k + S / 2, S / 2 - (q[..., 1] - mid[1]) * k, q[..., 2]], -1)          # noqa: E731
    Q = scr(P)
    zb = np.full((S, S), -1e9); img = np.zeros((S, S, 4))
    L = np.array([-.35, .8, .5]); L /= np.linalg.norm(L); F = np.array([.7, .15, .7]); F /= np.linalg.norm(F)
    for i in range(len(Q)):
        a, b, c = Q[i]
        x0, x1 = max(int(Q[i, :, 0].min()), 0), min(int(Q[i, :, 0].max()) + 2, S); y0, y1 = max(int(Q[i, :, 1].min()), 0), min(int(Q[i, :, 1].max()) + 2, S)
        den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(den) < 1e-9 or x0 >= x1 or y0 >= y1:
            continue
        X, Y = np.meshgrid(np.arange(x0, x1) + .5, np.arange(y0, y1) + .5)
        w0 = ((b[1] - c[1]) * (X - c[0]) + (c[0] - b[0]) * (Y - c[1])) / den; w1 = ((c[1] - a[1]) * (X - c[0]) + (a[0] - c[0]) * (Y - c[1])) / den; w2 = 1 - w0 - w1
        z = w0 * a[2] + w1 * b[2] + w2 * c[2]
        hit = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6) & (z > zb[y0:y1, x0:x1])
        if not hit.any():
            continue
        n = w0[..., None] * V[i, 0] + w1[..., None] * V[i, 1] + w2[..., None] * V[i, 2]
        n /= np.linalg.norm(n, axis=-1, keepdims=True) + 1e-9
        n = np.where(n[..., 2:] < 0, -n, n)
        lit = .50 + .46 * np.clip(n @ L, 0, 1) + .16 * np.clip(n @ F, 0, 1)
        hl = np.clip(n @ ((L + [0, 0, 1]) / np.linalg.norm(L + [0, 0, 1])), 0, 1) ** 40 * 38
        zb[y0:y1, x0:x1][hit] = z[hit]
        img[y0:y1, x0:x1][hit] = np.concatenate([np.clip(C[i] * lit[..., None] + hl[..., None], 0, 255), np.full(lit.shape + (1,), 255.)], -1)[hit]
    lum = float(np.dot(rgb, (.3, .59, .11)))
    ink = np.array([90, 100, 104, 255.]) if lum < 60 else np.append(np.array(rgb) * .45, 255)
    lines = [scr((e * flip) @ R.T) for e in edges]
    for c in conds:                                                    # an outline counts only when both control points lie on one side
        q = scr((c * flip) @ R.T); d = q[1, :2] - q[0, :2]
        s = [d[0] * (q[j, 1] - q[0, 1]) - d[1] * (q[j, 0] - q[0, 0]) for j in (2, 3)]
        if s[0] * s[1] > 1e-6:
            lines.append(q[:2])
    r = max(1, round(ss * size / 420)); eps = (hi[2] - lo[2]) * .006 + .25
    for q in lines:
        n = int(max(abs(q[1] - q[0])[:2]) * 1.5) + 2
        pts = q[0] + (q[1] - q[0]) * np.linspace(0, 1, n)[:, None]
        for ox in range(-r + 1, r + 1):
            for oy in range(-r + 1, r + 1):
                X, Y = (pts[:, 0] + ox).astype(int), (pts[:, 1] + oy).astype(int)
                o = (X >= 0) & (X < S) & (Y >= 0) & (Y < S); X, Y, z = X[o], Y[o], pts[o, 2]
                v = z > zb[Y, X] - eps
                img[Y[v], X[v]] = ink
    a = img[..., 3:] / 255
    im = np.concatenate([img[..., :3] * a, img[..., 3:]], -1).reshape(size, ss, size, ss, 4).mean((1, 3))
    al = im[..., 3:] / 255
    im[..., :3] = np.where(al > 0, im[..., :3] / np.maximum(al, 1e-6), 0)
    return Image.fromarray(np.clip(im, 0, 255).astype('uint8'), 'RGBA')


os.makedirs(OUT, exist_ok=True)
for job in sys.argv[3:]:
    name, spec = job.split('=')
    s = spec.split(':')
    render(s[0], tuple(int(s[1][i:i + 2], 16) for i in (0, 2, 4)), int(s[2]), *(float(v) for v in s[3:5])).save(os.path.join(OUT, name + '.png'), optimize=True)
    print(name)
