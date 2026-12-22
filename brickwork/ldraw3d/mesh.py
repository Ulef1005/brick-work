"""LDraw part geometry: normal smoothing, welding, per-material meshes, and edges."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Optional

import numpy as np

from .load import (
    MAX_DEPTH,
    Loader,
    Model,
    colour_to_int,
    is_primitive_type,
    m4_det3,
    normalize_sub_name,
)

_HASH_MULT = (1.0 + 1e-10) * 1e2
MAX_FACES = 20_000_000


@dataclass
class MeshGroup:
    """Welded triangle geometry for a single material colour in part-local space."""

    positions: np.ndarray
    normals: np.ndarray
    indices: np.ndarray


@dataclass
class Mesh:
    """Part-local mesh grouped by resolved LDraw material colour code."""

    groups: dict[int, MeshGroup]


class FlatPart:
    """Flattened faces and edges after folding primitive/subpart children."""

    __slots__ = ("fcodes", "fnv", "fv", "lcodes", "lv", "fm")

    def __init__(
        self,
        fcodes: list[str],
        fnv: np.ndarray,
        fv: np.ndarray,
        lcodes: list[str],
        lv: np.ndarray,
        fm: set[str],
    ) -> None:
        self.fcodes = fcodes
        self.fnv = fnv
        self.fv = fv
        self.lcodes = lcodes
        self.lv = lv
        self.fm = fm


class MeshData:
    """Unwelded part-local triangle and line arrays grouped by raw LDraw colour code."""

    __slots__ = ("pos", "nor", "fgroups", "lpos", "lgroups", "ntri", "welded")

    def __init__(self) -> None:
        self.pos: Optional[np.ndarray] = None
        self.nor: Optional[np.ndarray] = None
        self.fgroups: list[list] = []
        self.lpos: Optional[np.ndarray] = None
        self.lgroups: list[list] = []
        self.ntri: int = 0
        self.welded: Optional[tuple[np.ndarray, np.ndarray, list[tuple[str, np.ndarray]]]] = None


def _apply_matrix(m: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Apply a row-major 4x4 affine matrix to an array of 3D points."""
    x = v[..., 0]
    y = v[..., 1]
    z = v[..., 2]
    out = np.empty_like(v, dtype=np.float64)
    out[..., 0] = m[0, 0] * x + m[0, 1] * y + m[0, 2] * z + m[0, 3]
    out[..., 1] = m[1, 0] * x + m[1, 1] * y + m[1, 2] * z + m[1, 3]
    out[..., 2] = m[2, 0] * x + m[2, 1] * y + m[2, 2] * z + m[2, 3]
    return out


def _js_round(x: np.ndarray) -> np.ndarray:
    """Round to nearest integer with ties toward +infinity (matching JS Math.round)."""
    fl = np.floor(x)
    return fl + ((x - fl) >= 0.5)


def _vhash(a: np.ndarray) -> list[tuple[int, int, int]]:
    """Quantize 3D coordinates into integer hash tuples for edge/vertex matching."""
    q = np.trunc(a * _HASH_MULT).astype(np.int64)
    return list(map(tuple, q.tolist()))


def _ray_hash(v0: np.ndarray, v1: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Compute normalized ray origin and direction for collinear sub-segment matching."""
    d = v1 - v0
    ln = np.sqrt(d[:, 0] * d[:, 0] + d[:, 1] * d[:, 1] + d[:, 2] * d[:, 2])
    ln = np.where(ln == 0.0, 1.0, ln)
    dr = d * (1.0 / ln)[:, None]
    sc = v0[:, 0] * dr[:, 0] + v0[:, 1] * dr[:, 1] + v0[:, 2] * dr[:, 2]
    origin = v0 + dr * (-sc)[:, None]
    return origin, dr


def _classify_faces(
    fv: np.ndarray,
    fnv: np.ndarray,
) -> tuple[list[bool], list[Optional[tuple[int, list[int]]]]]:
    """Identify unique faces vs coincident duplicates and reversed twins before quad split."""
    num_faces = len(fnv)
    if num_faces == 0:
        return [], []
    hashes = _vhash(fv.reshape(-1, 3))
    nv = fnv.tolist()
    seen_fwd: dict[tuple[tuple[int, int, int], ...], tuple[int, int]] = {}
    keep_face = [False] * num_faces
    twin_of: list[Optional[tuple[int, list[int]]]] = [None] * num_faces
    for i in range(num_faces):
        n = nv[i]
        hs = tuple(hashes[i * 4 + k] for k in range(n))
        fwd, r_fwd = min((hs[r:] + hs[:r], r) for r in range(n))
        if fwd in seen_fwd:
            continue
        rhs = hs[::-1]
        bwd, r_bwd = min((rhs[r:] + rhs[:r], r) for r in range(n))
        if bwd in seen_fwd:
            orig, r_orig = seen_fwd[bwd]
            cmap = [(r_orig + n - 1 - k - r_bwd) % n for k in range(n)]
            twin_of[i] = (orig, cmap)
            continue
        seen_fwd[fwd] = (i, r_fwd)
        keep_face[i] = True
    return keep_face, twin_of


def smooth_normals(
    fv: np.ndarray,
    fnv: np.ndarray,
    hard: np.ndarray,
    check_sub: bool,
    *,
    keep_face: Optional[list[bool]] = None,
    twin_of: Optional[list[Optional[tuple[int, list[int]]]]] = None,
) -> tuple[np.ndarray, list[list[Optional[dict[str, list[float]]]]]]:
    """Compute face normals and smoothed per-vertex normal accumulators."""
    num_faces = len(fnv)
    v0 = fv[:, 0]
    v1 = fv[:, 1]
    v2 = fv[:, 2]
    a = v1 - v0
    b = v2 - v1
    c = np.empty_like(a)
    c[:, 0] = a[:, 1] * b[:, 2] - a[:, 2] * b[:, 1]
    c[:, 1] = a[:, 2] * b[:, 0] - a[:, 0] * b[:, 2]
    c[:, 2] = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    ln = np.sqrt(c[:, 0] * c[:, 0] + c[:, 1] * c[:, 1] + c[:, 2] * c[:, 2])
    ln = np.where(ln == 0.0, 1.0, ln)
    fn = c * (1.0 / ln)[:, None]
    if num_faces == 0:
        return fn, []
    fn_list = fn.tolist()
    hashes = _vhash(fv.reshape(-1, 3))
    nv = fnv.tolist()
    if keep_face is None or twin_of is None:
        keep_face, twin_of = _classify_faces(fv, fnv)
    hard_edges: set[tuple[tuple[int, int, int], tuple[int, int, int]]] = set()
    rays: dict[tuple[tuple[int, int, int], tuple[int, int, int]], dict] = {}
    if len(hard):
        h0 = _vhash(hard[:, 0])
        h1 = _vhash(hard[:, 1])
        for x, y in zip(h0, h1):
            hard_edges.add((x, y))
            hard_edges.add((y, x))
        if check_sub:
            ro, _ = _ray_hash(hard[:, 0], hard[:, 1])
            ro2, rd2 = _ray_hash(hard[:, 1], hard[:, 0])
            ro_h = _vhash(ro)
            rd_h = _vhash(_ray_hash(hard[:, 0], hard[:, 1])[1])
            k1 = list(zip(ro_h, rd_h))
            k2 = list(zip(_vhash(ro2), _vhash(rd2)))
            for i in range(len(hard)):
                if k1[i] not in rays:
                    info = {"dir": rd2[i], "dist": []}
                    rays[k1[i]] = info
                    rays[k2[i]] = info
                info = rays[k1[i]]
                d = info["dir"]
                d0 = d[0] * hard[i, 0, 0] + d[1] * hard[i, 0, 1] + d[2] * hard[i, 0, 2]
                d1 = d[0] * hard[i, 1, 0] + d[1] * hard[i, 1, 1] + d[2] * hard[i, 1, 2]
                if d0 > d1:
                    d0, d1 = d1, d0
                info["dist"].append(d0)
                info["dist"].append(d1)
    flat_verts = fv.reshape(-1, 3)
    ekeys: list[tuple[tuple[int, int, int], tuple[int, int, int]]] = []
    if check_sub and rays:
        idx0: list[int] = []
        idx1: list[int] = []
        for i in range(num_faces):
            if not keep_face[i]:
                continue
            n = nv[i]
            for k in range(n):
                idx0.append(i * 4 + k)
                idx1.append(i * 4 + (k + 1) % n)
        if idx0:
            eo, ed = _ray_hash(flat_verts[idx0], flat_verts[idx1])
            ekeys = list(zip(_vhash(eo), _vhash(ed)))
    half: dict[tuple[tuple[int, int, int], tuple[int, int, int]], tuple[int, int]] = {}
    order: list[tuple[tuple[int, int, int], tuple[int, int, int]]] = []
    edge_idx = 0
    for i in range(num_faces):
        if not keep_face[i]:
            continue
        n = nv[i]
        for k in range(n):
            nx = (k + 1) % n
            hsh = (hashes[i * 4 + k], hashes[i * 4 + nx])
            if hsh in hard_edges:
                edge_idx += 1
                continue
            if check_sub and rays:
                info = rays.get(ekeys[edge_idx])
                if info is not None:
                    d = info["dir"]
                    p0 = flat_verts[i * 4 + k]
                    p1 = flat_verts[i * 4 + nx]
                    d0 = d[0] * p0[0] + d[1] * p0[1] + d[2] * p0[2]
                    d1 = d[0] * p1[0] + d[1] * p1[1] + d[2] * p1[2]
                    if d0 > d1:
                        d0, d1 = d1, d0
                    dist = info["dist"]
                    if any(d0 >= dist[j] and d1 <= dist[j + 1] for j in range(0, len(dist), 2)):
                        edge_idx += 1
                        continue
            if hsh not in half:
                order.append(hsh)
            half[hsh] = (k, i)
            edge_idx += 1
    vnorm: list[list[Optional[dict[str, list[float]]]]] = [[None] * nv[i] for i in range(num_faces)]
    ptr = 0
    while True:
        while ptr < len(order) and order[ptr] not in half:
            ptr += 1
        if ptr >= len(order):
            break
        queue = [half[order[ptr]]]
        while queue:
            ti = queue.pop()[1]
            vn = vnorm[ti]
            n = nv[ti]
            fnorm = fn_list[ti]
            for index in range(n):
                nxt = (index + 1) % n
                hsh = (hashes[ti * 4 + index], hashes[ti * 4 + nxt])
                half.pop(hsh, None)
                rev = (hsh[1], hsh[0])
                other = half.get(rev)
                if other is None:
                    continue
                oindex, oi = other
                if oi == ti:
                    continue
                onorm = vnorm[oi]
                overt = len(onorm)
                ofn = fn_list[oi]
                if abs(ofn[0] * fnorm[0] + ofn[1] * fnorm[1] + ofn[2] * fnorm[2]) < 0.25:
                    continue
                if rev in half:
                    queue.append(other)
                    del half[rev]
                onext = (oindex + 1) % overt
                _share_vertex_normal(vn, index, fnorm, onorm, onext, ofn)
                _share_vertex_normal(vn, nxt, fnorm, onorm, oindex, ofn)
    done: set[int] = set()
    for row in vnorm:
        for wrapper in row:
            if wrapper is None:
                continue
            acc = wrapper["n"]
            if id(acc) not in done:
                done.add(id(acc))
                x, y, z = acc
                inv = 1.0 / (math.sqrt(x * x + y * y + z * z) or 1.0)
                acc[0] = x * inv
                acc[1] = y * inv
                acc[2] = z * inv
    for i, twin in enumerate(twin_of):
        if twin is None:
            continue
        orig, cmap = twin
        orig_row = vnorm[orig]
        orig_fn = fn_list[orig]
        row = vnorm[i]
        for k, c in enumerate(cmap):
            wrapper = orig_row[c]
            src = wrapper["n"] if wrapper is not None else orig_fn
            row[k] = {"n": [-src[0], -src[1], -src[2]]}
    return fn, vnorm


def _share_vertex_normal(
    vn: list[Optional[dict[str, list[float]]]],
    v_idx: int,
    fnorm: list[float],
    onorm: list[Optional[dict[str, list[float]]]],
    o_idx: int,
    ofn: list[float],
) -> None:
    """Merge or initialize shared normal accumulators across a smooth half-edge."""
    if vn[v_idx] is not None and onorm[o_idx] is not None and vn[v_idx] is not onorm[o_idx]:
        on = onorm[o_idx]["n"]
        vv = vn[v_idx]["n"]
        on[0] += vv[0]
        on[1] += vv[1]
        on[2] += vv[2]
        vn[v_idx]["n"] = on
    shared = vn[v_idx] if vn[v_idx] is not None else onorm[o_idx]
    if shared is None:
        shared = {"n": [0.0, 0.0, 0.0]}
    if vn[v_idx] is None:
        vn[v_idx] = shared
        acc = shared["n"]
        acc[0] += fnorm[0]
        acc[1] += fnorm[1]
        acc[2] += fnorm[2]
    if onorm[o_idx] is None:
        onorm[o_idx] = shared
        acc = shared["n"]
        acc[0] += ofn[0]
        acc[1] += ofn[1]
        acc[2] += ofn[2]


def _tri_valid_mask(v0: np.ndarray, v1: np.ndarray, v2: np.ndarray) -> np.ndarray:
    """Return boolean mask of non-degenerate triangles (v0, v1, v2)."""
    a = v1 - v0
    b = v2 - v0
    c = np.cross(a, b)
    la = np.linalg.norm(a, axis=1)
    lb = np.linalg.norm(b, axis=1)
    nc = np.linalg.norm(c, axis=1)
    return (la > 0.0) & (lb > 0.0) & (nc > 1e-12 * la * lb)


def _drop_degenerate_faces(
    fcodes: list[str],
    fnv: np.ndarray,
    fv: np.ndarray,
    keep_face: list[bool],
    twin_of: list[Optional[tuple[int, list[int]]]],
) -> tuple[
    list[str],
    np.ndarray,
    np.ndarray,
    int,
    list[bool],
    list[Optional[tuple[int, list[int]]]],
]:
    """Filter degenerate triangles (splitting quads 0,1,2 / 0,2,3 before checking)."""
    num_faces = len(fnv)
    if num_faces == 0:
        return fcodes, fnv, fv, 0, keep_face, twin_of
    ok1 = _tri_valid_mask(fv[:, 0], fv[:, 1], fv[:, 2])
    is_quad = fnv == 4
    has_quad = bool(np.any(is_quad))
    ok2 = _tri_valid_mask(fv[:, 0], fv[:, 2], fv[:, 3]) if has_quad else np.zeros(num_faces, dtype=bool)
    if np.all(ok1) and (not has_quad or np.all(ok2[is_quad])):
        return fcodes, fnv, fv, 0, keep_face, twin_of
    fnv = fnv.copy()
    fv = fv.copy()
    keep = np.zeros(num_faces, dtype=bool)
    action: list[str] = [""] * num_faces
    dropped = 0
    for i in range(num_faces):
        if twin_of[i] is not None:
            continue
        if not is_quad[i]:
            if ok1[i]:
                action[i] = "keep"
                keep[i] = True
            else:
                action[i] = "drop"
                dropped += 1
        elif ok1[i] and ok2[i]:
            action[i] = "keep"
            keep[i] = True
        elif ok1[i]:
            action[i] = "t1"
            keep[i] = True
            fnv[i] = 3
            fv[i, 3] = 0.0
            dropped += 1
        elif ok2[i]:
            action[i] = "t2"
            keep[i] = True
            fnv[i] = 3
            fv[i, 1] = fv[i, 2]
            fv[i, 2] = fv[i, 3]
            fv[i, 3] = 0.0
            dropped += 1
        else:
            action[i] = "drop"
            dropped += 2
    for i in range(num_faces):
        twin = twin_of[i]
        if twin is None:
            continue
        orig, cmap = twin
        act = action[orig]
        if act == "drop":
            dropped += 2 if is_quad[i] else 1
            continue
        keep[i] = True
        inv = [0] * len(cmap)
        for k, c in enumerate(cmap):
            inv[c] = k
        if act == "keep":
            if is_quad[i] and not (ok1[i] and ok2[i]):
                fv[i, :4] = fv[i, [inv[2], inv[1], inv[0], inv[3]]]
                twin_of[i] = (orig, [2, 1, 0, 3])
        else:
            sel = [inv[2], inv[1], inv[0]] if act == "t1" else [inv[3], inv[2], inv[0]]
            fv[i, :3] = fv[i, sel]
            fv[i, 3] = 0.0
            fnv[i] = 3
            twin_of[i] = (orig, [2, 1, 0])
            dropped += 1
    if dropped == 0:
        return fcodes, fnv, fv, 0, keep_face, twin_of
    new_idx = np.full(num_faces, -1, dtype=np.int64)
    new_idx[keep] = np.arange(int(np.count_nonzero(keep)), dtype=np.int64)
    new_keep_face = [kf for kf, ok in zip(keep_face, keep) if ok]
    new_twin_of: list[Optional[tuple[int, list[int]]]] = []
    for i in range(num_faces):
        if not keep[i]:
            continue
        twin = twin_of[i]
        new_twin_of.append((int(new_idx[twin[0]]), twin[1]) if twin is not None else None)
    return (
        [c for c, ok in zip(fcodes, keep) if ok],
        fnv[keep],
        fv[keep],
        dropped,
        new_keep_face,
        new_twin_of,
    )


def build_mesh(
    flat: FlatPart,
    *,
    warnings: Optional[list[str]] = None,
    part_name: Optional[str] = None,
) -> MeshData:
    """Triangulate faces (quads split 0,1,2 / 0,2,3) and collect edge lines."""
    mesh = MeshData()
    num_faces = len(flat.fcodes)
    fcodes = flat.fcodes
    fnv = flat.fnv
    fv = flat.fv
    if num_faces:
        keep_face, twin_of = _classify_faces(fv, fnv)
        fcodes, fnv, fv, dropped, keep_face, twin_of = _drop_degenerate_faces(
            fcodes, fnv, fv, keep_face, twin_of
        )
        num_faces = len(fcodes)
        if dropped and warnings is not None:
            label = part_name or "<part>"
            warnings.append(f"{label}: dropped {dropped} degenerate triangle(s)")
    if num_faces:
        check_sub = len(flat.fm) > 1
        fn, vnorm = smooth_normals(
            fv, fnv, flat.lv, check_sub, keep_face=keep_face, twin_of=twin_of
        )
        order = sorted(range(num_faces), key=lambda i: fcodes[i])
        ordr = np.array(order, dtype=np.int64)
        nvs = fnv[ordr].astype(np.int64)
        counts = np.where(nvs == 3, 3, 6)
        starts = np.cumsum(counts) - counts
        n_tri = int(counts.sum() // 3)
        fvs = fv[ordr]
        nvec = np.repeat(fn[:, None, :], 4, axis=1).copy()
        for i in range(num_faces):
            vn = vnorm[i]
            for j, wrapper in enumerate(vn):
                # A smoothed normal whose sum cancelled out (faces of opposite
                # winding on one edge) keeps the face's own normal.
                if wrapper is not None and sum(c * c for c in wrapper["n"]) > 0.25:
                    nvec[i, j] = wrapper["n"]
        nvs_ = nvec[ordr]
        pos = np.empty((n_tri * 3, 3), dtype=np.float64)
        nor = np.empty((n_tri * 3, 3), dtype=np.float64)
        m3 = nvs == 3
        i3 = starts[m3][:, None] + np.array([0, 1, 2])[None, :]
        pos[i3] = fvs[m3][:, [0, 1, 2]]
        nor[i3] = nvs_[m3][:, [0, 1, 2]]
        i4 = starts[~m3][:, None] + np.arange(6)[None, :]
        sel4 = [0, 1, 2, 0, 2, 3]
        pos[i4] = fvs[~m3][:, sel4]
        nor[i4] = nvs_[~m3][:, sel4]
        groups: list[list] = []
        prev = None
        for j, i in enumerate(order):
            code = fcodes[i]
            if code != prev:
                groups.append([code, int(starts[j]), 0])
                prev = code
            groups[-1][2] += int(counts[j])
        mesh.pos = pos.astype(np.float32)
        mesh.nor = nor.astype(np.float32)
        mesh.fgroups = groups
        mesh.ntri = n_tri
    num_lines = len(flat.lcodes)
    if num_lines:
        order = sorted(range(num_lines), key=lambda i: flat.lcodes[i])
        mesh.lpos = flat.lv[order].reshape(-1, 3).astype(np.float32)
        lgroups: list[list] = []
        prev = None
        for j, i in enumerate(order):
            code = flat.lcodes[i]
            if code != prev:
                lgroups.append([code, j * 2, 0])
                prev = code
            lgroups[-1][2] += 2
        mesh.lgroups = lgroups
    return mesh


def void_view(a: np.ndarray) -> np.ndarray:
    """View a contiguous 2D array as 1D fixed-width byte records."""
    a = np.ascontiguousarray(a)
    return a.view(np.dtype((np.void, a.dtype.itemsize * a.shape[1]))).reshape(-1)


def first_occurrence_unique(rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return unique row indices in first-occurrence order and an inverse remap."""
    if len(rows) == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    _, first, inv = np.unique(void_view(rows), return_index=True, return_inverse=True)
    order = np.argsort(first, kind="stable")
    rank = np.empty(len(order), dtype=np.int64)
    rank[order] = np.arange(len(order), dtype=np.int64)
    return first[order], rank[inv.reshape(-1)]


def weld_mesh(mesh: MeshData) -> tuple[np.ndarray, np.ndarray, list[tuple[str, np.ndarray]]]:
    """Merge exact-duplicate (position, normal) vertices in first-use order."""
    if mesh.welded is not None:
        return mesh.welded
    assert mesh.pos is not None and mesh.nor is not None
    rows = np.concatenate([mesh.pos, mesh.nor], axis=1).view(np.uint32)
    first, remap = first_occurrence_unique(rows)
    pos = mesh.pos[first]
    nor = mesh.nor[first]
    idx = remap.astype(np.uint32)
    groups = [(g[0], idx[g[1] : g[1] + g[2]]) for g in mesh.fgroups]
    mesh.welded = (pos, nor, groups)
    return mesh.welded


class _GeometryCache:
    """Per-file flattening and part-mesh cache backed by Loader."""

    def __init__(
        self,
        library_dir: Optional[str | Path],
        loader: Optional[Loader] = None,
    ) -> None:
        if loader is not None:
            self.loader = loader
        elif library_dir is not None:
            self.loader = Loader(library_dir)
        else:
            raise ValueError("library_dir is required when loader is None")
        self.warnings: list[str] = []
        self.flat_cache: dict[str, FlatPart] = {}
        self.line_cache: dict[str, FlatPart] = {}
        self.line_group_cache: dict[str, list[tuple[str, np.ndarray]]] = {}
        self.mesh_cache: dict[str, MeshData] = {}

    def flat(self, name: str, stack: tuple[str, ...] = ()) -> FlatPart:
        """Flatten a part/primitive and its primitive/subpart children into own space."""
        return self._flat(name, stack, include_faces=True)

    def _flat(
        self,
        name: str,
        stack: tuple[str, ...] = (),
        *,
        include_faces: bool = True,
    ) -> FlatPart:
        """Flatten a part/primitive (optionally lines only) and enforce MAX_FACES."""
        key = normalize_sub_name(name)
        cache = self.flat_cache if include_faces else self.line_cache
        cached = cache.get(key)
        if cached is not None:
            return cached
        parsed = self.loader.get(name)
        if parsed is None:
            return FlatPart(
                [],
                np.zeros(0, dtype=np.int8),
                np.zeros((0, 4, 3), dtype=np.float64),
                [],
                np.zeros((0, 2, 3), dtype=np.float64),
                set(),
            )
        fcodes = list(parsed.fcodes) if include_faces else []
        fnv = list(parsed.fnv) if include_faces else []
        fvs = [parsed.fv] if include_faces else []
        lcodes = list(parsed.lcodes)
        lvs = [parsed.lv]
        fm: set[str] = set()
        cur_stack = stack if stack else (key,)
        total_count = len(fcodes) + len(lcodes)
        if total_count > MAX_FACES:
            root_label = cur_stack[0]
            msg = f"Part {name!r} (in {root_label!r}) exceeds MAX_FACES cap ({MAX_FACES})"
            self.warnings.append(msg)
            raise ValueError(msg)
        for sub in parsed.subs:
            cp = self.loader.get(sub.name)
            if cp is None or not is_primitive_type(cp.type):
                continue
            child_key = normalize_sub_name(sub.name)
            if child_key in cur_stack:
                raise ValueError(f"sub-part cycle: {' > '.join(cur_stack + (child_key,))}")
            if len(cur_stack) >= MAX_DEPTH:
                raise ValueError(f"sub-part nesting deeper than {MAX_DEPTH}")
            cf = self._flat(sub.name, cur_stack + (child_key,), include_faces=include_faces)
            total_count += len(cf.fcodes) + len(cf.lcodes)
            if total_count > MAX_FACES:
                root_label = cur_stack[0]
                msg = f"Part {name!r} (in {root_label!r}) exceeds MAX_FACES cap ({MAX_FACES})"
                self.warnings.append(msg)
                raise ValueError(msg)
            mat = sub.M
            line_code = "24" if sub.code == "16" else sub.code
            lcodes += [line_code if c == "24" else c for c in cf.lcodes]
            if len(cf.lcodes):
                lvs.append(_apply_matrix(mat, cf.lv))
            if include_faces:
                face_code = "16" if sub.code in ("16", "24") else sub.code
                codes = [face_code if c == "16" else c for c in cf.fcodes]
                fm |= cf.fm
                fm.update(sub.code if c == "16" else c for c in cf.fcodes)
                if codes:
                    v = _apply_matrix(mat, cf.fv)
                    flip = (m4_det3(mat) < 0) != sub.inverted
                    if flip:
                        nv = cf.fnv
                        v = v.copy()
                        m3 = nv == 3
                        v[m3] = v[m3][:, [2, 1, 0, 3]]
                        v[~m3] = v[~m3][:, [3, 2, 1, 0]]
                    fvs.append(v)
                fcodes += codes
                fnv += cf.fnv.tolist()
        fv_out = (
            (np.concatenate(fvs) if len(fvs) > 1 else fvs[0])
            if include_faces
            else np.zeros((0, 4, 3), dtype=np.float64)
        )
        out = FlatPart(
            fcodes=fcodes,
            fnv=np.array(fnv, dtype=np.int8),
            fv=fv_out,
            lcodes=lcodes,
            lv=np.concatenate(lvs) if len(lvs) > 1 else lvs[0],
            fm=fm,
        )
        cache[key] = out
        return out

    def line_groups(self, name: str) -> list[tuple[str, np.ndarray]]:
        """Return cached part-local edge segments grouped by raw LDraw colour code."""
        key = normalize_sub_name(name)
        cached = self.line_group_cache.get(key)
        if cached is not None:
            return cached
        fp = self._flat(name, include_faces=False)
        groups: list[tuple[str, np.ndarray]] = []
        if fp.lcodes:
            by_code: dict[str, list[int]] = {}
            for idx, code in enumerate(fp.lcodes):
                by_code.setdefault(code, []).append(idx)
            for code in sorted(by_code):
                pts = fp.lv[by_code[code]].astype(np.float32).astype(np.float64)
                groups.append((code, pts))
        self.line_group_cache[key] = groups
        return groups

    def mesh(self, name: str) -> MeshData:
        """Return cached part-local MeshData for one LDraw file."""
        key = normalize_sub_name(name)
        cached = self.mesh_cache.get(key)
        if cached is None:
            cached = build_mesh(self.flat(name), warnings=self.warnings, part_name=name)
            self.mesh_cache[key] = cached
        return cached


def _collect_parts(
    cache: _GeometryCache,
    part_name: str,
) -> list[tuple[str, np.ndarray, bool, str]]:
    """Collect (inherited_code, rel, inverted, file_name) for non-primitive part trees."""
    out: list[tuple[str, np.ndarray, bool, str]] = []

    def rec(
        name: str,
        inherited_code: str,
        rel: np.ndarray,
        inverted: bool,
        stack: tuple[str, ...],
    ) -> None:
        parsed = cache.loader.get(name)
        if parsed is None:
            return
        for sub in parsed.subs:
            cp = cache.loader.get(sub.name)
            if cp is None or is_primitive_type(cp.type):
                continue
            child_key = normalize_sub_name(sub.name)
            if child_key in stack:
                raise ValueError(f"sub-part cycle: {' > '.join(stack + (child_key,))}")
            if len(stack) >= MAX_DEPTH:
                raise ValueError(f"sub-part nesting deeper than {MAX_DEPTH}")
            child_code = inherited_code if sub.code in ("16", "24") else sub.code
            rec(
                sub.name,
                child_code,
                rel @ sub.M,
                inverted != sub.inverted,
                stack + (child_key,),
            )
        out.append((inherited_code, rel, inverted, name))

    root_key = normalize_sub_name(part_name)
    rec(part_name, "16", np.eye(4, dtype=np.float64), False, (root_key,))
    return out


def collect_meshes(
    cache: _GeometryCache,
    part_name: str,
) -> list[tuple[str, np.ndarray, bool, MeshData]]:
    """Collect a part's own MeshData and any non-primitive child parts with local transforms."""
    out: list[tuple[str, np.ndarray, bool, MeshData]] = []
    for inherited_code, rel, inverted, name in _collect_parts(cache, part_name):
        m = cache.mesh(name)
        if m.pos is not None or m.lpos is not None:
            out.append((inherited_code, rel, inverted, m))
    return out


def _compact_group(
    pos: np.ndarray,
    nor: np.ndarray,
    idx: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compact a material group's vertices to those referenced by its triangle indices."""
    first, remap = first_occurrence_unique(idx.reshape(-1, 1).astype(np.uint32))
    used = idx[first]
    return pos[used], nor[used], remap.astype(np.uint32).reshape(-1, 3)


def _merge_material_chunks(
    chunks: list[tuple[np.ndarray, np.ndarray, np.ndarray]],
) -> MeshGroup:
    """Combine one or more compacted (positions, normals, indices) chunks into one MeshGroup."""
    if len(chunks) == 1:
        pos, nor, idx = chunks[0]
        return MeshGroup(positions=pos, normals=nor, indices=idx)
    pos_list: list[np.ndarray] = []
    nor_list: list[np.ndarray] = []
    idx_list: list[np.ndarray] = []
    offset = 0
    for pos, nor, idx in chunks:
        pos_list.append(pos)
        nor_list.append(nor)
        idx_list.append(idx + np.uint32(offset))
        offset += len(pos)
    pos_all = np.concatenate(pos_list, axis=0)
    nor_all = np.concatenate(nor_list, axis=0)
    idx_all = np.concatenate(idx_list, axis=0).reshape(-1)
    rows = np.concatenate([pos_all, nor_all], axis=1).view(np.uint32)
    first, remap = first_occurrence_unique(rows)
    return MeshGroup(
        positions=pos_all[first].astype(np.float32, copy=False),
        normals=nor_all[first].astype(np.float32, copy=False),
        indices=remap[idx_all].astype(np.uint32).reshape(-1, 3),
    )


def _resolve_face_colour(raw_code: str, inherited_code: str, inst_colour: int) -> int:
    """Resolve a face's LDraw colour code to an integer colour."""
    if raw_code == "16":
        return inst_colour if inherited_code in ("16", "24") else colour_to_int(inherited_code)
    return colour_to_int(raw_code)


def _resolve_edge_colour(
    cache: _GeometryCache,
    raw_code: str,
    inherited_code: str,
    inst_colour: int,
) -> int:
    """Resolve an edge's LDraw colour code (24 -> instance colour's Mat.edge)."""
    if raw_code == "24":
        resolved = str(inst_colour) if inherited_code in ("16", "24") else inherited_code
    else:
        resolved = raw_code
    mat = cache.loader.lib.get(resolved)
    em = mat.edge if (mat is not None and mat.edge is not None) else mat
    if em is not None and em.code is not None and em.code != "-1":
        return colour_to_int(em.code)
    return colour_to_int(resolved)


def _merge_warnings(model: Model, cache: _GeometryCache) -> None:
    """Append new geometry-pass warnings onto model.warnings without duplicates."""
    seen = set(model.warnings)
    for w in (*cache.loader.warnings, *cache.warnings):
        if w not in seen:
            model.warnings.append(w)
            seen.add(w)


def _transform_mesh_verts(
    pos_w: np.ndarray,
    nor_w: np.ndarray,
    mat: np.ndarray,
    invert_normals: bool,
) -> tuple[np.ndarray, np.ndarray]:
    """Transform welded positions and normals by a 4x4 affine matrix."""
    pos_t = _apply_matrix(mat, pos_w.astype(np.float64)).astype(np.float32)
    nm = np.linalg.inv(mat[:3, :3]).T
    nn = nor_w.astype(np.float64) @ nm.T
    ln = np.linalg.norm(nn, axis=1)
    nn = nn / np.where(ln == 0.0, 1.0, ln)[:, None]
    if invert_normals:
        nn = -nn
    return pos_t, nn.astype(np.float32)


def meshes(
    model: Model,
    library_dir: Optional[str | Path] = None,
) -> dict[tuple[str, int, bool, bool], Mesh]:
    """Build welded part-local meshes keyed by ``(part, colour, mirrored, inverted)``.

    Each ``Mesh.groups`` maps an integer LDraw material colour code (with ``16``
    resolved to the instance colour and sub-part explicit colours preserved) to
    a ``MeshGroup`` containing ``positions`` (``float32 (N, 3)``), ``normals``
    (``float32 (N, 3)`` unit vectors), and ``indices`` (``uint32 (M, 3)``).
    Mirrored meshes have triangle winding swapped so faces point outward after
    applying the instance matrix; ``inverted`` marks an INVERTNEXT on the
    reference, whose batch gets negated normals.
    """
    cache = _GeometryCache(library_dir, loader=model.loader)
    collected: dict[str, list[tuple[str, np.ndarray, bool, MeshData]]] = {}
    out: dict[tuple[str, int, bool, bool], Mesh] = {}
    eye4 = np.eye(4, dtype=np.float64)
    try:
        for part_idx, colour, _step, _sub, _place, matrix, mirrored in model.inst:
            part_name = model.parts[part_idx]
            inverted = mirrored != bool(m4_det3(matrix) < 0)
            key = (part_name, colour, mirrored, inverted)
            if key in out:
                continue
            pieces = collected.get(part_name)
            if pieces is None:
                pieces = collect_meshes(cache, part_name)
                collected[part_name] = pieces
            by_mat: dict[int, list[tuple[np.ndarray, np.ndarray, np.ndarray]]] = {}
            for inherited_code, rel, rel_inverted, m in pieces:
                if m.pos is None:
                    continue
                pos_w, nor_w, fgroups = weld_mesh(m)
                if not np.array_equal(rel, eye4):
                    pos_t, nor_t = _transform_mesh_verts(pos_w, nor_w, rel, rel_inverted)
                else:
                    pos_t = pos_w
                    nor_t = (-nor_w) if rel_inverted else nor_w
                if inverted:
                    nor_t = -nor_t
                flip = mirrored != ((m4_det3(rel) < 0) != rel_inverted)
                for raw_code, raw_idx in fgroups:
                    mat_col = _resolve_face_colour(raw_code, inherited_code, colour)
                    idx = raw_idx.copy()
                    if flip and not inverted:
                        idx = idx.reshape(-1, 3)[:, [0, 2, 1]].reshape(-1)
                    pos_c, nor_c, idx_c = _compact_group(pos_t, nor_t, idx)
                    if flip and inverted:
                        idx_c = idx_c[:, [0, 2, 1]]
                    by_mat.setdefault(mat_col, []).append((pos_c, nor_c, idx_c))
            if by_mat:
                out[key] = Mesh(
                    groups={col: _merge_material_chunks(chunks) for col, chunks in by_mat.items()}
                )
            else:
                cache.warnings.append(f"Part {part_name!r} yielded no faces")
    finally:
        _merge_warnings(model, cache)
    return out


def loose_meshes(
    model: Model,
    library_dir: Optional[str | Path] = None,
) -> dict[int, list[tuple[int, MeshGroup]]]:
    """Bake loose primitive placements in world space grouped by colour and ordered by step."""
    if not model.loose:
        return {}
    cache = _GeometryCache(library_dir, loader=model.loader)
    by_col_step: dict[int, dict[int, list[tuple[np.ndarray, np.ndarray, np.ndarray]]]] = {}
    try:
        for prim_name, colour, step, matrix, mirrored in sorted(model.loose, key=lambda row: row[2]):
            m = cache.mesh(prim_name)
            if m.pos is None:
                continue
            pos_w, nor_w, fgroups = weld_mesh(m)
            invert_normals = mirrored != (m4_det3(matrix) < 0)
            pos_t, nor_t = _transform_mesh_verts(pos_w, nor_w, matrix, invert_normals)
            for raw_code, raw_idx in fgroups:
                mat_col = _resolve_face_colour(raw_code, "16", colour)
                idx = raw_idx.copy()
                if mirrored:
                    idx = idx.reshape(-1, 3)[:, [0, 2, 1]].reshape(-1)
                pos_c, nor_c, idx_c = _compact_group(pos_t, nor_t, idx)
                by_col_step.setdefault(mat_col, {}).setdefault(step, []).append((pos_c, nor_c, idx_c))
    finally:
        _merge_warnings(model, cache)
    return {
        col: [(step, _merge_material_chunks(chunks)) for step, chunks in by_step.items()]
        for col, by_step in by_col_step.items()
    }


def edges(
    model: Model,
    library_dir: Optional[str | Path] = None,
) -> dict[int, list[tuple[int, np.ndarray]]]:
    """Collect deduplicated world-space edge segments grouped by edge colour.

    Edges of loose primitives are included alongside part instances.

    Returns ``{edge_colour_code: [(step, segments), ...]}`` where:
    - ``edge_colour_code`` is the resolved LDraw integer edge colour code (edge
      colour ``24`` resolves to the edge of the instance/inherited colour via
      ``colour.Mat.edge``);
    - each list is ordered by ascending ``step`` (only steps introducing at least
      one new segment are included);
    - ``segments`` is a ``float32`` array of shape ``(K, 2, 3)`` in world space;
    - duplicate segments (in either endpoint direction) within ``0.001`` world
      units are removed, keeping the earliest ``step``.
    """
    cache = _GeometryCache(library_dir, loader=model.loader)
    collected: dict[str, list[tuple[str, np.ndarray, list[tuple[str, np.ndarray]]]]] = {}
    raw_by_col: dict[int, list[tuple[int, np.ndarray]]] = {}
    try:
        for part_idx, colour, step, _sub, _place, matrix, _mirrored in sorted(
            model.inst, key=lambda row: row[2]
        ):
            part_name = model.parts[part_idx]
            pieces = collected.get(part_name)
            if pieces is None:
                pieces = []
                for inherited_code, rel, _rel_inverted, name in _collect_parts(cache, part_name):
                    lgroups = cache.line_groups(name)
                    if lgroups:
                        pieces.append((inherited_code, rel, lgroups))
                collected[part_name] = pieces
            for inherited_code, rel, lgroups in pieces:
                world_mat = matrix @ rel
                for raw_code, src in lgroups:
                    edge_col = _resolve_edge_colour(cache, raw_code, inherited_code, colour)
                    segs = _apply_matrix(world_mat, src)
                    raw_by_col.setdefault(edge_col, []).append((step, segs))
        for prim_name, colour, step, matrix, _mirrored in model.loose:
            lgroups = cache.line_groups(prim_name)
            for raw_code, src in lgroups:
                edge_col = _resolve_edge_colour(cache, raw_code, "16", colour)
                segs = _apply_matrix(matrix, src)
                raw_by_col.setdefault(edge_col, []).append((step, segs))
    finally:
        _merge_warnings(model, cache)
    out: dict[int, list[tuple[int, np.ndarray]]] = {}
    for edge_col, chunks in raw_by_col.items():
        if model.loose:
            chunks.sort(key=lambda c: c[0])
        world = np.concatenate([segs for _, segs in chunks], axis=0)
        steps_arr = np.concatenate(
            [np.full(len(segs), step, dtype=np.int64) for step, segs in chunks]
        )
        q = _js_round(world * 1000.0).astype(np.int64)
        a = q[:, 0]
        b = q[:, 1]
        d = a - b
        sgn = np.where(d[:, 0] != 0, d[:, 0], np.where(d[:, 1] != 0, d[:, 1], d[:, 2]))
        swap = sgn > 0
        lo = np.where(swap[:, None], b, a)
        hi = np.where(swap[:, None], a, b)
        keys = np.concatenate([lo, hi], axis=1)
        _, first = np.unique(void_view(keys), return_index=True)
        keep = np.zeros(len(world), dtype=bool)
        keep[first] = True
        kept_world = (world[keep] + 0.0).astype(np.float32)
        kept_steps = steps_arr[keep]
        if len(kept_world) == 0:
            continue
        step_list: list[tuple[int, np.ndarray]] = []
        boundaries = np.flatnonzero(kept_steps[1:] != kept_steps[:-1]) + 1
        starts = [0, *boundaries.tolist()]
        ends = [*boundaries.tolist(), len(kept_world)]
        for s_idx, e_idx in zip(starts, ends):
            step_list.append((int(kept_steps[s_idx]), kept_world[s_idx:e_idx]))
        out[edge_col] = step_list
    return out
